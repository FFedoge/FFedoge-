import hmac
import os
import secrets
import sqlite3

from flask import Flask, jsonify, request, session, send_from_directory
from flask_cors import CORS
from werkzeug.security import check_password_hash

from core import FFEDOGE, OpenAIProvider
from memory_api import memory_api
from auth_rate_limit import clear_login_attempts, record_login_attempt

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("FFEDOGE_SESSION_SECRET", ""),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="None",
    PERMANENT_SESSION_LIFETIME=1800,
    MAX_CONTENT_LENGTH=64 * 1024,
)

# Never reflect arbitrary origins or enable wildcard credentialed CORS.
allowed_origins = [
    origin.strip().rstrip("/")
    for origin in os.environ.get("FFEDOGE_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
CORS(app, origins=allowed_origins, supports_credentials=True)

app.register_blueprint(memory_api)

print("OPENAI_API_KEY detected:", bool(os.environ.get("OPENAI_API_KEY")))
assistant = FFEDOGE(OpenAIProvider())


def auth_is_configured():
    return bool(
        app.config["SECRET_KEY"]
        and os.environ.get("FFEDOGE_ADMIN_PASSWORD_HASH", "").strip()
    )


def login_required():
    if session.get("authenticated") is not True:
        return jsonify({"error": "Authentication required"}), 401
    return None


def csrf_required():
    expected = session.get("csrf_token", "")
    supplied = request.headers.get("X-FFEDOGE-CSRF", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        return jsonify({"error": "CSRF validation failed"}), 403
    return None


@app.route("/")
def home():
    # Serve the dashboard from the API origin so session cookies are first-party.
    return send_from_directory(app.root_path, "index.html")


@app.route("/auth/status", methods=["GET"])
def auth_status():
    return jsonify({
        "configured": auth_is_configured(),
        "authenticated": session.get("authenticated") is True,
    })


@app.route("/auth/login", methods=["POST"])
def auth_login():
    if not auth_is_configured():
        return jsonify({"error": "Authentication is not configured on this server"}), 503
    client_key = hmac.new(
        str(app.config["SECRET_KEY"]).encode("utf-8"),
        (request.remote_addr or "unknown").encode("utf-8"),
        "sha256",
    ).hexdigest()
    try:
        allowed, retry_after = record_login_attempt(client_key)
    except (OSError, sqlite3.Error):
        app.logger.exception("Login rate-limit storage is unavailable")
        return jsonify({"error": "Login is temporarily unavailable"}), 503
    if not allowed:
        response = jsonify({"error": "Too many login attempts. Try again later."})
        response.headers["Retry-After"] = str(retry_after)
        return response, 429

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("password"), str):
        return jsonify({"error": "A password is required"}), 400
    password = data["password"]
    if not password or len(password) > 1024:
        return jsonify({"error": "Invalid credentials"}), 401

    password_hash = os.environ["FFEDOGE_ADMIN_PASSWORD_HASH"].strip()
    try:
        valid = check_password_hash(password_hash, password)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        return jsonify({"error": "Invalid credentials"}), 401

    try:
        clear_login_attempts(client_key)
    except (OSError, sqlite3.Error):
        app.logger.exception("Could not clear successful login rate-limit history")
    session.clear()
    session.permanent = True
    session["authenticated"] = True
    session["identity"] = "owner"
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify({"authenticated": True, "csrf_token": session["csrf_token"]})


@app.route("/auth/me", methods=["GET"])
def auth_me():
    denied = login_required()
    if denied:
        return denied
    return jsonify({"authenticated": True, "csrf_token": session.get("csrf_token", "")})


@app.route("/auth/logout", methods=["POST"])
def auth_logout():
    denied = login_required()
    if denied:
        return denied
    denied = csrf_required()
    if denied:
        return denied
    session.clear()
    response = jsonify({"authenticated": False})
    response.delete_cookie(
        app.config.get("SESSION_COOKIE_NAME", "session"),
        secure=True,
        httponly=True,
        samesite="None",
    )
    return response


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("message"), str):
        return jsonify({"error": "Please enter a message"}), 400
    message = data["message"].strip()
    if not message:
        return jsonify({"error": "Please enter a message"}), 400
    if len(message) > 12000:
        return jsonify({"error": "Message is too long"}), 413

    try:
        reply = assistant.respond(message)
        return jsonify({"reply": reply})
    except Exception:
        app.logger.exception("Chat provider request failed")
        return jsonify({"error": "AI response is temporarily unavailable"}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
