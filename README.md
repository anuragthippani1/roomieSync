# RoomieSync V2 (Flatmate)

Local roommate-matching prototype with Hinge-inspired interaction patterns (like a specific answer/prompt with a note; mutual likes unlock chat) — original branding and roommate-focused prompts. Flask + SQLite, localhost only.

## Run

```bash
cd /path/to/Flatmate
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open **http://127.0.0.1:5001** (override with `ROOMIESYNC_PORT`). Binds to `127.0.0.1` only.

On first launch V2 runs **non-destructive migrations** (prompts, passes, blocks, reports, photo columns). Existing users/profiles are preserved. A random session secret is stored at `instance/secret_key` (or set `ROOMIESYNC_SECRET`).

Optional: `ROOMIESYNC_OLLAMA_MODEL=…` for local LLM agents (still confirmation-before-save).

## Demo path (V2)

Password for all demos: **`demo1234`**

1. Sign in as `alex@demo.local` → **Discover** (illustrations + custom prompts).
2. **Like** a prompt/answer on Casey (optional note), or **Pass** someone.
3. Sign in as `casey@demo.local` → **Likes You** (pending) → like Alex back → **Match**.
4. **Chat**; try **Unmatch** (revokes chat) or **Block** / **Report** (report stays on this Mac only).
5. Profile: optional JPEG/PNG upload (metadata stripped) or seeded local illustration.

Other demos: `jordan@`, `sam@`, `riley@` `@demo.local`.

## Tests

```bash
source .venv/bin/activate
pytest -q
```

Covers auth/CSRF, reciprocal matching, likes/chat, agents, migrations on a DB copy, pass/unmatch/block/report, media authorization, and a two-account HTTP smoke flow.

## Trust & safety notes

- Gender and traits are **self-reported only**.
- Agents propose habits / explain matches; humans confirm before enrollment.
- CSRF on all mutations (forms + JSON).
- Photos: decoded JPEG/PNG only, size-capped, re-encoded without EXIF; authorized reads; no SVG/remote URLs.
- Demo accounts are explicitly local (`*.demo.local`).

## Before a public launch (not done here)

- Production WSGI, HTTPS, hardened cookie flags, rate limits, abuse review tooling
- Real identity/verification policy, moderation workflow beyond local reports
- Backups, migrations in CI, dependency pinning/audits
- Accessibility audit, content moderation for uploads, legal/privacy review
- Do **not** bind `0.0.0.0` or ship the default local secret workflow as-is
