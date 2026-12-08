"""Hosted beta email ownership and account recovery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from email.utils import parseaddr
from html import escape
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import generate_password_hash

from db import get_db
from security import csrf_protect
from validators import validate_email, validate_password


bp = Blueprint("beta_accounts", __name__, url_prefix="/account")
DEFAULT_ORIGIN = "https://roomiesync-public-demo.onrender.com"
TOKEN_TTL = {"verify": 86_400, "reset": 1_800}
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
SEND_INTERVAL = 120
FORGOT_MESSAGE = "If this email belongs to an account, check your inbox for a reset link."

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS beta_auth_state (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        verified_at INTEGER,
        session_version INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS beta_auth_links (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        purpose TEXT NOT NULL CHECK(purpose IN ('verify', 'reset')),
        digest TEXT UNIQUE NOT NULL,
        issued_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        PRIMARY KEY(user_id, purpose)
    )
    """,
)


def _origin(app):
    raw = app.config.get("ROOMIESYNC_PUBLIC_ORIGIN", "").strip()
    try:
        url = urlsplit(raw)
        allowed = (
            url.scheme == "https" and url.hostname and not url.username and not url.password
            and url.path in {"", "/"} and not url.query and not url.fragment
            and not any(c.isspace() for c in raw) and "\\" not in raw
        )
    except ValueError:
        return None
    return raw.rstrip("/") if allowed else None


def email_enabled(app):
    sender = app.config.get("ROOMIESYNC_EMAIL_FROM", "").strip()
    _, address = parseaddr(sender)
    valid_sender, _ = validate_email(address)
    return bool(
        app.config.get("HOSTED_BETA")
        and (app.config.get("ROOMIESYNC_BREVO_API_KEY", "").strip()
             or app.config.get("ROOMIESYNC_RESEND_API_KEY", "").strip())
        and valid_sender
        and _origin(app)
    )


def init_app(app):
    if not app.config.get("HOSTED_BETA"):
        return
    for name in ("ROOMIESYNC_BREVO_API_KEY", "ROOMIESYNC_RESEND_API_KEY",
                 "ROOMIESYNC_EMAIL_FROM", "ROOMIESYNC_PUBLIC_ORIGIN"):
        app.config.setdefault(name, os.environ.get(name, DEFAULT_ORIGIN if name.endswith("_ORIGIN") else ""))
    with app.app_context():
        db = get_db()
        for statement in SCHEMA:
            db.execute(statement)
        db.commit()
    app.register_blueprint(bp)

    @app.context_processor
    def account_options():
        return {
            "beta_email_enabled": email_enabled(app),
            "beta_email_verified": bool(g.get("user") and is_verified(get_db(), g.user["id"]))
            if email_enabled(app) else False,
        }


def _state(db, uid):
    return db.execute(
        "SELECT verified_at, session_version FROM beta_auth_state WHERE user_id = ?", (uid,)
    ).fetchone()


def is_verified(db, uid):
    row = _state(db, uid)
    return bool(row and row["verified_at"] is not None)


def record_login(db, uid):
    row = _state(db, uid)
    session["beta_session_version"] = row["session_version"] if row else 0


def session_is_current(db, uid):
    row = _state(db, uid)
    actual = row["session_version"] if row else 0
    return session.get("beta_session_version", 0) == actual


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _send_email(recipient, purpose, link):
    label = "Verify your email" if purpose == "verify" else "Reset your password"
    expires = "24 hours" if purpose == "verify" else "30 minutes"
    app = current_app
    sender = app.config["ROOMIESYNC_EMAIL_FROM"].strip()
    subject = f"{label} for RoomieSync"
    message = f"{label}:\n\n{link}\n\nThis link expires in {expires}. If you didn't request it, you can ignore this email."
    headers = {"Content-Type": "application/json", "User-Agent": "RoomieSync/1.0"}
    brevo_key = app.config.get("ROOMIESYNC_BREVO_API_KEY", "").strip()
    if brevo_key:
        name, address = parseaddr(sender)
        target = "https://api.brevo.com/v3/smtp/email"
        headers["api-key"] = brevo_key
        payload = {
            "sender": {"name": name or "RoomieSync", "email": address},
            "to": [{"email": recipient}],
            "subject": subject,
            "textContent": message,
            "htmlContent": f"<p>{escape(label)}</p><p><a href=\"{escape(link, quote=True)}\">{escape(label)}</a></p>"
                           f"<p>This link expires in {expires}. If you didn't request it, you can ignore this email.</p>",
        }
    else:
        target = "https://api.resend.com/emails"
        headers["Authorization"] = "Bearer " + app.config["ROOMIESYNC_RESEND_API_KEY"].strip()
        payload = {"from": sender, "to": [recipient], "subject": subject, "text": message}
    outgoing = Request(
        target,
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(outgoing, timeout=6) as response:
            return 200 <= response.status < 300
    except (URLError, OSError):
        # Avoid logging recipient addresses, URLs, tokens, or provider keys.
        app.logger.warning("RoomieSync transactional email provider unavailable")
        return False


def _issue_link(db, user, purpose):
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    digest = _digest(token)
    row = db.execute(
        """
        INSERT INTO beta_auth_links(user_id, purpose, digest, issued_at, expires_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, purpose) DO UPDATE SET digest = excluded.digest,
            issued_at = excluded.issued_at, expires_at = excluded.expires_at
        WHERE beta_auth_links.issued_at <= ?
        RETURNING user_id
        """,
        (user["id"], purpose, digest, now, now + TOKEN_TTL[purpose], now - SEND_INTERVAL),
    ).fetchone()
    db.commit()
    if not row:
        return False
    target = "beta_accounts.verify_confirm" if purpose == "verify" else "beta_accounts.reset"
    link = _origin(current_app) + url_for(target, token=token)
    # Keep the cooldown even on provider failure to protect the email quota.
    return _send_email(user["email"], purpose, link)


def _token_row(db, token, purpose, consume=False):
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        return None
    search = "DELETE FROM beta_auth_links" if consume else "SELECT user_id FROM beta_auth_links"
    suffix = " RETURNING user_id" if consume else ""
    return db.execute(
        search + " WHERE digest = ? AND purpose = ? AND expires_at > ?" + suffix,
        (_digest(token), purpose, int(time.time())),
    ).fetchone()


def _stash_token(purpose, endpoint):
    """GET redirects to remove secrets from the visible address before forms load."""
    if request.method != "GET" or "token" not in request.args:
        return None
    token = request.args["token"]
    key = "beta_link_" + purpose
    if TOKEN_RE.fullmatch(token):
        session[key] = token
    else:
        session.pop(key, None)
    return redirect(url_for(endpoint), code=303)


@bp.before_request
def _provider_required():
    if not email_enabled(current_app):
        abort(404)


@bp.after_request
def _privacy_headers(response):
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.route("/verify", methods=["GET", "POST"])
@csrf_protect
def verify():
    user = g.get("user")
    if not user:
        return redirect(url_for("login", next=url_for("beta_accounts.verify")))
    db = get_db()
    if is_verified(db, user["id"]):
        return render_template("beta_account.html", mode="verified")
    if request.method == "POST":
        if _issue_link(db, user, "verify"):
            flash("Check your inbox for a verification link.", "success")
        else:
            flash("A new verification link couldn't be sent. Wait a couple of minutes and try again.", "info")
        return redirect(url_for("beta_accounts.verify"), code=303)
    return render_template("beta_account.html", mode="verify")


@bp.route("/verify/confirm", methods=["GET", "POST"])
@csrf_protect
def verify_confirm():
    clean = _stash_token("verify", "beta_accounts.verify_confirm")
    if clean:
        return clean
    token = session.get("beta_link_verify")
    db = get_db()
    pending = _token_row(db, token, "verify")
    if not pending:
        return render_template("beta_account.html", mode="expired_verify"), 400
    if not g.get("user") or g.user["id"] != pending["user_id"]:
        return render_template("beta_account.html", mode="verify_sign_in"), 403
    if request.method == "GET":
        return render_template("beta_account.html", mode="confirm_verify")
    row = _token_row(db, token, "verify", consume=True)
    if not row:
        db.rollback()
        return render_template("beta_account.html", mode="expired_verify"), 400
    db.execute(
        """
        INSERT INTO beta_auth_state(user_id, verified_at) VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET verified_at = excluded.verified_at
        """,
        (row["user_id"], int(time.time())),
    )
    db.commit()
    session.pop("beta_link_verify", None)
    return render_template("beta_account.html", mode="verified")


@bp.route("/forgot-password", methods=["GET", "POST"])
@csrf_protect
def forgot():
    if request.method == "POST":
        address, error = validate_email(request.form.get("email"))
        if address and not error:
            db = get_db()
            user = db.execute(
                "SELECT id, email FROM users WHERE email = ? AND is_demo = 0", (address,)
            ).fetchone()
            if user:
                _issue_link(db, user, "reset")
        flash(FORGOT_MESSAGE, "info")
        return redirect(url_for("beta_accounts.forgot"), code=303)
    return render_template("beta_account.html", mode="forgot")


@bp.route("/reset-password", methods=["GET", "POST"])
@csrf_protect
def reset():
    clean = _stash_token("reset", "beta_accounts.reset")
    if clean:
        return clean
    token = session.get("beta_link_reset")
    db = get_db()
    if not _token_row(db, token, "reset"):
        return render_template("beta_account.html", mode="expired_reset"), 400
    if request.method == "GET":
        return render_template("beta_account.html", mode="reset")
    password = request.form.get("password")
    error = validate_password(password)
    if not error and password != request.form.get("password_confirm"):
        error = "The two passwords don't match."
    if error:
        return render_template("beta_account.html", mode="reset", error=error), 400
    password_hash = generate_password_hash(password)
    row = _token_row(db, token, "reset", consume=True)
    if not row:
        db.rollback()
        return render_template("beta_account.html", mode="expired_reset"), 400
    uid = row["user_id"]
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, uid))
    db.execute(
        """
        INSERT INTO beta_auth_state(user_id, session_version) VALUES (?, 1)
        ON CONFLICT(user_id) DO UPDATE SET session_version = beta_auth_state.session_version + 1
        """,
        (uid,),
    )
    db.commit()
    session.clear()
    flash("Password updated. Sign in with your new password.", "success")
    return redirect(url_for("login"), code=303)
