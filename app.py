import logging
from datetime import datetime
from urllib.parse import urlparse

from flask import Flask, g, jsonify, redirect, render_template, request
from werkzeug.exceptions import HTTPException

import api_admin
import api_auth
import api_misc
import api_prompts
from config import Settings
from db import Database
from helpers import conn, current_admin, current_user

MESSAGES = {
    400: ("Bad request", "The request could not be understood."),
    401: ("Sign in required", "Please sign in to continue."),
    403: ("Not allowed", "You do not have access to this page."),
    404: ("Page not found", "The page you asked for does not exist, or you do not have access to it."),
    405: ("Method not allowed", "That action is not supported here."),
    413: ("Too large", "That upload is too large."),
    429: ("Slow down", "Too many requests. Please wait a moment and try again."),
    500: ("Something went wrong", "An unexpected error happened on our side. It has been logged. Please try again."),
}


def create_app(settings=None, database=None):
    s = settings or Settings()
    s.validate()
    if not s.secret_key:
        s.secret_key = "development-only-secret-do-not-use-in-production"
    if database is None:
        if not s.database_url:
            raise RuntimeError("Set DATABASE_URL to your PostgreSQL connection string, for example "
                               "postgresql://user:password@localhost:5432/promptmind")
        database = Database(s.database_url)
    app = Flask(__name__, static_folder="public/static", static_url_path="/static", template_folder="templates")
    app.config.update(S=s, DB=database, MAX_CONTENT_LENGTH=2 * 1024 * 1024, JSON_SORT_KEYS=False)
    logging.basicConfig(level=logging.INFO)
    for bp in (api_auth.bp, api_prompts.bp, api_misc.bp, api_admin.bp):
        app.register_blueprint(bp)

    # ----- request safety -----
    @app.before_request
    def csrf_guard():
        if request.method in ("GET", "HEAD", "OPTIONS") or not request.path.startswith("/api/") or request.path.startswith("/api/v1/"):
            return None
        origin = request.headers.get("Origin")
        if request.headers.get("X-Requested-With") != "pm" or (origin and urlparse(origin).netloc != request.host):
            return jsonify(error="Cross-site request blocked."), 403

    @app.after_request
    def headers(resp):
        g.ok = resp.status_code < 500
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                                   "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if s.production:
            resp.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        if request.path.startswith(("/api/", "/app", "/admin", "/reset")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.teardown_appcontext
    def release(exc):
        c = g.pop("db", None)
        if c is not None:
            database.release(c, ok=exc is None and g.get("ok", False))

    @app.context_processor
    def site():
        return {"site": {"name": s.operator_name, "email": s.contact_email, "year": datetime.now().year}}

    # ----- pages -----
    @app.get("/")
    def landing():
        return render_template("landing.html")

    @app.get("/login")
    def login_page():
        return redirect("/app") if current_user() else render_template("login.html")

    @app.get("/signup")
    def signup_page():
        return redirect("/app") if current_user() else render_template("signup.html")

    @app.get("/forgot")
    def forgot_page():
        return render_template("forgot.html")

    @app.get("/reset")
    def reset_page():
        return render_template("reset.html")

    @app.get("/privacy")
    def privacy():
        return render_template("privacy.html")

    @app.get("/terms")
    def terms():
        return render_template("terms.html")

    @app.get("/app")
    @app.get("/app/<path:rest>")
    def user_app(rest=None):
        return render_template("app.html") if current_user() else redirect("/login")

    @app.get("/admin")
    def admin_home():
        return render_template("admin.html") if current_admin() else redirect("/admin/login")

    @app.get("/admin/login")
    def admin_login_page():
        return redirect("/admin") if current_admin() else render_template("admin_login.html")

    @app.get("/healthz")
    def health():
        conn().one("SELECT 1 AS ok")
        return jsonify(status="ok")

    # ----- errors (JSON for the API, a designed page for browsers) -----
    @app.errorhandler(Exception)
    def on_error(e):
        if isinstance(e, HTTPException):
            code = e.code or 500
        else:
            code = 500
            app.logger.exception("Unhandled error on %s %s", request.method, request.path)
        title, text = MESSAGES.get(code, MESSAGES[500])
        if request.path.startswith("/api/"):
            return jsonify(error=text), code
        return render_template("error.html", code=code, title=title, text=text), code

    return app


# Vercel looks for a top-level `app`. It is only created there, so tests and local runs are unaffected.
import os  # noqa: E402
if os.environ.get("VERCEL"):
    app = create_app()
