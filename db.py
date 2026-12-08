"""SQLite helpers with explicit schema and parameterized queries."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from flask import current_app, g


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    gender TEXT NOT NULL DEFAULT 'Prefer not to say',
    prefer TEXT NOT NULL DEFAULT 'Open to any gender',
    city TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    hours TEXT NOT NULL DEFAULT '',
    work TEXT NOT NULL DEFAULT 'Other',
    sleep TEXT NOT NULL DEFAULT 'Flexible',
    guests TEXT NOT NULL DEFAULT 'Rarely',
    clean TEXT NOT NULL DEFAULT 'Shared routine',
    cooking TEXT NOT NULL DEFAULT 'Some days',
    pets TEXT NOT NULL DEFAULT 'No pets',
    min_rent INTEGER NOT NULL DEFAULT 0,
    max_rent INTEGER NOT NULL DEFAULT 0,
    move_date TEXT NOT NULL DEFAULT '',
    guests_strict INTEGER NOT NULL DEFAULT 0,
    sleep_strict INTEGER NOT NULL DEFAULT 0,
    bio TEXT NOT NULL DEFAULT '',
    onboarding_complete INTEGER NOT NULL DEFAULT 0,
    budget_inr_confirmed INTEGER NOT NULL DEFAULT 0,
    housing_status TEXT NOT NULL DEFAULT 'seeker',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS likes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    liker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    liked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (liker_id, liked_id, field),
    CHECK (liker_id != liked_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (sender_id != recipient_id)
);

CREATE INDEX IF NOT EXISTS idx_likes_liked ON likes(liked_id);
CREATE INDEX IF NOT EXISTS idx_likes_pair ON likes(liker_id, liked_id);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(sender_id, recipient_id);
"""


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db():
    if "db" not in g:
        # PUBLIC DEMO may set g.database_path to a per-visitor sandbox file.
        path = getattr(g, "database_path", None) or current_app.config["DATABASE"]
        target = current_app.config.get("TURSO_DATABASE_URL")
        if current_app.config.get("HOSTED_BETA") and target:
            import turso_serverless

            conn = turso_serverless.connect(
                target, auth_token=current_app.config["TURSO_AUTH_TOKEN"]
            )
            conn.row_factory = turso_serverless.Row
        else:
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db(app):
    with app.app_context():
        db = get_db()
        db.executescript(SCHEMA)
        db.commit()
        from migrations import run_migrations

        run_migrations(db, seed_fictional=not app.config.get("HOSTED_BETA"))
        if app.config.get("HOSTED_BETA"):
            db.execute(
                "CREATE TABLE IF NOT EXISTS uploaded_images "
                "(filename TEXT PRIMARY KEY, jpeg BLOB NOT NULL)"
            )
            db.commit()
            # Fail closed on misconfiguration rather than expose imported fixtures.
            if db.execute("SELECT 1 FROM users WHERE is_demo != 0 LIMIT 1").fetchone():
                raise RuntimeError("Hosted beta must use a separate database without demo accounts.")


@contextmanager
def db_transaction(db):
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise


def row_to_profile(row):
    if row is None:
        return None
    data = dict(row)
    data["guests_strict"] = bool(data.get("guests_strict"))
    data["sleep_strict"] = bool(data.get("sleep_strict"))
    data["onboarding_complete"] = bool(data.get("onboarding_complete"))
    data["budget_inr_confirmed"] = bool(data.get("budget_inr_confirmed", 0))
    status = (data.get("housing_status") or "seeker").strip()
    data["housing_status"] = status if status in ("seeker", "host") else "seeker"
    data["is_demo"] = bool(data.get("is_demo", 0))
    return data
