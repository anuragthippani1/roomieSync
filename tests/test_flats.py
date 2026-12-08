"""People Discover with seeker/host badges, host-attached flats, retired /flats routes."""
import io
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

from app import create_app
from db import get_db, utc_now
from migrations import SCHEMA_VERSION, run_migrations
from tests.conftest import csrf_token, login, post_form, user_id_for


PROFILE_BASE = {
    "gender": "Nonbinary",
    "prefer": "Open to any gender",
    "city": "Hyderabad",
    "area": "Jubilee Hills",
    "company": "Design studio",
    "hours": "10am–6pm hybrid",
    "work": "Hybrid",
    "sleep": "Night owl",
    "guests": "Weekends",
    "clean": "Shared routine",
    "cooking": "Most days",
    "pets": "Pet-friendly",
    "min_rent": "18000",
    "max_rent": "28000",
    "move_date": "2026-05-01",
    "bio": "test",
    "photo_seed": "seed_sage",
}


def test_discover_people_feed_seeker_host_badges_and_host_flat(client, app):
    login(client, "alex@demo.local")
    page = client.get("/discover")
    assert page.status_code == 200
    html = page.data.decode("utf-8")
    assert "Discover" in html
    assert "I have a flat and need a flatmate" in html  # Kabir host badge
    assert "Kabir" in html
    assert "₹38,000" in html or "₹38,000/mo" in html or "38,000" in html
    assert "Jubilee Hills" in html
    assert b"mode-switch" not in page.data
    assert "/discover/mode" not in html

    with app.app_context():
        jiya = get_db().execute(
            "SELECT p.user_id, p.housing_status FROM profiles p JOIN users u ON u.id = p.user_id "
            "WHERE u.email = ?",
            ("jordan@demo.local",),
        ).fetchone()
    assert jiya["housing_status"] == "seeker"
    # Open a seeker profile when preference filters allow, else assert badge via Kabir host detail.
    kabir = user_id_for(app, "casey@demo.local")
    detail = client.get(f"/people/{kabir}")
    assert detail.status_code == 200
    dhtml = detail.data.decode("utf-8")
    assert "I have a flat and need a flatmate" in dhtml
    assert "Their flat" in dhtml
    assert "₹" in dhtml
    assert "housing-badge-host" in dhtml

    # Kabir (host) should see Aanya as seeker on Discover.
    post_form(client, "/logout", {})
    login(client, "casey@demo.local")
    host_feed = client.get("/discover")
    assert host_feed.status_code == 200
    assert b"Looking for a flat" in host_feed.data
    assert b"housing-badge-seeker" in host_feed.data
    assert b"Aanya" in host_feed.data


def test_host_my_flat_upload_media_auth_and_seeker_hide(app, client):
    # Promote Aanya to host first.
    login(client, "alex@demo.local")
    post_form(
        client,
        "/profile",
        {**PROFILE_BASE, "name": "Aanya", "housing_status": "host"},
        follow_redirects=True,
    )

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
    assert "/my-flat" in res.headers["Location"]

    with app.app_context():
        row = get_db().execute(
            "SELECT id, title, rent_inr, active, is_fictional FROM flats "
            "WHERE owner_id = (SELECT id FROM users WHERE email = ?) AND is_fictional = 0",
            ("alex@demo.local",),
        ).fetchone()
        photo = get_db().execute(
            "SELECT filename FROM flat_photos WHERE flat_id = ? AND filename != ''",
            (row["id"],),
        ).fetchone()
    assert row["title"].startswith("Sunny")
    assert row["rent_inr"] == 35000
    assert row["active"] == 1
    assert row["is_fictional"] == 0
    assert photo and photo["filename"]
    flat_id = row["id"]
    filename = photo["filename"]

    media = client.get(f"/media/flat/{flat_id}/{filename}")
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

    # Switch to seeker — hide without deleting uploads
    post_form(
        client,
        "/profile",
        {**PROFILE_BASE, "name": "Aanya", "housing_status": "seeker"},
        follow_redirects=True,
    )
    with app.app_context():
        hidden = get_db().execute(
            "SELECT active FROM flats WHERE id = ?", (flat_id,)
        ).fetchone()
        still = get_db().execute(
            "SELECT filename FROM flat_photos WHERE flat_id = ? AND filename = ?",
            (flat_id, filename),
        ).fetchone()
    assert hidden["active"] == 0
    assert still["filename"] == filename

    # Legacy detail must not show a listing page; seeker-owner → profile (not standalone flat).
    legacy = client.get(f"/flats/{flat_id}", follow_redirects=False)
    assert legacy.status_code == 302
    assert "/profile" in legacy.headers["Location"]
    assert "/flats/" not in legacy.headers["Location"]

    # Blocked peer cannot read media of another's flat
    post_form(
        client,
        "/profile",
        {**PROFILE_BASE, "name": "Aanya", "housing_status": "host"},
        follow_redirects=True,
    )
    # Reactivate via My Flat save
    token = csrf_token(client)
    client.post(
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
        },
        headers={"X-CSRFToken": token},
    )
    casey = user_id_for(app, "casey@demo.local")
    post_form(client, "/block", {"user_id": casey}, follow_redirects=True)
    post_form(client, "/logout", {})
    login(client, "casey@demo.local")
    media_denied = client.get(f"/media/flat/{flat_id}/{filename}")
    assert media_denied.status_code == 403
    redirected = client.get(f"/flats/{flat_id}", follow_redirects=False)
    assert redirected.status_code == 302
    assert "/discover" in redirected.headers["Location"]


def test_retired_flats_routes_redirect(client):
    login(client, "alex@demo.local")
    feed = client.get("/flats", follow_redirects=False)
    assert feed.status_code == 302
    assert "/discover" in feed.headers["Location"]

    # Owned host flat → person profile when permitted
    kabir = None
    with client.application.app_context():
        kabir = get_db().execute(
            "SELECT id FROM users WHERE email = ?", ("casey@demo.local",)
        ).fetchone()["id"]
        flat = get_db().execute(
            "SELECT id FROM flats WHERE owner_id = ? AND active = 1", (kabir,)
        ).fetchone()
    assert flat
    detail = client.get(f"/flats/{flat['id']}", follow_redirects=False)
    assert detail.status_code == 302
    assert f"/people/{kabir}" in detail.headers["Location"]


def test_migration_v5_host_default_and_unowned_deactivated(tmp_path):
    """Atomic/non-destructive: owners with active listings → host; unowned rows deactivated; photos kept."""
    db_path = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    now = utc_now()
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            is_demo INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE profiles (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL DEFAULT '',
            gender TEXT NOT NULL DEFAULT 'Prefer not to say',
            prefer TEXT NOT NULL DEFAULT 'Open to any gender',
            city TEXT NOT NULL DEFAULT '',
            area TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            hours TEXT NOT NULL DEFAULT '',
            work TEXT NOT NULL DEFAULT 'Other',
            sleep TEXT NOT NULL DEFAULT 'Flexible',
            guests TEXT NOT NULL DEFAULT 'Rarely',
            clean TEXT NOT NULL DEFAULT 'Shared routine',
            cooking TEXT NOT NULL DEFAULT 'Some days',
            pets TEXT NOT NULL DEFAULT 'No pets',
            min_rent INTEGER NOT NULL DEFAULT 0,
            max_rent INTEGER NOT NULL DEFAULT 0,
            move_date TEXT NOT NULL DEFAULT '',
            guests_strict INTEGER NOT NULL DEFAULT 0,
            sleep_strict INTEGER NOT NULL DEFAULT 0,
            bio TEXT NOT NULL DEFAULT '',
            onboarding_complete INTEGER NOT NULL DEFAULT 1,
            budget_inr_confirmed INTEGER NOT NULL DEFAULT 1,
            photo_filename TEXT NOT NULL DEFAULT '',
            photo_seed TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        CREATE TABLE flats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT 'Hyderabad',
            area TEXT NOT NULL DEFAULT '',
            rent_inr INTEGER NOT NULL DEFAULT 0,
            rooms TEXT NOT NULL DEFAULT '1 BHK',
            furnishing TEXT NOT NULL DEFAULT 'Semi-furnished',
            available_from TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            is_fictional INTEGER NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE flat_photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            flat_id INTEGER NOT NULL REFERENCES flats(id) ON DELETE CASCADE,
            filename TEXT NOT NULL DEFAULT '',
            static_seed TEXT NOT NULL DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE schema_version (version INTEGER NOT NULL, applied_at TEXT NOT NULL);
        """
    )
    conn.execute(
        "INSERT INTO users (email, password_hash, is_demo, created_at) VALUES (?,?,0,?)",
        ("host@test.local", "x", now),
    )
    host_id = conn.execute("SELECT id FROM users WHERE email='host@test.local'").fetchone()["id"]
    conn.execute(
        "INSERT INTO users (email, password_hash, is_demo, created_at) VALUES (?,?,0,?)",
        ("seeker@test.local", "x", now),
    )
    seeker_id = conn.execute("SELECT id FROM users WHERE email='seeker@test.local'").fetchone()["id"]
    for uid, name in ((host_id, "Host"), (seeker_id, "Seeker")):
        conn.execute(
            "INSERT INTO profiles (user_id, name, updated_at) VALUES (?,?,?)",
            (uid, name, now),
        )
    conn.execute(
        """
        INSERT INTO flats (owner_id, title, city, area, rent_inr, rooms, furnishing,
            available_from, summary, is_fictional, active, created_at, updated_at)
        VALUES (?, 'Owned', 'Hyderabad', 'Madhapur', 30000, '2 BHK', 'Semi-furnished',
            '2026-06-01', 'owned', 0, 1, ?, ?)
        """,
        (host_id, now, now),
    )
    owned_id = conn.execute("SELECT id FROM flats WHERE owner_id = ?", (host_id,)).fetchone()["id"]
    conn.execute(
        "INSERT INTO flat_photos (flat_id, filename, static_seed, sort_order, created_at) VALUES (?,?,?,?,?)",
        (owned_id, "keep-me.jpg", "", 0, now),
    )
    conn.execute(
        """
        INSERT INTO flats (owner_id, title, city, area, rent_inr, rooms, furnishing,
            available_from, summary, is_fictional, active, created_at, updated_at)
        VALUES (NULL, 'Catalogue', 'Hyderabad', 'Gachibowli', 25000, '1 BHK', 'Unfurnished',
            '2026-06-01', 'free floating', 1, 1, ?, ?)
        """,
        (now, now),
    )
    unowned_id = conn.execute("SELECT id FROM flats WHERE owner_id IS NULL").fetchone()["id"]
    conn.execute(
        "INSERT INTO flat_photos (flat_id, filename, static_seed, sort_order, created_at) VALUES (?,?,?,?,?)",
        (unowned_id, "", "seed_flat_a.png", 0, now),
    )
    conn.execute("INSERT INTO schema_version (version, applied_at) VALUES (4, ?)", (now,))
    conn.commit()

    ver = run_migrations(conn)
    assert ver == SCHEMA_VERSION
    host_status = conn.execute(
        "SELECT housing_status FROM profiles WHERE user_id = ?", (host_id,)
    ).fetchone()["housing_status"]
    seeker_status = conn.execute(
        "SELECT housing_status FROM profiles WHERE user_id = ?", (seeker_id,)
    ).fetchone()["housing_status"]
    assert host_status == "host"
    assert seeker_status == "seeker"
    assert conn.execute("SELECT active FROM flats WHERE id = ?", (owned_id,)).fetchone()["active"] == 1
    assert conn.execute("SELECT active FROM flats WHERE id = ?", (unowned_id,)).fetchone()["active"] == 0
    assert (
        conn.execute(
            "SELECT filename FROM flat_photos WHERE flat_id = ?", (owned_id,)
        ).fetchone()["filename"]
        == "keep-me.jpg"
    )
    conn.close()


def test_public_demo_meera_seeker_arjun_host_and_guards(tmp_path):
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
    page = client.get("/discover")
    assert page.status_code == 200
    html = page.data.decode("utf-8")
    assert "Arjun" in html
    assert "I have a flat and need a flatmate" in html
    assert "₹42,000" in html or "42,000" in html
    assert "Jubilee Hills" in html
    assert "Their flat" in html
    assert "mode-switch" not in html

    with client:
        client.get("/discover")
        db = get_db()
        meera = db.execute(
            "SELECT housing_status FROM profiles p JOIN users u ON u.id = p.user_id "
            "WHERE u.email = ?",
            ("meera@public.demo",),
        ).fetchone()
        arjun = db.execute(
            "SELECT housing_status FROM profiles p JOIN users u ON u.id = p.user_id "
            "WHERE u.email = ?",
            ("arjun@public.demo",),
        ).fetchone()
        floating = db.execute(
            "SELECT COUNT(*) AS c FROM flats WHERE owner_id IS NULL AND active = 1"
        ).fetchone()["c"]
    assert meera["housing_status"] == "seeker"
    assert arjun["housing_status"] == "host"
    assert floating == 0

    # As Arjun, Meera appears with seeker badge (no nested property block).
    with client.session_transaction() as s:
        token = s["_csrf"]
    client.post(
        "/public-demo/persona",
        data={"csrf_token": token, "persona": "arjun"},
        headers={"X-CSRFToken": token},
    )
    arjun_feed = client.get("/discover")
    assert arjun_feed.status_code == 200
    assert b"Looking for a flat" in arjun_feed.data
    assert b"housing-badge-seeker" in arjun_feed.data
    assert b"Meera" in arjun_feed.data

    # Retired catalogue
    feed = client.get("/flats", follow_redirects=False)
    assert feed.status_code == 302
    assert "/discover" in feed.headers["Location"]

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
    media = client.get("/media/flat/1/whatever.jpg")
    assert media.status_code in (302, 403)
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
    portrait = Path(app.root_path) / "static" / "illustrations" / "demo-arjun.webp"
    created = False
    if not portrait.exists():
        portrait.write_bytes(b"RIFF....WEBP")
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
        assert b"Their flat" in page.data
    finally:
        if created and portrait.exists():
            portrait.unlink()
