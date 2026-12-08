"""Block, unmatch, and report helpers with server-side enforcement."""
from db import utc_now


def pair_key(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def is_blocked(db, a: int, b: int) -> bool:
    row = db.execute(
        """
        SELECT 1 FROM blocks
        WHERE (blocker_id = ? AND blocked_id = ?)
           OR (blocker_id = ? AND blocked_id = ?)
        LIMIT 1
        """,
        (a, b, b, a),
    ).fetchone()
    return bool(row)


def blocked_ids(db, user_id: int) -> set[int]:
    rows = db.execute(
        """
        SELECT blocked_id AS uid FROM blocks WHERE blocker_id = ?
        UNION
        SELECT blocker_id AS uid FROM blocks WHERE blocked_id = ?
        """,
        (user_id, user_id),
    ).fetchall()
    return {r["uid"] for r in rows}


def passed_ids(db, user_id: int) -> set[int]:
    rows = db.execute(
        "SELECT passed_id AS uid FROM passes WHERE passer_id = ?",
        (user_id,),
    ).fetchall()
    return {r["uid"] for r in rows}


def chat_allowed(db, a: int, b: int) -> bool:
    """Mutual like required; blocks and unmatch (which deletes likes) revoke access."""
    if is_blocked(db, a, b):
        return False
    forward = db.execute(
        "SELECT 1 FROM likes WHERE liker_id = ? AND liked_id = ? LIMIT 1",
        (a, b),
    ).fetchone()
    backward = db.execute(
        "SELECT 1 FROM likes WHERE liker_id = ? AND liked_id = ? LIMIT 1",
        (b, a),
    ).fetchone()
    return bool(forward and backward)


def unmatch_users(db, actor_id: int, other_id: int) -> None:
    """Remove likes both ways, record unmatched, revoke chat history access by deleting messages."""
    low, high = pair_key(actor_id, other_id)
    now = utc_now()
    db.execute(
        "DELETE FROM likes WHERE (liker_id = ? AND liked_id = ?) OR (liker_id = ? AND liked_id = ?)",
        (actor_id, other_id, other_id, actor_id),
    )
    db.execute(
        "DELETE FROM messages WHERE (sender_id = ? AND recipient_id = ?) OR (sender_id = ? AND recipient_id = ?)",
        (actor_id, other_id, other_id, actor_id),
    )
    db.execute(
        "INSERT INTO unmatched (user_a, user_b, by_user, created_at) VALUES (?, ?, ?, ?)",
        (low, high, actor_id, now),
    )


def block_user(db, blocker_id: int, blocked_id: int) -> None:
    now = utc_now()
    db.execute(
        """
        INSERT INTO blocks (blocker_id, blocked_id, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(blocker_id, blocked_id) DO NOTHING
        """,
        (blocker_id, blocked_id, now),
    )
    # Unmatch + remove passes/likes involving the pair
    unmatch_users(db, blocker_id, blocked_id)
    db.execute(
        "DELETE FROM passes WHERE (passer_id = ? AND passed_id = ?) OR (passer_id = ? AND passed_id = ?)",
        (blocker_id, blocked_id, blocked_id, blocker_id),
    )


def create_report(db, reporter_id: int, reported_id: int, reason: str, details: str) -> None:
    db.execute(
        """
        INSERT INTO reports (reporter_id, reported_id, reason, details, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (reporter_id, reported_id, reason, details, utc_now()),
    )


REPORT_REASONS = (
    "Harassment or unsafe messages",
    "Fake or misleading profile",
    "Spam or solicitation",
    "Other safety concern",
)
