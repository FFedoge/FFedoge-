import os
import math
import time
from collections import deque
from threading import Lock

from flask import Flask, jsonify, request
from flask_cors import CORS
from core import FFEDOGE, OpenAIProvider
from memory_api import memory_api
from agent_api import agent_api

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

# Only the deployed FFEDOGE dashboard origin may call this API from a browser.
_allowed_origins = [
    origin.strip()
    for origin in os.environ.get(
        "FFEDOGE_ALLOWED_ORIGINS", "https://ffedoge.github.io"
    ).split(",")
    if origin.strip() and origin.strip() != "*"
]
CORS(
    app,
    resources={
        r"/*": {
            "origins": _allowed_origins,
            "allow_headers": ["Content-Type", "Authorization"],
            "methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        }
    },
)

app.register_blueprint(memory_api)
app.register_blueprint(agent_api)


@app.after_request
def apply_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.path == "/chat" or request.path == "/health" or request.path.startswith("/memory/"):
        response.headers["Cache-Control"] = "no-store"
    return response


assistant = FFEDOGE(OpenAIProvider())


@app.route("/")
def home():
    return "FFEDOGE is online!"


@app.route("/health")
def health():
    # Report configuration presence only; never expose environment values.
    return jsonify({
        "status": "online",
        "ai_provider_configured": bool(os.environ.get("OPENAI_API_KEY", "").strip()),
        "agent_worker_opt_in": (
            os.environ.get("FFEDOGE_AGENT_WORKER_ENABLED", "").strip().lower() == "true"
        ),
        "chat_rate_limit_per_minute": CHAT_RATE_LIMIT_PER_MINUTE,
        "chat_rate_limit_scope": "per_process",
        "memory_auth_configured": bool(
            os.environ.get("FFEDOGE_ADMIN_PASSWORD_HASH", "").strip()
            and os.environ.get("FFEDOGE_SESSION_SECRET", "").strip()
        ),
        "memory_database_configured": bool(
            os.environ.get("DATABASE_URL", "").strip()
        ),
        "github_workspace_token_configured": bool(
            os.environ.get("FFEDOGE_GITHUB_TOKEN", "").strip()
            and os.environ.get(
                "FFEDOGE_GITHUB_REPOSITORY", "FFedoge/FFedoge-"
            ).strip() == "FFedoge/FFedoge-"
        ),
    })


MAX_CHAT_MESSAGE_LENGTH = 8000
CHAT_RATE_WINDOW_SECONDS = 60
try:
    CHAT_RATE_LIMIT_PER_MINUTE = max(
        1, min(1000, int(os.environ.get("FFEDOGE_CHAT_RATE_LIMIT_PER_MINUTE", "20")))
    )
except ValueError:
    CHAT_RATE_LIMIT_PER_MINUTE = 20

# Best-effort, per-process protection for the model-backed public chat route.
# A shared/edge limiter is still required for multi-instance production scaling.
_chat_request_times = deque()
_chat_rate_lock = Lock()


def _consume_chat_rate_limit():
    now = time.monotonic()
    cutoff = now - CHAT_RATE_WINDOW_SECONDS
    with _chat_rate_lock:
        while _chat_request_times and _chat_request_times[0] <= cutoff:
            _chat_request_times.popleft()
        if len(_chat_request_times) >= CHAT_RATE_LIMIT_PER_MINUTE:
            retry_after = max(
                1, math.ceil(_chat_request_times[0] + CHAT_RATE_WINDOW_SECONDS - now)
            )
            return False, retry_after
        _chat_request_times.append(now)
    return True, 0


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Send a JSON object containing a message."}), 400

    raw_message = data.get("message")
    if not isinstance(raw_message, str):
        return jsonify({"error": "Message must be text."}), 400

    message = raw_message.strip()
    if not message:
        return jsonify({"error": "Please enter a message."}), 400
    if len(message) > MAX_CHAT_MESSAGE_LENGTH:
        return jsonify({
            "error": "Message is too long. Maximum length is 8000 characters."
        }), 413

    allowed, retry_after = _consume_chat_rate_limit()
    if not allowed:
        response = jsonify({"error": "Too many chat requests. Please wait before trying again."})
        response.status_code = 429
        response.headers["Retry-After"] = str(retry_after)
        return response

    try:
        reply = assistant.respond(message)
        if not isinstance(reply, str) or not reply.strip():
            app.logger.error("FFEDOGE provider returned an empty or invalid response.")
            return jsonify({"error": "AI response is currently unavailable."}), 503
        return jsonify({"reply": reply})
    except Exception:
        app.logger.exception("FFEDOGE chat request failed.")
        return jsonify({"error": "AI response is currently unavailable."}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
