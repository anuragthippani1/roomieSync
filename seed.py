"""Deterministic local demo accounts (India). Password: demo1234. Emails kept stable for tests."""
from werkzeug.security import generate_password_hash

from db import utc_now
from formatting import future_move_in

DEMO_PASSWORD = "demo1234"

# Emails unchanged for login/tests; names/locales/budgets are India-facing INR (integers).
DEMO_USERS = [
    {
        "email": "alex@demo.local",
        "name": "Aanya",
        "gender": "Nonbinary",
        "prefer": "Open to any gender",
        "city": "Hyderabad",
        "area": "Jubilee Hills",
        "company": "Design studio",
        "hours": "10am–6pm hybrid Tue/Thu",
        "work": "Hybrid",
        "sleep": "Night owl",
        "guests": "Weekends",
        "clean": "Shared routine",
        "cooking": "Most days",
        "pets": "Pet-friendly",
        "min_rent": 18000,
        "max_rent": 28000,
        "move_date": None,  # filled relative at seed time
        "move_in_days": 45,
        "guests_strict": 0,
        "sleep_strict": 0,
        "bio": "Looking for a calm Jubilee Hills flat with a real kitchen and soft evenings.",
        "photo_seed": "seed_sage",
        "prompts": [
            ("quiet_hours", "Around 11pm on work nights — headphones after that is fine."),
            ("kitchen_vibe", "Cooking most evenings; happy to share spices and a cleaning pass."),
        ],
    },
    {
        "email": "jordan@demo.local",
        "name": "Jiya",
        "gender": "Woman",
        "prefer": "Open to any gender",
        "city": "Hyderabad",
        "area": "Banjara Hills",
        "company": "Healthcare ops",
        "hours": "8am–4pm on-site",
        "work": "On-site",
        "sleep": "Early bird",
        "guests": "Weekends",
        "clean": "Very tidy",
        "cooking": "Some days",
        "pets": "No pets",
        "min_rent": 20000,
        "max_rent": 30000,
        "move_in_days": 60,
        "guests_strict": 0,
        "sleep_strict": 1,
        "bio": "Early riser who likes a quiet weeknight and a tidy shared sink.",
        "photo_seed": "seed_mist",
        "prompts": [
            ("quiet_hours", "I’m asleep by 10 most nights — early mornings are non-negotiable for me."),
            ("chore_style", "A simple weekly checklist keeps the shared sink clear."),
        ],
    },
    {
        "email": "sam@demo.local",
        "name": "Samar",
        "gender": "Man",
        "prefer": "Men",
        "city": "Hyderabad",
        "area": "Gachibowli",
        "company": "Software",
        "hours": "Fully remote, flexible",
        "work": "Remote",
        "sleep": "Flexible",
        "guests": "Rarely",
        "clean": "Shared routine",
        "cooking": "Rarely",
        "pets": "I have a pet",
        "min_rent": 16000,
        "max_rent": 26000,
        "move_in_days": 30,
        "guests_strict": 1,
        "sleep_strict": 0,
        "bio": "Quiet remote worker with a friendly dog. Prefer a low-guest household.",
        "photo_seed": "seed_pine",
        "prompts": [
            ("guest_notice", "I rarely host — a quiet home helps my dog settle."),
            ("pet_care", "My dog is crate-trained; I’ll cover walks and any pet deposits."),
        ],
    },
    {
        "email": "riley@demo.local",
        "name": "Rhea",
        "gender": "Woman",
        "prefer": "Women",
        "city": "Hyderabad",
        "area": "Madhapur",
        "company": "Education",
        "hours": "Hybrid Mon/Wed/Fri",
        "work": "Hybrid",
        "sleep": "Flexible",
        "guests": "Often",
        "clean": "Relaxed",
        "cooking": "Most days",
        "pets": "Pet-friendly",
        "min_rent": 22000,
        "max_rent": 32000,
        "move_in_days": 75,
        "guests_strict": 0,
        "sleep_strict": 0,
        "bio": "Cook a lot, host friends often, and want someone who enjoys a lived-in kitchen.",
        "photo_seed": "seed_clay",
        "prompts": [
            ("weekend_energy", "Friends over for dinner most weekends — always with a heads-up."),
            ("kitchen_vibe", "I cook often and don’t mind sharing counter space."),
        ],
    },
    {
        "email": "casey@demo.local",
        "name": "Kabir",
        "gender": "Man",
        "prefer": "Open to any gender",
        "city": "Hyderabad",
        "area": "Jubilee Hills",
        "company": "Nonprofit",
        "hours": "9–5 hybrid",
        "work": "Hybrid",
        "sleep": "Night owl",
        "guests": "Weekends",
        "clean": "Shared routine",
        "cooking": "Some days",
        "pets": "Pet-friendly",
        "min_rent": 19000,
        "max_rent": 29000,
        "move_in_days": 55,
        "guests_strict": 0,
        "sleep_strict": 0,
        "bio": "Night-owl hybrid worker seeking a roommate who likes weekend hangs and clear chores.",
        "photo_seed": "seed_sand",
        "prompts": [
            ("quiet_hours", "Late focus blocks midweek; weekends are more social."),
            ("deal_talk", "How we handle overnight guests and chore swaps."),
        ],
    },
]


def _demo_move_date(demo):
    if demo.get("move_date"):
        return demo["move_date"]
    return future_move_in(int(demo.get("move_in_days", 45)))


def seed_demo_users(db, force=False):
    """Insert demo users if missing. Does not overwrite non-demo rows."""
    existing = db.execute(
        "SELECT COUNT(*) AS c FROM users WHERE is_demo = 1"
    ).fetchone()["c"]
    if existing and not force:
        enrich_demo_v2(db)
        return 0

    if force:
        demo_ids = [
            r["id"]
            for r in db.execute("SELECT id FROM users WHERE is_demo = 1").fetchall()
        ]
        for uid in demo_ids:
            db.execute("DELETE FROM messages WHERE sender_id = ? OR recipient_id = ?", (uid, uid))
            db.execute("DELETE FROM likes WHERE liker_id = ? OR liked_id = ?", (uid, uid))
            db.execute("DELETE FROM prompt_answers WHERE user_id = ?", (uid,))
            db.execute("DELETE FROM passes WHERE passer_id = ? OR passed_id = ?", (uid, uid))
            db.execute("DELETE FROM blocks WHERE blocker_id = ? OR blocked_id = ?", (uid, uid))
            db.execute("DELETE FROM reports WHERE reporter_id = ? OR reported_id = ?", (uid, uid))
            db.execute("DELETE FROM unmatched WHERE user_a = ? OR user_b = ?", (uid, uid))
            db.execute("DELETE FROM profiles WHERE user_id = ?", (uid,))
            db.execute("DELETE FROM users WHERE id = ?", (uid,))

    inserted = 0
    now = utc_now()
    pw = generate_password_hash(DEMO_PASSWORD)
    for demo in DEMO_USERS:
        row = db.execute(
            "SELECT id FROM users WHERE email = ?", (demo["email"],)
        ).fetchone()
        if row:
            continue
        cur = db.execute(
            "INSERT INTO users (email, password_hash, is_demo, created_at) VALUES (?, ?, 1, ?)",
            (demo["email"], pw, now),
        )
        uid = cur.lastrowid
        db.execute(
            """
            INSERT INTO profiles (
                user_id, name, gender, prefer, city, area, company, hours, work,
                sleep, guests, clean, cooking, pets, min_rent, max_rent, move_date,
                guests_strict, sleep_strict, bio, onboarding_complete, updated_at,
                photo_seed, photo_filename, budget_inr_confirmed
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, '', 1
            )
            """,
            (
                uid,
                demo["name"],
                demo["gender"],
                demo["prefer"],
                demo["city"],
                demo["area"],
                demo["company"],
                demo["hours"],
                demo["work"],
                demo["sleep"],
                demo["guests"],
                demo["clean"],
                demo["cooking"],
                demo["pets"],
                demo["min_rent"],
                demo["max_rent"],
                _demo_move_date(demo),
                demo["guests_strict"],
                demo["sleep_strict"],
                demo["bio"],
                now,
                demo.get("photo_seed", "seed_sage"),
            ),
        )
        for order, (key, answer) in enumerate(demo.get("prompts") or []):
            db.execute(
                """
                INSERT INTO prompt_answers
                    (user_id, prompt_key, answer, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (uid, key, answer, order, now, now),
            )
        inserted += 1
    db.commit()
    enrich_demo_v2(db)
    return inserted


def enrich_demo_v2(db):
    """
    Localize *demo* accounts to India INR without touching non-demo users.
    Safe for existing is_demo rows; never converts non-demo budgets.
    """
    now = utc_now()
    cols = {r["name"] for r in db.execute("PRAGMA table_info(profiles)").fetchall()}
    for demo in DEMO_USERS:
        row = db.execute(
            "SELECT u.id, p.photo_seed, p.photo_filename FROM users u "
            "JOIN profiles p ON p.user_id = u.id WHERE u.email = ? AND u.is_demo = 1",
            (demo["email"],),
        ).fetchone()
        if not row:
            continue
        uid = row["id"]
        if "budget_inr_confirmed" in cols:
            db.execute(
                """
                UPDATE profiles SET
                    name = ?, city = ?, area = ?, company = ?, hours = ?, work = ?,
                    sleep = ?, guests = ?, clean = ?, cooking = ?, pets = ?,
                    min_rent = ?, max_rent = ?, move_date = ?, guests_strict = ?,
                    sleep_strict = ?, bio = ?, budget_inr_confirmed = 1, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    demo["name"],
                    demo["city"],
                    demo["area"],
                    demo["company"],
                    demo["hours"],
                    demo["work"],
                    demo["sleep"],
                    demo["guests"],
                    demo["clean"],
                    demo["cooking"],
                    demo["pets"],
                    demo["min_rent"],
                    demo["max_rent"],
                    _demo_move_date(demo),
                    demo["guests_strict"],
                    demo["sleep_strict"],
                    demo["bio"],
                    now,
                    uid,
                ),
            )
        if not (row["photo_seed"] or "").strip() and not (row["photo_filename"] or "").strip():
            db.execute(
                "UPDATE profiles SET photo_seed = ? WHERE user_id = ?",
                (demo.get("photo_seed", "seed_sage"), uid),
            )
        count = db.execute(
            "SELECT COUNT(*) AS c FROM prompt_answers WHERE user_id = ?", (uid,)
        ).fetchone()["c"]
        if count == 0:
            for order, (key, answer) in enumerate(demo.get("prompts") or []):
                db.execute(
                    """
                    INSERT OR IGNORE INTO prompt_answers
                        (user_id, prompt_key, answer, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (uid, key, answer, order, now, now),
                )
    db.commit()
