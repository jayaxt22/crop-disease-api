"""
auth.py  –  User registration, login, token-based auth middleware
"""

import os
import secrets
import hashlib
from datetime import datetime, timedelta
from functools import wraps

from flask import request, jsonify, g
from database import db_cursor

TOKEN_TTL_HOURS = int(os.environ.get("TOKEN_TTL_HOURS", 72))


# ─── Password hashing ─────────────────────────────────────────

def hash_password(plain: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.sha256((salt + plain).encode()).hexdigest()
    return f"{salt}${digest}"


def verify_password(plain: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
        return secrets.compare_digest(
            digest,
            hashlib.sha256((salt + plain).encode()).hexdigest()
        )
    except Exception:
        return False


# ─── Token helpers ────────────────────────────────────────────

def generate_token() -> str:
    return secrets.token_hex(32)          # 64-char hex string


def create_session(user_id: int) -> str:
    token = generate_token()
    expires = datetime.utcnow() + timedelta(hours=TOKEN_TTL_HOURS)
    with db_cursor(commit=True) as cur:
        cur.execute(
            "INSERT INTO sessions (user_id, token, expires_at) VALUES (%s, %s, %s)",
            (user_id, token, expires)
        )
    return token


def get_user_by_token(token: str) -> dict | None:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.name, u.phone, u.username,
                   u.village, u.district, u.state,
                   u.farm_size_acres, u.primary_crop, u.secondary_crops,
                   u.preferred_lang
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = %s
              AND s.expires_at > NOW()
              AND u.is_active = 1
            """,
            (token,)
        )
        return cur.fetchone()


# ─── Auth decorator ───────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid Authorization header"}), 401
        token = auth_header[7:]
        user = get_user_by_token(token)
        if not user:
            return jsonify({"error": "Invalid or expired token"}), 401
        g.current_user = user
        return f(*args, **kwargs)
    return decorated


def optional_auth(f):
    """Like login_required but sets g.current_user to None if no token."""
    @wraps(f)
    def decorated(*args, **kwargs):
        g.current_user = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
            g.current_user = get_user_by_token(token)
        return f(*args, **kwargs)
    return decorated


# ─── User CRUD ────────────────────────────────────────────────

def register_user(data: dict) -> dict:
    """
    Create a new user. Raises ValueError on validation / duplicate.
    Returns the created user row (without password).
    """
    required = ["name", "phone", "username", "password"]
    for field in required:
        if not data.get(field):
            raise ValueError(f"'{field}' is required")

    pw_hash = hash_password(data["password"])

    with db_cursor(commit=True) as cur:
        # check duplicates
        cur.execute(
            "SELECT id FROM users WHERE phone = %s OR username = %s",
            (data["phone"], data["username"])
        )
        if cur.fetchone():
            raise ValueError("Phone number or username already registered")

        cur.execute(
            """
            INSERT INTO users
              (name, phone, username, password_hash,
               village, district, state,
               farm_size_acres, primary_crop, secondary_crops,
               preferred_lang)
            VALUES
              (%s, %s, %s, %s,
               %s, %s, %s,
               %s, %s, %s,
               %s)
            """,
            (
                data["name"], data["phone"], data["username"], pw_hash,
                data.get("village"), data.get("district"), data.get("state"),
                data.get("farm_size_acres"), data.get("primary_crop"),
                data.get("secondary_crops"),
                data.get("preferred_lang", "en"),
            )
        )
        user_id = cur.lastrowid

    with db_cursor() as cur:
        cur.execute(
            """SELECT id, name, phone, username,
                      village, district, state,
                      farm_size_acres, primary_crop, secondary_crops,
                      preferred_lang, created_at
               FROM users WHERE id = %s""",
            (user_id,)
        )
        return cur.fetchone()


def login_user(username_or_phone: str, password: str) -> tuple[dict, str]:
    """Returns (user_dict, token) or raises ValueError."""
    with db_cursor() as cur:
        cur.execute(
            """SELECT id, name, phone, username, password_hash,
                      village, district, state,
                      farm_size_acres, primary_crop, secondary_crops,
                      preferred_lang
               FROM users
               WHERE (username = %s OR phone = %s) AND is_active = 1""",
            (username_or_phone, username_or_phone)
        )
        user = cur.fetchone()

    if not user or not verify_password(password, user["password_hash"]):
        raise ValueError("Invalid credentials")

    token = create_session(user["id"])
    user.pop("password_hash", None)
    return user, token
