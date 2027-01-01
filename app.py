import os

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
    if origin.strip()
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

print("OPENAI_API_KEY detected:", bool(os.environ.get("OPENAI_API_KEY")))
assistant = FFEDOGE(OpenAIProvider())


@app.route("/")
def home():
    return "FFEDOGE is online!"


@app.route("/health")
def health():
    # Report configuration presence only; never expose environment values.
    return jsonify({
        "status": "online",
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
