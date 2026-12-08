"""RoomieSync V2 — local roommate matching with Hinge-inspired interaction patterns."""
import os
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import secrets

import agents
import beta_accounts
from beta_safety import register_beta_safety
import matching
import public_demo
from config import Config
from db import close_db, get_db, init_db, row_to_profile, utc_now
from formatting import (
    format_date_in,
    format_inr,
    format_inr_range,
    format_ist_datetime,
    looks_like_legacy_usd_budget,
)
from flats import (
    FURNISHING,
    HOUSING_STATUS,
    MAX_FLAT_PHOTOS,
    ROOMS,
    flat_card_dict,
    seed_fictional_flats,
    validate_flat_form,
)
from media import (
    delete_flat_photo_file,
    delete_photo_file,
    ensure_seed_illustrations,
    flat_uploads_dir,
    pillow_available,
    normalize_beta_photo,
    process_and_store_flat_photo,
    process_and_store_photo,
)
from prompts import PROMPT_CATALOG, parse_prompt_answers, prompt_title
from safety import (
    REPORT_REASONS,
    block_user,
    blocked_ids,
    chat_allowed,
    create_report,
    is_blocked,
    passed_ids,
    unmatch_users,
)
from security import csrf_protect, ensure_csrf_token, inject_csrf
from seed import seed_demo_users
from validators import (
    LIKEABLE_FIELDS,
    matching_dict,
    normalize_email,
    profile_ready,
    validate_email,
    validate_like,
    validate_message,
    validate_password,
    validate_profile,
)


# Only known neighborhood names enter shareable links, never free-form addresses.
BETA_AREAS = {
    name.casefold(): name for name in (
        "Madhapur", "Gachibowli", "Kondapur", "HITEC City", "Jubilee Hills",
        "Kukatpally", "Manikonda", "Financial District", "Nanakramguda",
    )
}


def invite_area(value):
    return BETA_AREAS.get((value or "").strip().casefold())


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
        # Tests may inject SECRET_KEY; avoid rewriting the shared secret file.

    hosted_beta = bool(app.config.get("HOSTED_BETA"))
    public_mode = not hosted_beta and (
        bool(app.config.get("PUBLIC_DEMO")) or public_demo.env_public_demo()
    )
    if hosted_beta:
        app.config["PUBLIC_DEMO"] = False
        if not (app.config.get("TESTING") or (
            app.config.get("TURSO_DATABASE_URL") and app.config.get("TURSO_AUTH_TOKEN")
        )):
            raise RuntimeError("Hosted beta requires durable storage.")
    if public_mode:
        app.config["PUBLIC_DEMO"] = True
        # Ephemeral secret for hosted demo — never written to disk.
        if not (test_config and test_config.get("SECRET_KEY")):
            app.config["SECRET_KEY"] = secrets.token_urlsafe(48)
        if not app.config.get("PUBLIC_DEMO_ROOT"):
            import tempfile

            root = Path(tempfile.gettempdir()) / "roomiesync_public_demo"
            root.mkdir(parents=True, exist_ok=True)
            app.config["PUBLIC_DEMO_ROOT"] = str(root)
        # Ignore any local/env DB path in public mode.
        app.config["DATABASE"] = str(Path(app.config["PUBLIC_DEMO_ROOT"]) / "_unused_placeholder.sqlite")
        app.config["INSTANCE_PATH"] = app.config["PUBLIC_DEMO_ROOT"]
        app.config["UPLOAD_FOLDER"] = str(Path(app.config["PUBLIC_DEMO_ROOT"]) / "uploads_disabled")

    app.teardown_appcontext(close_db)

    app.jinja_env.filters["inr"] = format_inr
    app.jinja_env.filters["inr_range"] = (
        lambda lo_hi, per_month=True: format_inr_range(lo_hi[0], lo_hi[1], per_month=per_month)
        if isinstance(lo_hi, (list, tuple)) and len(lo_hi) >= 2
        else format_inr(lo_hi)
    )
    app.jinja_env.filters["date_in"] = format_date_in
    app.jinja_env.filters["ist"] = format_ist_datetime
    app.jinja_env.globals["format_inr"] = format_inr
    app.jinja_env.globals["format_inr_range"] = format_inr_range

    static_dir = Path(app.root_path) / "static"
    ensure_seed_illustrations(static_dir)

    with app.app_context():
        if app.config.get("PUBLIC_DEMO"):
            public_demo.ensure_template_db(app)
            public_demo.cleanup_sandboxes(app)
        else:
            init_db(app)
            if not hosted_beta:
                if not app.config.get("TESTING"):
                    seed_demo_users(get_db())
                seed_fictional_flats(get_db())

    def prepare_public_demo_request():
        """Attach per-visitor sandbox DB; never opens project instance SQLite."""
        g.database_path = None
        g.public_personas = []
        if not app.config.get("PUBLIC_DEMO"):
            return None
        if request.endpoint in ("static", "healthz"):
            return None
        visitor_id = public_demo.ensure_visitor_id()
        db_path = public_demo.ensure_visitor_db(app, visitor_id)
        g.database_path = str(db_path)
        g.public_visitor_id = visitor_id

    def load_user():
        g.user = None
        g.profile = None
        ensure_csrf_token()
        if app.config.get("PUBLIC_DEMO") and not getattr(g, "database_path", None):
            return
        uid = session.get("user_id")
        if not uid:
            return
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if not user:
            session.pop("user_id", None)
            return
        if hosted_beta and not beta_accounts.session_is_current(db, uid):
            session.clear()
            ensure_csrf_token()
            return
        g.user = dict(user)
        profile = db.execute(
            "SELECT p.*, u.is_demo FROM profiles p JOIN users u ON u.id = p.user_id WHERE p.user_id = ?",
            (uid,),
        ).fetchone()
        g.profile = row_to_profile(profile)
        if app.config.get("PUBLIC_DEMO"):
            g.public_personas = public_demo.persona_rows(db)

    def guard_public_demo_mutations():
        if not app.config.get("PUBLIC_DEMO"):
            return None
        endpoint = request.endpoint or ""
        # Block real-account and free-text / upload surfaces in PUBLIC DEMO.
        blocked = {
            "signup",
            "login",
            "onboarding",
            "propose_habits",
            "media_photo",
            "media_flat_photo",
        }
        if endpoint in blocked:
            if wants_json_request():
                return jsonify({"error": public_demo.public_demo_blocked_message(endpoint)}), 403
            flash(public_demo.public_demo_blocked_message("That action"), "info")
            return redirect(url_for("public_demo_home"))
        authed = bool(session.get("user_id"))
        if endpoint == "profile_edit" and request.method == "POST":
            flash(public_demo.public_demo_blocked_message("Profile editing"), "info")
            return redirect(url_for("discover") if authed else url_for("public_demo_home"))
        if endpoint == "report" and request.method == "POST":
            flash(public_demo.public_demo_blocked_message("Free-text reports"), "info")
            return redirect(url_for("discover") if authed else url_for("public_demo_home"))
        if endpoint == "my_flat" and request.method == "POST":
            flash(
                public_demo.public_demo_blocked_message(
                    "Real flat listings and photo uploads"
                ),
                "info",
            )
            return redirect(url_for("discover") if authed else url_for("public_demo_home"))
        return None

    def wants_json_request():
        return (
            request.accept_mimetypes.best == "application/json"
            or request.headers.get("X-Requested-With") == "XMLHttpRequest"
            or request.is_json
        )

    @app.before_request
    def _before():
        if hosted_beta and (
            request.endpoint in ("public_demo_home", "public_demo_switch_persona", "demo_info")
            or (request.endpoint == "static" and
                (request.view_args or {}).get("filename", "").startswith("illustrations/demo-"))
        ):
            abort(404)
        prepare_public_demo_request()
        blocked = guard_public_demo_mutations()
        if blocked is not None:
            return blocked
        load_user()

    if hosted_beta:
        from collections import deque
        from threading import Lock
        from time import monotonic

        auth_attempts = {"login": deque(), "signup": deque(), "beta_accounts.forgot": deque()}
        auth_lock = Lock()

        @app.before_request
        def throttle_beta_auth():
            if request.method != "POST" or request.endpoint not in auth_attempts:
                return None
            now = monotonic()
            limit = 30 if request.endpoint == "login" else 12
            with auth_lock:
                attempts = auth_attempts[request.endpoint]
                while attempts and attempts[0] <= now - 60:
                    attempts.popleft()
                if len(attempts) >= limit:
                    return "Too many attempts. Try again in a minute.", 429, {"Retry-After": "60"}
                attempts.append(now)

        @app.after_request
        def set_beta_headers(response):
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers.setdefault("Referrer-Policy", "same-origin")
            if request.endpoint != "static":
                response.headers["Cache-Control"] = "private, no-store"
            return response

    app.context_processor(inject_csrf)

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if app.config.get("PUBLIC_DEMO"):
                    flash("Choose a fictional persona to continue the PUBLIC DEMO.", "info")
                    return redirect(url_for("public_demo_home"))
                flash("Please sign in to continue.", "info")
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)

        return wrapped

    def onboarding_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if app.config.get("PUBLIC_DEMO"):
                    return redirect(url_for("public_demo_home"))
                return redirect(url_for("login"))
            if not profile_ready(g.profile):
                if app.config.get("PUBLIC_DEMO"):
                    flash("PUBLIC DEMO personas are pre-filled. Pick another persona.", "info")
                    return redirect(url_for("public_demo_home"))
                flash("Finish your profile before browsing matches.", "info")
                return redirect(url_for("onboarding"))
            if (
                not app.config.get("PUBLIC_DEMO")
                and g.profile
                and not g.profile.get("budget_inr_confirmed")
                and request.endpoint not in ("profile_edit", "onboarding", "logout")
            ):
                flash(
                    "Confirm your rent in ₹ per month before INR matching. "
                    "Stored numbers were not converted automatically.",
                    "info",
                )
                return redirect(url_for("profile_edit"))
            return view(*args, **kwargs)

        return wrapped

    wants_json = wants_json_request

    def mutual_like(db, a, b):
        return chat_allowed(db, a, b)

    def fetch_prompts(db, user_id):
        rows = db.execute(
            """
            SELECT id, prompt_key, answer, sort_order
            FROM prompt_answers WHERE user_id = ?
            ORDER BY sort_order, id
            """,
            (user_id,),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "prompt_key": r["prompt_key"],
                "title": prompt_title(r["prompt_key"]),
                "answer": r["answer"],
            }
            for r in rows
        ]

    def save_prompts(db, user_id, answers):
        db.execute("DELETE FROM prompt_answers WHERE user_id = ?", (user_id,))
        now = utc_now()
        for item in answers:
            db.execute(
                """
                INSERT INTO prompt_answers
                    (user_id, prompt_key, answer, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    item["prompt_key"],
                    item["answer"],
                    item["sort_order"],
                    now,
                    now,
                ),
            )

    def fetch_profile(db, user_id, viewer_id=None):
        if viewer_id is not None and is_blocked(db, viewer_id, user_id):
            return None
        row = db.execute(
            """
            SELECT p.*, u.email, u.is_demo
            FROM profiles p JOIN users u ON u.id = p.user_id
            WHERE p.user_id = ? AND p.onboarding_complete = 1
            """,
            (user_id,),
        ).fetchone()
        return row_to_profile(row)

    def can_view_media(db, viewer_id, owner_id):
        if viewer_id == owner_id:
            return True
        if is_blocked(db, viewer_id, owner_id):
            return False
        other = fetch_profile(db, owner_id, viewer_id)
        if not other:
            return False
        # Visible if compatible for discover, or any like either way, or chat-allowed.
        me = matching_dict(g.profile) if g.profile and g.user and g.user["id"] == viewer_id else None
        if me and matching.compatible(me, matching_dict(other)):
            return True
        like = db.execute(
            """
            SELECT 1 FROM likes
            WHERE (liker_id = ? AND liked_id = ?) OR (liker_id = ? AND liked_id = ?)
            LIMIT 1
            """,
            (viewer_id, owner_id, owner_id, viewer_id),
        ).fetchone()
        return bool(like)

    def photo_url_for(profile):
        if not profile:
            return None
        if profile.get("photo_filename") and not app.config.get("PUBLIC_DEMO"):
            return url_for("media_photo", user_id=profile["user_id"])
        # PUBLIC DEMO: optional fictional Arjun portrait (never a real upload).
        if app.config.get("PUBLIC_DEMO"):
            email = (profile.get("email") or "").lower()
            if email == "arjun@public.demo" or profile.get("name") == "Arjun":
                arjun = Path(app.root_path) / "static" / "illustrations" / "demo-arjun.webp"
                if arjun.is_file():
                    return url_for("static", filename="illustrations/demo-arjun.webp")
        seed = (profile.get("photo_seed") or "").strip()
        if seed and ".." not in seed and "/" not in seed:
            webp = Path(app.root_path) / "static" / "illustrations" / f"{seed}.webp"
            png = Path(app.root_path) / "static" / "illustrations" / f"{seed}.png"
            if webp.is_file():
                return url_for("static", filename=f"illustrations/{seed}.webp")
            if png.is_file():
                return url_for("static", filename=f"illustrations/{seed}.png")
        return url_for("static", filename="illustrations/seed_sage.png")

    def flat_photo_urls(flat_id, photos, owner_id=None):
        urls = []
        static_root = Path(app.root_path) / "static" / "illustrations"
        for p in photos:
            filename = (p.get("filename") or "").strip()
            seed = (p.get("static_seed") or "").strip()
            if filename and owner_id and not app.config.get("PUBLIC_DEMO"):
                urls.append(
                    url_for("media_flat_photo", flat_id=flat_id, filename=filename)
                )
            elif seed and ".." not in seed and "/" not in seed:
                # Prefer demo-flat.webp when present; else PNG fallbacks.
                candidate = static_root / seed
                if candidate.is_file():
                    urls.append(url_for("static", filename=f"illustrations/{seed}"))
                elif seed.endswith(".webp"):
                    png_name = seed.rsplit(".", 1)[0] + ".png"
                    # Map demo-flat.webp → first landscape fallback if webp absent.
                    alt = static_root / png_name
                    if alt.is_file():
                        urls.append(url_for("static", filename=f"illustrations/{png_name}"))
                    elif (static_root / "seed_flat_a.png").is_file():
                        urls.append(url_for("static", filename="illustrations/seed_flat_a.png"))
                elif (static_root / f"{seed}.png").is_file():
                    urls.append(url_for("static", filename=f"illustrations/{seed}.png"))
        if not urls:
            urls.append(url_for("static", filename="illustrations/seed_flat_a.png"))
        return urls

    def load_flat_photos(db, flat_id):
        rows = db.execute(
            """
            SELECT id, filename, static_seed, sort_order
            FROM flat_photos WHERE flat_id = ?
            ORDER BY sort_order, id
            """,
            (flat_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def can_view_flat(db, viewer_id, flat_row):
        """Owner always; others only when listing is active and host profile is viewable."""
        if not flat_row:
            return False
        owner_id = flat_row["owner_id"]
        if viewer_id and owner_id == viewer_id:
            return True
        if not flat_row["active"] or owner_id is None:
            return False
        host = db.execute(
            "SELECT housing_status FROM profiles WHERE user_id = ?", (owner_id,)
        ).fetchone()
        if not host or host["housing_status"] != "host":
            return False
        if viewer_id and is_blocked(db, viewer_id, owner_id):
            return False
        if not viewer_id:
            return False
        return can_view_media(db, viewer_id, owner_id)

    def load_active_host_flat(db, owner_id):
        row = db.execute(
            """
            SELECT * FROM flats
            WHERE owner_id = ? AND active = 1
            ORDER BY is_fictional DESC, id DESC
            LIMIT 1
            """,
            (owner_id,),
        ).fetchone()
        if not row:
            return None
        photos = load_flat_photos(db, row["id"])
        flat = flat_card_dict(row, photos, public_demo=bool(app.config.get("PUBLIC_DEMO")))
        flat["photo_urls"] = flat_photo_urls(row["id"], photos, owner_id=row["owner_id"])
        return flat

    def hide_owned_listings(db, user_id):
        """Seeker switch: deactivate owned flats without deleting rows or upload files."""
        db.execute(
            """
            UPDATE flats SET active = 0, updated_at = ?
            WHERE owner_id = ? AND active = 1
            """,
            (utc_now(), user_id),
        )

    def public_card(profile, report=None, liked_targets=None, prompts=None):
        liked_targets = liked_targets or set()
        prompts = prompts or []
        status = profile.get("housing_status") or "seeker"
        if status not in HOUSING_STATUS:
            status = "seeker"
        card = {
            "user_id": profile["user_id"],
            "name": profile["name"],
            "city": profile["city"],
            "area": profile["area"],
            "work": profile["work"],
            "hours": profile["hours"],
            "company": profile["company"],
            "sleep": profile["sleep"],
            "guests": profile["guests"],
            "clean": profile["clean"],
            "pets": profile["pets"],
            "cooking": profile["cooking"],
            "bio": profile["bio"],
            "min_rent": profile["min_rent"],
            "max_rent": profile["max_rent"],
            "rent_label": format_inr_range(profile["min_rent"], profile["max_rent"]),
            "move_date": profile["move_date"],
            "move_date_label": format_date_in(profile["move_date"]),
            "gender": profile["gender"],
            "prefer": profile["prefer"],
            "housing_status": status,
            "housing_badge": HOUSING_STATUS[status],
            "host_flat": None,
            "budget_inr_confirmed": bool(profile.get("budget_inr_confirmed", 1)),
            "photo_url": photo_url_for(profile),
            "fictional_persona": bool(
                app.config.get("PUBLIC_DEMO")
                or (profile.get("email") or "").endswith("@public.demo")
            ),
            "answers": [],
            "prompts": prompts,
        }
        if status == "host":
            card["host_flat"] = load_active_host_flat(get_db(), profile["user_id"])
        for key in ("sleep", "guests", "clean", "work", "pets", "cooking", "bio"):
            if profile.get(key):
                card["answers"].append(
                    {
                        "field": key,
                        "title": matching.TITLES.get(key, key.title()),
                        "value": profile[key],
                        "liked": f"field:{key}" in liked_targets,
                    }
                )
        if profile.get("hours"):
            card["answers"].insert(
                3,
                {
                    "field": "hours",
                    "title": "Work schedule / hours",
                    "value": profile["hours"],
                    "liked": "field:hours" in liked_targets,
                },
            )
        if profile.get("company"):
            card["answers"].insert(
                4 if profile.get("hours") else 3,
                {
                    "field": "company",
                    "title": "Workplace or industry",
                    "value": profile["company"],
                    "liked": "field:company" in liked_targets,
                },
            )
        for p in prompts:
            p["liked"] = f"prompt:{p['id']}" in liked_targets
        if report:
            card["score"] = report["score"]
            tension = []
            for item in report["tension"]:
                if item and item[0] == "Move-in timing" and len(item) >= 4:
                    tension.append(
                        (item[0], format_date_in(item[1]), format_date_in(item[2]), item[3])
                    )
                else:
                    tension.append(item)
            card["matches"] = report["matches"]
            card["tension"] = tension
            card["budget"] = report["budget"]
            card["budget_label"] = format_inr_range(report["budget"][0], report["budget"][1])
            intro, starter, source = agents.briefing(report)
            card["briefing"] = {"intro": intro, "starter": starter, "source": source}
        return card

    def liked_target_set(db, liker_id, liked_id):
        rows = db.execute(
            "SELECT field, prompt_answer_id FROM likes WHERE liker_id = ? AND liked_id = ?",
            (liker_id, liked_id),
        ).fetchall()
        out = set()
        for r in rows:
            if str(r["field"]).startswith("prompt:") or r["prompt_answer_id"]:
                pid = r["prompt_answer_id"] or str(r["field"]).split(":")[-1]
                out.add(f"prompt:{pid}")
            else:
                out.add(f"field:{r['field']}")
        return out

    def persist_beta_photo(db, file_storage):
        jpeg, error = normalize_beta_photo(file_storage)
        if jpeg is None:
            return None, error
        filename = secrets.token_hex(24) + ".jpg"
        db.execute("INSERT INTO uploaded_images (filename, jpeg) VALUES (?, ?)", (filename, jpeg))
        return filename, None

    def beta_image(db, filename):
        row = db.execute("SELECT jpeg FROM uploaded_images WHERE filename = ?", (filename,)).fetchone()
        if not row:
            abort(404)
        return Response(row["jpeg"], content_type="image/jpeg")

    def save_profile_from_form(user_id, form, files):
        data, errors = validate_profile(form, partial=False)
        prompt_answers, prompt_errors = parse_prompt_answers(form)
        errors.extend(prompt_errors)
        if errors:
            return None, errors

        data["onboarding_complete"] = 1
        # Saving rent through the ₹ form confirms INR — never auto-converts old integers.
        data["budget_inr_confirmed"] = 1
        data["updated_at"] = utc_now()
        db = get_db()
        existing = db.execute(
            "SELECT photo_filename, photo_seed FROM profiles WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        photo_file = files.get("photo") if files else None
        if hosted_beta:
            filename, photo_err = persist_beta_photo(db, photo_file)
        else:
            filename, photo_err = process_and_store_photo(
                photo_file, Path(app.config["INSTANCE_PATH"]), user_id
            )
        if photo_err and filename is None and photo_file and getattr(photo_file, "filename", None):
            # Soft-fail upload when Pillow missing; hard-fail invalid images.
            if "Pillow" in photo_err:
                flash(photo_err, "info")
            else:
                errors.append(photo_err)
                return None, errors
        if filename:
            if existing and existing["photo_filename"]:
                if hosted_beta:
                    db.execute("DELETE FROM uploaded_images WHERE filename = ?", (existing["photo_filename"],))
                else:
                    delete_photo_file(Path(app.config["INSTANCE_PATH"]), existing["photo_filename"])
            data["photo_filename"] = filename
            data["photo_seed"] = ""

        seed_choice = (form.get("photo_seed") or "").strip()
        if seed_choice and not filename:
            allowed = {p.stem for p in (Path(app.root_path) / "static" / "illustrations").glob("*.png")}
            if seed_choice in allowed:
                data["photo_seed"] = seed_choice

        cols = ", ".join(f"{k} = ?" for k in data)
        db.execute(
            f"UPDATE profiles SET {cols} WHERE user_id = ?",
            (*data.values(), user_id),
        )
        # Changing to seeker hides listings without deleting rows or upload files.
        if data.get("housing_status") == "seeker":
            hide_owned_listings(db, user_id)
        save_prompts(db, user_id, prompt_answers)
        db.commit()
        return data, []

    def interaction_guard(db, other_id):
        if other_id == g.user["id"]:
            return "You can’t do that on your own profile."
        if is_blocked(db, g.user["id"], other_id):
            return "That profile isn’t available."
        other = fetch_profile(db, other_id, g.user["id"])
        if not other:
            return "Profile not found."
        me = matching_dict(g.profile)
        if not matching.compatible(me, matching_dict(other)):
            return "Outside your preference filters."
        return None

    # —— Health / PUBLIC DEMO entry ——
    @app.route("/healthz")
    def healthz():
        return jsonify({"ok": True, "public_demo": bool(app.config.get("PUBLIC_DEMO"))}), 200

    @app.route("/public-demo", methods=["GET"])
    def public_demo_home():
        if not app.config.get("PUBLIC_DEMO"):
            return redirect(url_for("demo_info"))
        db = get_db()
        personas = public_demo.persona_rows(db)
        return render_template(
            "public_demo.html",
            personas=personas,
            active_user=g.user,
        )

    @app.route("/public-demo/persona", methods=["POST"])
    @csrf_protect
    def public_demo_switch_persona():
        if not app.config.get("PUBLIC_DEMO"):
            abort(404)
        db = get_db()
        key = request.form.get("persona") or (request.get_json(silent=True) or {}).get("persona")
        uid = public_demo.resolve_persona_id(db, key)
        if not uid:
            flash("Pick a fictional PUBLIC DEMO persona.", "error")
            return redirect(url_for("public_demo_home"))
        session["user_id"] = uid
        flash("Switched persona. Likes and chat stay in your private demo sandbox.", "success")
        return redirect(url_for("discover"))

    @app.get("/privacy")
    def privacy():
        if not hosted_beta:
            abort(404)
        return render_template("beta_privacy.html")

    # —— Public / auth ——
    @app.route("/")
    def index():
        if app.config.get("PUBLIC_DEMO"):
            if g.user and profile_ready(g.profile):
                return redirect(url_for("discover"))
            return redirect(url_for("public_demo_home"))
        if g.user:
            if profile_ready(g.profile):
                return redirect(url_for("discover"))
            return redirect(url_for("onboarding"))
        return render_template("index.html", choices=matching.CHOICES)

    @app.route("/signup", methods=["GET", "POST"])
    @csrf_protect
    def signup():
        referral_area = invite_area(request.values.get("area")) if hosted_beta else None
        if g.user and request.method == "GET":
            return redirect(url_for("index"))
        if request.method == "GET":
            return render_template("auth.html", mode="signup", referral_area=referral_area)

        email, email_err = validate_email(request.form.get("email"))
        pw_err = validate_password(request.form.get("password"))
        if email_err or pw_err:
            flash(email_err or pw_err, "error")
            return render_template("auth.html", mode="signup", referral_area=referral_area), 400

        db = get_db()
        if db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
            flash("An account with that email already exists.", "error")
            return render_template("auth.html", mode="signup", referral_area=referral_area), 400

        now = utc_now()
        cur = db.execute(
            "INSERT INTO users (email, password_hash, is_demo, created_at) VALUES (?, ?, 0, ?)",
            (email, generate_password_hash(request.form["password"]), now),
        )
        uid = cur.lastrowid
        db.execute(
            "INSERT INTO profiles (user_id, updated_at, photo_seed) VALUES (?, ?, ?)",
            (uid, now, "seed_sage"),
        )
        db.commit()
        session.clear()
        ensure_csrf_token()
        session["user_id"] = uid
        if hosted_beta:
            beta_accounts.record_login(db, uid)
        if referral_area:
            session["referral_area"] = referral_area
        flash("Welcome. Tell us how you like to live — nothing is inferred.", "success")
        if beta_accounts.email_enabled(app):
            return redirect(url_for("beta_accounts.verify", new="1"))
        return redirect(url_for("onboarding"))

    @app.route("/login", methods=["GET", "POST"])
    @csrf_protect
    def login():
        if request.method == "GET":
            if g.user:
                return redirect(url_for("index"))
            return render_template("auth.html", mode="login")

        email = normalize_email(request.form.get("email"))
        password = request.form.get("password") or ""
        if len(password) > 128 or len(email) > 120:
            flash("Email or password is incorrect.", "error")
            return render_template("auth.html", mode="login"), 401
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user or not check_password_hash(user["password_hash"], password):
            flash("Email or password is incorrect.", "error")
            return render_template("auth.html", mode="login"), 401

        session.clear()
        ensure_csrf_token()
        session["user_id"] = user["id"]
        if hosted_beta:
            beta_accounts.record_login(db, user["id"])
        next_url = request.args.get("next") or url_for("index")
        if not next_url.startswith("/") or next_url.startswith("//") or "\\" in next_url:
            next_url = url_for("index")
        return redirect(next_url)

    @app.route("/logout", methods=["POST"])
    @login_required
    @csrf_protect
    def logout():
        if app.config.get("PUBLIC_DEMO"):
            # Keep visitor sandbox; only drop active persona.
            session.pop("user_id", None)
            ensure_csrf_token()
            flash("Persona cleared. Your PUBLIC DEMO sandbox is still private to this browser session.", "info")
            return redirect(url_for("public_demo_home"))
        session.clear()
        ensure_csrf_token()
        flash("Signed out.", "info")
        return redirect(url_for("index"))

    # —— Onboarding / profile ——
    @app.route("/onboarding", methods=["GET", "POST"])
    @login_required
    @csrf_protect
    def onboarding():
        db = get_db()
        prompts = fetch_prompts(db, g.user["id"])
        if request.method == "POST":
            _, errors = save_profile_from_form(g.user["id"], request.form, request.files)
            if errors:
                for e in errors:
                    flash(e, "error")
                return (
                    render_template(
                        "onboarding.html",
                        profile=g.profile or {},
                        choices=matching.CHOICES,
                        titles=matching.TITLES,
                        prompt_catalog=PROMPT_CATALOG,
                        prompts=prompts,
                        pillow_ok=pillow_available(),
                    ),
                    400,
                )
            session.pop("referral_area", None)
            flash("Profile saved. Browse people who match your stated preferences.", "success")
            return redirect(url_for("discover"))

        profile = dict(g.profile or {})
        if hosted_beta and not profile.get("onboarding_complete"):
            profile["city"] = profile.get("city") or "Hyderabad"
            profile["area"] = profile.get("area") or session.get("referral_area") or ""
        return render_template(
            "onboarding.html",
            profile=profile,
            choices=matching.CHOICES,
            titles=matching.TITLES,
            prompt_catalog=PROMPT_CATALOG,
            prompts=prompts,
            pillow_ok=pillow_available(),
        )

    @app.route("/profile", methods=["GET", "POST"])
    @login_required
    @csrf_protect
    def profile_edit():
        db = get_db()
        prompts = fetch_prompts(db, g.user["id"])
        if request.method == "POST":
            _, errors = save_profile_from_form(g.user["id"], request.form, request.files)
            if errors:
                for e in errors:
                    flash(e, "error")
                return (
                    render_template(
                        "profile_edit.html",
                        profile=g.profile or {},
                        choices=matching.CHOICES,
                        titles=matching.TITLES,
                        prompt_catalog=PROMPT_CATALOG,
                        prompts=prompts,
                        pillow_ok=pillow_available(),
                    ),
                    400,
                )
            flash("Profile updated.", "success")
            return redirect(url_for("profile_edit"))

        return render_template(
            "profile_edit.html",
            profile=g.profile or {},
            choices=matching.CHOICES,
            titles=matching.TITLES,
            prompt_catalog=PROMPT_CATALOG,
            prompts=prompts,
            pillow_ok=pillow_available(),
            photo_url=photo_url_for({**(g.profile or {}), "user_id": g.user["id"]}),
        )

    @app.route("/api/onboarding/propose", methods=["POST"])
    @login_required
    @csrf_protect
    def propose_habits():
        payload = request.get_json(silent=True) or {}
        note = (payload.get("note") or "").strip()
        if len(note) < 8:
            return jsonify({"error": "Share a bit more about how you like to live."}), 400
        if len(note) > 2000:
            return jsonify({"error": "Keep the note under 2000 characters."}), 400
        picks, used_llm = agents.intake(note)
        proposals = [
            {
                "field": field,
                "value": value,
                "title": matching.TITLES.get(field, field.title()),
                "choices": matching.CHOICES[field],
            }
            for field, value in picks.items()
        ]
        return jsonify(
            {
                "proposals": proposals,
                "source": "Local model" if used_llm else "Built-in rules",
                "message": "Review each suggestion before saving. Nothing is stored until you confirm.",
            }
        )

    @app.route("/media/profile/<int:user_id>")
    @login_required
    def media_photo(user_id):
        db = get_db()
        if not can_view_media(db, g.user["id"], user_id):
            abort(403)
        row = db.execute(
            "SELECT photo_filename FROM profiles WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row or not row["photo_filename"]:
            abort(404)
        filename = row["photo_filename"]
        if "/" in filename or "\\" in filename or ".." in filename:
            abort(404)
        if hosted_beta:
            return beta_image(db, filename)
        folder = Path(app.config["UPLOAD_FOLDER"])
        return send_from_directory(folder, filename)

    # —— Discover (one people feed) ——
    @app.route("/discover")
    @login_required
    @onboarding_required
    def discover():
        db = get_db()
        me = matching_dict(g.profile)
        hide = blocked_ids(db, g.user["id"]) | passed_ids(db, g.user["id"])
        rows = db.execute(
            """
            SELECT p.*, u.is_demo, u.email FROM profiles p
            JOIN users u ON u.id = p.user_id
            WHERE p.user_id != ? AND p.onboarding_complete = 1
            """,
            (g.user["id"],),
        ).fetchall()

        cards = []
        for row in rows:
            if row["user_id"] in hide:
                continue
            other = row_to_profile(row)
            other["user_id"] = row["user_id"]
            other["email"] = row["email"]
            # Exclude profiles that have not confirmed INR budgets (legacy safety).
            if not other.get("budget_inr_confirmed"):
                continue
            if not matching.compatible(me, matching_dict(other)):
                continue
            # Hide people you've already liked (they move to Likes / Matches)
            already = db.execute(
                "SELECT 1 FROM likes WHERE liker_id = ? AND liked_id = ? LIMIT 1",
                (g.user["id"], other["user_id"]),
            ).fetchone()
            if already and mutual_like(db, g.user["id"], other["user_id"]):
                continue
            report = matching.compare(me, matching_dict(other))
            prompts = fetch_prompts(db, other["user_id"])
            liked = liked_target_set(db, g.user["id"], other["user_id"])
            card = public_card(other, report=report, liked_targets=liked, prompts=prompts)
            card["is_mutual"] = mutual_like(db, g.user["id"], other["user_id"])
            card["already_liked"] = bool(already)
            cards.append(card)

        cards.sort(key=lambda c: (-c["score"], c["name"]))
        area = invite_area(g.profile.get("area")) if hosted_beta else None
        invite_path = url_for("signup", **({"area": area} if area else {}))
        return render_template(
            "discover.html", cards=cards, titles=matching.TITLES, invite_area=area,
            invite_path=invite_path,
        )

    @app.route("/people/<int:user_id>")
    @login_required
    @onboarding_required
    def person(user_id):
        if user_id == g.user["id"]:
            return redirect(url_for("profile_edit"))
        db = get_db()
        if is_blocked(db, g.user["id"], user_id):
            flash("That profile isn’t available.", "info")
            return redirect(url_for("discover"))
        other = fetch_profile(db, user_id, g.user["id"])
        if not other:
            flash("Profile not found.", "error")
            return redirect(url_for("discover"))
        me = matching_dict(g.profile)
        them = matching_dict(other)
        if not matching.compatible(me, them):
            # Allow viewing if they liked you (Likes You deep link)
            incoming_any = db.execute(
                "SELECT 1 FROM likes WHERE liker_id = ? AND liked_id = ? LIMIT 1",
                (user_id, g.user["id"]),
            ).fetchone()
            if not incoming_any:
                flash("This profile is outside your stated preference filters.", "info")
                return redirect(url_for("discover"))
        report = matching.compare(me, them) if matching.compatible(me, them) else None
        prompts = fetch_prompts(db, user_id)
        liked = liked_target_set(db, g.user["id"], user_id)
        card = public_card(other, report=report, liked_targets=liked, prompts=prompts)
        card["is_mutual"] = mutual_like(db, g.user["id"], user_id)
        incoming = db.execute(
            """
            SELECT field, note, prompt_answer_id, created_at FROM likes
            WHERE liker_id = ? AND liked_id = ?
            ORDER BY created_at
            """,
            (user_id, g.user["id"]),
        ).fetchall()
        return render_template(
            "person.html",
            card=card,
            incoming=[dict(r) for r in incoming],
            titles=matching.TITLES,
            report_reasons=REPORT_REASONS,
        )

    # —— Likes / pass ——
    @app.route("/like", methods=["POST"])
    @login_required
    @onboarding_required
    @csrf_protect
    def like():
        payload = request.get_json(silent=True) if request.is_json else request.form
        try:
            liked_id = int(payload.get("liked_id"))
        except (TypeError, ValueError, AttributeError):
            msg = "Invalid profile."
            if wants_json():
                return jsonify({"error": msg}), 400
            flash(msg, "error")
            return redirect(url_for("discover"))

        note_in = payload.get("note")
        if app.config.get("PUBLIC_DEMO"):
            note_in = public_demo.sanitize_public_like_note(note_in)
        field, note, prompt_id, err = validate_like(
            payload.get("field"),
            note_in,
            payload.get("prompt_answer_id") or payload.get("prompt_id"),
        )
        if err:
            if wants_json():
                return jsonify({"error": err}), 400
            flash(err, "error")
            return redirect(url_for("person", user_id=liked_id))
        if app.config.get("PUBLIC_DEMO"):
            note = public_demo.sanitize_public_like_note(note)

        db = get_db()
        guard = interaction_guard(db, liked_id)
        if guard:
            if wants_json():
                return jsonify({"error": guard}), 403
            flash(guard, "error")
            return redirect(url_for("discover"))

        other = fetch_profile(db, liked_id, g.user["id"])
        if field.startswith("prompt:"):
            prow = db.execute(
                "SELECT id FROM prompt_answers WHERE id = ? AND user_id = ?",
                (prompt_id, liked_id),
            ).fetchone()
            if not prow:
                msg = "That prompt answer isn’t on their profile."
                if wants_json():
                    return jsonify({"error": msg}), 400
                flash(msg, "error")
                return redirect(url_for("person", user_id=liked_id))
        else:
            answer_value = (
                (other.get(field) or "").strip()
                if field in ("hours", "company", "bio")
                else other.get(field)
            )
            if field in matching.CHOICES and answer_value not in matching.CHOICES[field]:
                msg = "That answer is not on their profile."
                if wants_json():
                    return jsonify({"error": msg}), 400
                flash(msg, "error")
                return redirect(url_for("person", user_id=liked_id))
            if field in ("hours", "company", "bio") and not answer_value:
                msg = "That answer is empty."
                if wants_json():
                    return jsonify({"error": msg}), 400
                flash(msg, "error")
                return redirect(url_for("person", user_id=liked_id))

        # Remove pass if re-engaging
        db.execute(
            "DELETE FROM passes WHERE passer_id = ? AND passed_id = ?",
            (g.user["id"], liked_id),
        )
        db.execute(
            """
            INSERT INTO likes (liker_id, liked_id, field, note, prompt_answer_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(liker_id, liked_id, field) DO UPDATE SET
                note = excluded.note,
                prompt_answer_id = excluded.prompt_answer_id,
                created_at = excluded.created_at
            """,
            (g.user["id"], liked_id, field, note, prompt_id, utc_now()),
        )
        db.commit()
        is_mutual = mutual_like(db, g.user["id"], liked_id)
        result = {
            "ok": True,
            "field": field,
            "mutual": is_mutual,
            "message": "It’s a match — private chat is unlocked." if is_mutual else "Like saved.",
        }
        if wants_json():
            return jsonify(result)
        flash(result["message"], "success")
        return redirect(url_for("person", user_id=liked_id))

    @app.route("/pass", methods=["POST"])
    @login_required
    @onboarding_required
    @csrf_protect
    def pass_profile():
        payload = request.get_json(silent=True) if request.is_json else request.form
        try:
            passed_id = int(payload.get("passed_id") or payload.get("user_id"))
        except (TypeError, ValueError, AttributeError):
            msg = "Invalid profile."
            if wants_json():
                return jsonify({"error": msg}), 400
            flash(msg, "error")
            return redirect(url_for("discover"))
        db = get_db()
        guard = interaction_guard(db, passed_id)
        if guard:
            if wants_json():
                return jsonify({"error": guard}), 403
            flash(guard, "error")
            return redirect(url_for("discover"))
        db.execute(
            """
            INSERT INTO passes (passer_id, passed_id, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(passer_id, passed_id) DO UPDATE SET created_at = excluded.created_at
            """,
            (g.user["id"], passed_id, utc_now()),
        )
        db.commit()
        if wants_json():
            return jsonify({"ok": True, "message": "Passed — hidden from Discover."})
        flash("Passed — hidden from Discover.", "info")
        return redirect(url_for("discover"))

    @app.route("/likes")
    @login_required
    @onboarding_required
    def likes_inbox():
        db = get_db()
        hide = blocked_ids(db, g.user["id"])
        sent = db.execute(
            """
            SELECT l.*, p.name AS other_name, p.photo_seed, p.photo_filename
            FROM likes l JOIN profiles p ON p.user_id = l.liked_id
            WHERE l.liker_id = ?
            ORDER BY l.created_at DESC
            """,
            (g.user["id"],),
        ).fetchall()
        received = db.execute(
            """
            SELECT l.*, p.name AS other_name, p.photo_seed, p.photo_filename, p.user_id AS other_id
            FROM likes l JOIN profiles p ON p.user_id = l.liker_id
            WHERE l.liked_id = ?
            ORDER BY l.created_at DESC
            """,
            (g.user["id"],),
        ).fetchall()

        received_cards = []
        seen_incoming = set()
        for row in received:
            if row["liker_id"] in hide or row["liker_id"] in seen_incoming:
                continue
            seen_incoming.add(row["liker_id"])
            other = fetch_profile(db, row["liker_id"], g.user["id"])
            if not other:
                continue
            status = "mutual" if mutual_like(db, g.user["id"], row["liker_id"]) else "pending"
            received_cards.append(
                {
                    "user_id": row["liker_id"],
                    "name": other["name"],
                    "note": row["note"],
                    "field": row["field"],
                    "photo_url": photo_url_for(other),
                    "status": status,
                    "created_at": row["created_at"],
                }
            )

        mutuals = []
        for row in sent:
            uid = row["liked_id"]
            if uid in hide or not mutual_like(db, g.user["id"], uid):
                continue
            p = fetch_profile(db, uid, g.user["id"])
            if p:
                p["photo_url"] = photo_url_for(p)
                mutuals.append(p)

        # Deduplicate mutuals
        seen_m = set()
        mutual_unique = []
        for m in mutuals:
            if m["user_id"] in seen_m:
                continue
            seen_m.add(m["user_id"])
            mutual_unique.append(m)

        return render_template(
            "likes.html",
            sent=[dict(r) for r in sent if r["liked_id"] not in hide],
            received=received_cards,
            mutuals=mutual_unique,
            titles=matching.TITLES,
        )

    # —— Safety ——
    @app.route("/unmatch", methods=["POST"])
    @login_required
    @onboarding_required
    @csrf_protect
    def unmatch():
        payload = request.get_json(silent=True) if request.is_json else request.form
        try:
            other_id = int(payload.get("user_id"))
        except (TypeError, ValueError, AttributeError):
            abort(400)
        db = get_db()
        if other_id == g.user["id"] or is_blocked(db, g.user["id"], other_id):
            abort(403)
        if not mutual_like(db, g.user["id"], other_id):
            flash("No active match to remove.", "info")
            return redirect(url_for("likes_inbox"))
        unmatch_users(db, g.user["id"], other_id)
        db.commit()
        flash("Unmatched. Chat access is revoked.", "info")
        return redirect(url_for("likes_inbox"))

    @app.route("/block", methods=["POST"])
    @login_required
    @csrf_protect
    def block():
        payload = request.get_json(silent=True) if request.is_json else request.form
        try:
            other_id = int(payload.get("user_id"))
        except (TypeError, ValueError, AttributeError):
            abort(400)
        db = get_db()
        if other_id == g.user["id"]:
            abort(403)
        block_user(db, g.user["id"], other_id)
        db.commit()
        flash("Blocked. You’re hidden from each other.", "info")
        return redirect(url_for("discover"))

    @app.route("/report", methods=["POST"])
    @login_required
    @csrf_protect
    def report():
        payload = request.get_json(silent=True) if request.is_json else request.form
        try:
            other_id = int(payload.get("user_id"))
        except (TypeError, ValueError, AttributeError):
            abort(400)
        reason = (payload.get("reason") or "").strip()
        details = (payload.get("details") or "").strip()[:500]
        if reason not in REPORT_REASONS:
            flash("Choose a report reason.", "error")
            return redirect(url_for("person", user_id=other_id))
        db = get_db()
        if other_id == g.user["id"]:
            abort(403)
        create_report(db, g.user["id"], other_id, reason, details)
        db.commit()
        flash("Report saved privately on this device. No one else was notified.", "success")
        return redirect(url_for("discover"))

    # —— Chat ——
    @app.route("/chat")
    @login_required
    @onboarding_required
    def chat_list():
        db = get_db()
        hide = blocked_ids(db, g.user["id"])
        liked = db.execute(
            "SELECT DISTINCT liked_id AS uid FROM likes WHERE liker_id = ?",
            (g.user["id"],),
        ).fetchall()
        threads = []
        for row in liked:
            uid = row["uid"]
            if uid in hide or not chat_allowed(db, g.user["id"], uid):
                continue
            other = fetch_profile(db, uid, g.user["id"])
            if not other:
                continue
            last = db.execute(
                """
                SELECT body, created_at, sender_id FROM messages
                WHERE (sender_id = ? AND recipient_id = ?)
                   OR (sender_id = ? AND recipient_id = ?)
                ORDER BY id DESC LIMIT 1
                """,
                (g.user["id"], uid, uid, g.user["id"]),
            ).fetchone()
            threads.append(
                {
                    "user_id": uid,
                    "name": other["name"],
                    "photo_url": photo_url_for(other),
                    "last": dict(last) if last else None,
                }
            )
        threads.sort(key=lambda t: (t["last"] or {}).get("created_at") or "", reverse=True)
        return render_template("chat_list.html", threads=threads)

    @app.route("/chat/<int:user_id>", methods=["GET", "POST"])
    @login_required
    @onboarding_required
    @csrf_protect
    def chat_thread(user_id):
        db = get_db()
        if user_id == g.user["id"] or not chat_allowed(db, g.user["id"], user_id):
            flash("Chat unlocks after a mutual like and stays closed after unmatch or block.", "info")
            return redirect(url_for("likes_inbox"))
        other = fetch_profile(db, user_id, g.user["id"])
        if not other:
            flash("Profile not found.", "error")
            return redirect(url_for("chat_list"))

        if request.method == "POST":
            if app.config.get("PUBLIC_DEMO"):
                choice = (request.form.get("canned_id") or "").strip()
                body = public_demo.canned_chat_text(choice)
                if not body:
                    flash("PUBLIC DEMO chat only allows canned choices — no free-text messages.", "error")
                    return redirect(url_for("chat_thread", user_id=user_id))
            else:
                body, err = validate_message(request.form.get("body"))
                if err:
                    flash(err, "error")
                    return redirect(url_for("chat_thread", user_id=user_id))
            db.execute(
                """
                INSERT INTO messages (sender_id, recipient_id, body, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (g.user["id"], user_id, body, utc_now()),
            )
            db.commit()
            return redirect(url_for("chat_thread", user_id=user_id))

        messages = db.execute(
            """
            SELECT * FROM messages
            WHERE (sender_id = ? AND recipient_id = ?)
               OR (sender_id = ? AND recipient_id = ?)
            ORDER BY id ASC
            """,
            (g.user["id"], user_id, user_id, g.user["id"]),
        ).fetchall()
        me = matching_dict(g.profile)
        report = matching.compare(me, matching_dict(other))
        intro, starter, source = agents.briefing(report)
        other["photo_url"] = photo_url_for(other)
        return render_template(
            "chat.html",
            other=other,
            messages=[dict(m) for m in messages],
            briefing={"intro": intro, "starter": starter, "source": source},
            report_reasons=REPORT_REASONS,
            canned_chat=public_demo.CANNED_CHAT if app.config.get("PUBLIC_DEMO") else None,
        )

    @app.route("/demo")
    def demo_info():
        return render_template("demo.html")

    # —— Retired flats catalogue: redirect only (no standalone listings) ——
    @app.route("/flats")
    def flats_feed():
        if g.user is None:
            if app.config.get("PUBLIC_DEMO"):
                return redirect(url_for("public_demo_home"))
            flash("Sign in to open Discover.", "info")
            return redirect(url_for("login", next="/discover"))
        return redirect(url_for("discover"))

    @app.route("/flats/<int:flat_id>")
    def flat_detail(flat_id):
        """Legacy URL → Discover or the host's person profile when permitted."""
        if g.user is None:
            if app.config.get("PUBLIC_DEMO"):
                return redirect(url_for("public_demo_home"))
            return redirect(url_for("login", next="/discover"))

        db = get_db()
        row = db.execute("SELECT * FROM flats WHERE id = ?", (flat_id,)).fetchone()
        if not row or row["owner_id"] is None:
            return redirect(url_for("discover"))

        owner_id = row["owner_id"]
        if owner_id == g.user["id"]:
            # Never reopen a standalone listing; hosts land on My Flat, seekers on Profile.
            if g.profile and g.profile.get("housing_status") == "host":
                return redirect(url_for("my_flat"))
            return redirect(url_for("profile_edit"))

        if not row["active"]:
            return redirect(url_for("discover"))

        host = db.execute(
            "SELECT housing_status FROM profiles WHERE user_id = ?", (owner_id,)
        ).fetchone()
        if not host or host["housing_status"] != "host":
            return redirect(url_for("discover"))

        if is_blocked(db, g.user["id"], owner_id):
            return redirect(url_for("discover"))

        other = fetch_profile(db, owner_id, g.user["id"])
        if not other:
            return redirect(url_for("discover"))
        me = matching_dict(g.profile) if g.profile else None
        if me and matching.compatible(me, matching_dict(other)):
            return redirect(url_for("person", user_id=owner_id))
        # Likes either way can still open the person profile.
        like = db.execute(
            """
            SELECT 1 FROM likes
            WHERE (liker_id = ? AND liked_id = ?) OR (liker_id = ? AND liked_id = ?)
            LIMIT 1
            """,
            (g.user["id"], owner_id, owner_id, g.user["id"]),
        ).fetchone()
        if like:
            return redirect(url_for("person", user_id=owner_id))
        return redirect(url_for("discover"))

    @app.route("/my-flat", methods=["GET", "POST"])
    @login_required
    @csrf_protect
    def my_flat():
        if app.config.get("PUBLIC_DEMO"):
            flash(
                "PUBLIC DEMO does not accept real listings or photo uploads. "
                "On your Mac, hosts manage a flat under Profile → My Flat.",
                "info",
            )
            return redirect(url_for("discover"))

        if not g.profile or g.profile.get("housing_status") != "host":
            flash(
                "Set your status to “I have a flat and need a flatmate” in Profile to manage My Flat.",
                "info",
            )
            return redirect(url_for("profile_edit"))

        db = get_db()
        existing = db.execute(
            "SELECT * FROM flats WHERE owner_id = ? AND is_fictional = 0 ORDER BY id DESC LIMIT 1",
            (g.user["id"],),
        ).fetchone()

        if request.method == "POST":
            data, errors = validate_flat_form(request.form)
            if errors:
                for e in errors:
                    flash(e, "error")
                photos = load_flat_photos(db, existing["id"]) if existing else []
                return (
                    render_template(
                        "my_flat.html",
                        flat=dict(existing) if existing else {},
                        photos=photos,
                        rooms=ROOMS,
                        furnishing=FURNISHING,
                        pillow_ok=pillow_available(),
                    ),
                    400,
                )
            now = utc_now()
            if existing:
                flat_id = existing["id"]
                cols = ", ".join(f"{k} = ?" for k in data)
                db.execute(
                    f"UPDATE flats SET {cols}, updated_at = ?, active = 1 WHERE id = ? AND owner_id = ?",
                    (*data.values(), now, flat_id, g.user["id"]),
                )
            else:
                cur = db.execute(
                    """
                    INSERT INTO flats (
                        owner_id, title, city, area, rent_inr, rooms, furnishing,
                        available_from, summary, is_fictional, active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                    """,
                    (
                        g.user["id"],
                        data["title"],
                        data["city"],
                        data["area"],
                        data["rent_inr"],
                        data["rooms"],
                        data["furnishing"],
                        data["available_from"],
                        data["summary"],
                        now,
                        now,
                    ),
                )
                flat_id = cur.lastrowid

            # Optional new photos (up to 4 total). Preserve existing uploads.
            current_count = db.execute(
                "SELECT COUNT(*) AS c FROM flat_photos WHERE flat_id = ?", (flat_id,)
            ).fetchone()["c"]
            files = request.files.getlist("photos") if request.files else []
            for storage in files:
                if current_count >= MAX_FLAT_PHOTOS:
                    flash("You can attach up to 4 photos per flat.", "info")
                    break
                if not storage or not storage.filename:
                    continue
                if hosted_beta:
                    filename, err = persist_beta_photo(db, storage)
                else:
                    filename, err = process_and_store_flat_photo(
                        storage, Path(app.config["INSTANCE_PATH"]), g.user["id"], flat_id
                    )
                if err:
                    flash(err, "error")
                    continue
                if not filename:
                    continue
                db.execute(
                    """
                    INSERT INTO flat_photos (flat_id, filename, static_seed, sort_order, created_at)
                    VALUES (?, ?, '', ?, ?)
                    """,
                    (flat_id, filename, current_count, now),
                )
                current_count += 1

            db.commit()
            flash("Flat listing saved. It appears on your Discover profile while you are a host.", "success")
            return redirect(url_for("my_flat"))

        photos = load_flat_photos(db, existing["id"]) if existing else []
        return render_template(
            "my_flat.html",
            flat=dict(existing) if existing else {},
            photos=photos,
            rooms=ROOMS,
            furnishing=FURNISHING,
            pillow_ok=pillow_available(),
        )

    @app.route("/media/flat/<int:flat_id>/<path:filename>")
    @login_required
    def media_flat_photo(flat_id, filename):
        if app.config.get("PUBLIC_DEMO"):
            abort(403)
        if "/" in filename or "\\" in filename or ".." in filename:
            abort(404)
        db = get_db()
        row = db.execute("SELECT * FROM flats WHERE id = ?", (flat_id,)).fetchone()
        if not row or not can_view_flat(db, g.user["id"], row):
            abort(403)
        photo = db.execute(
            "SELECT filename FROM flat_photos WHERE flat_id = ? AND filename = ?",
            (flat_id, filename),
        ).fetchone()
        if not photo:
            abort(404)
        if hosted_beta:
            return beta_image(db, filename)
        folder = flat_uploads_dir(Path(app.config["INSTANCE_PATH"]))
        return send_from_directory(folder, filename)

    @app.context_processor
    def inject_globals():
        return {
            "app_name": "RoomieSync",
            "brand_tag": "Flatmate",
            "likeable_fields": LIKEABLE_FIELDS,
            "current_user": g.user,
            "current_profile": g.profile,
            "prompt_catalog": PROMPT_CATALOG,
            "public_demo": bool(app.config.get("PUBLIC_DEMO")),
            "hosted_beta": hosted_beta,
            "public_personas": getattr(g, "public_personas", []) or [],
            "hyderabad_beta_label": "Hyderabad beta — coming soon",
            "housing_statuses": HOUSING_STATUS,
            "budget_needs_inr_review": bool(
                g.profile
                and not g.profile.get("budget_inr_confirmed")
                and not app.config.get("PUBLIC_DEMO")
            ),
            "legacy_usd_budget_hint": bool(
                g.profile
                and not g.profile.get("budget_inr_confirmed")
                and looks_like_legacy_usd_budget(
                    g.profile.get("min_rent", 0), g.profile.get("max_rent", 0)
                )
            ),
        }

    beta_accounts.init_app(app)
    register_beta_safety(app, login_required)
    return app


# Eager app for `python app.py` / flask. Skip during pytest so the Mac's live DB is untouched.
if os.environ.get("ROOMIESYNC_SKIP_EAGER_APP") == "1":
    app = None
else:
    app = create_app()


if __name__ == "__main__":
    if app is None:
        app = create_app()
    app.run(host=Config.HOST, port=Config.PORT, debug=False)
