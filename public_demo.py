"""PUBLIC DEMO mode for hosted previews — isolated sandboxes, fictional personas only."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from flask import current_app, g, session
from werkzeug.security import generate_password_hash

from db import SCHEMA, utc_now
from formatting import future_move_in
from migrations import run_migrations

# Bounded temporary sandboxes (never under project instance/ or ROOMIESYNC_DB).
MAX_SANDBOXES = 48
SANDBOX_TTL_SEC = 2 * 60 * 60
VISITOR_ID_RE = re.compile(r"^[a-f0-9]{32}$")

CANNED_CHAT = [
    {"id": "quiet", "text": "Want to compare quiet hours for weeknights?"},
    {"id": "chores", "text": "How should we split shared chores the first month?"},
    {"id": "guests", "text": "What’s a comfortable heads-up before weekend guests?"},
    {"id": "move", "text": "Does this move-in window still work for you?"},
    {"id": "budget", "text": "Is the overlapping rent range still okay on your side?"},
]

CANNED_LIKE_NOTES = [
    "",
    "This answer helps",
    "Same preference here",
]

# Fictional hosted personas only (not tied to local demo accounts / real emails).
PUBLIC_PERSONAS = [
    {
        "key": "meera",
        "email": "meera@public.demo",
        "name": "Meera",
        "gender": "Woman",
        "prefer": "Open to any gender",
        "city": "Hyderabad",
        "area": "Jubilee Hills",
        "company": "Product design",
        "hours": "Hybrid Tue/Thu",
        "work": "Hybrid",
        "sleep": "Night owl",
        "guests": "Weekends",
        "clean": "Shared routine",
        "cooking": "Most days",
        "pets": "Pet-friendly",
        "min_rent": 18000,
        "max_rent": 28000,
        "move_in_days": 45,
        "guests_strict": 0,
        "sleep_strict": 0,
        "bio": "Fictional demo profile — calm evenings, real kitchen, clear chore list.",
        "photo_seed": "seed_sage",
        "prompts": [
            ("quiet_hours", "Quiet after 11pm on work nights; headphones are fine after that."),
            ("kitchen_vibe", "I cook most evenings and keep the counter clear before bed."),
        ],
    },
    {
        "key": "arjun",
        "email": "arjun@public.demo",
        "name": "Arjun",
        "gender": "Man",
        "prefer": "Open to any gender",
        "city": "Hyderabad",
        "area": "Jubilee Hills",
        "company": "Nonprofit ops",
        "hours": "9–5 hybrid",
        "work": "Hybrid",
        "sleep": "Night owl",
        "guests": "Weekends",
        "clean": "Shared routine",
        "cooking": "Some days",
        "pets": "Pet-friendly",
        "min_rent": 20000,
        "max_rent": 30000,
        "move_in_days": 55,
        "guests_strict": 0,
        "sleep_strict": 0,
        "bio": "Fictional demo profile — night-owl hybrid worker, weekend guests with notice.",
        "photo_seed": "seed_sand",
        "prompts": [
            ("quiet_hours", "Late focus blocks midweek; weekends are more social."),
            ("deal_talk", "Let’s align early on overnight guests and chore swaps."),
        ],
    },
    {
        "key": "sara",
        "email": "sara@public.demo",
        "name": "Sara",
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
        "min_rent": 22000,
        "max_rent": 32000,
        "move_in_days": 60,
        "guests_strict": 0,
        "sleep_strict": 1,
        "bio": "Fictional demo profile — early riser, tidy sink, quiet weeknights.",
        "photo_seed": "seed_mist",
        "prompts": [
            ("quiet_hours", "Asleep by 10 most nights — early mornings matter for my schedule."),
            ("chore_style", "A simple weekly checklist keeps shared spaces usable."),
        ],
    },
    {
        "key": "neil",
        "email": "neil@public.demo",
        "name": "Neil",
        "prefer": "Men",
        "gender": "Man",
        "city": "Hyderabad",
        "area": "Gachibowli",
        "company": "Software",
        "hours": "Fully remote",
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
        "bio": "Fictional demo profile — quiet remote setup with a pet; low-guest home.",
        "photo_seed": "seed_pine",
        "prompts": [
            ("guest_notice", "I rarely host — a quiet home helps my pet settle."),
            ("pet_care", "I’ll cover walks and any pet deposit if we share a place."),
        ],
    },
]


def env_public_demo() -> bool:
    return os.environ.get("ROOMIESYNC_PUBLIC_DEMO", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def is_public_demo(app=None) -> bool:
    if app is not None:
        return bool(app.config.get("PUBLIC_DEMO"))
    try:
        return bool(current_app.config.get("PUBLIC_DEMO"))
    except RuntimeError:
        return env_public_demo()


def sandbox_root(app=None) -> Path:
    cfg = (app or current_app).config
    root = Path(cfg.get("PUBLIC_DEMO_ROOT") or (Path(tempfile.gettempdir()) / "roomiesync_public_demo"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def template_db_path(app=None) -> Path:
    return sandbox_root(app) / "_persona_template.sqlite"


def visitor_db_path(visitor_id: str, app=None) -> Path:
    if not VISITOR_ID_RE.match(visitor_id):
        raise ValueError("invalid visitor id")
    return sandbox_root(app) / f"v_{visitor_id}.sqlite"


def cleanup_sandboxes(app=None) -> int:
    """Remove expired visitor DBs; cap total count. Never touches project instance/."""
    root = sandbox_root(app)
    now = time.time()
    removed = 0
    files = sorted(
        (p for p in root.glob("v_*.sqlite") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
    )
    for path in list(files):
        age = now - path.stat().st_mtime
        if age > SANDBOX_TTL_SEC:
            try:
                path.unlink()
                removed += 1
                files.remove(path)
            except OSError:
                pass
    while len(files) > MAX_SANDBOXES:
        oldest = files.pop(0)
        try:
            oldest.unlink()
            removed += 1
        except OSError:
            break
    return removed


def _seed_personas(db: sqlite3.Connection) -> None:
    now = utc_now()
    # Unusable password — public demo never accepts password login.
    pw = generate_password_hash(secrets.token_urlsafe(24))
    for persona in PUBLIC_PERSONAS:
        cur = db.execute(
            "INSERT INTO users (email, password_hash, is_demo, created_at) VALUES (?, ?, 1, ?)",
            (persona["email"], pw, now),
        )
        uid = cur.lastrowid
        move = persona.get("move_date") or future_move_in(int(persona.get("move_in_days", 45)))
        db.execute(
            """
            INSERT INTO profiles (
                user_id, name, gender, prefer, city, area, company, hours, work,
                sleep, guests, clean, cooking, pets, min_rent, max_rent, move_date,
                guests_strict, sleep_strict, bio, onboarding_complete, updated_at,
                photo_seed, photo_filename, budget_inr_confirmed
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, '', 1)
            """,
            (
                uid,
                persona["name"],
                persona["gender"],
                persona["prefer"],
                persona["city"],
                persona["area"],
                persona["company"],
                persona["hours"],
                persona["work"],
                persona["sleep"],
                persona["guests"],
                persona["clean"],
                persona["cooking"],
                persona["pets"],
                persona["min_rent"],
                persona["max_rent"],
                move,
                persona["guests_strict"],
                persona["sleep_strict"],
                persona["bio"],
                now,
                persona.get("photo_seed", "seed_sage"),
            ),
        )
        for order, (key, answer) in enumerate(persona.get("prompts") or []):
            db.execute(
                """
                INSERT INTO prompt_answers
                    (user_id, prompt_key, answer, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (uid, key, answer, order, now, now),
            )
    db.commit()


def ensure_template_db(app) -> Path:
    path = template_db_path(app)
    if path.exists() and path.stat().st_size > 0:
        return path
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.commit()
    run_migrations(conn)
    _seed_personas(conn)
    from flats import seed_fictional_flats

    seed_fictional_flats(conn)
    conn.close()
    return path


def ensure_visitor_id() -> str:
    vid = session.get("public_visitor_id")
    if isinstance(vid, str) and VISITOR_ID_RE.match(vid):
        return vid
    vid = secrets.token_hex(16)
    session["public_visitor_id"] = vid
    return vid


def ensure_visitor_db(app, visitor_id: str) -> Path:
    cleanup_sandboxes(app)
    ensure_template_db(app)
    dest = visitor_db_path(visitor_id, app)
    if not dest.exists():
        # Bound new session starts if disk is saturated after cleanup.
        existing = list(sandbox_root(app).glob("v_*.sqlite"))
        if len(existing) >= MAX_SANDBOXES:
            existing.sort(key=lambda p: p.stat().st_mtime)
            try:
                existing[0].unlink()
            except OSError:
                pass
        shutil.copy2(template_db_path(app), dest)
    else:
        # Touch for TTL tracking.
        try:
            os.utime(dest, None)
        except OSError:
            pass
    return dest


def persona_rows(db) -> list[dict]:
    rows = db.execute(
        """
        SELECT u.id, u.email, p.name, p.city, p.area, p.photo_seed
        FROM users u JOIN profiles p ON p.user_id = u.id
        ORDER BY u.id
        """
    ).fetchall()
    by_email = {p["email"]: p for p in PUBLIC_PERSONAS}
    out = []
    for r in rows:
        meta = by_email.get(r["email"], {})
        out.append(
            {
                "id": r["id"],
                "email": r["email"],
                "name": r["name"],
                "key": meta.get("key", r["email"].split("@")[0]),
                "city": r["city"],
                "area": r["area"],
                "photo_seed": r["photo_seed"],
            }
        )
    return out


def resolve_persona_id(db, key_or_id) -> int | None:
    personas = persona_rows(db)
    raw = str(key_or_id or "").strip()
    for p in personas:
        if raw == p["key"] or raw == str(p["id"]) or raw == p["email"]:
            return p["id"]
    return None


def canned_chat_text(choice_id: str) -> str | None:
    for item in CANNED_CHAT:
        if item["id"] == choice_id:
            return item["text"]
    return None


def sanitize_public_like_note(note) -> str:
    text = (note or "").strip()
    if text in CANNED_LIKE_NOTES:
        return text
    return ""


def public_demo_blocked_message(action: str) -> str:
    return (
        f"{action} is disabled in PUBLIC DEMO. "
        "Switch fictional personas to try likes, matches, and canned chat. "
        "Demo state can reset."
    )
