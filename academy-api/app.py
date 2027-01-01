import os, re, json, hmac, hashlib, secrets
from contextlib import contextmanager
from datetime import timedelta
from flask import Flask, request, jsonify
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
CORS(app, resources={r"/api/*": {"origins": ["https://young-ai-innovators-academy.onrender.com"]}})
serializer = URLSafeTimedSerializer(os.environ["APP_SECRET"], salt="young-ai-academy-parent-session")
SETUP_CODE = os.environ["SETUP_CODE"]
VALID_CLASSES = {"ai","art","video","story","voice","edit","code","safety"}

def db():
    return psycopg2.connect(os.environ["DATABASE_URL"], sslmode="require", cursor_factory=RealDictCursor)

@contextmanager
def connection():
    conn = db()
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def password_hash(value):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", value.encode(), salt, 310000)
    return "pbkdf2_sha256$310000$%s$%s" % (salt.hex(), digest.hex())

def password_verify(value, encoded):
    try:
        algo, rounds, salt, expected = encoded.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", value.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return algo == "pbkdf2_sha256" and hmac.compare_digest(actual, expected)
    except Exception:
        return False

def parent_required():
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not token:
        return None
    try:
        data = serializer.loads(token, max_age=60*60*24*30)
        return data if data.get("role") == "parent" else None
    except (BadSignature, SignatureExpired):
        return None

def student_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()

@app.get("/healthz")
def health():
    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return jsonify(status="ok", database="connected")
    except Exception:
        app.logger.exception("Health check failed")
        return jsonify(status="unavailable"), 503

@app.post("/api/setup")
def setup():
    body = request.get_json(silent=True) or {}
    if not hmac.compare_digest(str(body.get("setup_code","")), SETUP_CODE):
        return jsonify(error="Setup code is not correct."), 403
    password = str(body.get("parent_password",""))
    join_code = str(body.get("student_code","")).strip()
    name = str(body.get("student_name","")).strip()[:40]
    if len(password) < 10:
        return jsonify(error="Choose a parent password with at least 10 characters."), 400
    if not re.fullmatch(r"[A-Za-z0-9-]{8,32}", join_code):
        return jsonify(error="Student access code must be 8–32 letters, numbers or hyphens."), 400
    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) AS n FROM parent_accounts")
                if cur.fetchone()["n"]:
                    return jsonify(error="Parent setup has already been completed. Please sign in."), 409
                cur.execute("INSERT INTO parent_accounts(username,password_hash) VALUES('parent',%s)", (password_hash(password),))
                cur.execute("INSERT INTO academy_students(display_name,join_code_hash) VALUES(%s,%s)", (name,student_hash(join_code)))
        token = serializer.dumps({"role":"parent","username":"parent"})
        return jsonify(token=token, message="Parent account created.")
    except Exception:
        app.logger.exception("Parent setup failed")
        return jsonify(error="Could not complete setup. Please try again."), 500

@app.post("/api/login")
def login():
    body = request.get_json(silent=True) or {}
    password = str(body.get("password",""))
    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT password_hash FROM parent_accounts WHERE username='parent'")
                row = cur.fetchone()
        if not row or not password_verify(password, row["password_hash"]):
            return jsonify(error="Password was not accepted."), 401
        return jsonify(token=serializer.dumps({"role":"parent","username":"parent"}))
    except Exception:
        app.logger.exception("Parent login failed")
        return jsonify(error="Sign-in is temporarily unavailable."), 503

@app.post("/api/student/progress")
def student_progress():
    body = request.get_json(silent=True) or {}
    code = str(body.get("student_code","")).strip()
    classroom = str(body.get("classroom_id",""))
    work = str(body.get("work_text",""))[:5000]
    score = body.get("quiz_score")
    completed = bool(body.get("completed",False))
    name = str(body.get("student_name","")).strip()[:40]
    if classroom not in VALID_CLASSES or not re.fullmatch(r"[A-Za-z0-9-]{8,32}", code):
        return jsonify(error="Classroom or student access code is invalid."), 400
    if score is not None and (not isinstance(score,int) or score < 0 or score > 3):
        return jsonify(error="Quiz score is invalid."), 400
    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM academy_students WHERE join_code_hash=%s", (student_hash(code),))
                student = cur.fetchone()
                if not student:
                    return jsonify(error="Student access code was not recognized."), 403
                if name:
                    cur.execute("UPDATE academy_students SET display_name=%s WHERE id=%s", (name,student["id"]))
                cur.execute("""INSERT INTO student_progress(student_id,classroom_id,work_text,quiz_score,completed)
                    VALUES(%s,%s,%s,%s,%s)
                    ON CONFLICT(student_id,classroom_id) DO UPDATE SET
                    work_text=CASE WHEN EXCLUDED.work_text='' THEN student_progress.work_text ELSE EXCLUDED.work_text END,
                    quiz_score=COALESCE(EXCLUDED.quiz_score,student_progress.quiz_score),
                    completed=student_progress.completed OR EXCLUDED.completed,
                    updated_at=now()""", (student["id"],classroom,work,score,completed))
                cur.execute("INSERT INTO academy_activity(student_id,event_type,classroom_id,details) VALUES(%s,%s,%s,%s::jsonb)",
                    (student["id"],"progress_saved",classroom,json.dumps({"quiz_score":score,"completed":completed,"work_saved":bool(work)})))
        return jsonify(status="saved")
    except Exception:
        app.logger.exception("Student progress save failed")
        return jsonify(error="Progress could not be saved online. It remains on this device; try again later."), 503

@app.get("/api/parent/progress")
def parent_progress():
    if not parent_required():
        return jsonify(error="Please sign in again."), 401
    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,display_name,created_at FROM academy_students ORDER BY id LIMIT 1")
                student = cur.fetchone()
                if not student:
                    return jsonify(student=None,classes=[])
                cur.execute("""SELECT classroom_id,work_text,quiz_score,completed,updated_at
                    FROM student_progress WHERE student_id=%s ORDER BY classroom_id""",(student["id"],))
                rows=cur.fetchall()
                cur.execute("""SELECT event_type,classroom_id,created_at FROM academy_activity
                    WHERE student_id=%s ORDER BY created_at DESC LIMIT 25""",(student["id"],))
                activity=cur.fetchall()
        return jsonify(student=student,classes=rows,activity=activity)
    except Exception:
        app.logger.exception("Parent progress read failed")
        return jsonify(error="Progress is temporarily unavailable."), 503

@app.post("/api/parent/change-student-code")
def change_student_code():
    if not parent_required():
        return jsonify(error="Please sign in again."), 401
    body=request.get_json(silent=True) or {}
    code=str(body.get("student_code","")).strip()
    if not re.fullmatch(r"[A-Za-z0-9-]{8,32}",code):
        return jsonify(error="Use 8–32 letters, numbers or hyphens."),400
    try:
        with connection() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE academy_students SET join_code_hash=%s",(student_hash(code),))
        return jsonify(status="updated")
    except Exception:
        app.logger.exception("Student code update failed")
        return jsonify(error="Could not update student code."),503

@app.errorhandler(413)
def too_large(_):
    return jsonify(error="Request is too large."),413

if __name__ == "__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT","10000")))
