import io
import shutil
import sqlite3
from pathlib import Path

from PIL import Image

from app import create_app
from db import get_db, init_db
from migrations import SCHEMA_VERSION, run_migrations
from tests.conftest import login, post_form, post_json, user_id_for


def test_migration_on_legacy_copy(tmp_path):
    """Copy a v1-shaped DB and migrate without wiping profile rows."""
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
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
            user_id INTEGER PRIMARY KEY,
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
            onboarding_complete INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        INSERT INTO users VALUES (1, 'keep@demo.local', 'x', 0, '2026-01-01T00:00:00+00:00');
        INSERT INTO profiles (
            user_id, name, city, move_date, min_rent, max_rent, onboarding_complete, updated_at
        ) VALUES (1, 'Keep Me', 'Austin', '2026-05-01', 900, 1200, 1, '2026-01-01T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()

    migrated = tmp_path / "migrated.db"
    shutil.copy(legacy, migrated)
    conn = sqlite3.connect(migrated)
    conn.row_factory = sqlite3.Row
    ver = run_migrations(conn)
    assert ver == SCHEMA_VERSION
    row = conn.execute("SELECT name, city FROM profiles WHERE user_id = 1").fetchone()
    assert row["name"] == "Keep Me"
    assert row["city"] == "Austin"
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()}
    assert "photo_filename" in cols
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE name='blocks'"
    ).fetchone()
    conn.close()


def test_pass_like_unmatch_block_report(app, client):
    alex = user_id_for(app, "alex@demo.local")
    casey = user_id_for(app, "casey@demo.local")
    jordan = user_id_for(app, "jordan@demo.local")

    login(client, "alex@demo.local")
    # Pass Jordan (may or may not be compatible depending on sleep dealbreaker —
    # Sam/Riley differently). Use Casey for like path.
    # Prompt like on Casey
    with app.app_context():
        prompt = get_db().execute(
            "SELECT id FROM prompt_answers WHERE user_id = ? LIMIT 1", (casey,)
        ).fetchone()
    assert prompt
    liked = post_json(
        client,
        "/like",
        {
            "liked_id": casey,
            "field": "prompt",
            "prompt_answer_id": prompt["id"],
            "note": "This quiet-hours answer resonates",
        },
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert liked.status_code == 200

    post_form(client, "/logout", {})
    login(client, "casey@demo.local")
    likes_you = client.get("/likes")
    assert likes_you.status_code == 200
    assert b"Aanya" in likes_you.data
    assert b"Pending" in likes_you.data or b"pending" in likes_you.data.lower()

    mutual = post_json(
        client,
        "/like",
        {"liked_id": alex, "field": "sleep", "note": "back"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert mutual.get_json()["mutual"] is True
    assert client.get(f"/chat/{alex}").status_code == 200

    # Unmatch revokes chat
    post_form(client, "/unmatch", {"user_id": alex}, follow_redirects=True)
    assert client.get(f"/chat/{alex}").status_code == 302

    # Re-match then block
    post_json(client, "/like", {"liked_id": alex, "field": "guests", "note": ""})
    post_form(client, "/logout", {})
    login(client, "alex@demo.local")
    post_json(client, "/like", {"liked_id": casey, "field": "clean", "note": ""})
    assert client.get(f"/chat/{casey}").status_code == 200
    post_form(client, "/block", {"user_id": casey}, follow_redirects=True)
    discover = client.get("/discover")
    assert b"Kabir" not in discover.data
    assert client.get(f"/chat/{casey}").status_code == 302
    assert client.get(f"/people/{casey}").status_code == 302

    # Report is local-only persistence
    post_form(client, "/logout", {})
    login(client, "alex@demo.local")
    # jordan may be filtered; report route still accepts id
    post_form(
        client,
        "/report",
        {
            "user_id": jordan,
            "reason": "Spam or solicitation",
            "details": "test local report",
        },
        follow_redirects=True,
    )
    with app.app_context():
        row = get_db().execute(
            "SELECT reason, details FROM reports WHERE reporter_id = ? AND reported_id = ?",
            (alex, jordan),
        ).fetchone()
    assert row is not None
    assert row["reason"] == "Spam or solicitation"


def test_media_authorization_and_upload(app, client, tmp_path):
    alex = user_id_for(app, "alex@demo.local")
    casey = user_id_for(app, "casey@demo.local")

    # Build a tiny JPEG in memory
    buf = io.BytesIO()
    Image.new("RGB", (32, 40), (47, 107, 79)).save(buf, format="JPEG")
    buf.seek(0)

    login(client, "alex@demo.local")
    token_page = client.get("/profile")
    assert token_page.status_code == 200
    from tests.conftest import csrf_token

    token = csrf_token(client)
    res = client.post(
        "/profile",
        data={
            "csrf_token": token,
            "name": "Aanya",
            "gender": "Nonbinary",
            "prefer": "Open to any gender",
            "city": "Hyderabad",
            "area": "Jubilee Hills",
            "company": "Design studio",
            "hours": "10am–6pm",
            "work": "Hybrid",
            "sleep": "Night owl",
            "guests": "Weekends",
            "clean": "Shared routine",
            "cooking": "Most days",
            "pets": "Pet-friendly",
            "min_rent": "18000",
            "max_rent": "28000",
            "move_date": "2026-05-01",
            "bio": "photo test",
            "housing_status": "seeker",
            "photo_seed": "seed_sage",
            "photo": (buf, "avatar.jpg"),
        },
        follow_redirects=True,
        headers={"X-CSRFToken": token},
    )
    assert res.status_code == 200

    with app.app_context():
        row = get_db().execute(
            "SELECT photo_filename FROM profiles WHERE user_id = ?", (alex,)
        ).fetchone()
    assert row["photo_filename"]

    # Owner can read
    media = client.get(f"/media/profile/{alex}")
    assert media.status_code == 200
    assert media.mimetype in ("image/jpeg", "image/png")

    # Stranger without relationship / compatibility path: Sam prefers Men only —
    # use logged-out denial
    post_form(client, "/logout", {})
    denied = client.get(f"/media/profile/{alex}")
    assert denied.status_code in (302, 401, 403)

    # Blocked user cannot read
    login(client, "casey@demo.local")
    # Ensure block from alex side first
    post_form(client, "/logout", {})
    login(client, "alex@demo.local")
    post_form(client, "/block", {"user_id": casey}, follow_redirects=True)
    post_form(client, "/logout", {})
    login(client, "casey@demo.local")
    blocked_media = client.get(f"/media/profile/{alex}")
    assert blocked_media.status_code == 403


def test_http_smoke_two_accounts(app, client):
    """Simple two-account HTTP smoke: discover → like → likes you → match → chat."""
    alex = user_id_for(app, "alex@demo.local")
    casey = user_id_for(app, "casey@demo.local")

    login(client, "alex@demo.local")
    assert client.get("/discover").status_code == 200
    assert b"illustrations/" in client.get("/discover").data or b"/media/" in client.get("/discover").data
    post_json(client, "/like", {"liked_id": casey, "field": "sleep", "note": "smoke"})
    post_form(client, "/logout", {})

    login(client, "casey@demo.local")
    likes = client.get("/likes")
    assert likes.status_code == 200
    assert b"Aanya" in likes.data
    post_json(client, "/like", {"liked_id": alex, "field": "bio", "note": "smoke back"})
    chat = client.get(f"/chat/{alex}")
    assert chat.status_code == 200
    post_form(client, f"/chat/{alex}", {"body": "Smoke test hello"}, follow_redirects=True)
    assert b"Smoke test hello" in client.get(f"/chat/{alex}").data
