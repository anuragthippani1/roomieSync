"""Render entry: public preview by default, isolated sandbox only by opt-in."""
import os
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, send_from_directory, url_for


def create_preview():
    # Disable automatic static serving: only publish the stylesheet, not demo assets.
    app = Flask(__name__, static_folder=None)

    @app.get("/")
    def preview():
        return render_template("public_preview.html")

    @app.get("/static/css/app.css")
    def stylesheet():
        return send_from_directory(Path(app.root_path) / "static" / "css", "app.css")

    @app.get("/healthz")
    def health():
        return jsonify(ok=True, public_preview=True)

    @app.errorhandler(404)
    def unavailable(error):
        if request.method in {"GET", "HEAD"} and not request.path.startswith(
            ("/static/", "/media/", "/api/")
        ):
            return redirect(url_for("preview"))
        return jsonify(error="Not available on the public preview."), 404

    return app


def create_sandbox():
    os.environ["ROOMIESYNC_PUBLIC_DEMO"] = "1"
    os.environ.pop("ROOMIESYNC_DB", None)
    os.environ.pop("ROOMIESYNC_SECRET", None)
    os.environ["ROOMIESYNC_SKIP_EAGER_APP"] = "1"

    from app import create_app

    return create_app({"PUBLIC_DEMO": True})


def create_beta():
    url = os.environ.get("TURSO_DATABASE_URL", "")
    token = os.environ.get("TURSO_AUTH_TOKEN", "")
    secret = os.environ.get("ROOMIESYNC_SECRET", "")
    if not url.startswith(("turso://", "libsql://")) or not token.strip() or len(secret) < 48:
        raise RuntimeError("Hosted beta needs Turso credentials and a stable secret.")
    os.environ.pop("ROOMIESYNC_PUBLIC_DEMO", None)
    os.environ["ROOMIESYNC_SKIP_EAGER_APP"] = "1"

    from app import create_app

    return create_app()


if os.environ.get("ROOMIESYNC_HOSTED_BETA") == "1":
    application = create_beta()
elif os.environ.get("ROOMIESYNC_ENABLE_HOSTED_SANDBOX") == "1":
    application = create_sandbox()
else:
    application = create_preview()
