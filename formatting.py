"""India-facing display helpers (en-IN). Integer paise-free INR only — no conversion."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def indian_digit_group(n: int) -> str:
    """Group as 12,34,567 (last 3, then pairs)."""
    sign = "-" if n < 0 else ""
    s = str(abs(int(n)))
    if len(s) <= 3:
        return sign + s
    head, tail = s[:-3], s[-3:]
    parts = []
    while head:
        parts.append(head[-2:])
        head = head[:-2]
    return sign + ",".join(reversed(parts)) + "," + tail


def format_inr(amount) -> str:
    """Format an integer rupee amount: ₹18,000"""
    try:
        n = int(amount)
    except (TypeError, ValueError):
        return "₹—"
    return f"₹{indian_digit_group(n)}"


def format_inr_range(lo, hi, *, per_month: bool = True) -> str:
    """₹18,000–₹28,000/mo"""
    text = f"{format_inr(lo)}–{format_inr(hi)}"
    if per_month:
        text += "/mo"
    return text


def format_date_in(value) -> str:
    """Display date familiar in India: 01 May 2026 (from ISO date or datetime)."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        text = str(value).strip()
        try:
            if "T" in text:
                d = datetime.fromisoformat(text.replace("Z", "+00:00")).date()
            else:
                d = date.fromisoformat(text[:10])
        except ValueError:
            return str(value)
    return d.strftime("%d %b %Y")


def format_ist_datetime(value) -> str:
    """Render stored UTC (or naive) timestamps in IST."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return str(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone(IST)
    return local.strftime("%d %b %Y, %I:%M %p IST")


def future_move_in(days_ahead: int) -> str:
    """ISO move-in date relative to today (UTC date), for demo seeds."""
    return (date.today() + timedelta(days=days_ahead)).isoformat()


def looks_like_legacy_usd_budget(min_rent: int, max_rent: int) -> bool:
    """Heuristic only for prompting — never auto-convert stored integers."""
    try:
        lo, hi = int(min_rent), int(max_rent)
    except (TypeError, ValueError):
        return False
    if hi <= 0:
        return False
    # Typical flatshare USD monthly bands vs Hyderabad INR room rents.
    return hi < 10_000
