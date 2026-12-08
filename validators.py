"""Input validation for auth and profiles. Never invent gender/identity."""
import re
from datetime import date

from flats import HOUSING_STATUS
from matching import CHOICES, FIELDS

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
LIKEABLE_FIELDS = ("sleep", "guests", "clean", "work", "pets", "cooking", "bio", "hours", "company")
HOUSING_STATUSES = tuple(HOUSING_STATUS.keys())


def normalize_email(email):
    return (email or "").strip().lower()


def validate_email(email):
    email = normalize_email(email)
    if not email or len(email) > 120 or not EMAIL_RE.match(email):
        return None, "Enter a valid email address."
    return email, None


def validate_password(password):
    if not isinstance(password, str) or len(password) < 8:
        return "Password must be at least 8 characters."
    if len(password) > 128:
        return "Password is too long."
    return None


def _clean_text(value, max_len, field_label):
    text = (value or "").strip()
    if len(text) > max_len:
        return None, f"{field_label} must be under {max_len} characters."
    return text, None


def validate_profile(form, partial=False):
    """Validate structured profile fields. Gender is optional and never inferred."""
    errors = []
    data = {}

    name, err = _clean_text(form.get("name"), 60, "Name")
    if err:
        errors.append(err)
    elif not name and not partial:
        errors.append("Name is required.")
    else:
        data["name"] = name

    for key in ("gender", "prefer", "sleep", "guests", "clean", "pets", "work", "cooking"):
        raw = (form.get(key) or "").strip()
        if not raw and partial:
            continue
        if raw not in CHOICES[key]:
            errors.append(f"Invalid choice for {key}.")
        else:
            data[key] = raw

    city, err = _clean_text(form.get("city"), 80, "City")
    if err:
        errors.append(err)
    elif not city and not partial:
        errors.append("City is required.")
    else:
        data["city"] = city

    for key, label, maxlen in (
        ("area", "Area", 80),
        ("company", "Workplace or industry", 100),
        ("hours", "Work schedule / hours", 120),
        ("bio", "Bio", 500),
    ):
        value, err = _clean_text(form.get(key), maxlen, label)
        if err:
            errors.append(err)
        else:
            data[key] = value

    for key in ("min_rent", "max_rent"):
        raw = form.get(key)
        if (raw is None or str(raw).strip() == "") and partial:
            continue
        try:
            amount = int(raw)
        except (TypeError, ValueError):
            errors.append(f"{key.replace('_', ' ').title()} must be a whole number.")
            continue
        if amount < 0 or amount > 1_000_000:
            errors.append(f"{key.replace('_', ' ').title()} looks out of range for ₹ / month.")
        else:
            data[key] = amount

    if "min_rent" in data and "max_rent" in data and data["min_rent"] > data["max_rent"]:
        errors.append("Minimum rent cannot exceed maximum rent.")

    move_raw = (form.get("move_date") or "").strip()
    if move_raw:
        try:
            move = date.fromisoformat(move_raw)
            if move.year < 2020 or move.year > 2100:
                errors.append("Move-in date looks invalid.")
            else:
                data["move_date"] = move.isoformat()
        except ValueError:
            errors.append("Move-in date must be YYYY-MM-DD.")
    elif not partial:
        errors.append("Move-in date is required.")

    data["guests_strict"] = 1 if str(form.get("guests_strict", "")).lower() in ("1", "true", "on", "yes") else 0
    data["sleep_strict"] = 1 if str(form.get("sleep_strict", "")).lower() in ("1", "true", "on", "yes") else 0

    housing = (form.get("housing_status") or "").strip()
    if not housing and partial:
        pass
    elif housing not in HOUSING_STATUSES:
        errors.append("Choose whether you are looking for a flat or have a flat and need a flatmate.")
    else:
        data["housing_status"] = housing

    return data, errors


def profile_ready(profile):
    if not profile:
        return False
    required = ("name", "city", "move_date", "gender", "prefer", "sleep", "guests", "clean", "pets", "work", "cooking")
    if any(not str(profile.get(k, "")).strip() for k in required):
        return False
    if profile.get("housing_status") not in HOUSING_STATUSES:
        return False
    try:
        min_r = int(profile["min_rent"])
        max_r = int(profile["max_rent"])
    except (KeyError, TypeError, ValueError):
        return False
    return 0 <= min_r <= max_r <= 1_000_000 and bool(profile.get("onboarding_complete"))


def validate_like(field, note, prompt_answer_id=None):
    """Return (field_key, note, prompt_answer_id, error). Prompt likes use field prompt:<id>."""
    field = (field or "").strip()
    note, err = _clean_text(note, 280, "Note")
    if err:
        return None, None, None, err
    pid = 0
    if field == "prompt" or field.startswith("prompt:"):
        try:
            if field.startswith("prompt:"):
                pid = int(field.split(":", 1)[1])
            else:
                pid = int(prompt_answer_id)
        except (TypeError, ValueError):
            return None, None, None, "Pick a specific prompt answer to like."
        if pid <= 0:
            return None, None, None, "Pick a specific prompt answer to like."
        return f"prompt:{pid}", note, pid, None
    if field not in LIKEABLE_FIELDS:
        return None, None, None, "You can only like a specific profile answer."
    return field, note, 0, None


def validate_message(body):
    body, err = _clean_text(body, 1000, "Message")
    if err:
        return None, err
    if not body:
        return None, "Message cannot be empty."
    return body, None


def matching_dict(profile):
    """Shape used by matching.compatible / compare."""
    return {k: profile[k] for k in FIELDS if k in profile}
