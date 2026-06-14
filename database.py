"""
database.py  –  MySQL connection pool via PyMySQL + helpers
"""

import os
import pymysql
import pymysql.cursors
from contextlib import contextmanager

# ─── Pool-like config (single connection factory; swap for pooling lib if needed) ─

DB_CONFIG = {
    "host"    : os.environ.get("DB_HOST",   "localhost"),
    "port"    : int(os.environ.get("DB_PORT", 3306)),
    "user"    : os.environ.get("DB_USER",   "cropuser"),
    "password": os.environ.get("DB_PASS",   "1234"),
    "database": os.environ.get("DB_NAME",   "crop_disease_db"),
    "charset" : "utf8mb4",
    "cursorclass": pymysql.cursors.DictCursor,
    "autocommit" : False,
}


def get_connection():
    return pymysql.connect(**DB_CONFIG)


@contextmanager
def db_cursor(commit: bool = False):
    """
    Context manager that yields a cursor and optionally commits.
    Always closes the connection.

    Usage:
        with db_cursor(commit=True) as cur:
            cur.execute("INSERT ...")
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(schema_path: str = "schema.sql"):
    """
    Run the schema SQL file against the database.
    Safe to call on every startup (uses CREATE TABLE IF NOT EXISTS).
    """
    with open(schema_path, "r") as f:
        sql = f.read()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for statement in sql.split(";"):
                stmt = statement.strip()
                if stmt:
                    cur.execute(stmt)
        conn.commit()
    finally:
        conn.close()
