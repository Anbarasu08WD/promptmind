import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

import db as dbm
import security
from helpers import (ADMIN_COOKIE, USER_COOKIE, audit, body, client_ip, conn, current_admin, current_user, err,
                     limited, settings, workspace_of)
from mailer import send_mail

bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_FAILS, LOCK_MIN = 5, 15


def _session_cookie(resp, user, kind):
    ttl = 8 * 3600 if kind == "admin" else 7 * 86400
    token = security.sign(settings().secret_key, {"u": user["id"], "sv": user["session_version"], "k": kind}, ttl)
    resp.set_cookie(ADMIN_COOKIE if kind == "admin" else USER_COOKIE, token, max_age=ttl, httponly=True,
                    secure=settings().production, samesite="Strict" if kind == "admin" else "Lax", path="/")
    return resp


def _public(u):
    return {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"]}


@bp.post("/api/auth/signup")
def signup():
    d = body()
    name, email, pw = str(d.get("name", "")).strip(), str(d.get("email", "")).strip().lower(), str(d.get("password", ""))
    if (r := limited(f"signup:{client_ip()}", 10, 3600, "sign-ups")):
        return r
    if not name or len(name) > 80:
        return err("Enter your name (80 characters or fewer).")
    if not EMAIL_RE.match(email) or len(email) > 200:
        return err("Enter a valid email address.")
    if (msg := security.password_error(pw, email, name)):
        return err(msg)
    c = conn()
    if c.one("SELECT id FROM users WHERE email = %s", (email,)):
        return err("An account with this email already exists.", 409)
    uid, wid, ts = dbm.new_id(), dbm.new_id(), dbm.now()
    c.run("INSERT INTO users (id,email,name,password_hash,role,is_active,created_at) VALUES (%s,%s,%s,%s,'USER',%s,%s)",
          (uid, email, name, security.hash_password(pw), True, ts))
    c.run("INSERT INTO workspaces (id,name,owner_id,created_at) VALUES (%s,%s,%s,%s)", (wid, f"{name}'s workspace", uid, ts))
    c.run("INSERT INTO memberships (id,workspace_id,user_id,role,created_at) VALUES (%s,%s,%s,'OWNER',%s)", (dbm.new_id(), wid, uid, ts))
    user = c.one("SELECT * FROM users WHERE id = %s", (uid,))
    return _session_cookie(jsonify(user=_public(user)), user, "user")


def _attempt_login(email, pw, want_admin):
    """Returns (user, error_response). Applies lockout, constant-time checks and generic errors."""
    ip = client_ip()
    if (r := limited(f"login-ip:{ip}", 40, 900, "sign-in attempts")) or (r := limited(f"login:{ip}:{email}", 10, 900, "sign-in attempts")):
        return None, r
    c = conn()
    u = c.one("SELECT * FROM users WHERE email = %s", (email,))
    now = datetime.now(timezone.utc)
    if u and u["locked_until"] and datetime.fromisoformat(u["locked_until"]) > now:
        security.verify_password(pw, None)
        return None, err("This account is temporarily locked after too many failed attempts. Try again later or reset your password.", 429)
    ok = security.verify_password(pw, u["password_hash"] if u else None)
    if not ok:
        if u:
            fails = u["failed_logins"] + 1
            locked = (now + timedelta(minutes=LOCK_MIN)).isoformat() if fails >= MAX_FAILS else None
            c.run("UPDATE users SET failed_logins = %s, locked_until = %s WHERE id = %s", (0 if locked else fails, locked, u["id"]))
        return None, err("Incorrect email or password.", 401)
    is_admin = u["role"] == "ADMIN"
    if want_admin != is_admin:
        # Correct password but wrong door: say where to go instead of pretending it failed.
        return None, err("Admin accounts sign in at /admin/login." if is_admin else "Incorrect email or password.", 403 if is_admin else 401)
    if not u["is_active"]:
        return None, err("This account has been suspended. Contact the site administrator.", 403)
    c.run("UPDATE users SET failed_logins = 0, locked_until = NULL, last_login_at = %s WHERE id = %s", (dbm.now(), u["id"]))
    return u, None


@bp.post("/api/auth/login")
def login():
    d = body()
    u, e = _attempt_login(str(d.get("email", "")).strip().lower(), str(d.get("password", "")), False)
    return e if e else _session_cookie(jsonify(user=_public(u)), u, "user")


@bp.post("/api/admin/login")
def admin_login():
    d = body()
    u, e = _attempt_login(str(d.get("email", "")).strip().lower(), str(d.get("password", "")), True)
    if e:
        return e
    audit(u["id"], "admin.login", u["email"])
    return _session_cookie(jsonify(user=_public(u)), u, "admin")


@bp.post("/api/auth/logout")
def logout():
    resp = jsonify(ok=True)
    resp.delete_cookie(USER_COOKIE, path="/")
    return resp


@bp.post("/api/admin/logout")
def admin_logout():
    resp = jsonify(ok=True)
    resp.delete_cookie(ADMIN_COOKIE, path="/")
    return resp


@bp.get("/api/auth/me")
def me():
    u = current_user()
    if not u:
        return err("Not signed in.", 401)
    ws = workspace_of(u["id"])
    return jsonify(user=_public(u), workspace={"id": ws["id"], "name": ws["name"]} if ws else None)


@bp.post("/api/auth/forgot")
def forgot():
    """Always answers the same way so the form cannot be used to discover which emails have accounts."""
    email = str(body().get("email", "")).strip().lower()
    generic = {"ok": True, "message": "If an account exists for that email, a reset link has been sent. It expires in 30 minutes."}
    if (r := limited(f"forgot-ip:{client_ip()}", 8, 3600, "reset requests")) or (r := limited(f"forgot:{email}", 3, 3600, "reset requests")):
        return r
    c, s = conn(), settings()
    u = c.one("SELECT * FROM users WHERE email = %s", (email,)) if EMAIL_RE.match(email) else None
    if u and u["is_active"]:
        raw, digest = security.new_reset_token()
        c.run("INSERT INTO password_resets (id,user_id,token_hash,expires_at,created_at) VALUES (%s,%s,%s,%s,%s)",
              (dbm.new_id(), u["id"], digest, (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(), dbm.now()))
        link = f"{s.app_url}/reset?token={raw}"
        sent = send_mail(s, u["email"], "Reset your PromptMind password",
                         f"Hi {u['name']},\n\nUse this link to choose a new password. It works once and expires in 30 minutes:\n{link}\n\n"
                         "If you did not ask for this, you can ignore this email.")
        if not sent and not s.production:
            generic["dev_link"] = link  # only in development with no SMTP, so you can test without an email server
    return jsonify(generic)


@bp.post("/api/auth/reset")
def reset():
    d = body()
    token, pw = str(d.get("token", "")), str(d.get("password", ""))
    if (r := limited(f"reset-ip:{client_ip()}", 15, 3600, "attempts")):
        return r
    c = conn()
    row = c.one("SELECT * FROM password_resets WHERE token_hash = %s", (security.sha256(token),)) if token else None
    if (not row or row["used_at"] or datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc)):
        return err("This reset link is invalid or has expired. Request a new one.", 400)
    u = c.one("SELECT * FROM users WHERE id = %s", (row["user_id"],))
    if (msg := security.password_error(pw, u["email"], u["name"])):
        return err(msg)
    c.run("UPDATE users SET password_hash = %s, session_version = session_version + 1, failed_logins = 0, locked_until = NULL WHERE id = %s",
          (security.hash_password(pw), u["id"]))
    c.run("UPDATE password_resets SET used_at = %s WHERE user_id = %s AND used_at IS NULL", (dbm.now(), u["id"]))
    return jsonify(ok=True, message="Password updated. You can sign in now.")


@bp.get("/api/admin/me")
def admin_me():
    a = current_admin()
    return (jsonify(user=_public(a)) if a else err("Not signed in.", 401))
