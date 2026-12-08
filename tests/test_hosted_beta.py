import io

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from app import create_app
from db import get_db
from media import normalize_beta_photo
from tests.conftest import post_form, login


def beta_app(tmp_path):
    return create_app({
        "TESTING": True,
        "HOSTED_BETA": True,
        "SECRET_KEY": "scratch tests only",
        "DATABASE": str(tmp_path / "beta.db"),
        "SESSION_COOKIE_SECURE": True,
        "SESSION_COOKIE_NAME": "__Host-roomiesync",
    })


def test_real_account_survives_restart_without_demo_users(tmp_path):
    app = beta_app(tmp_path)
    client = app.test_client()
    assert b"Create account" in client.get("/").data
    assert b"Demo accounts" not in client.get("/").data
    for path in ("/demo", "/public-demo", "/static/illustrations/demo-arjun.webp"):
        assert client.get(path).status_code == 404
    data = {"email": "beta-user@example.test", "password": "test-only-password"}
    response = post_form(client, "/signup", data)
    assert response.location == "/onboarding"
    assert "Secure" in response.headers["Set-Cookie"]
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) AS n FROM users WHERE is_demo = 0").fetchone()["n"] == 1
        assert get_db().execute("SELECT COUNT(*) AS n FROM users WHERE is_demo != 0").fetchone()["n"] == 0
        assert get_db().execute("SELECT COUNT(*) AS n FROM flats").fetchone()["n"] == 0

    client = beta_app(tmp_path).test_client()
    assert login(client, data["email"], data["password"]).status_code == 302
    assert client.get("/onboarding").status_code == 200


def test_beta_photo_normalization():
    source = io.BytesIO()
    Image.new("RGB", (1600, 1200), "green").save(source, format="PNG")
    source.seek(0)
    jpg, error = normalize_beta_photo(FileStorage(stream=source, filename="test.png"))
    assert error is None
    with Image.open(io.BytesIO(jpg)) as image:
        assert image.format == "JPEG"
        assert image.size == (900, 675)
        assert not image.getexif()


def test_beta_rejects_ephemeral_database():
    with pytest.raises(RuntimeError, match="durable storage"):
        create_app({"HOSTED_BETA": True, "TURSO_DATABASE_URL": None})


def test_real_profile_photo_survives_restart(tmp_path):
    from tests.conftest import user_id_for
    from tests.test_flats import PROFILE_BASE

    app = beta_app(tmp_path)
    client = app.test_client()
    data = {"email": "photo-user@example.test", "password": "test-only-password"}
    assert post_form(client, "/signup", data).status_code == 302

    photo = io.BytesIO()
    Image.new("RGB", (50, 50), "green").save(photo, format="PNG")
    photo.seek(0)
    resp = post_form(client, "/onboarding", {
        **PROFILE_BASE, "name": "Scratch profile", "housing_status": "host",
        "photo": (photo, "profile.png"),
    })
    assert resp.status_code == 302
    uid = user_id_for(app, data["email"])

    client = beta_app(tmp_path).test_client()
    assert client.get(f"/media/profile/{uid}").status_code == 302
    assert login(client, data["email"], data["password"]).status_code == 302
    response = client.get(f"/media/profile/{uid}")
    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"


def test_neighborhood_invite_prefills_but_stays_editable(tmp_path):
    from tests.test_flats import PROFILE_BASE

    app = beta_app(tmp_path)
    first = app.test_client()
    page = first.get("/signup?area=Madhapur")
    assert b'Looking around <strong>Madhapur</strong>' in page.data
    credentials = {"email": "invite-user@example.test", "password": "test-only-password"}
    assert post_form(first, "/signup?area=Madhapur", credentials).status_code == 302
    onboarding = first.get("/onboarding")
    assert b'name="area" value="Madhapur"' in onboarding.data
    assert post_form(first, "/onboarding", {
        **PROFILE_BASE, "area": "Gachibowli", "name": "Scratch profile", "housing_status": "seeker"
    }).status_code == 302
    discover = first.get("/discover")
    assert b"No matches around Gachibowli yet" in discover.data
    assert b'/signup?area=Gachibowli' in discover.data
    assert b"invite-user@example.test" not in discover.data
    second = app.test_client()
    assert b"Looking around" not in second.get("/signup?area=Apartment-42").data
