"""Flat listings: fictional Hyderabad examples + validation for local user listings."""
from __future__ import annotations

from formatting import format_date_in, format_inr, future_move_in

FURNISHING = ("Unfurnished", "Semi-furnished", "Fully furnished")
ROOMS = ("1 RK", "1 BHK", "2 BHK", "3 BHK", "4+ BHK")
MAX_FLAT_PHOTOS = 4

# Explicitly fictional browse examples (IDs assigned at seed time).
FICTIONAL_FLATS = [
    {
        "key": "jubilee_2bhk",
        "title": "Bright 2 BHK near Jubilee Hills checkpost",
        "city": "Hyderabad",
        "area": "Jubilee Hills",
        "rent_inr": 42000,
        "rooms": "2 BHK",
        "furnishing": "Semi-furnished",
        "available_days": 20,
        "summary": "Fictional listing — airy living room, modular kitchen, covered parking for one car. Area only; no exact address or phone shown.",
        "static_seeds": ["demo-flat.webp", "seed_flat_a.png"],
    },
    {
        "key": "gachibowli_1bhk",
        "title": "Compact 1 BHK for a quiet WFH setup",
        "city": "Hyderabad",
        "area": "Gachibowli",
        "rent_inr": 28000,
        "rooms": "1 BHK",
        "furnishing": "Fully furnished",
        "available_days": 35,
        "summary": "Fictional listing — desk nook, fast society Wi‑Fi note, balcony. Neighbourhood-level location only.",
        "static_seeds": ["seed_flat_b.png"],
    },
    {
        "key": "banjara_3bhk",
        "title": "Spacious 3 BHK with shared terrace access",
        "city": "Hyderabad",
        "area": "Banjara Hills",
        "rent_inr": 65000,
        "rooms": "3 BHK",
        "furnishing": "Unfurnished",
        "available_days": 50,
        "summary": "Fictional listing — three bedrooms, utility area, morning light. No door number or contact number published.",
        "static_seeds": ["seed_flat_c.png"],
    },
]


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
        # Soft reject obvious phone / door-level leakage in free text.
        lowered = summary.lower()
        if any(x in lowered for x in ("+91", "phone", "whatsapp", "call me", "door no", "flat no.")):
            errors.append("Don’t include phone numbers or precise door/flat numbers by default.")
        else:
            data["summary"] = summary

    # Explicitly reject precise address / phone fields if clients send them.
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
        "photo_seeds": seeds,
        "photo_files": uploads,
        "fictional_label": "Fictional listing" if row["is_fictional"] or public_demo else "",
    }


def seed_fictional_flats(db):
    """Insert fictional flats once per database. Idempotent by title+area key."""
    from db import utc_now

    existing = db.execute(
        "SELECT COUNT(*) AS c FROM flats WHERE is_fictional = 1"
    ).fetchone()["c"]
    if existing:
        return 0
    now = utc_now()
    inserted = 0
    for item in FICTIONAL_FLATS:
        cur = db.execute(
            """
            INSERT INTO flats (
                owner_id, title, city, area, rent_inr, rooms, furnishing,
                available_from, summary, is_fictional, active, created_at, updated_at
            ) VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
            """,
            (
                item["title"],
                item["city"],
                item["area"],
                item["rent_inr"],
                item["rooms"],
                item["furnishing"],
                future_move_in(item["available_days"]),
                item["summary"],
                now,
                now,
            ),
        )
        flat_id = cur.lastrowid
        for order, seed in enumerate(item["static_seeds"]):
            db.execute(
                """
                INSERT INTO flat_photos (flat_id, filename, static_seed, sort_order, created_at)
                VALUES (?, '', ?, ?, ?)
                """,
                (flat_id, seed, order, now),
            )
        inserted += 1
    db.commit()
    return inserted
