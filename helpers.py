"""Request helpers: database access, authentication decorators and JSON utilities."""
from functools import wraps

from flask import current_app, g, jsonify, request

import db as dbm
import security

USER_COOKIE = "pm_session"
ADMIN_COOKIE = "pm_admin"


def settings():
    return current_app.config["S"]


def conn():
    if "db" not in g:
        g.db = current_app.config["DB"].acquire()
    return g.db


def err(message, status=400, **extra):
    return jsonify(error=message, **extra), status


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def client_ip():
    """The connecting address. X-Forwarded-For is only believed when TRUST_PROXY=1 (a proxy you control appends
    the real address last), because otherwise a client could invent it to dodge rate limits."""
    if settings().trust_proxy and request.headers.get("X-Forwarded-For"):
        return request.headers["X-Forwarded-For"].split(",")[-1].strip()
    return request.remote_addr or "local"


def limited(key, max_hits, window_s, what="requests"):
    ok, wait = security.rate_limit(key, max_hits, window_s)
    return None if ok else err(f"Too many {what}. Try again in {wait} seconds.", 429)


def _load(cookie, kind):
    token = request.cookies.get(cookie)
    data = security.unsign(settings().secret_key, token) if token else None
    if not data or data.get("k") != kind:
        return None
    u = conn().one("SELECT * FROM users WHERE id = %s", (data.get("u"),))
    if not u or not u["is_active"] or u["session_version"] != data.get("sv"):
        return None
    if kind == "admin" and u["role"] != "ADMIN":
        return None
    if kind == "user" and u["role"] == "ADMIN":
        return None
    return u


def current_user():
    if "_user" not in g:
        g._user = _load(USER_COOKIE, "user")
    return g._user


def current_admin():
    if "_admin" not in g:
        g._admin = _load(ADMIN_COOKIE, "admin")
    return g._admin


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not current_user():
            return err("Please sign in.", 401)
        return f(*a, **kw)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not current_admin():
            return err("Admin sign-in required.", 401)
        return f(*a, **kw)
    return wrapper


def workspace_of(uid):
    return conn().one(
        "SELECT w.* FROM workspaces w JOIN memberships m ON m.workspace_id = w.id WHERE m.user_id = %s ORDER BY m.created_at LIMIT 1", (uid,))


def visible_sql(uid, alias="p"):
    """SQL fragment and params for prompts the user may read: own, PUBLIC, or TEAM in a shared workspace."""
    sql = (f"({alias}.author_id = %s OR {alias}.visibility = 'PUBLIC' OR ({alias}.visibility = 'TEAM' AND "
           f"{alias}.workspace_id IN (SELECT workspace_id FROM memberships WHERE user_id = %s)))")
    return sql, [uid, uid]


def audit(actor_id, action, target="", detail=""):
    conn().run("INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) VALUES (%s,%s,%s,%s,%s,%s)",
               (dbm.new_id(), actor_id, action, target, detail[:500], dbm.now()))


def delete_user(uid):
    """Removes a user and everything they own. Workspaces cascade to prompts, collections and memberships."""
    c = conn()
    c.run("DELETE FROM workspaces WHERE owner_id = %s", (uid,))
    c.run("DELETE FROM users WHERE id = %s", (uid,))
