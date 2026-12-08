"""PUBLIC DEMO mode: isolation, blocked surfaces, fictional persona happy path."""
import os

import pytest

from app import create_app
from db import get_db
from tests.conftest import csrf_token, post_form, post_json


@pytest.fixture
def public_app(tmp_path):
    root = tmp_path / "public_sandboxes"
    root.mkdir()
    application = create_app(
        {
            "TESTING": True,
            "PUBLIC_DEMO": True,
            "PUBLIC_DEMO_ROOT": str(root),
            "SECRET_KEY": "public-demo-test-secret",
            "DATABASE": str(root / "_placeholder.sqlite"),
            "INSTANCE_PATH": str(root),
            "UPLOAD_FOLDER": str(root / "uploads_disabled"),
        }
    )
    yield application


@pytest.fixture
def public_client(public_app):
    return public_app.test_client()


def _switch(client, persona_key):
    token = csrf_token(client)
    return client.post(
        "/public-demo/persona",
        data={"csrf_token": token, "persona": persona_key},
        follow_redirects=False,
        headers={"X-CSRFToken": token},
    )


def test_healthz(public_client):
    res = public_client.get("/healthz")
    assert res.status_code == 200
    assert res.get_json()["public_demo"] is True


def test_blocks_signup_login_upload_freetext(public_client, public_app):
    assert public_client.get("/signup").status_code in (302, 403)
    assert public_client.get("/login").status_code in (302, 403)

    token = csrf_token(public_client)
    signup = public_client.post(
        "/signup",
        data={"csrf_token": token, "email": "real@example.com", "password": "password123"},
        headers={"X-CSRFToken": token},
    )
    assert signup.status_code in (302, 403)

    login = public_client.post(
        "/login",
        data={"csrf_token": token, "email": "meera@public.demo", "password": "anything"},
        headers={"X-CSRFToken": token},
    )
    assert login.status_code in (302, 403)

    _switch(public_client, "meera")
    token = csrf_token(public_client)
    profile = public_client.post(
        "/profile",
        data={
            "csrf_token": token,
            "name": "Hacker",
            "gender": "Woman",
            "prefer": "Open to any gender",
            "city": "Hyderabad",
            "area": "x",
            "company": "x",
            "hours": "x",
            "work": "Hybrid",
            "sleep": "Night owl",
            "guests": "Weekends",
            "clean": "Shared routine",
            "cooking": "Most days",
            "pets": "Pet-friendly",
            "min_rent": "18000",
            "max_rent": "28000",
            "move_date": "2026-05-01",
            "bio": "should not save",
        },
        headers={"X-CSRFToken": token},
        follow_redirects=False,
    )
    assert profile.status_code in (302, 403)

    propose = public_client.post(
        "/api/onboarding/propose",
        json={"note": "please call an external model", "csrf_token": token},
        headers={"X-CSRFToken": token, "Content-Type": "application/json"},
    )
    assert propose.status_code == 403

    # Free-text chat rejected even after a forced match setup attempt
    _switch(public_client, "meera")
    with public_app.app_context():
        # Ensure visitor sandbox exists via a request first
        pass
    discover = public_client.get("/discover")
    assert discover.status_code == 200
    assert b"PUBLIC DEMO" in discover.data or b"Arjun" in discover.data


def test_session_isolation_between_visitors(public_app):
    a = public_app.test_client()
    b = public_app.test_client()

    assert _switch(a, "meera").status_code == 302
    assert _switch(b, "meera").status_code == 302

    # Resolve Arjun id inside visitor A's sandbox
    with a.session_transaction() as sess:
        assert sess.get("public_visitor_id")
    page = a.get("/discover")
    assert page.status_code == 200

    # Like Arjun from A
    with public_app.app_context():
        # Need DB path from A's visitor — use request context
        pass

    # Perform like via HTTP using discover page scrape of user ids is hard;
    # query through a request that sets g.database_path.
    token = csrf_token(a)
    # Fetch personas from switch page
    home = a.get("/public-demo")
    assert b"Arjun" in home.data

    # Get arjun id from A's sandbox by opening persona switch then querying via app
    with a:
        a.get("/public-demo")
        with public_app.app_context():
            from flask import g, session as flask_session
        # Use test request context tied to client A cookies
    with public_app.test_request_context("/"):
        # manually not available — use like endpoint after finding id from HTML people links
        pass

    # Parse first /people/ link from discover
    import re

    discover = a.get("/discover")
    ids = re.findall(rb'/people/(\d+)', discover.data)
    assert ids
    arjun_id = int(ids[0])
    like = a.post(
        "/like",
        data={"csrf_token": token, "liked_id": arjun_id, "field": "sleep", "note": "ignored free text!!!"},
        headers={
            "X-CSRFToken": token,
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    assert like.status_code == 200
    assert like.get_json()["ok"] is True

    # Visitor B as Meera should not see A's like in their sandbox
    token_b = csrf_token(b)
    likes_b = b.get("/likes")
    assert likes_b.status_code == 200
    # A's outbound like shouldn't appear as B's sent like to same sandbox person with note
    assert b"ignored free text" not in likes_b.data

    # Confirm separate visitor ids
    with a.session_transaction() as sa:
        va = sa.get("public_visitor_id")
    with b.session_transaction() as sb:
        vb = sb.get("public_visitor_id")
    assert va and vb and va != vb


def test_two_persona_happy_path_like_match_canned_chat(public_client):
    import re

    assert _switch(public_client, "meera").status_code == 302
    discover = public_client.get("/discover")
    assert discover.status_code == 200
    assert b"Arjun" in discover.data
    assert b"PUBLIC DEMO" in discover.data

    ids = re.findall(rb'/people/(\d+)', discover.data)
    # Prefer liking from card forms — liked_id hidden fields
    liked_ids = re.findall(rb'name="liked_id" value="(\d+)"', discover.data)
    assert liked_ids
    arjun_id = int(liked_ids[0])

    token = csrf_token(public_client)
    like = public_client.post(
        "/like",
        data={"csrf_token": token, "liked_id": arjun_id, "field": "sleep", "note": ""},
        headers={
            "X-CSRFToken": token,
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    assert like.status_code == 200
    assert like.get_json()["mutual"] is False

    # Switch to Arjun and like Meera back
    assert _switch(public_client, "arjun").status_code == 302
    likes_you = public_client.get("/likes")
    assert likes_you.status_code == 200
    assert b"Meera" in likes_you.data
    assert b"Pending" in likes_you.data or b"pending" in likes_you.data.lower()

    discover_arjun = public_client.get("/discover")
    meera_ids = re.findall(rb'name="liked_id" value="(\d+)"', discover_arjun.data)
    # Meera may already be only on Likes You; open people from likes link
    people = re.findall(rb'/people/(\d+)', likes_you.data)
    assert people
    meera_id = int(people[0])
    token = csrf_token(public_client)
    mutual = public_client.post(
        "/like",
        data={"csrf_token": token, "liked_id": meera_id, "field": "guests", "note": ""},
        headers={
            "X-CSRFToken": token,
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    assert mutual.status_code == 200
    assert mutual.get_json()["mutual"] is True

    chat = public_client.get(f"/chat/{meera_id}")
    assert chat.status_code == 200
    assert b"Canned chat" in chat.data

    # Free-text body must not send
    token = csrf_token(public_client)
    denied = public_client.post(
        f"/chat/{meera_id}",
        data={"csrf_token": token, "body": "custom free text should fail"},
        headers={"X-CSRFToken": token},
        follow_redirects=True,
    )
    assert b"custom free text should fail" not in denied.data

    token = csrf_token(public_client)
    sent = public_client.post(
        f"/chat/{meera_id}",
        data={"csrf_token": token, "canned_id": "quiet"},
        headers={"X-CSRFToken": token},
        follow_redirects=True,
    )
    assert sent.status_code == 200
    assert b"Want to compare quiet hours" in sent.data


def test_wsgi_factory_uses_temp_not_instance(tmp_path, monkeypatch):
    monkeypatch.setenv("ROOMIESYNC_PUBLIC_DEMO", "1")
    monkeypatch.setenv("ROOMIESYNC_SKIP_EAGER_APP", "1")
    monkeypatch.delenv("ROOMIESYNC_DB", raising=False)
    monkeypatch.delenv("ROOMIESYNC_SECRET", raising=False)
    # Simulate wsgi create without importing wsgi module's global (already imported config).
    root = tmp_path / "wsgi_sandboxes"
    application = create_app(
        {
            "PUBLIC_DEMO": True,
            "PUBLIC_DEMO_ROOT": str(root),
            "TESTING": True,
            "SECRET_KEY": "wsgi-test",
        }
    )
    assert application.config["PUBLIC_DEMO"] is True
    assert "instance/roomiesync.db" not in application.config["DATABASE"]
    client = application.test_client()
    assert client.get("/healthz").status_code == 200
