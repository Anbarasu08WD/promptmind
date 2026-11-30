import csv
import io
import json
import secrets
from datetime import datetime, timedelta, timezone

from flask import Blueprint, Response, jsonify, request

import ai
import db as dbm
import security
from api_prompts import COLS, FROM, insert_prompt, prompt_error, shape, tags_map
from helpers import (USER_COOKIE, body, client_ip, conn, current_user, delete_user, err, limited, login_required, settings,
                     visible_sql, workspace_of)

bp = Blueprint("misc", __name__)


# ---------- AI ----------
@bp.get("/api/ai/status")
@login_required
def ai_status():
    s = settings()
    return jsonify(configured=bool(s.gemini_api_key), models=s.gemini_models, embeddings="gemini" if s.ai_provider == "gemini" and s.gemini_api_key else "local")


def _text():
    t = body().get("body")
    if not isinstance(t, str) or not t.strip():
        return None, err("Write the prompt text first.")
    if len(t) > 20000:
        return None, err("Prompt text must be 20000 characters or fewer.")
    return t, None


@bp.post("/api/ai/lint")
@login_required
def lint():
    t, e = _text()
    return e or jsonify(ai.health_check(t))


@bp.post("/api/ai/improve")
@login_required
def improve():
    t, e = _text()
    if e:
        return e
    if (r := limited(f"ai:{current_user()['id']}", 20, 60, "AI requests")):
        return r
    res = ai.improve_prompt(settings(), t)
    return jsonify(dict(res, original=t, ops=ai.line_diff(t, res["improved"]), health_before=ai.health_check(t)["score"], health_after=ai.health_check(res["improved"])["score"]))


@bp.post("/api/ai/enrich")
@login_required
def enrich():
    t, e = _text()
    if e:
        return e
    if (r := limited(f"ai:{current_user()['id']}", 20, 60, "AI requests")):
        return r
    return jsonify(ai.enrich_prompt(settings(), t))


@bp.post("/api/ai/playground")
@login_required
def playground():
    u, d, s = current_user(), body(), settings()
    if not s.gemini_api_key:
        return err("The playground needs GEMINI_API_KEY to be set on the server.", 503)
    if (r := limited(f"play:{u['id']}", 12, 60, "playground runs")):
        return r
    text = d.get("body")
    if not isinstance(text, str) or not text.strip() or len(text) > 20000:
        return err("Write a prompt up to 20000 characters.")
    models = [m for m in (d.get("models") if isinstance(d.get("models"), list) else [s.gemini_models[0]]) if m in s.gemini_models] or [s.gemini_models[0]]
    values = {k: str(v)[:5000] for k, v in (d.get("variables") or {}).items() if isinstance(v, (str, int, float))} if isinstance(d.get("variables"), dict) else {}
    final = ai.fill_variables(text, values)
    pid = d.get("prompt_id") if isinstance(d.get("prompt_id"), str) else None
    if pid:
        vis, params = visible_sql(u["id"])
        if not conn().one(f"SELECT p.id FROM prompts p WHERE p.id = %s AND {vis}", [pid] + params):
            pid = None
    results = []
    for m in models:
        try:
            r = ai.gemini_generate(s, final, model=m, timeout=45)
            conn().run("INSERT INTO playground_runs (id,prompt_id,user_id,model_id,prompt_sent,response_text,latency_ms,prompt_tokens,completion_tokens,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                       (dbm.new_id(), pid, u["id"], m, final, r["text"], r["latency_ms"], r["prompt_tokens"], r["completion_tokens"], dbm.now()))
            results.append({"model": m, "output": r["text"], "latency_ms": r["latency_ms"], "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"]})
        except ai.GeminiError as e:
            results.append({"model": m, "error": ai.REASONS.get(e.reason, ai.REASONS["provider_error"])})
    return jsonify(results=results)


@bp.get("/api/templates")
@login_required
def templates():
    return jsonify(templates=ai.TEMPLATES)


# ---------- analytics (the user's own real numbers) ----------
@bp.get("/api/analytics")
@login_required
def analytics():
    u, c = current_user(), conn()
    uid = u["id"]
    n = lambda sql, p=(): c.one(sql, p)["n"]
    runs = c.one("SELECT COUNT(*) AS n, COALESCE(SUM(prompt_tokens),0) AS pt, COALESCE(SUM(completion_tokens),0) AS ct FROM playground_runs WHERE user_id = %s", (uid,))
    since = (datetime.now(timezone.utc) - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
    recent = c.all("SELECT created_at, prompt_tokens, completion_tokens FROM playground_runs WHERE user_id = %s AND created_at >= %s", (uid, since.isoformat()))
    trend = []
    for i in range(7):
        day = (since + timedelta(days=i)).date().isoformat()
        todays = [r for r in recent if r["created_at"][:10] == day]
        trend.append({"date": day, "runs": len(todays), "tokens": sum(r["prompt_tokens"] + r["completion_tokens"] for r in todays)})
    return jsonify(
        prompts=n("SELECT COUNT(*) AS n FROM prompts WHERE author_id = %s", (uid,)),
        searches=n("SELECT COUNT(*) AS n FROM search_logs WHERE user_id = %s", (uid,)),
        runs=runs["n"], tokens=int(runs["pt"]) + int(runs["ct"]), trend=trend,
        categories=c.all("SELECT category, COUNT(*) AS n FROM prompts WHERE author_id = %s GROUP BY category ORDER BY n DESC", (uid,)),
        top_tags=c.all("SELECT t.name, COUNT(*) AS n FROM tags t JOIN prompt_tags pt ON pt.tag_id = t.id JOIN prompts p ON p.id = pt.prompt_id WHERE p.author_id = %s GROUP BY t.name ORDER BY n DESC, t.name LIMIT 10", (uid,)),
        most_run=c.all("SELECT p.id, p.title, COUNT(*) AS n FROM playground_runs r JOIN prompts p ON p.id = r.prompt_id WHERE r.user_id = %s GROUP BY p.id, p.title ORDER BY n DESC LIMIT 5", (uid,)),
        recent_searches=c.all("SELECT query, results_count, created_at FROM search_logs WHERE user_id = %s ORDER BY created_at DESC LIMIT 8", (uid,)))


# ---------- API keys ----------
@bp.get("/api/keys")
@login_required
def list_keys():
    rows = conn().all("SELECT id, name, key_prefix, last_used_at, created_at FROM api_keys WHERE user_id = %s AND revoked_at IS NULL ORDER BY created_at DESC", (current_user()["id"],))
    return jsonify(keys=rows)


@bp.post("/api/keys")
@login_required
def create_key():
    u = current_user()
    name = str(body().get("name", "")).strip()
    if not name or len(name) > 60:
        return err("Give the key a name up to 60 characters.")
    if conn().one("SELECT COUNT(*) AS n FROM api_keys WHERE user_id = %s AND revoked_at IS NULL", (u["id"],))["n"] >= 10:
        return err("You can have at most 10 active keys. Revoke one first.")
    raw = "pm_live_" + secrets.token_urlsafe(32)
    conn().run("INSERT INTO api_keys (id,user_id,name,key_prefix,key_hash,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
               (dbm.new_id(), u["id"], name, raw[:12], security.sha256(raw), dbm.now()))
    return jsonify(key=raw, note="Copy this key now. It is stored hashed and cannot be shown again."), 201


@bp.delete("/api/keys/<kid>")
@login_required
def revoke_key(kid):
    if not conn().run("UPDATE api_keys SET revoked_at = %s WHERE id = %s AND user_id = %s AND revoked_at IS NULL", (dbm.now(), kid, current_user()["id"])):
        return err("Key not found.", 404)
    return jsonify(ok=True)


def _bearer_user():
    h = request.headers.get("Authorization", "")
    if not h.startswith("Bearer "):
        return None
    k = conn().one("SELECT k.id, k.user_id FROM api_keys k JOIN users u ON u.id = k.user_id WHERE k.key_hash = %s AND k.revoked_at IS NULL AND u.is_active = %s AND u.role = 'USER'",
                   (security.sha256(h[7:].strip()), True))
    if k:
        conn().run("UPDATE api_keys SET last_used_at = %s WHERE id = %s", (dbm.now(), k["id"]))
    return k


@bp.route("/api/v1/prompts", methods=["GET", "POST"])
def v1_prompts():
    k = _bearer_user()
    if not k:
        return err("Send a valid API key as 'Authorization: Bearer <key>'.", 401)
    if (r := limited(f"v1:{k['id']}", 60, 60, "API requests")):
        return r
    uid = k["user_id"]
    if request.method == "GET":
        vis, params = visible_sql(uid)
        rows = conn().all(f"SELECT {COLS} {FROM} WHERE {vis} AND p.is_archived = %s ORDER BY p.created_at DESC LIMIT 50", params + [False])
        return jsonify(prompts=shape(rows, uid))
    d = body()
    if (m := prompt_error(d, True)):
        return err(m)
    ws = workspace_of(uid)
    pid = insert_prompt(uid, ws["id"], d, d.get("tags") or [])
    return jsonify(id=pid), 201


# ---------- account ----------
@bp.get("/api/workspace")
@login_required
def workspace():
    ws = workspace_of(current_user()["id"])
    members = conn().all("SELECT u.name, u.email, m.role, m.created_at FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.workspace_id = %s ORDER BY m.created_at", (ws["id"],))
    return jsonify(workspace={"name": ws["name"]}, members=members)


@bp.patch("/api/account")
@login_required
def rename():
    name = str(body().get("name", "")).strip()
    if not name or len(name) > 80:
        return err("Enter a name up to 80 characters.")
    conn().run("UPDATE users SET name = %s WHERE id = %s", (name, current_user()["id"]))
    return jsonify(ok=True)


@bp.post("/api/account/password")
@login_required
def change_password():
    u, d = current_user(), body()
    if (r := limited(f"pw:{u['id']}", 5, 900, "attempts")):
        return r
    if not security.verify_password(str(d.get("current", "")), u["password_hash"]):
        return err("Your current password is incorrect.")
    if (m := security.password_error(str(d.get("next", "")), u["email"], u["name"])):
        return err(m)
    conn().run("UPDATE users SET password_hash = %s, session_version = session_version + 1 WHERE id = %s", (security.hash_password(d["next"]), u["id"]))
    fresh = conn().one("SELECT * FROM users WHERE id = %s", (u["id"],))
    resp = jsonify(ok=True)
    resp.set_cookie(USER_COOKIE, security.sign(settings().secret_key, {"u": u["id"], "sv": fresh["session_version"], "k": "user"}, 7 * 86400),
                    max_age=7 * 86400, httponly=True, secure=settings().production, samesite="Lax", path="/")
    return resp


@bp.delete("/api/account")
@login_required
def delete_account():
    u = current_user()
    if (r := limited(f"pw:{u['id']}", 5, 900, "attempts")):
        return r
    if not security.verify_password(str(body().get("password", "")), u["password_hash"]):
        return err("Your password is incorrect.")
    delete_user(u["id"])
    resp = jsonify(ok=True)
    resp.delete_cookie(USER_COOKIE, path="/")
    return resp


# ---------- export / import ----------
def _mine():
    uid = current_user()["id"]
    rows = conn().all(f"SELECT {COLS} {FROM} WHERE p.author_id = %s ORDER BY p.created_at", (uid,))
    tm = tags_map([r["id"] for r in rows])
    return [{"title": r["title"], "body": r["body"], "description": r["description"], "category": r["category"], "difficulty": r["difficulty"],
             "target_model": r["target_model"], "visibility": r["visibility"], "tags": tm[r["id"]], "created_at": r["created_at"]} for r in rows]


@bp.get("/api/export")
@login_required
def export():
    fmt, items = request.args.get("format", "json"), _mine()
    if fmt == "csv":
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["title", "category", "difficulty", "visibility", "tags", "body"])
        for i in items:
            # prefix formula characters so spreadsheets do not run them
            w.writerow([("'" + str(v) if str(v)[:1] in "=+-@" else v) for v in (i["title"], i["category"], i["difficulty"], i["visibility"], ", ".join(i["tags"]), i["body"])])
        data, mime, ext = out.getvalue(), "text/csv", "csv"
    elif fmt == "markdown":
        data = "\n\n".join(f"## {i['title']}\n\n*{i['category']}, {i['difficulty']}*\n\n```\n{i['body']}\n```" for i in items)
        mime, ext = "text/markdown", "md"
    else:
        data, mime, ext = json.dumps({"prompts": items}, indent=2), "application/json", "json"
    return Response(data, mimetype=mime, headers={"Content-Disposition": f"attachment; filename=promptmind-export.{ext}"})


@bp.post("/api/import")
@login_required
def import_prompts():
    u, d = current_user(), body()
    items = d.get("prompts")
    if not isinstance(items, list) or not items:
        return err("Send a JSON object with a non-empty 'prompts' list.")
    if len(items) > 200:
        return err("Import up to 200 prompts at a time.")
    ws, added, skipped = workspace_of(u["id"]), 0, 0
    for it in items:
        if not isinstance(it, dict) or prompt_error(it, True):
            skipped += 1
            continue
        insert_prompt(u["id"], ws["id"], dict(it, visibility=it.get("visibility") if it.get("visibility") in ("PRIVATE", "TEAM") else "PRIVATE"), it.get("tags") or [])
        added += 1
    return jsonify(imported=added, skipped=skipped)
