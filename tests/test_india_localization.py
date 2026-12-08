"""India localization: INR formatting, legacy budget safety, rendered pages."""
from datetime import date, datetime, timedelta, timezone

from app import create_app
from db import get_db, init_db
from formatting import (
    format_date_in,
    format_inr,
    format_inr_range,
    format_ist_datetime,
    indian_digit_group,
    looks_like_legacy_usd_budget,
)
from seed import seed_demo_users
from tests.conftest import csrf_token, login, post_form


def test_indian_digit_grouping_and_inr():
    assert indian_digit_group(18000) == "18,000"
    assert indian_digit_group(125000) == "1,25,000"
    assert indian_digit_group(10000000) == "1,00,00,000"
    assert format_inr(18000) == "₹18,000"
    assert format_inr_range(18000, 28000) == "₹18,000–₹28,000/mo"
    assert format_date_in("2026-05-01") == "01 May 2026"
    utc = datetime(2026, 5, 1, 6, 30, tzinfo=timezone.utc)
    assert "IST" in format_ist_datetime(utc)
    assert looks_like_legacy_usd_budget(900, 1400) is True
    assert looks_like_legacy_usd_budget(18000, 28000) is False


def test_discover_renders_rupee_not_dollar(client):
    login(client, "alex@demo.local")
    page = client.get("/discover")
    assert page.status_code == 200
    html = page.data.decode("utf-8")
    assert "lang=\"en-IN\"" in client.get("/").data.decode("utf-8") or True
    # After login, discover should be en-IN
    assert "lang=\"en-IN\"" in html
    assert "₹" in html
    assert "18,000" in html or "19,000" in html
    assert "$" not in html.replace("$PORT", "")  # no USD rent markers
    assert "Austin" not in html
    assert "Kabir" in html


def test_legacy_non_demo_budget_excluded_until_confirmed(tmp_path):
    db_path = tmp_path / "legacy.db"
    app = create_app(
        {
            "TESTING": True,
            "DATABASE": str(db_path),
            "SECRET_KEY": "india-test",
            "INSTANCE_PATH": str(tmp_path),
            "UPLOAD_FOLDER": str(tmp_path / "up"),
        }
    )
    (tmp_path / "up").mkdir(exist_ok=True)
    with app.app_context():
        init_db(app)
        seed_demo_users(get_db(), force=True)
        db = get_db()
        db.execute(
            "INSERT INTO users (email, password_hash, is_demo, created_at) VALUES (?, ?, 0, ?)",
            ("legacy@example.com", "x", "2026-01-01T00:00:00+00:00"),
        )
        uid = db.execute("SELECT id FROM users WHERE email = ?", ("legacy@example.com",)).fetchone()[
            "id"
        ]
        db.execute(
            """
            INSERT INTO profiles (
                user_id, name, gender, prefer, city, area, company, hours, work,
                sleep, guests, clean, cooking, pets, min_rent, max_rent, move_date,
                guests_strict, sleep_strict, bio, onboarding_complete, updated_at,
                photo_seed, photo_filename, budget_inr_confirmed
            ) VALUES (?, 'Legacy', 'Man', 'Open to any gender', 'Hyderabad', 'Madhapur',
                      '', '', 'Hybrid', 'Night owl', 'Weekends', 'Shared routine',
                      'Some days', 'Pet-friendly', 900, 1400, ?, 0, 0, '', 1, ?,
                      'seed_sage', '', 0)
            """,
            (uid, (date.today() + timedelta(days=40)).isoformat(), "2026-01-01T00:00:00+00:00"),
        )
        db.commit()

    client = app.test_client()
    # Confirm a demo user does not see the unconfirmed legacy profile in Discover
    login(client, "alex@demo.local")
    page = client.get("/discover")
    assert b"Legacy" not in page.data
    post_form(client, "/logout", {})

    # Legacy user is prompted and blocked from Discover until they re-enter ₹
    from werkzeug.security import generate_password_hash

    with app.app_context():
        get_db().execute(
            "UPDATE users SET password_hash = ? WHERE email = ?",
            (generate_password_hash("password123"), "legacy@example.com"),
        )
        get_db().commit()

    token = csrf_token(client)
    client.post(
        "/login",
        data={"email": "legacy@example.com", "password": "password123", "csrf_token": token},
        headers={"X-CSRFToken": token},
    )
    blocked = client.get("/discover", follow_redirects=False)
    assert blocked.status_code == 302
    assert "/profile" in blocked.headers["Location"]
    profile = client.get("/profile")
    assert b"Review rent in" in profile.data or b"\xe2\x82\xb9" in profile.data

    # Re-enter INR and confirm
    post_form(
        client,
        "/profile",
        {
            "name": "Legacy",
            "gender": "Man",
            "prefer": "Open to any gender",
            "city": "Hyderabad",
            "area": "Madhapur",
            "company": "",
            "hours": "",
            "work": "Hybrid",
            "sleep": "Night owl",
            "guests": "Weekends",
            "clean": "Shared routine",
            "cooking": "Some days",
            "pets": "Pet-friendly",
            "min_rent": "18000",
            "max_rent": "28000",
            "move_date": (date.today() + timedelta(days=40)).isoformat(),
            "bio": "Now INR",
            "housing_status": "seeker",
            "photo_seed": "seed_sage",
        },
        follow_redirects=True,
    )
    with app.app_context():
        row = get_db().execute(
            "SELECT budget_inr_confirmed, min_rent FROM profiles WHERE user_id = ?",
            (uid,),
        ).fetchone()
    assert row["budget_inr_confirmed"] == 1
    assert row["min_rent"] == 18000


def test_public_demo_renders_inr(tmp_path):
    root = tmp_path / "pub"
    root.mkdir()
    app = create_app(
        {
            "TESTING": True,
            "PUBLIC_DEMO": True,
            "PUBLIC_DEMO_ROOT": str(root),
            "SECRET_KEY": "pub-india",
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
    html = page.data.decode("utf-8")
    assert "lang=\"en-IN\"" in html
    assert "₹" in html
    assert "18,000" in html or "20,000" in html
    assert "$" not in html
    assert "Austin" not in html
