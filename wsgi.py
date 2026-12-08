"""Hosted PUBLIC DEMO WSGI entry (Render / gunicorn). Does not use local instance SQLite."""
import os

# Force hosted demo mode before config/app import. Never reuse local DB/secret env.
os.environ["ROOMIESYNC_PUBLIC_DEMO"] = "1"
os.environ.pop("ROOMIESYNC_DB", None)
os.environ.pop("ROOMIESYNC_SECRET", None)
os.environ["ROOMIESYNC_SKIP_EAGER_APP"] = "1"

from app import create_app  # noqa: E402

application = create_app({"PUBLIC_DEMO": True})
