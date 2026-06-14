"""
Crop Disease Prediction API  –  v3
===================================
Flask server with:
  • MySQL persistence (users, predictions, dataset)
  • Token-based auth (register / login)
  • Dataset import from images-in-folders
  • Multilanguage responses (12 Indian languages)
  • Two prediction endpoints (multipart + base64)
"""
import os
import re
import json
import uuid
import base64
from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, request, jsonify, g
from flask_cors import CORS
from werkzeug.utils import secure_filename
import anthropic
from dotenv import load_dotenv
load_dotenv()   # loads .env file into os.environ

app = Flask(__name__)
CORS(app)   # allow all origins — tighten in production if needed

@app.route("/")
def home():
    return render_template("index.html")

from database import db_cursor, init_db
from auth     import (register_user, login_user, login_required,
                      optional_auth, get_user_by_token)
from dataset  import import_dataset, get_dataset_stats

# ─── Config ───────────────────────────────────────────────────────────────────

ALLOWED_EXTENSIONS  = {"png", "jpg", "jpeg", "webp", "gif"}
MAX_CONTENT_LENGTH  = 10 * 1024 * 1024
UPLOAD_FOLDER       = os.environ.get("UPLOAD_FOLDER", "uploads")
DEFAULT_LANG        = "en"

Path(UPLOAD_FOLDER).mkdir(parents=True, exist_ok=True)
# ── Groq API key for vision check & chatbot ───────────────────────────────────
# Set your gsk_... key below OR add GROQ_API_KEY=gsk_... to your .env file
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
if GROQ_API_KEY:
    os.environ["GROQ_API_KEY"] = GROQ_API_KEY   # make available to is_crop_image()

# ─── Supported Languages ──────────────────────────────────────────────────────

SUPPORTED_LANGUAGES = {
    "en": {"name": "English",   "native": "English"},
    "hi": {"name": "Hindi",     "native": "हिन्दी"},
    "mr": {"name": "Marathi",   "native": "मराठी"},
    "pa": {"name": "Punjabi",   "native": "ਪੰਜਾਬੀ"},
    "ta": {"name": "Tamil",     "native": "தமிழ்"},
    "te": {"name": "Telugu",    "native": "తెలుగు"},
    "kn": {"name": "Kannada",   "native": "ಕನ್ನಡ"},
    "bn": {"name": "Bengali",   "native": "বাংলা"},
    "gu": {"name": "Gujarati",  "native": "ગુજરાતી"},
    "or": {"name": "Odia",      "native": "ଓଡ଼ିଆ"},
    "ur": {"name": "Urdu",      "native": "اردو"},
    "ml": {"name": "Malayalam", "native": "മലയാളം"},
}

# ─── Helpers ──────────────────────────────────────────────────────────────────

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

def get_media_type(filename):
    ext = filename.rsplit(".", 1)[1].lower()
    return {"jpg":"image/jpeg","jpeg":"image/jpeg","png":"image/png",
            "webp":"image/webp","gif":"image/gif"}.get(ext, "image/jpeg")

def resolve_lang(raw, user=None):
    if not raw and user:
        raw = user.get("preferred_lang")
    if not raw:
        return DEFAULT_LANG
    code = raw.strip().lower()
    return code if code in SUPPORTED_LANGUAGES else DEFAULT_LANG

def save_upload(image_bytes: bytes, original_filename: str) -> str:
    """Save bytes to UPLOAD_FOLDER with a UUID name. Returns stored filename."""
    ext = original_filename.rsplit(".", 1)[-1].lower()
    stored = f"{uuid.uuid4().hex}.{ext}"
    (Path(UPLOAD_FOLDER) / stored).write_bytes(image_bytes)
    return stored

def build_system_prompt(lang_code: str) -> str:
    info      = SUPPORTED_LANGUAGES[lang_code]
    lang_name = info["name"]
    native    = info["native"]
    if lang_code == "en":
        lang_instr = "Write ALL text values in clear, simple English."
    else:
        lang_instr = (
            f"Write ALL human-readable text values (description, symptoms, "
            f"treatment steps, additional_notes, crop_identified, disease name) "
            f"in {lang_name} ({native}). Use simple everyday language a rural "
            f"farmer can understand. Keep JSON keys and enum values "
            f"(health_status, severity, urgency, affected_parts) in English."
        )
    return f"""You are an expert agronomist and plant pathologist.
Analyze the crop image and return ONLY a JSON object — no markdown, no extra text.

{lang_instr}

Required JSON schema:
{{
  "crop_identified": "string",
  "health_status": "Healthy | Diseased | Uncertain",
  "confidence": 0-100,
  "diseases": [
    {{
      "name": "string",
      "scientific_name": "string (English/Latin)",
      "probability": 0-100,
      "severity": "Mild | Moderate | Severe",
      "affected_parts": ["leaf","stem","root","fruit"],
      "description": "string",
      "symptoms": ["..."],
      "treatment": {{
        "immediate": ["..."],
        "preventive": ["..."],
        "chemical": ["..."],
        "organic": ["..."]
      }}
    }}
  ],
  "environmental_factors": ["..."],
  "urgency": "Low | Medium | High | Critical",
  "additional_notes": "string",
  "language_used": "{lang_code}"
}}"""



def save_prediction(user_id, original_filename, stored_filename,
                    lang_code, prediction: dict):
    """Save prediction to MySQL. Returns new prediction id."""
    crop    = prediction.get("crop_identified") or prediction.get("class", "")
    disease = prediction.get("diseases", [{}])[0].get("name", crop) if prediction.get("diseases") else crop
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO predictions
              (user_id, original_filename, stored_filename, lang,
               crop_name, disease_name,
               crop_identified, health_status,
               confidence, image_path, raw_prediction)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                user_id,
                original_filename,
                stored_filename,
                lang_code,
                crop,
                disease,
                crop,
                prediction.get("health_status", "Uncertain"),
                float(prediction.get("confidence", 0)),
                stored_filename,
                json.dumps(prediction),
            )
        )
        pred_id = cur.lastrowid
    return pred_id
def is_crop_image(image_bytes: bytes, filename: str) -> tuple[bool, str]:
    """Vision check disabled — all images allowed through."""
    return True, "ok"


def _run_prediction(image_bytes, filename, lang_code, user_id=None):
    import traceback

    if not image_bytes:
        return jsonify({"error": "Empty file"}), 400

    safe = secure_filename(filename)

    # ── Step 0: verify this is actually a crop/plant image ──
    valid, reason = is_crop_image(image_bytes, safe)
    if not valid:
        return jsonify({
            "error"      : "not_a_crop",
            "message"    : reason,
            "user_facing": True
        }), 422

    try:
        from model import predict_image

        # Step 1: get raw output
        raw = predict_image(image_bytes)

        # Step 2: convert to your format
        prediction = {
            "crop_identified": raw["class"],
            "health_status": "Healthy" if "healthy" in raw["class"].lower() else "Diseased",
            "confidence": raw["confidence"],
            "diseases": [
                {
                    "name": raw["class"],
                    "probability": raw["confidence"]
                }
            ]
        }

        # Step 3: save image + prediction to DB
        stored_name = save_upload(image_bytes, safe)
        try:
            pred_id = save_prediction(user_id, safe, stored_name, lang_code, prediction)
        except Exception as db_err:
            print(f"[db] save_prediction failed: {db_err}")
            pred_id = 0

    except Exception as e:
        tb = traceback.format_exc()
        print("=== PREDICTION ERROR ===")
        print(tb)
        print("========================")
        return jsonify({"error": str(e), "detail": tb}), 500

    return jsonify({
        "prediction_id": pred_id,
        "filename": safe,
        "lang": lang_code,
        "prediction": prediction,
    }), 200

# ─── Auth Routes ──────────────────────────────────────────────────────────────

@app.route("/auth/register", methods=["POST"])
def register():
    """
    POST /auth/register
    Body (JSON):
      name, phone, username, password           ← required
      village, district, state                  ← optional
      farm_size_acres, primary_crop,
      secondary_crops, preferred_lang           ← optional
    """
    data = request.get_json(silent=True) or {}
    try:
        user = register_user(data)
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    return jsonify({"message": "Registered successfully", "user": user}), 201


@app.route("/auth/login", methods=["POST"])
def login():
    """
    POST /auth/login
    Body (JSON): { "username": "...", "password": "..." }
    username can be the phone number too.
    """
    data     = request.get_json(silent=True) or {}
    username = data.get("username") or data.get("phone", "")
    password = data.get("password", "")
    try:
        user, token = login_user(username, password)
    except ValueError as e:
        return jsonify({"error": str(e)}), 401
    return jsonify({"token": token, "user": user}), 200


@app.route("/auth/me", methods=["GET"])
@login_required
def me():
    return jsonify({"user": g.current_user}), 200


# ─── Prediction Routes ────────────────────────────────────────────────────────

@app.route("/predict", methods=["POST"])
@optional_auth
def predict():
    """POST /predict?lang=hi  —  multipart/form-data, field 'image'"""
    if "image" not in request.files:
        return jsonify({"error": "No 'image' field"}), 400
    file = request.files["image"]
    if not file.filename or not allowed_file(file.filename):
        return jsonify({"error": "Invalid or unsupported file"}), 415
    lang      = resolve_lang(
        request.args.get("lang") or request.form.get("lang"),
        g.current_user
    )
    user_id   = g.current_user["id"] if g.current_user else None
    return _run_prediction(file.read(), file.filename, lang, user_id)


@app.route("/predict/base64", methods=["POST"])
@optional_auth
def predict_base64():
    """POST /predict/base64  —  JSON { image, filename, lang }"""
    body = request.get_json(silent=True) or {}
    if "image" not in body:
        return jsonify({"error": "Body must include 'image' (base64)"}), 400
    filename = body.get("filename", "upload.jpg")
    if not allowed_file(filename):
        return jsonify({"error": "Unsupported file type"}), 415
    try:
        image_bytes = base64.b64decode(body["image"])
    except Exception:
        return jsonify({"error": "Invalid base64"}), 400
    lang    = resolve_lang(body.get("lang") or request.args.get("lang"), g.current_user)
    user_id = g.current_user["id"] if g.current_user else None
    return _run_prediction(image_bytes, filename, lang, user_id)


# ─── Prediction History ───────────────────────────────────────────────────────

@app.route("/predictions", methods=["GET"])
@login_required
def my_predictions():
    """GET /predictions?page=1&limit=20  —  logged-in user's history"""
    page  = max(1, int(request.args.get("page",  1)))
    limit = min(50, int(request.args.get("limit", 20)))
    offset = (page - 1) * limit
    uid = g.current_user["id"]

    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM predictions WHERE user_id=%s", (uid,))
        total = cur.fetchone()["n"]

        cur.execute(
            """SELECT id, original_filename, lang,
                      IFNULL(crop_identified, crop_name) AS crop_identified,
                      IFNULL(health_status, 'Uncertain') AS health_status,
                      confidence, urgency, created_at
               FROM predictions
               WHERE user_id = %s
               ORDER BY created_at DESC
               LIMIT %s OFFSET %s""",
            (uid, limit, offset)
        )
        rows = cur.fetchall()

    return jsonify({
        "total": total, "page": page, "limit": limit,
        "predictions": rows
    }), 200


@app.route("/predictions/stats", methods=["GET"])
@login_required
def my_prediction_stats():
    """GET /predictions/stats — summary stats for logged-in user"""
    uid = g.current_user["id"]
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS total FROM predictions WHERE user_id=%s", (uid,))
        total = cur.fetchone()["total"]
        cur.execute(
            """SELECT COUNT(*) AS n FROM predictions
               WHERE user_id=%s AND health_status='Healthy'""", (uid,)
        )
        healthy = cur.fetchone()["n"]
        cur.execute(
            """SELECT COUNT(*) AS n FROM predictions
               WHERE user_id=%s AND health_status='Diseased'""", (uid,)
        )
        diseased = cur.fetchone()["n"]
        cur.execute(
            """SELECT AVG(confidence) AS avg_conf FROM predictions
               WHERE user_id=%s AND confidence IS NOT NULL""", (uid,)
        )
        avg_conf = cur.fetchone()["avg_conf"] or 0
        cur.execute(
            """SELECT IFNULL(crop_identified, crop_name) AS crop, COUNT(*) AS cnt
               FROM predictions WHERE user_id=%s
               AND (crop_identified IS NOT NULL OR crop_name IS NOT NULL)
               GROUP BY IFNULL(crop_identified, crop_name)
               ORDER BY cnt DESC""", (uid,)
        )
        crops = cur.fetchall()
    return jsonify({
        "total"   : total,
        "healthy" : healthy,
        "diseased": diseased,
        "avg_confidence": round(float(avg_conf), 1),
        "crop_breakdown": crops,
    }), 200


@app.route("/predictions/<int:pred_id>", methods=["GET"])
@login_required
def prediction_detail(pred_id):
    uid = g.current_user["id"]
    with db_cursor() as cur:
        cur.execute(
            "SELECT * FROM predictions WHERE id=%s AND user_id=%s",
            (pred_id, uid)
        )
        row = cur.fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    # raw_prediction stored as JSON string — parse it
    if isinstance(row.get("raw_prediction"), str):
        row["raw_prediction"] = json.loads(row["raw_prediction"])
    return jsonify(row), 200


# ─── Dataset Routes ───────────────────────────────────────────────────────────

@app.route("/dataset/import", methods=["POST"])
def dataset_import():
    """
    POST /dataset/import
    Body (JSON): { "path": "/absolute/path/to/dataset" }
    Scans the folder and imports image metadata to MySQL.
    """
    body = request.get_json(silent=True) or {}
    root = body.get("path", "").strip()
    if not root or not os.path.isdir(root):
        return jsonify({"error": "Provide a valid 'path' to the dataset folder"}), 400
    try:
        result = import_dataset(root)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(result), 200


@app.route("/dataset/stats", methods=["GET"])
def dataset_stats():
    """GET /dataset/stats — image counts by crop and split"""
    try:
        stats = get_dataset_stats()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(stats), 200


@app.route("/dataset/images", methods=["GET"])
def dataset_images():
    """GET /dataset/images?crop=Wheat&split=train&page=1&limit=50"""
    crop  = request.args.get("crop")
    split = request.args.get("split")
    page  = max(1, int(request.args.get("page",  1)))
    limit = min(200, int(request.args.get("limit", 50)))
    offset = (page - 1) * limit

    filters, params = [], []
    if crop:
        filters.append("crop_name = %s");  params.append(crop)
    if split:
        filters.append("split = %s");      params.append(split)

    where = ("WHERE " + " AND ".join(filters)) if filters else ""

    with db_cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM dataset_images {where}", params)
        total = cur.fetchone()["n"]
        cur.execute(
            f"SELECT * FROM dataset_images {where} ORDER BY id LIMIT %s OFFSET %s",
            params + [limit, offset]
        )
        rows = cur.fetchall()

    return jsonify({"total": total, "page": page, "limit": limit, "images": rows}), 200


# ─── Chat Route (Kisan AI — proxied server-side so key stays secret) ─────────

@app.route("/chat", methods=["POST"])
@optional_auth
def chat():
    """
    POST /chat
    Body (JSON): { "messages": [...], "lang": "hi" }
    Proxies to Groq so the API key never touches the browser.
    """
    import urllib.request, urllib.error

    body     = request.get_json(silent=True) or {}
    messages = body.get("messages", [])
    lang     = body.get("lang", "en")

    if not messages:
        return jsonify({"error": "No messages provided"}), 400

    groq_key = os.environ.get("GROQ_API_KEY", "")
    if not groq_key:
        return jsonify({"error": "GROQ_API_KEY not configured on server"}), 503

    # System prompt for Kisan AI
    lang_info = SUPPORTED_LANGUAGES.get(lang, SUPPORTED_LANGUAGES["en"])
    system_msg = {
        "role": "system",
        "content": (
            f"You are Kisan AI, a friendly expert agronomist assistant for Indian farmers. "
            f"Provide practical, actionable advice about crop diseases, treatments, and farming. "
            f"Be concise and farmer-friendly. Use simple language. "
            f"When mentioning medicines or chemicals, also suggest organic alternatives. "
            f"Respond in {lang_info['name']} ({lang_info['native']}) if the user wrote in that language, "
            f"otherwise respond in English."
        )
    }

    # Build message list — inject system prompt if not already present
    full_messages = messages if messages and messages[0].get("role") == "system" else [system_msg] + messages

    # Try models in order
    CHAT_MODELS = [
        "llama3-8b-8192",
        "llama-3.1-8b-instant",
        "mixtral-8x7b-32768",
    ]

    payload = json.dumps({
        "model"      : CHAT_MODELS[0],
        "messages"   : full_messages,
        "max_tokens" : 600,
        "temperature": 0.7,
    }).encode("utf-8")

    last_error = "All Groq models failed"
    for model in CHAT_MODELS:
        try:
            payload = json.dumps({
                "model"      : model,
                "messages"   : full_messages,
                "max_tokens" : 600,
                "temperature": 0.7,
            }).encode("utf-8")

            req = urllib.request.Request(
                "https://api.groq.com/openai/v1/chat/completions",
                data    = payload,
                headers = {
                    "Content-Type" : "application/json",
                    "Authorization": f"Bearer {groq_key}",
                },
                method = "POST"
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            reply = data["choices"][0]["message"]["content"]
            return jsonify({"reply": reply, "model": model}), 200

        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            print(f"[chat] HTTP {e.code} model={model}: {err_body[:200]}")
            last_error = err_body
            if e.code == 401:
                return jsonify({"error": "Invalid GROQ_API_KEY"}), 502
            continue   # try next model
        except Exception as e:
            print(f"[chat] ERROR model={model}: {e}")
            last_error = str(e)
            continue

    return jsonify({"error": f"Chat service unavailable: {last_error[:200]}"}), 502


# ─── Utility Routes ───────────────────────────────────────────────────────────

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "version": "3.0"}), 200


@app.route("/languages", methods=["GET"])
def languages():
    return jsonify({
        "default": DEFAULT_LANG,
        "languages": [{"code": c, **v} for c, v in SUPPORTED_LANGUAGES.items()]
    }), 200


# ─── Admin Routes ────────────────────────────────────────────────────────────
# Protected by ADMIN_SECRET env var — set it before running!
# Access: http://localhost:5000/admin
ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "admin123")

def admin_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        token = (request.headers.get("X-Admin-Token") or
                 request.args.get("token") or "")
        if token != ADMIN_SECRET:
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated

@app.route("/admin")
def admin_page():
    return render_template("admin.html")

# ── Users ──
@app.route("/admin/users", methods=["GET"])
@admin_required
def admin_users():
    page   = max(1, int(request.args.get("page", 1)))
    limit  = min(100, int(request.args.get("limit", 20)))
    search = request.args.get("search", "").strip()
    offset = (page - 1) * limit
    where, params = "", []
    if search:
        where  = "WHERE name LIKE %s OR username LIKE %s OR phone LIKE %s OR district LIKE %s"
        params = [f"%{search}%"] * 4
    with db_cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM users {where}", params)
        total = cur.fetchone()["n"]
        cur.execute(
            f"""SELECT id, name, phone, username, village, district, state,
                       farm_size_acres, primary_crop, preferred_lang,
                       is_active, created_at
                FROM users {where} ORDER BY created_at DESC
                LIMIT %s OFFSET %s""",
            params + [limit, offset]
        )
        rows = cur.fetchall()
    # make datetime serializable
    for r in rows:
        if r.get("created_at"):
            r["created_at"] = str(r["created_at"])
    return jsonify({"total": total, "page": page, "limit": limit, "users": rows})

@app.route("/admin/users/<int:uid>", methods=["GET"])
@admin_required
def admin_user_detail(uid):
    with db_cursor() as cur:
        cur.execute(
            """SELECT id, name, phone, username, village, district, state,
                      farm_size_acres, primary_crop, secondary_crops,
                      preferred_lang, is_active, created_at, updated_at
               FROM users WHERE id=%s""", (uid,)
        )
        user = cur.fetchone()
    if not user:
        return jsonify({"error": "Not found"}), 404
    for k in ("created_at", "updated_at"):
        if user.get(k): user[k] = str(user[k])
    return jsonify(user)

@app.route("/admin/users/<int:uid>", methods=["PUT"])
@admin_required
def admin_update_user(uid):
    data    = request.get_json(silent=True) or {}
    allowed = ["name","phone","username","village","district","state",
               "farm_size_acres","primary_crop","secondary_crops",
               "preferred_lang","is_active"]
    fields  = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return jsonify({"error": "No valid fields"}), 400
    set_clause = ", ".join(f"{k}=%s" for k in fields)
    with db_cursor(commit=True) as cur:
        cur.execute(f"UPDATE users SET {set_clause} WHERE id=%s",
                    list(fields.values()) + [uid])
    return jsonify({"message": "Updated", "updated": list(fields.keys())})

@app.route("/admin/users/<int:uid>", methods=["DELETE"])
@admin_required
def admin_delete_user(uid):
    with db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM users WHERE id=%s", (uid,))
    return jsonify({"message": f"User {uid} deleted"})

@app.route("/admin/users/<int:uid>/toggle", methods=["POST"])
@admin_required
def admin_toggle_user(uid):
    with db_cursor(commit=True) as cur:
        cur.execute("UPDATE users SET is_active = 1 - is_active WHERE id=%s", (uid,))
        cur.execute("SELECT is_active FROM users WHERE id=%s", (uid,))
        row = cur.fetchone()
    return jsonify({"is_active": row["is_active"] if row else None})

# ── Predictions ──
@app.route("/admin/predictions", methods=["GET"])
@admin_required
def admin_predictions():
    page   = max(1, int(request.args.get("page", 1)))
    limit  = min(100, int(request.args.get("limit", 20)))
    offset = (page - 1) * limit
    uid    = request.args.get("user_id")
    where, params = "", []
    if uid:
        where  = "WHERE p.user_id=%s"
        params = [uid]
    with db_cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM predictions p {where}", params)
        total = cur.fetchone()["n"]
        cur.execute(
            f"""SELECT p.id, p.user_id, u.name AS user_name, u.username,
                       IFNULL(p.crop_identified, p.crop_name) AS crop_identified,
                       IFNULL(p.health_status, 'Unknown')     AS health_status,
                       IFNULL(p.confidence, 0)                AS confidence,
                       IFNULL(p.lang, 'en')                   AS lang,
                       p.original_filename, p.created_at
                FROM predictions p
                LEFT JOIN users u ON u.id = p.user_id
                {where}
                ORDER BY p.created_at DESC
                LIMIT %s OFFSET %s""",
            params + [limit, offset]
        )
        rows = cur.fetchall()
    for r in rows:
        if r.get("created_at"): r["created_at"] = str(r["created_at"])
    return jsonify({"total": total, "page": page, "limit": limit, "predictions": rows})

@app.route("/admin/predictions/<int:pid>", methods=["DELETE"])
@admin_required
def admin_delete_prediction(pid):
    with db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM predictions WHERE id=%s", (pid,))
    return jsonify({"message": f"Prediction {pid} deleted"})

# ── Dashboard stats ──
@app.route("/admin/stats", methods=["GET"])
@admin_required
def admin_stats():
    with db_cursor() as cur:
        # Users
        cur.execute("SELECT COUNT(*) AS n FROM users")
        total_users = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM users WHERE is_active=1")
        active_users = cur.fetchone()["n"]
        # Predictions total
        cur.execute("SELECT COUNT(*) AS n FROM predictions")
        total_preds = cur.fetchone()["n"]
        # Check if health_status column exists
        cur.execute("""
            SELECT COUNT(*) AS n FROM information_schema.columns
            WHERE table_schema = DATABASE()
              AND table_name = 'predictions'
              AND column_name = 'health_status'
        """)
        has_health_status = cur.fetchone()["n"] > 0
        if has_health_status:
            cur.execute("SELECT COUNT(*) AS n FROM predictions WHERE health_status='Diseased'")
            diseased = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) AS n FROM predictions WHERE health_status='Healthy'")
            healthy = cur.fetchone()["n"]
        else:
            diseased = 0
            healthy  = 0
        # Top crops
        cur.execute("""
            SELECT IFNULL(crop_identified, crop_name) AS crop_identified,
                   COUNT(*) AS cnt
            FROM predictions
            WHERE crop_identified IS NOT NULL OR crop_name IS NOT NULL
            GROUP BY IFNULL(crop_identified, crop_name)
            ORDER BY cnt DESC LIMIT 5
        """)
        top_crops = cur.fetchall()
        # Weekly activity
        cur.execute("""
            SELECT DATE(created_at) AS day, COUNT(*) AS cnt
            FROM predictions
            WHERE created_at >= DATE_SUB(NOW(), INTERVAL 7 DAY)
            GROUP BY day ORDER BY day
        """)
        weekly = cur.fetchall()
        for r in weekly:
            r["day"] = str(r["day"])
    return jsonify({
        "total_users"      : total_users,
        "active_users"     : active_users,
        "total_predictions": total_preds,
        "diseased"         : diseased,
        "healthy"          : healthy,
        "top_crops"        : top_crops,
        "weekly_activity"  : weekly,
    })

# ─── Entrypoint ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    init_db("schema.sql")           # create tables if they don't exist
    port  = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
