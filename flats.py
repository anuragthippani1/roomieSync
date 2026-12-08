"""Host flat listings attached to people profiles (not a separate catalogue)."""
from __future__ import annotations

from formatting import format_date_in, format_inr, future_move_in

FURNISHING = ("Unfurnished", "Semi-furnished", "Fully furnished")
ROOMS = ("1 RK", "1 BHK", "2 BHK", "3 BHK", "4+ BHK")
MAX_FLAT_PHOTOS = 4

HOUSING_STATUS = {
    "seeker": "Looking for a flat",
    "host": "I have a flat and need a flatmate",
}

# Single fictional host flat for public demo Arjun (owned, never free-floating).
ARJUN_HOST_FLAT = {
    "title": "Bright 2 BHK near Jubilee Hills checkpost",
    "city": "Hyderabad",
    "area": "Jubilee Hills",
    "rent_inr": 42000,
    "rooms": "2 BHK",
    "furnishing": "Semi-furnished",
    "available_days": 20,
    "summary": "Fictional host flat — airy living room, modular kitchen, covered parking for one car. Area only; no exact address or phone shown.",
    "static_seeds": ["demo-flat.webp", "seed_flat_a.png"],
}

# Optional local demo host flat for casey@ / Kabir.
KABIR_HOST_FLAT = {
    "title": "Shared 2 BHK in Jubilee Hills",
    "city": "Hyderabad",
    "area": "Jubilee Hills",
    "rent_inr": 38000,
    "rooms": "2 BHK",
    "furnishing": "Semi-furnished",
    "available_days": 25,
    "summary": "Demo host flat for Kabir — clear chores, weekend guests with notice. Locality only.",
    "static_seeds": ["seed_flat_a.png"],
}


def validate_flat_form(form) -> tuple[dict, list[str]]:
    errors = []
    data = {}
    title = (form.get("title") or "").strip()
    if not title or len(title) > 120:
        errors.append("Add a short flat title (under 120 characters).")
    else:
        data["title"] = title

    city = (form.get("city") or "").strip() or "Hyderabad"
    if len(city) > 80:
        errors.append("City is too long.")
    else:
        data["city"] = city

    area = (form.get("area") or "").strip()
    if not area or len(area) > 80:
        errors.append("Area / locality is required (not a precise street address).")
    else:
        data["area"] = area

    try:
        rent = int(form.get("rent_inr"))
    except (TypeError, ValueError):
        errors.append("Monthly rent must be a whole rupee amount.")
        rent = None
    if rent is not None:
        if rent < 1000 or rent > 1_000_000:
            errors.append("Monthly rent looks out of range for ₹ / month.")
        else:
            data["rent_inr"] = rent

    rooms = (form.get("rooms") or "").strip()
    if rooms not in ROOMS:
        errors.append("Pick a rooms option.")
    else:
        data["rooms"] = rooms

    furnishing = (form.get("furnishing") or "").strip()
    if furnishing not in FURNISHING:
        errors.append("Pick a furnishing option.")
    else:
        data["furnishing"] = furnishing

    available = (form.get("available_from") or "").strip()
    if not available:
        errors.append("Availability date is required.")
    else:
        try:
            from datetime import date

            data["available_from"] = date.fromisoformat(available).isoformat()
        except ValueError:
            errors.append("Availability must be YYYY-MM-DD.")

    summary = (form.get("summary") or "").strip()
    if len(summary) > 600:
        errors.append("Summary must be under 600 characters.")
    else:
        lowered = summary.lower()
        if any(x in lowered for x in ("+91", "phone", "whatsapp", "call me", "door no", "flat no.")):
            errors.append("Don’t include phone numbers or precise door/flat numbers by default.")
        else:
            data["summary"] = summary

    if (form.get("phone") or form.get("address") or form.get("street") or "").strip():
        errors.append("Precise addresses and phone numbers are not accepted on listings.")

    return data, errors


def flat_card_dict(row, photos, *, public_demo=False):
    seeds = []
    uploads = []
    for p in photos:
        if p.get("filename"):
            uploads.append(p["filename"])
        elif p.get("static_seed"):
            seeds.append(p["static_seed"])
    return {
        "id": row["id"],
        "owner_id": row["owner_id"],
        "title": row["title"],
        "city": row["city"],
        "area": row["area"],
        "rent_inr": row["rent_inr"],
        "rent_label": format_inr(row["rent_inr"]) + "/mo",
        "rooms": row["rooms"],
        "furnishing": row["furnishing"],
        "available_from": row["available_from"],
        "available_label": format_date_in(row["available_from"]),
        "summary": row["summary"],
        "is_fictional": bool(row["is_fictional"]),
        "active": bool(row["active"]),
        "photo_seeds": seeds,
        "photo_files": uploads,
        "fictional_label": "Fictional listing" if row["is_fictional"] or public_demo else "",
    }


def _ensure_owned_flat(db, owner_id: int, spec: dict, *, fictional: bool) -> int:
    from db import utc_now

    now = utc_now()
    row = db.execute(
        """
        SELECT id FROM flats
        WHERE owner_id = ? AND is_fictional = ?
        ORDER BY id DESC LIMIT 1
        """,
        (owner_id, 1 if fictional else 0),
    ).fetchone()
    if row:
        flat_id = row["id"]
        db.execute(
            """
            UPDATE flats SET
                title = ?, city = ?, area = ?, rent_inr = ?, rooms = ?, furnishing = ?,
                available_from = ?, summary = ?, active = 1, updated_at = ?
            WHERE id = ?
            """,
            (
                spec["title"],
                spec["city"],
                spec["area"],
                spec["rent_inr"],
                spec["rooms"],
                spec["furnishing"],
                future_move_in(spec["available_days"]),
                spec["summary"],
                now,
                flat_id,
            ),
        )
        # Ensure photos exist (preserve any uploads already on the flat).
        count = db.execute(
            "SELECT COUNT(*) AS c FROM flat_photos WHERE flat_id = ?", (flat_id,)
        ).fetchone()["c"]
        if count == 0:
            for order, seed in enumerate(spec.get("static_seeds") or []):
                db.execute(
                    """
                    INSERT INTO flat_photos (flat_id, filename, static_seed, sort_order, created_at)
                    VALUES (?, '', ?, ?, ?)
                    """,
                    (flat_id, seed, order, now),
                )
        return flat_id

    cur = db.execute(
        """
        INSERT INTO flats (
            owner_id, title, city, area, rent_inr, rooms, furnishing,
            available_from, summary, is_fictional, active, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (
            owner_id,
            spec["title"],
            spec["city"],
            spec["area"],
            spec["rent_inr"],
            spec["rooms"],
            spec["furnishing"],
            future_move_in(spec["available_days"]),
            spec["summary"],
            1 if fictional else 0,
            now,
            now,
        ),
    )
    flat_id = cur.lastrowid
    for order, seed in enumerate(spec.get("static_seeds") or []):
        db.execute(
            """
            INSERT INTO flat_photos (flat_id, filename, static_seed, sort_order, created_at)
            VALUES (?, '', ?, ?, ?)
            """,
            (flat_id, seed, order, now),
        )
    return flat_id


def seed_fictional_flats(db):
    """
    Attach host flats to known demo personas. Deactivate unowned free-floating listings.
    Never deletes uploaded photo files.
    """
    # Hide legacy catalogue-style rows with no owner.
    db.execute(
        "UPDATE flats SET active = 0, updated_at = updated_at WHERE owner_id IS NULL AND active = 1"
    )

    arjun = db.execute(
        "SELECT id FROM users WHERE email = ?", ("arjun@public.demo",)
    ).fetchone()
    if arjun:
        db.execute(
            "UPDATE profiles SET housing_status = 'host' WHERE user_id = ?",
            (arjun["id"],),
        )
        _ensure_owned_flat(db, arjun["id"], ARJUN_HOST_FLAT, fictional=True)

    meera = db.execute(
        "SELECT id FROM users WHERE email = ?", ("meera@public.demo",)
    ).fetchone()
    if meera:
        db.execute(
            "UPDATE profiles SET housing_status = 'seeker' WHERE user_id = ?",
            (meera["id"],),
        )

    kabir = db.execute(
        "SELECT id FROM users WHERE email = ? AND is_demo = 1", ("casey@demo.local",)
    ).fetchone()
    if kabir:
        db.execute(
            "UPDATE profiles SET housing_status = 'host' WHERE user_id = ?",
            (kabir["id"],),
        )
        _ensure_owned_flat(db, kabir["id"], KABIR_HOST_FLAT, fictional=False)

    for email in ("sara@public.demo", "neil@public.demo", "alex@demo.local", "jordan@demo.local", "sam@demo.local", "riley@demo.local"):
        row = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if row:
            db.execute(
                "UPDATE profiles SET housing_status = 'seeker' WHERE user_id = ?",
                (row["id"],),
            )

    db.commit()
    return 1
