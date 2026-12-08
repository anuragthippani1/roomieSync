"""Non-destructive SQLite migrations. Never drops user/profile data."""
from db import utc_now

SCHEMA_VERSION = 5

MIGRATIONS = {}


def _columns(db, table):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_column(db, table, column_def):
    name = column_def.split()[0]
    if name not in _columns(db, table):
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column_def}")


def migrate_to_v2(db):
    """Add V2 tables/columns used by prompts, safety, and photos."""
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER NOT NULL,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS prompt_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            prompt_key TEXT NOT NULL,
            answer TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (user_id, prompt_key)
        );

        CREATE TABLE IF NOT EXISTS passes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            passer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            passed_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            UNIQUE (passer_id, passed_id),
            CHECK (passer_id != passed_id)
        );

        CREATE TABLE IF NOT EXISTS blocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            blocker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            blocked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            UNIQUE (blocker_id, blocked_id),
            CHECK (blocker_id != blocked_id)
        );

        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reported_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reason TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            CHECK (reporter_id != reported_id)
        );

        CREATE TABLE IF NOT EXISTS unmatched (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_a INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            user_b INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            by_user INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            CHECK (user_a < user_b)
        );

        CREATE INDEX IF NOT EXISTS idx_prompt_user ON prompt_answers(user_id);
        CREATE INDEX IF NOT EXISTS idx_passes_passer ON passes(passer_id);
        CREATE INDEX IF NOT EXISTS idx_blocks_blocker ON blocks(blocker_id);
        CREATE INDEX IF NOT EXISTS idx_blocks_blocked ON blocks(blocked_id);
        CREATE INDEX IF NOT EXISTS idx_unmatched_pair ON unmatched(user_a, user_b);
        """
    )

    _add_column(db, "profiles", "photo_filename TEXT NOT NULL DEFAULT ''")
    _add_column(db, "profiles", "photo_seed TEXT NOT NULL DEFAULT ''")

    # Legacy DBs may lack interaction tables; create them safely.
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS likes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            liker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            liked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            field TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (liker_id, liked_id, field),
            CHECK (liker_id != liked_id)
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            CHECK (sender_id != recipient_id)
        );
        """
    )
    _add_column(db, "likes", "prompt_answer_id INTEGER NOT NULL DEFAULT 0")

    try:
        db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_likes_prompt_unique
            ON likes(liker_id, liked_id, field, prompt_answer_id)
            """
        )
    except Exception:
        pass


def current_version(db):
    row = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if not row:
        return 0
    ver = db.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return int(ver["v"] or 0)


def migrate_to_v3(db):
    """INR confirmation flag — never auto-converts stored rent integers."""
    _add_column(db, "profiles", "budget_inr_confirmed INTEGER NOT NULL DEFAULT 0")
    # Demo / fictional accounts are INR by definition once localized seeds run.
    db.execute(
        """
        UPDATE profiles SET budget_inr_confirmed = 1
        WHERE user_id IN (SELECT id FROM users WHERE is_demo = 1)
        """
    )
    # Non-demo rows keep budget_inr_confirmed=0 until the user re-enters ₹ amounts.


def migrate_to_v4(db):
    """Flat listings + photos (local user listings and fictional browse examples)."""
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS flats (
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

        CREATE TABLE IF NOT EXISTS flat_photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            flat_id INTEGER NOT NULL REFERENCES flats(id) ON DELETE CASCADE,
            filename TEXT NOT NULL DEFAULT '',
            static_seed TEXT NOT NULL DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_flats_owner ON flats(owner_id);
        CREATE INDEX IF NOT EXISTS idx_flats_active ON flats(active, is_fictional);
        CREATE INDEX IF NOT EXISTS idx_flat_photos_flat ON flat_photos(flat_id);
        """
    )


def run_migrations(db, *, seed_fictional=True):
    """Apply pending migrations in order. Safe to call repeatedly."""
    # Ensure base tables exist before migrating (init_db handles CREATE IF NOT EXISTS).
    ver = current_version(db)
    if ver < 2:
        migrate_to_v2(db)
        db.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (2, utc_now()),
        )
        db.commit()
        ver = current_version(db)
    if ver < 3:
        # v2 may be missing on brand-new DBs that jumped via migrate_to_v2 above.
        if "schema_version" not in {
            r["name"] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }:
            migrate_to_v2(db)
        migrate_to_v3(db)
        db.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (3, utc_now()),
        )
        db.commit()
        ver = current_version(db)
    if ver < 4:
        migrate_to_v4(db)
        db.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (4, utc_now()),
        )
        db.commit()
        ver = current_version(db)
    if ver < 5:
        migrate_to_v5(db, seed_fictional=seed_fictional)
        db.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (5, utc_now()),
        )
        db.commit()
    return current_version(db)


def migrate_to_v5(db, *, seed_fictional=True):
    """Seeker/host housing_status; deactivate unowned catalogue flats without deleting uploads."""
    _add_column(db, "profiles", "housing_status TEXT NOT NULL DEFAULT 'seeker'")
    # Existing users with an active owned listing → host; everyone else stays seeker.
    db.execute(
        """
        UPDATE profiles SET housing_status = 'host'
        WHERE user_id IN (
            SELECT DISTINCT owner_id FROM flats
            WHERE owner_id IS NOT NULL AND active = 1
        )
        """
    )
    db.execute(
        """
        UPDATE profiles SET housing_status = 'seeker'
        WHERE housing_status NOT IN ('seeker', 'host')
        """
    )
    # Soft-retire free-floating catalogue rows (no owner). Keep rows/photos for safety.
    db.execute(
        """
        UPDATE flats SET active = 0
        WHERE owner_id IS NULL AND active = 1
        """
    )
    # Align known demo personas only in environments that use them.
    if not seed_fictional:
        return
    try:
        from flats import seed_fictional_flats

        seed_fictional_flats(db)
    except Exception:
        db.commit()
