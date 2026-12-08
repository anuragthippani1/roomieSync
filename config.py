"""App configuration. Local-only; secret is generated and persisted under instance/."""
import os
from pathlib import Path

from security import load_or_create_secret

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(exist_ok=True)
UPLOADS_DIR = INSTANCE_DIR / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)
SECRET_PATH = INSTANCE_DIR / "secret_key"


class Config:
    SECRET_KEY = load_or_create_secret(
        SECRET_PATH, os.environ.get("ROOMIESYNC_SECRET")
    )
    DATABASE = os.environ.get("ROOMIESYNC_DB", str(INSTANCE_DIR / "roomiesync.db"))
    # Bind localhost only; never expose to the network by default.
    HOST = "127.0.0.1"
    PORT = int(os.environ.get("ROOMIESYNC_PORT", "5001"))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 14
    # Allow small photo uploads (validated & re-encoded in media.py).
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024
    INSTANCE_PATH = str(INSTANCE_DIR)
    UPLOAD_FOLDER = str(UPLOADS_DIR)
