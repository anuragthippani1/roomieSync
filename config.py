"""App configuration. Local persists under instance/; PUBLIC DEMO uses ephemeral temp sandboxes."""
import os
import secrets
import tempfile
from pathlib import Path

from security import load_or_create_secret

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
SECRET_PATH = INSTANCE_DIR / "secret_key"

PUBLIC_DEMO_ENV = os.environ.get("ROOMIESYNC_PUBLIC_DEMO", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


def _local_dirs():
    INSTANCE_DIR.mkdir(exist_ok=True)
    uploads = INSTANCE_DIR / "uploads"
    uploads.mkdir(exist_ok=True)
    return uploads


if os.environ.get("ROOMIESYNC_HOSTED_BETA") == "1":
    class Config:
        HOSTED_BETA = True
        BETA_MODERATOR_EMAILS = os.environ.get("ROOMIESYNC_MODERATOR_EMAILS", "")
        PUBLIC_DEMO = False
        SECRET_KEY = os.environ.get("ROOMIESYNC_SECRET")
        DATABASE = None  # Hosted beta must not fall back to an ephemeral DB.
        TURSO_DATABASE_URL = os.environ.get("TURSO_DATABASE_URL")
        TURSO_AUTH_TOKEN = os.environ.get("TURSO_AUTH_TOKEN")
        PUBLIC_DEMO_ROOT = ""
        HOST = "0.0.0.0"
        PORT = int(os.environ.get("PORT") or "10000")
        SESSION_COOKIE_NAME = "__Host-roomiesync"
        SESSION_COOKIE_SECURE = True
        SESSION_COOKIE_HTTPONLY = True
        SESSION_COOKIE_SAMESITE = "Lax"
        PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 7
        MAX_CONTENT_LENGTH = 7 * 1024 * 1024
        INSTANCE_PATH = None
        UPLOAD_FOLDER = None

elif PUBLIC_DEMO_ENV:
    # Hosted/public path: never touch project instance/ or ROOMIESYNC_DB.
    _demo_root = Path(tempfile.gettempdir()) / "roomiesync_public_demo"
    _demo_root.mkdir(parents=True, exist_ok=True)

    class Config:
        PUBLIC_DEMO = True
        # Ephemeral process secret — never written to disk.
        SECRET_KEY = secrets.token_urlsafe(48)
        # Placeholder only; each visitor uses an isolated sandbox DB path.
        DATABASE = str(_demo_root / "_unused_placeholder.sqlite")
        PUBLIC_DEMO_ROOT = str(_demo_root)
        HOST = "0.0.0.0"
        PORT = int(os.environ.get("PORT") or os.environ.get("ROOMIESYNC_PORT") or "10000")
        SESSION_COOKIE_HTTPONLY = True
        SESSION_COOKIE_SAMESITE = "Lax"
        PERMANENT_SESSION_LIFETIME = 60 * 60 * 6
        MAX_CONTENT_LENGTH = 64_000
        INSTANCE_PATH = str(_demo_root)
        UPLOAD_FOLDER = str(_demo_root / "uploads_disabled")
else:
    _uploads = _local_dirs()

    class Config:
        PUBLIC_DEMO = False
        SECRET_KEY = load_or_create_secret(
            SECRET_PATH, os.environ.get("ROOMIESYNC_SECRET")
        )
        DATABASE = os.environ.get("ROOMIESYNC_DB", str(INSTANCE_DIR / "roomiesync.db"))
        PUBLIC_DEMO_ROOT = ""
        HOST = "127.0.0.1"
        PORT = int(os.environ.get("ROOMIESYNC_PORT", "5001"))
        SESSION_COOKIE_HTTPONLY = True
        SESSION_COOKIE_SAMESITE = "Lax"
        PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 14
        MAX_CONTENT_LENGTH = 2 * 1024 * 1024
        INSTANCE_PATH = str(INSTANCE_DIR)
        UPLOAD_FOLDER = str(_uploads)
