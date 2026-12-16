
from flask import Flask, request, jsonify
from flask_cors import CORS
from core import FFEDOGE, OpenAIProvider

app = Flask(__name__)
CORS(app)
import os
print("OPENAI_API_KEY detected:", bool(os.environ.get("OPENAI_API_KEY")))
assistant = FFEDOGE(OpenAIProvider())

@app.route("/")
def home():
    return "FFEDOGE is online!"

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    message = data.get("message", "").strip()

    if not message:
        return jsonify({"error": "Please enter a message"}), 400

    try:
        reply = assistant.respond(message)
        return jsonify({"reply": reply})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
