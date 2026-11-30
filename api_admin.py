from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

from helpers import admin_required, audit, body, conn, current_admin, delete_user, err, settings

bp = Blueprint("admin", __name__)


@bp.get("/api/admin/stats")
@admin_required
def stats():
    c = conn()
    n = lambda sql, p=(): c.one(sql, p)["n"]
    since = (datetime.now(timezone.utc) - timedelta(days=13)).replace(hour=0, minute=0, second=0, microsecond=0)
    signups = c.all("SELECT created_at FROM users WHERE created_at >= %s", (since.isoformat(),))
    trend = [{"date": (since + timedelta(days=i)).date().isoformat(), "signups": 0} for i in range(14)]
    for r in signups:
        for t in trend:
            if t["date"] == r["created_at"][:10]:
                t["signups"] += 1
    return jsonify(
        users=n("SELECT COUNT(*) AS n FROM users WHERE role = 'USER'"), suspended=n("SELECT COUNT(*) AS n FROM users WHERE role = 'USER' AND is_active = %s", (False,)),
        new_7d=n("SELECT COUNT(*) AS n FROM users WHERE role = 'USER' AND created_at >= %s", ((datetime.now(timezone.utc) - timedelta(days=7)).isoformat(),)),
        prompts=n("SELECT COUNT(*) AS n FROM prompts"), public_prompts=n("SELECT COUNT(*) AS n FROM prompts WHERE visibility = 'PUBLIC'"),
        runs=n("SELECT COUNT(*) AS n FROM playground_runs"), searches=n("SELECT COUNT(*) AS n FROM search_logs"),
        ai_configured=bool(settings().gemini_api_key), signups=trend)


@bp.get("/api/admin/users")
@admin_required
def users():
    q = request.args.get("q", "").strip().lower()[:100]
    like = f"%{q}%"
    rows = conn().all("SELECT u.id, u.email, u.name, u.role, u.is_active, u.created_at, u.last_login_at, "
                      "(SELECT COUNT(*) FROM prompts p WHERE p.author_id = u.id) AS prompt_count FROM users u "
                      "WHERE LOWER(u.email) LIKE %s OR LOWER(u.name) LIKE %s ORDER BY u.created_at DESC LIMIT 100", (like, like))
    for r in rows:
        r["is_active"] = bool(r["is_active"])
    return jsonify(users=rows)


def _target(uid):
    t = conn().one("SELECT * FROM users WHERE id = %s", (uid,))
    if not t:
        return None, err("User not found.", 404)
    if t["role"] == "ADMIN":
        return None, err("Admin accounts cannot be changed from here.", 403)
    return t, None


@bp.patch("/api/admin/users/<uid>")
@admin_required
def set_active(uid):
    t, e = _target(uid)
    if e:
        return e
    value = body().get("is_active")
    if not isinstance(value, bool):
        return err("is_active must be true or false.")
    # Bumping session_version signs the user out everywhere when they are suspended.
    conn().run("UPDATE users SET is_active = %s, session_version = session_version + 1 WHERE id = %s", (value, uid))
    audit(current_admin()["id"], "user.activate" if value else "user.suspend", t["email"])
    return jsonify(ok=True)


@bp.delete("/api/admin/users/<uid>")
@admin_required
def remove(uid):
    t, e = _target(uid)
    if e:
        return e
    audit(current_admin()["id"], "user.delete", t["email"])
    delete_user(uid)
    return jsonify(ok=True)


@bp.get("/api/admin/audit")
@admin_required
def audit_log():
    return jsonify(entries=conn().all("SELECT a.action, a.target, a.created_at, u.email AS actor FROM audit_log a LEFT JOIN users u ON u.id = a.actor_id ORDER BY a.created_at DESC LIMIT 30"))
