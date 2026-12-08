"""Hosted beta data controls and private, verified-identity report review."""

from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash

from db import db_transaction, get_db, utc_now
from security import csrf_protect

bp = Blueprint("beta_safety", __name__)
PAGE_SIZE = 25
REPORT_REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS report_reviews (
    report_id INTEGER PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
    reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TEXT NOT NULL
)
"""


def beta_moderator():
    """A configured email must be verified before it can see any reports."""
    if not current_app.config.get("HOSTED_BETA"):
        return False
    user = getattr(g, "user", None)
    if not user or user.get("is_demo"):
        return False
    allowlist = {
        email.strip().casefold()
        for email in current_app.config.get("BETA_MODERATOR_EMAILS", "").split(",")
        if email.strip()
    }
    if user["email"].casefold() not in allowlist:
        return False
    from beta_accounts import is_verified

    return is_verified(get_db(), user["id"])


def _account():
    user = getattr(g, "user", None)
    if not user:
        abort(403)
    if user.get("is_demo"):
        abort(404)
    return user


def register_beta_safety(app, login_required):
    """Install this feature only on the real hosted beta, after base DB setup."""
    if not app.config.get("HOSTED_BETA"):
        return

    with app.app_context():
        db = get_db()
        db.execute(REPORT_REVIEW_SCHEMA)
        db.commit()

    # Blueprint route decorators stay reusable when Flask builds another app.
    @app.context_processor
    def beta_safety_globals():
        return {"beta_moderator": beta_moderator()}

    @app.before_request
    def require_beta_safety_account():
        if request.blueprint != bp.name:
            return None
        if request.endpoint in ("beta_safety.moderation", "beta_safety.review_report"):
            if not beta_moderator():
                abort(404)
            return None
        if not getattr(g, "user", None):
            return login_required(lambda: None)()
        return None

    app.register_blueprint(bp)


@bp.get("/account/privacy")
def manage():
    user = _account()
    db = get_db()
    profile_photo = db.execute(
        "SELECT photo_filename FROM profiles WHERE user_id = ?", (user["id"],)
    ).fetchone()
    flat_photos = db.execute(
        """
        SELECT p.id, p.flat_id, p.filename, f.title
        FROM flat_photos p JOIN flats f ON f.id = p.flat_id
        WHERE f.owner_id = ? AND f.is_fictional = 0 AND p.filename != ''
        ORDER BY f.id, p.sort_order, p.id
        """,
        (user["id"],),
    ).fetchall()
    return render_template(
        "beta_account_privacy.html",
        has_profile_photo=bool(profile_photo and profile_photo["photo_filename"]),
        flat_photos=flat_photos,
    )


@bp.post("/account/privacy/profile-photo")
@csrf_protect
def remove_profile_photo():
    user = _account()
    db = get_db()
    with db_transaction(db):
        row = db.execute(
            "SELECT photo_filename FROM profiles WHERE user_id = ?", (user["id"],)
        ).fetchone()
        if row and row["photo_filename"]:
            filename = row["photo_filename"]
            # Check the name when updating too, to avoid racing an upload.
            db.execute(
                "UPDATE profiles SET photo_filename = '', photo_seed = 'seed_sage', updated_at = ? "
                "WHERE user_id = ? AND photo_filename = ?",
                (utc_now(), user["id"], filename),
            )
            db.execute("DELETE FROM uploaded_images WHERE filename = ?", (filename,))
    flash("Profile photo removed.", "success")
    return redirect(url_for(".manage"))


@bp.post("/account/privacy/flat-photo/<int:photo_id>")
@csrf_protect
def remove_flat_photo(photo_id):
    user = _account()
    db = get_db()
    with db_transaction(db):
        row = db.execute(
            """
            SELECT p.filename FROM flat_photos p JOIN flats f ON f.id = p.flat_id
            WHERE p.id = ? AND f.owner_id = ? AND f.is_fictional = 0 AND p.filename != ''
            """,
            (photo_id, user["id"]),
        ).fetchone()
        if not row:
            abort(404)
        db.execute("DELETE FROM flat_photos WHERE id = ?", (photo_id,))
        db.execute("DELETE FROM uploaded_images WHERE filename = ?", (row["filename"],))
    flash("Flat photo removed.", "success")
    return redirect(url_for(".manage"))


@bp.post("/account/privacy/delete")
@csrf_protect
def remove_account():
    user = _account()
    password = request.form.get("password") or ""
    if not password or len(password) > 128 or not check_password_hash(user["password_hash"], password):
        flash("Password was incorrect. Your account was not deleted.", "error")
        return redirect(url_for(".manage"))

    db = get_db()
    # Do not silently leave orphaned personal records if the connection loses FK enforcement.
    fk = db.execute("PRAGMA foreign_keys").fetchone()
    if not fk or fk[0] != 1:
        abort(503)
    with db_transaction(db):
        db.execute(
            """
            DELETE FROM uploaded_images
            WHERE filename IN (
                SELECT photo_filename FROM profiles WHERE user_id = ? AND photo_filename != ''
                UNION
                SELECT p.filename FROM flat_photos p JOIN flats f ON f.id = p.flat_id
                WHERE f.owner_id = ? AND f.is_fictional = 0 AND p.filename != ''
            )
            """,
            (user["id"], user["id"]),
        )
        deleted = db.execute(
            "DELETE FROM users WHERE id = ? AND password_hash = ? RETURNING id",
            (user["id"], user["password_hash"]),
        ).fetchone()
        if not deleted:
            # Roll back photo removal if the password was reset or the account changed.
            abort(409, description="The account changed. Sign in again before deleting it.")
    session.clear()
    flash("Your RoomieSync account and uploaded photos were deleted.", "success")
    return redirect(url_for("index"))


@bp.get("/moderation/reports")
def moderation():
    db = get_db()
    page = min(max(request.args.get("page", 1, type=int), 1), 5000)
    rows = db.execute(
        """
        SELECT r.id, r.reason, r.details, r.created_at,
          reviewer.reviewed_at,
          COALESCE(NULLIF(reporter.name, ''), 'Member') AS reporter_name,
          COALESCE(NULLIF(reported.name, ''), 'Member') AS reported_name,
          r.reporter_id, r.reported_id
        FROM reports r
        LEFT JOIN report_reviews reviewer ON reviewer.report_id = r.id
        LEFT JOIN profiles reporter ON reporter.user_id = r.reporter_id
        LEFT JOIN profiles reported ON reported.user_id = r.reported_id
        ORDER BY (reviewer.report_id IS NOT NULL), r.id DESC
        LIMIT ? OFFSET ?
        """,
        (PAGE_SIZE + 1, (page - 1) * PAGE_SIZE),
    ).fetchall()
    return render_template(
        "beta_moderation.html", reports=rows[:PAGE_SIZE], page=page, has_next=len(rows) > PAGE_SIZE
    )


@bp.post("/moderation/reports/<int:report_id>/review")
@csrf_protect
def review_report(report_id):
    db = get_db()
    with db_transaction(db):
        if not db.execute("SELECT 1 FROM reports WHERE id = ?", (report_id,)).fetchone():
            abort(404)
        # First review wins; repeated submissions do not overwrite the audit timestamp.
        db.execute(
            """
            INSERT INTO report_reviews (report_id, reviewed_by, reviewed_at)
            VALUES (?, ?, ?) ON CONFLICT(report_id) DO NOTHING
            """,
            (report_id, g.user["id"], utc_now()),
        )
    flash("Report marked as reviewed. No action was taken against either account.", "success")
    return redirect(url_for(".moderation"))
