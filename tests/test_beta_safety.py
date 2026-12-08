from functools import wraps

from flask import g, redirect, url_for

from beta_accounts import init_app as init_beta_accounts
from beta_safety import register_beta_safety
from db import get_db, utc_now
from safety import create_report
from tests.conftest import login, post_form, user_id_for
from tests.test_hosted_beta import beta_app


PASSWORD = "test-only-strong-password"


def _app(tmp_path, moderator="moderator@example.test"):
    app = beta_app(tmp_path)
    app.config["BETA_MODERATOR_EMAILS"] = moderator

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.user:
                return redirect(url_for("login"))
            return view(*args, **kwargs)

        return wrapped

    if "beta_accounts" not in app.blueprints:
        init_beta_accounts(app)
    if "beta_safety" not in app.blueprints:
        register_beta_safety(app, login_required)
    return app


def _member(app, email):
    client = app.test_client()
    assert post_form(client, "/signup", {"email": email, "password": PASSWORD}).status_code == 302
    return client, user_id_for(app, email)


def _photos(app, uid, label):
    with app.app_context():
        db = get_db()
        for kind in ("profile", "flat"):
            db.execute("INSERT INTO uploaded_images (filename, jpeg) VALUES (?, ?)", (f"{label}-{kind}.jpg", b"scratch"))
        db.execute(
            "UPDATE profiles SET photo_filename = ?, housing_status = 'host' WHERE user_id = ?",
            (f"{label}-profile.jpg", uid),
        )
        flat = db.execute(
            "INSERT INTO flats (owner_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (uid, f"{label} apartment", utc_now(), utc_now()),
        ).lastrowid
        photo = db.execute(
            "INSERT INTO flat_photos (flat_id, filename, created_at) VALUES (?, ?, ?)",
            (flat, f"{label}-flat.jpg", utc_now()),
        ).lastrowid
        db.commit()
    return photo


def test_remove_only_own_photos_and_keep_listing(tmp_path):
    app = _app(tmp_path)
    owner, uid = _member(app, "owner@example.test")
    outsider, other_id = _member(app, "outsider@example.test")
    photo_id = _photos(app, uid, "owner")
    _photos(app, other_id, "outsider")
    assert b"Remove profile photo" in owner.get("/account/privacy").data
    assert b"Remove flat photo 1" in owner.get("/account/privacy").data
    assert app.test_client().get("/account/privacy").status_code == 302
    assert outsider.post(f"/account/privacy/flat-photo/{photo_id}").status_code == 400
    assert post_form(outsider, f"/account/privacy/flat-photo/{photo_id}").status_code == 404
    assert post_form(owner, f"/account/privacy/flat-photo/{photo_id}").status_code == 302
    assert post_form(owner, "/account/privacy/profile-photo").status_code == 302

    with app.app_context():
        db = get_db()
        assert db.execute("SELECT photo_filename FROM profiles WHERE user_id = ?", (uid,)).fetchone()[0] == ""
        assert db.execute("SELECT COUNT(*) FROM flats WHERE owner_id = ?", (uid,)).fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM flat_photos WHERE id = ?", (photo_id,)).fetchone()[0] == 0
        assert [r[0] for r in db.execute("SELECT filename FROM uploaded_images ORDER BY filename").fetchall()] == [
            "outsider-flat.jpg", "outsider-profile.jpg",
        ]


def test_account_delete_requires_password_and_removes_related_data(tmp_path):
    app = _app(tmp_path)
    owner, uid = _member(app, "owner@example.test")
    other, other_id = _member(app, "other@example.test")
    _photos(app, uid, "owner")
    _photos(app, other_id, "other")
    with app.app_context():
        db = get_db()
        db.execute(
            "INSERT INTO messages (sender_id, recipient_id, body, created_at) VALUES (?, ?, ?, ?)",
            (uid, other_id, "scratch", utc_now()),
        )
        db.commit()
    assert owner.post("/account/privacy/delete", data={"password": PASSWORD}).status_code == 400
    assert post_form(owner, "/account/privacy/delete", {"password": "incorrect"}).location == "/account/privacy"
    assert user_id_for(app, "owner@example.test") == uid
    assert post_form(owner, "/account/privacy/delete", {"password": PASSWORD}).location == "/"
    assert owner.get("/account/privacy").status_code == 302
    assert login(owner, "owner@example.test", PASSWORD).status_code == 401
    assert login(other, "other@example.test", PASSWORD).status_code == 302

    with app.app_context():
        db = get_db()
        assert db.execute("SELECT COUNT(*) FROM users WHERE id = ?", (uid,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM profiles WHERE user_id = ?", (uid,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM flats WHERE owner_id = ?", (uid,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM messages WHERE sender_id = ?", (uid,)).fetchone()[0] == 0
        assert [r[0] for r in db.execute("SELECT filename FROM uploaded_images ORDER BY filename").fetchall()] == [
            "other-flat.jpg", "other-profile.jpg",
        ]


def test_reports_restricted_to_verified_configured_moderator(tmp_path):
    app = _app(tmp_path, "  MODERATOR@example.test  ")
    admin, admin_id = _member(app, "moderator@example.test")
    reporter, reporter_id = _member(app, "reporter@example.test")
    reported, reported_id = _member(app, "reported@example.test")
    with app.app_context():
        db = get_db()
        create_report(db, reporter_id, reported_id, "Other safety concern", "<script>injected</script>")
        row = db.execute("SELECT id FROM reports").fetchone()
        db.execute("INSERT INTO beta_auth_state (user_id, verified_at) VALUES (?, ?)", (reporter_id, 1))
        db.commit()
    endpoint = "/moderation/reports"
    review = f"{endpoint}/{row[0]}/review"
    assert admin.get(endpoint).status_code == 404  # Unverified spoof of configured email.
    assert reporter.get(endpoint).status_code == 404  # Verified but not allowlisted.
    assert post_form(reporter, review).status_code == 404
    assert app.test_client().get(endpoint).status_code == 404
    with app.app_context():
        db = get_db()
        db.execute("INSERT INTO beta_auth_state (user_id, verified_at) VALUES (?, ?)", (admin_id, 1))
        db.commit()
    queue = admin.get(endpoint)
    assert queue.status_code == 200
    assert b"&lt;script&gt;injected" in queue.data
    assert b"<script>injected" not in queue.data
    assert b"reporter@example.test" not in queue.data
    assert admin.post(review).status_code == 400
    assert post_form(admin, review).location == endpoint
    assert b"Reviewed" in admin.get(endpoint).data
    assert b"Mark report #" not in admin.get(endpoint).data


def test_safety_controls_are_not_enabled_for_local_demo(app, client):
    assert "beta_safety" not in app.blueprints
    assert client.get("/account/privacy").status_code == 404
    assert client.get("/moderation/reports").status_code == 404
