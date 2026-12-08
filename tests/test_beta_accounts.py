import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from flask import Flask, g, session
from werkzeug.security import check_password_hash, generate_password_hash

import beta_accounts
from db import close_db, get_db, utc_now
from security import ensure_csrf_token, inject_csrf


_transport_send = beta_accounts._send_email


@pytest.fixture
def setup(tmp_path, monkeypatch):
    app = Flask(__name__, template_folder=str(Path(__file__).parents[1] / "templates"))
    app.config.update(
        TESTING=True,
        SECRET_KEY="scratch",
        DATABASE=str(tmp_path / "accounts.sqlite"),
        HOSTED_BETA=True,
        ROOMIESYNC_PUBLIC_ORIGIN="https://roomies.example.test",
        ROOMIESYNC_RESEND_API_KEY="dummy-never-sends",
        ROOMIESYNC_EMAIL_FROM="Roomies <mail@roomies.example.test>",
    )
    app.teardown_appcontext(close_db)
    app.context_processor(inject_csrf)

    @app.before_request
    def setup_user():
        ensure_csrf_token()
        g.user = None
        uid = session.get("user_id")
        if uid and beta_accounts.session_is_current(get_db(), uid):
            g.user = dict(get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
        elif uid:
            session.clear()

    @app.route("/")
    def index():
        return "authenticated" if g.user else "signed out"

    @app.route("/login")
    def login():
        return "login"

    @app.route("/privacy")
    def privacy():
        return "privacy"

    @app.route("/signup")
    def signup():
        return "signup"

    @app.route("/discover")
    def discover():
        return "discover"

    @app.route("/likes")
    def likes_inbox():
        return "likes"

    @app.route("/chat")
    def chat_list():
        return "chat"

    @app.route("/profile")
    def profile_edit():
        return "profile"

    @app.route("/logout")
    def logout():
        return "logout"

    @app.context_processor
    def template_values():
        return {"hosted_beta": True, "current_user": g.user, "app_name": "RoomieSync"}

    with app.app_context():
        db = get_db()
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT, is_demo INTEGER, created_at TEXT)")
        db.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?)", (1, "person@example.test", generate_password_hash("old password"), 0, utc_now()))
        db.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?)", (2, "demo@example.test", generate_password_hash("demo password"), 1, utc_now()))
        db.commit()
    beta_accounts.init_app(app)
    sent = []

    def capture(address, purpose, link):
        sent.append((address, purpose, link))
        return True

    monkeypatch.setattr(beta_accounts, "_send_email", capture)
    return app, sent


def _post(client, path, params=None, **kwargs):
    client.get("/")
    with client.session_transaction() as sess:
        csrf = sess["_csrf"]
    return client.post(path, data={"csrf_token": csrf, **(params or {})}, **kwargs)


def _log_in(client, uid=1, version=0):
    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["beta_session_version"] = version


def _url(link):
    parts = urlsplit(link)
    return parts.path + "?" + parts.query


def test_verification_requires_confirm_post_and_can_only_be_used_once(setup):
    app, sent = setup
    client = app.test_client()
    _log_in(client)
    assert _post(client, "/account/verify", follow_redirects=True).status_code == 200
    assert _post(client, "/account/verify").status_code == 303
    assert len(sent) == 1
    address, purpose, link = sent[0]
    assert (address, purpose) == ("person@example.test", "verify")
    assert link.startswith("https://roomies.example.test/account/verify/confirm?")
    scanner = app.test_client()
    scanned = scanner.get(_url(link), follow_redirects=True)
    assert scanned.status_code == 403
    assert "token=" not in scanned.request.url
    with app.app_context():
        assert not beta_accounts.is_verified(get_db(), 1)
    _log_in(scanner, uid=2)
    assert _post(scanner, "/account/verify/confirm").status_code == 403
    _log_in(scanner)
    response = _post(scanner, "/account/verify/confirm")
    assert response.status_code == 200 and b"Email verified" in response.data
    assert scanner.get(_url(link), follow_redirects=True).status_code == 400
    with app.app_context():
        assert beta_accounts.is_verified(get_db(), 1)


def test_forgot_has_uniform_response_and_reset_invalidates_old_sessions(setup):
    app, sent = setup
    old_session = app.test_client()
    _log_in(old_session)
    anonymous = app.test_client()
    forgot = "/account/forgot-password"
    for address in ("unknown@example.test", "demo@example.test", "person@example.test"):
        outcome = _post(anonymous, forgot, {"email": address}, follow_redirects=True)
        assert outcome.status_code == 200
        assert beta_accounts.FORGOT_MESSAGE.encode() in outcome.data
    assert len(sent) == 1 and sent[0][1] == "reset"
    token_link = _url(sent[0][2])
    opened = anonymous.get(token_link, follow_redirects=True)
    assert opened.request.path == "/account/reset-password"
    assert "token=" not in opened.request.url
    assert opened.headers["Referrer-Policy"] == "no-referrer"
    form = {"password": "a new safe password", "password_confirm": "a new safe password"}
    assert _post(anonymous, opened.request.path, form).status_code == 303
    assert old_session.get("/").data == b"signed out"
    assert anonymous.get(token_link, follow_redirects=True).status_code == 400
    with app.app_context():
        db = get_db()
        row = db.execute("SELECT password_hash FROM users WHERE id = 1").fetchone()
        assert check_password_hash(row["password_hash"], form["password"])
        assert not check_password_hash(row["password_hash"], "old password")


def test_tokens_are_hashed_and_expire(setup, monkeypatch):
    app, sent = setup
    client = app.test_client()
    _post(client, "/account/forgot-password", {"email": "person@example.test"})
    raw = urlsplit(sent[0][2]).query.split("=")[1]
    with app.app_context():
        row = get_db().execute("SELECT digest, expires_at FROM beta_auth_links").fetchone()
        actual_expiry = row["expires_at"]
        assert row["digest"] != raw
        assert row["digest"] == beta_accounts._digest(raw)
    monkeypatch.setattr(beta_accounts.time, "time", lambda: actual_expiry + 1)
    assert client.get(_url(sent[0][2]), follow_redirects=True).status_code == 400


def test_provider_config_is_optional(setup):
    app, _ = setup
    app.config["ROOMIESYNC_RESEND_API_KEY"] = ""
    assert not beta_accounts.email_enabled(app)
    assert app.test_client().get("/account/forgot-password").status_code == 404


def test_brevo_payload_and_headers_are_scoped_to_transactional_delivery(setup, monkeypatch):
    app, _ = setup
    app.config["ROOMIESYNC_RESEND_API_KEY"] = ""
    app.config["ROOMIESYNC_BREVO_API_KEY"] = "dummy-never-sends"
    requests = []

    class Accepted:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def capture(req, timeout):
        assert timeout == 6
        requests.append(req)
        return Accepted()

    monkeypatch.setattr(beta_accounts, "urlopen", capture)
    with app.app_context():
        assert beta_accounts.email_enabled(app)
        assert _transport_send("person@example.test", "reset", "https://roomies.example.test/account/reset-password?token=dummy")
    [out] = requests
    assert out.full_url == "https://api.brevo.com/v3/smtp/email"
    assert out.get_header("Api-key") == "dummy-never-sends"
    payload = json.loads(out.data)
    assert payload["sender"] == {"name": "Roomies", "email": "mail@roomies.example.test"}
    assert payload["to"] == [{"email": "person@example.test"}]
    assert "token=dummy" in payload["textContent"] and "token=dummy" in payload["htmlContent"]
