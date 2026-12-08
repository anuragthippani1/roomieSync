import os

# Prevent importing app.py from opening/mutating the Mac's live instance DB.
os.environ["ROOMIESYNC_SKIP_EAGER_APP"] = "1"

import pytest

from app import create_app
from db import get_db, init_db
from flats import seed_fictional_flats
from seed import seed_demo_users


@pytest.fixture
def app(tmp_path):
    db_path = tmp_path / "test.db"
    application = create_app(
        {
            "TESTING": True,
            "DATABASE": str(db_path),
            "SECRET_KEY": "test-secret-not-for-production",
            "INSTANCE_PATH": str(tmp_path),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        }
    )
    (tmp_path / "uploads").mkdir(exist_ok=True)
    with application.app_context():
        init_db(application)
        seed_demo_users(get_db(), force=True)
        seed_fictional_flats(get_db())
    yield application


@pytest.fixture
def client(app):
    return app.test_client()


def csrf_token(client):
    # Hitting a safe page establishes a session CSRF token via before_request.
    # Prefer /healthz so PUBLIC DEMO (which blocks /login) still works.
    client.get("/healthz")
    with client.session_transaction() as sess:
        token = sess.get("_csrf")
    if token:
        return token
    client.get("/")
    with client.session_transaction() as sess:
        return sess.get("_csrf")


def login(client, email, password="demo1234"):
    token = csrf_token(client)
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": token},
        follow_redirects=False,
    )


def user_id_for(app, email):
    with app.app_context():
        row = get_db().execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        return row["id"]


def post_form(client, path, data=None, **kwargs):
    token = csrf_token(client)
    payload = dict(data or {})
    payload["csrf_token"] = token
    headers = kwargs.pop("headers", {})
    headers = {**headers, "X-CSRFToken": token}
    return client.post(path, data=payload, headers=headers, **kwargs)


def post_json(client, path, payload=None, **kwargs):
    token = csrf_token(client)
    body = dict(payload or {})
    body["csrf_token"] = token
    headers = kwargs.pop("headers", {})
    headers = {
        **headers,
        "X-CSRFToken": token,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    return client.post(path, json=body, headers=headers, **kwargs)
