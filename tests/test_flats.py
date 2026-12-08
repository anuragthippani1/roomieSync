"""Flat feed, local listing uploads, and PUBLIC DEMO restrictions."""
import io
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

from app import create_app
from db import get_db
from tests.conftest import csrf_token, login, post_form, user_id_for


def test_flatmate_and_flat_discovery_paths(client):
    login(client, "alex@demo.local")
    people = client.get("/discover")
    assert people.status_code == 200
    assert b"Looking for a flatmate" in people.data
    assert b"Kabir" in people.data

    token = csrf_token(client)
    switched = client.post(
        "/discover/mode",
        data={"csrf_token": token, "mode": "flat"},
        headers={"X-CSRFToken": token},
        follow_redirects=False,
    )
    assert switched.status_code == 302
    assert "/flats" in switched.headers["Location"]

    flats = client.get("/flats")
    assert flats.status_code == 200
    html = flats.data.decode("utf-8")
    assert "Looking for a flat" in html
    assert "Jubilee Hills" in html or "Gachibowli" in html
    assert "₹" in html
    assert "Fictional listing" in html
    assert "My Flat" in html or "Add a flat" in html


def test_local_flat_upload_and_media_auth(app, client, tmp_path):
    login(client, "alex@demo.local")
    token = csrf_token(client)
    buf = io.BytesIO()
    Image.new("RGB", (48, 32), (47, 107, 79)).save(buf, format="JPEG")
    buf.seek(0)
    res = client.post(
        "/my-flat",
        data={
            "csrf_token": token,
            "title": "Sunny 2 BHK test listing",
            "city": "Hyderabad",
            "area": "Madhapur",
            "rent_inr": "35000",
            "rooms": "2 BHK",
            "furnishing": "Semi-furnished",
            "available_from": (date.today() + timedelta(days=21)).isoformat(),
            "summary": "Local test flat near Hitec City metro — area only.",
            "photos": (buf, "flat.jpg"),
        },
        headers={"X-CSRFToken": token},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert "/flats/" in res.headers["Location"]
    flat_id = int(res.headers["Location"].rstrip("/").split("/")[-1])

    with app.app_context():
        row = get_db().execute(
            "SELECT title, rent_inr, is_fictional FROM flats WHERE id = ?", (flat_id,)
        ).fetchone()
        photo = get_db().execute(
            "SELECT filename FROM flat_photos WHERE flat_id = ? AND filename != ''",
            (flat_id,),
        ).fetchone()
    assert row["title"].startswith("Sunny")
    assert row["rent_inr"] == 35000
    assert row["is_fictional"] == 0
    assert photo and photo["filename"]

    media = client.get(f"/media/flat/{flat_id}/{photo['filename']}")
    assert media.status_code == 200

    # Reject phone / door leakage
    token = csrf_token(client)
    bad = client.post(
        "/my-flat",
        data={
            "csrf_token": token,
            "title": "Should fail",
            "city": "Hyderabad",
            "area": "Madhapur",
            "rent_inr": "30000",
            "rooms": "1 BHK",
            "furnishing": "Unfurnished",
            "available_from": (date.today() + timedelta(days=10)).isoformat(),
            "summary": "Call me on +91 99999 99999 at door no. 12",
        },
        headers={"X-CSRFToken": token},
    )
    assert bad.status_code == 400

    # Blocked user cannot view owner's uploaded flat media
    casey = user_id_for(app, "casey@demo.local")
    post_form(client, "/block", {"user_id": casey}, follow_redirects=True)
    post_form(client, "/logout", {})
    login(client, "casey@demo.local")
    denied = client.get(f"/flats/{flat_id}")
    assert denied.status_code in (302, 200)
    # After block, listing should be hidden from Casey's feed / detail
    if denied.status_code == 302:
        assert "/flats" in denied.headers.get("Location", "")
    else:
        assert b"Sunny 2 BHK test listing" not in denied.data
    media_denied = client.get(f"/media/flat/{flat_id}/{photo['filename']}")
    assert media_denied.status_code == 403


def test_public_demo_flats_browse_blocks_writes(tmp_path):
    root = tmp_path / "pubflats"
    root.mkdir()
    app = create_app(
        {
            "TESTING": True,
            "PUBLIC_DEMO": True,
            "PUBLIC_DEMO_ROOT": str(root),
            "SECRET_KEY": "flats-public",
            "DATABASE": str(root / "ph.sqlite"),
            "INSTANCE_PATH": str(root),
            "UPLOAD_FOLDER": str(root / "u"),
        }
    )
    client = app.test_client()
    client.get("/healthz")
    with client.session_transaction() as s:
        token = s["_csrf"]
    client.post(
        "/public-demo/persona",
        data={"csrf_token": token, "persona": "meera"},
        headers={"X-CSRFToken": token},
    )
    feed = client.get("/flats")
    assert feed.status_code == 200
    assert b"Fictional listing" in feed.data
    assert b"Jubilee Hills" in feed.data or b"Gachibowli" in feed.data
    assert b"My Flat" in feed.data or b"local Mac" in feed.data or b"My Flat" in feed.data.lower() or b"listing uploads" in feed.data

    # Direct write attempt blocked
    with client.session_transaction() as s:
        token = s["_csrf"]
    blocked = client.post(
        "/my-flat",
        data={
            "csrf_token": token,
            "title": "Hack listing",
            "city": "Hyderabad",
            "area": "X",
            "rent_inr": "10000",
            "rooms": "1 BHK",
            "furnishing": "Unfurnished",
            "available_from": date.today().isoformat(),
            "summary": "nope",
        },
        headers={"X-CSRFToken": token},
        follow_redirects=False,
    )
    assert blocked.status_code in (302, 403)

    # Uploaded media route blocked in public demo
    media = client.get("/media/flat/1/whatever.jpg")
    assert media.status_code in (302, 403)

    # Signup still blocked
    assert client.get("/signup").status_code in (302, 403)


def test_arjun_uses_demo_portrait_when_present(tmp_path):
    root = tmp_path / "arjun"
    root.mkdir()
    app = create_app(
        {
            "TESTING": True,
            "PUBLIC_DEMO": True,
            "PUBLIC_DEMO_ROOT": str(root),
            "SECRET_KEY": "arjun-pic",
            "DATABASE": str(root / "ph.sqlite"),
            "INSTANCE_PATH": str(root),
            "UPLOAD_FOLDER": str(root / "u"),
        }
    )
    # Create a tiny webp-or-png stand-in named demo-arjun.webp (PNG bytes accepted by browsers often;
    # we only check file presence for URL selection).
    portrait = Path(app.root_path) / "static" / "illustrations" / "demo-arjun.webp"
    created = False
    if not portrait.exists():
        portrait.write_bytes(b"RIFF....WEBP")  # presence-only for URL wiring
        created = True
    try:
        client = app.test_client()
        client.get("/healthz")
        with client.session_transaction() as s:
            token = s["_csrf"]
        client.post(
            "/public-demo/persona",
            data={"csrf_token": token, "persona": "meera"},
            headers={"X-CSRFToken": token},
        )
        page = client.get("/discover")
        assert page.status_code == 200
        assert b"demo-arjun.webp" in page.data or b"Arjun" in page.data
        assert b"Fictional persona" in page.data
    finally:
        if created and portrait.exists():
            portrait.unlink()
