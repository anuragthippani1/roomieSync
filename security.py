"""Session secret persistence and CSRF protection for local mutations."""
from __future__ import annotations

import hmac
import secrets
from functools import wraps
from pathlib import Path

from flask import abort, g, jsonify, request, session


def load_or_create_secret(secret_path: Path, environ_value: str | None = None) -> str:
    """Prefer env, else persistent local file, else create a new random secret."""
    if environ_value and environ_value.strip() and environ_value.strip() != "dev-only-local-roomiesync-key":
        return environ_value.strip()
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    if secret_path.exists():
        value = secret_path.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = secrets.token_urlsafe(48)
    secret_path.write_text(value + "\n", encoding="utf-8")
    try:
        secret_path.chmod(0o600)
    except OSError:
        pass
    return value


def ensure_csrf_token() -> str:
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def _extract_csrf():
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        return (
            request.headers.get("X-CSRFToken")
            or request.headers.get("X-CSRF-Token")
            or payload.get("csrf_token")
        )
    return (
        request.headers.get("X-CSRFToken")
        or request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token")
    )


def validate_csrf() -> bool:
    expected = session.get("_csrf")
    provided = _extract_csrf()
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


def csrf_protect(view):
    """Require CSRF on unsafe methods for browser and JSON clients."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return view(*args, **kwargs)
        if not validate_csrf():
            wants_json = (
                request.accept_mimetypes.best == "application/json"
                or request.headers.get("X-Requested-With") == "XMLHttpRequest"
                or request.is_json
            )
            if wants_json:
                return jsonify({"error": "Invalid or missing CSRF token."}), 400
            abort(400, description="Invalid or missing CSRF token.")
        return view(*args, **kwargs)

    return wrapped


def inject_csrf():
    return {"csrf_token": ensure_csrf_token()}
