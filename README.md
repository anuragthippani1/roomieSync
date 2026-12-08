# RoomieSync V2 (Flatmate)

Local roommate-matching prototype with Hinge-inspired interaction patterns (like a specific answer/prompt with a note; mutual likes unlock chat) — original branding and roommate-focused prompts. Flask + SQLite.

**[Open the live RoomieSync Hyderabad beta](https://roomiesync-public-demo.onrender.com/)**

The Hyderabad beta accepts real signups and never shows fictional profiles. Discover starts empty until compatible members join. Data is stored in Turso. Use the local demo below to try matching and chat with fictional accounts. The first visit may take a moment while Render wakes up.

## Product model (people Discover)

- **One Discover feed of people** — no separate flats catalogue and no looking-for-flat / mode-switch UI.
- Each person self-selects a persisted **housing status** on onboarding and profile edit:
  - **Looking for a flat** (seeker)
  - **I have a flat and need a flatmate** (host)
- Badges appear on Discover cards and person detail. Portrait stays first.
- Hosts may attach **one flat** (₹ rent, locality, photos) shown inside that same person card/profile. Seekers never show property content.
- Local listing edit/upload lives under **Profile → My Flat** (ownership + authorized media). Switching to seeker **hides** a listing (`active=0`) without deleting rows or uploads; legacy `/flats` and `/flats/<id>` only redirect to Discover or a permitted owner profile.
- Matching and chat behaviour are unchanged.

## Local run (unchanged)

```bash
cd /path/to/Flatmate
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5001** (override with `ROOMIESYNC_PORT`). Binds to `127.0.0.1` only. Uses `instance/roomiesync.db` and a persisted `instance/secret_key`.

Do **not** set `ROOMIESYNC_PUBLIC_DEMO` for normal local use.

### Local demo path

Password for local demos: **`demo1234`** (`alex@demo.local` / Aanya · seeker ↔ `casey@demo.local` / Kabir · host with My Flat, Hyderabad, ₹ / month).

## Hosted modes (Render)

Without beta configuration, the Render entry serves a coming-soon page and health check without opening a database. The fictional personas remain in the project and can be used locally.

### What the optional fictional sandbox does

This mode is off on the live site.

- Temporary per-visitor SQLite sandboxes under the system temp dir (`roomiesync_public_demo/`)
- Seeds **fictional** Hyderabad-flavored personas only — **Meera** seeker, **Arjun** host (portrait first, interior + ₹ rent nested on his card); no unowned free-floating listings
- Persona switch via CSRF `POST /public-demo/persona`
- Answer likes + mutual match + **canned chat choices only**
- Blocks: signup, password login, photo uploads, editable free-text profiles, free-text reports, free-text messages, onboarding agent / external LLM calls, My Flat writes
- Banner: **Hyderabad beta — coming soon** (no email capture)
- UI states that **demo state can reset**
- Ephemeral process `SECRET_KEY` (never written to disk)
- `GET /healthz`

### Render deployment settings

1. Create a Render **Web Service** (free plan) from this repo if you want to host your own copy.
2. Runtime: Python. Use `render.yaml` or set manually:

| Setting | Value |
| --- | --- |
| Build command | `pip install -r requirements.txt` |
| Start command | `gunicorn wsgi:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 60` |
| Health check path | `/healthz` |
| Env `ROOMIESYNC_ENABLE_HOSTED_SANDBOX` | `0` (preview; use `1` only to opt into a fictional sandbox) |
| Env `PYTHON_VERSION` | `3.12.8` (or Render’s current 3.12.x) |
| **Do not set** | `ROOMIESYNC_DB`, `ROOMIESYNC_SECRET` |

3. WSGI entry: `wsgi.py` → `application`
4. Single worker recommended so the in-memory secret stays consistent for that dyno.

Try the isolated sandbox on your own machine (optional):

```bash
ROOMIESYNC_ENABLE_HOSTED_SANDBOX=1 \
  .venv/bin/gunicorn wsgi:application --bind 127.0.0.1:10000 --workers 1
```

## Tests

```bash
source .venv/bin/activate
pytest -q
```

Includes seeker/host badges, host flat grouping/photos, host-only media, non-destructive v5 migration, retired `/flats` redirects, PUBLIC DEMO isolation/guards, and a Meera ↔ Arjun like/match/canned-chat path. Tests set `ROOMIESYNC_SKIP_EAGER_APP=1` so they do not open the live `instance/roomiesync.db`.

## Trust & safety notes

- Gender and traits are **self-reported only** (local). PUBLIC DEMO personas are fictional and fixed.
- CSRF on all mutations (forms + JSON).
- Local photos: JPEG/PNG only, metadata stripped, authorized reads.

## Before a wider launch

- Configure and verify transactional email delivery and enable the private review queue.
- Keep regular backups and test restoration.
- Review moderation procedures and privacy terms; email verification is not identity verification.

### Free hosted beta (optional)

Keep the Render web service on Free and provision a **new, empty Turso Cloud database**. Do not upload the local demo database. Set
`TURSO_DATABASE_URL` (a `turso://` or `libsql://` URL), `TURSO_AUTH_TOKEN`, and a stable random
`ROOMIESYNC_SECRET` of at least 48 characters as private Render environment
variables. Never commit these values. After validating the database connection
and signup flow, set `ROOMIESYNC_HOSTED_BETA=1`. Without this flag the public
preview stays in place. The hosted beta never seeds fictional accounts, uses a
different session cookie, and stores validated photos and account data in Turso
rather than on Render’s temporary filesystem.

### Beta account and community tools

Discover offers a shareable signup link. For supported Hyderabad neighborhoods,
the link prefills an editable area and contains no account ID or profile details.
Members can remove their profile photo, individual flat photos, or their account
through **Profile → Manage or delete your data**.

Email verification and password reset are enabled only after setting a verified
sender in `ROOMIESYNC_EMAIL_FROM` and either `ROOMIESYNC_BREVO_API_KEY` (preferred
when both are set) or `ROOMIESYNC_RESEND_API_KEY`, as private Render environment
variables. `ROOMIESYNC_PUBLIC_ORIGIN` can override the HTTPS public URL used in
email links. Set `ROOMIESYNC_MODERATOR_EMAILS` to a comma-separated allowlist for
the private report queue. A moderator must sign in and verify ownership of an
allowlisted email; the flag alone never grants access.
