import os

from flask import Flask, jsonify, request
from flask_cors import CORS
from core import FFEDOGE, OpenAIProvider
from memory_api import memory_api
from oracle_api import oracle_api

app = Flask(__name__)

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
            "methods": ["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        }
    },
)

app.register_blueprint(memory_api)
app.register_blueprint(oracle_api)

print("OPENAI_API_KEY detected:", bool(os.environ.get("OPENAI_API_KEY")))
assistant = FFEDOGE(OpenAIProvider())


@app.route("/")
def home():
    return "FFEDOGE is online!"


@app.route("/health")
def health():
    return jsonify({"status": "online", "memory_auth": "available"})


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    message = data.get("message", "").strip()

    if not message:
        return jsonify({"error": "Please enter a message"}), 400

    try:
        reply = assistant.respond(message)
        return jsonify({"reply": reply})
    except Exception:
        app.logger.exception("FFEDOGE chat request failed.")
        return jsonify({"error": "AI response is currently unavailable."}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
