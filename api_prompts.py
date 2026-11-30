import json
import re
import time

from flask import Blueprint, jsonify, request

import ai
import db as dbm
import search as searchmod
from helpers import body, conn, current_user, err, limited, login_required, settings, visible_sql, workspace_of

bp = Blueprint("prompts", __name__)
COLS = ("p.id,p.workspace_id,p.author_id,p.title,p.body,p.description,p.category,p.target_model,p.difficulty,p.visibility,"
        "p.is_archived,p.forks_count,p.upvotes_count,p.current_version,p.created_at,p.updated_at,u.name AS author_name")
FROM = "FROM prompts p JOIN users u ON u.id = p.author_id"
VISIBILITY = ("PRIVATE", "TEAM", "PUBLIC")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def prompt_error(d, require_body=False):
    def bad(v, mx):
        return v is not None and not (isinstance(v, str) and len(v) <= mx)
    if require_body and not (isinstance(d.get("body"), str) and d["body"].strip()):
        return "Write the prompt text first."
    for key, mx, label in (("title", 200, "Title"), ("body", 20000, "Prompt text"), ("description", 2000, "Description"),
                           ("change_summary", 500, "Change note"), ("category", 50, "Category"), ("difficulty", 20, "Difficulty")):
        if bad(d.get(key), mx):
            return f"{label} must be text up to {mx} characters."
    if d.get("visibility") is not None and d["visibility"] not in VISIBILITY:
        return "Visibility must be PRIVATE, TEAM or PUBLIC."
    t = d.get("tags")
    if t is not None and (not isinstance(t, list) or len(t) > 15 or any(not isinstance(x, str) or len(x) > 50 for x in t)):
        return "Tags must be a list of up to 15 short words."
    return None


def tags_map(ids):
    if not ids:
        return {}
    out = {i: [] for i in ids}
    for r in conn().all(f"SELECT pt.prompt_id, t.name FROM prompt_tags pt JOIN tags t ON t.id = pt.tag_id WHERE pt.prompt_id IN ({dbm.ph(len(ids))}) ORDER BY t.name", ids):
        out[r["prompt_id"]].append(r["name"])
    return out


def fav_set(uid, ids):
    if not ids:
        return set()
    return {r["prompt_id"] for r in conn().all(f"SELECT prompt_id FROM favorites WHERE user_id = %s AND prompt_id IN ({dbm.ph(len(ids))})", [uid] + list(ids))}


def shape(rows, uid, extra=None):
    ids = [r["id"] for r in rows]
    tm, fs = tags_map(ids), fav_set(uid, ids)
    out = []
    for r in rows:
        d = {k: r[k] for k in ("id", "title", "body", "description", "category", "target_model", "difficulty", "visibility", "forks_count",
                               "upvotes_count", "current_version", "created_at", "updated_at", "author_name")}
        d.update(is_archived=bool(r["is_archived"]), tags=tm[r["id"]], is_favorite=r["id"] in fs, is_owner=r["author_id"] == uid,
                 variables=ai.variables(r["body"]), tokens=ai.estimate_tokens(r["body"]))
        if extra and r["id"] in extra:
            d.update(extra[r["id"]])
        out.append(d)
    return out


def get_visible(pid, uid):
    vis, params = visible_sql(uid)
    return conn().one(f"SELECT {COLS} {FROM} WHERE p.id = %s AND {vis}", [pid] + params)


def embeddings(title, text, description="", tags=()):
    full = f"{title}\n{description or ''}\n{text}\nTags: {' '.join(tags)}"
    local = json.dumps(ai.local_embed(full))
    remote = None
    s = settings()
    if s.ai_provider == "gemini" and s.gemini_api_key:
        try:
            remote = json.dumps(ai.gemini_embed(s, full))
        except ai.GeminiError:
            remote = None
    return local, remote


def save_tags(pid, names):
    c = conn()
    c.run("DELETE FROM prompt_tags WHERE prompt_id = %s", (pid,))
    for name in dict.fromkeys(n.strip().lower() for n in names if n.strip()):
        t = c.one("SELECT id FROM tags WHERE name = %s", (name,))
        tid = t["id"] if t else dbm.new_id()
        if not t:
            c.run("INSERT INTO tags (id, name) VALUES (%s,%s)", (tid, name))
        c.run("INSERT INTO prompt_tags (prompt_id, tag_id) VALUES (%s,%s)", (pid, tid))


def similar(uid, text, exclude_id=None, threshold=0.88, limit=3):
    vec = ai.local_embed(text)
    vis, params = visible_sql(uid)
    rows = conn().all(f"SELECT p.id, p.title, p.embedding FROM prompts p WHERE {vis} AND p.is_archived = %s AND p.embedding IS NOT NULL LIMIT 2000", params + [False])
    hits = [(searchmod.cosine(vec, json.loads(r["embedding"])), r) for r in rows if r["id"] != exclude_id]
    hits = sorted((h for h in hits if h[0] >= threshold), key=lambda h: -h[0])[:limit]
    return [{"id": r["id"], "title": r["title"], "match": round(s * 100)} for s, r in hits]


def insert_prompt(uid, wid, d, tags):
    """Inserts a prompt and version 1. Returns the new id."""
    c, ts, pid = conn(), dbm.now(), dbm.new_id()
    text = d["body"].strip()
    guess = ai.rule_enrich(text)
    title = (d.get("title") or "").strip() or guess["title"]
    local, remote = embeddings(title, text, d.get("description"), tags)
    c.run("INSERT INTO prompts (id,workspace_id,author_id,title,body,description,category,target_model,difficulty,visibility,is_archived,"
          "forks_count,upvotes_count,current_version,embedding,embedding_ai,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,1,%s,%s,%s,%s)",
          (pid, wid, uid, title, text, d.get("description") or None, d.get("category") or guess["category"], d.get("target_model") or "All Models",
           d.get("difficulty") or guess["difficulty"], d.get("visibility") or "PRIVATE", False, local, remote, ts, ts))
    c.run("INSERT INTO prompt_versions (id,prompt_id,version_number,title,body,description,change_summary,author_id,created_at) VALUES (%s,%s,1,%s,%s,%s,%s,%s,%s)",
          (dbm.new_id(), pid, title, text, d.get("description") or None, "Created", uid, ts))
    save_tags(pid, tags if tags else guess["tags"])
    return pid


@bp.get("/api/prompts")
@login_required
def list_prompts():
    u, a, c = current_user(), request.args, conn()
    q = a.get("q", "").strip()[:500]
    vis, params = visible_sql(u["id"])
    where, params = [vis, "p.is_archived = %s"], params + [False]
    scope = a.get("scope", "mine")
    if scope == "mine":
        where.append("p.author_id = %s"); params.append(u["id"])
    elif scope == "public":
        where.append("p.visibility = 'PUBLIC'")
    if a.get("category"):
        where.append("p.category = %s"); params.append(a["category"][:50])
    if a.get("tag"):
        where.append("p.id IN (SELECT pt.prompt_id FROM prompt_tags pt JOIN tags t ON t.id = pt.tag_id WHERE t.name = %s)"); params.append(a["tag"][:50].lower())
    if a.get("favorites") == "1":
        where.append("p.id IN (SELECT prompt_id FROM favorites WHERE user_id = %s)"); params.append(u["id"])
    if a.get("collection"):
        where.append("p.id IN (SELECT cp.prompt_id FROM collection_prompts cp JOIN collections c ON c.id = cp.collection_id WHERE cp.collection_id = %s AND "
                     "(c.author_id = %s OR (c.is_private = %s AND c.workspace_id IN (SELECT workspace_id FROM memberships WHERE user_id = %s))))")
        params += [a["collection"], u["id"], False, u["id"]]
    clause = " AND ".join(where)
    if q:
        started = time.time()
        rows = c.all(f"SELECT {COLS}, p.embedding, p.embedding_ai {FROM} WHERE {clause} LIMIT 3000", params)
        tm = tags_map([r["id"] for r in rows])
        docs = [dict(r, tags=tm[r["id"]]) for r in rows]
        qv = None
        s = settings()
        if s.ai_provider == "gemini" and s.gemini_api_key:
            try:
                qv = ai.gemini_embed(s, q)
            except ai.GeminiError:
                qv = None
        hits = searchmod.search(docs, q, qv, limit=30)
        by_id = {r["id"]: r for r in rows}
        ordered = [by_id[h["id"]] for h in hits]
        c.run("INSERT INTO search_logs (id,user_id,query,results_count,execution_ms,created_at) VALUES (%s,%s,%s,%s,%s,%s)",
              (dbm.new_id(), u["id"], q, len(hits), int((time.time() - started) * 1000), dbm.now()))
        return jsonify(prompts=shape(ordered, u["id"], {h["id"]: {"match": h["match"]} for h in hits}), total=len(hits), query=q)
    order = {"updated": "p.updated_at DESC", "votes": "p.upvotes_count DESC, p.created_at DESC"}.get(a.get("sort"), "p.created_at DESC")
    try:
        limit, offset = min(max(int(a.get("limit", 40)), 1), 100), max(int(a.get("offset", 0)), 0)
    except ValueError:
        return err("limit and offset must be numbers.")
    total = c.one(f"SELECT COUNT(*) AS n {FROM} WHERE {clause}", params)["n"]
    rows = c.all(f"SELECT {COLS} {FROM} WHERE {clause} ORDER BY {order} LIMIT %s OFFSET %s", params + [limit, offset])
    return jsonify(prompts=shape(rows, u["id"]), total=total)


@bp.post("/api/prompts")
@login_required
def create_prompt():
    u, d = current_user(), body()
    if (r := limited(f"write:{u['id']}", 120, 60, "saves")):
        return r
    if (m := prompt_error(d, True)):
        return err(m)
    ws = workspace_of(u["id"])
    if not ws:
        return err("No workspace found for this account.", 400)
    pid = insert_prompt(u["id"], ws["id"], d, d.get("tags") or [])
    row = get_visible(pid, u["id"])
    dup = similar(u["id"], row["body"], exclude_id=pid)
    return jsonify(prompt=shape([row], u["id"])[0], similar=dup), 201


@bp.post("/api/prompts/check")
@login_required
def check_duplicates():
    d = body()
    text = d.get("body", "")
    if not isinstance(text, str) or len(text) > 20000:
        return err("Prompt text is required and must be under 20000 characters.")
    return jsonify(similar=similar(current_user()["id"], text, exclude_id=d.get("exclude_id")) if text.strip() else [])


@bp.get("/api/prompts/<pid>")
@login_required
def get_prompt(pid):
    u = current_user()
    row = get_visible(pid, u["id"])
    if not row:
        return err("Prompt not found.", 404)
    versions = conn().all("SELECT pv.version_number, pv.change_summary, pv.created_at, usr.name AS author_name FROM prompt_versions pv "
                          "LEFT JOIN users usr ON usr.id = pv.author_id WHERE pv.prompt_id = %s ORDER BY pv.version_number DESC", (pid,))
    return jsonify(prompt=shape([row], u["id"])[0], versions=versions, health=ai.health_check(row["body"]))


@bp.put("/api/prompts/<pid>")
@login_required
def update_prompt(pid):
    u, d, c = current_user(), body(), conn()
    row = get_visible(pid, u["id"])
    if not row:
        return err("Prompt not found.", 404)
    if row["author_id"] != u["id"]:
        return err("Only the author can edit this prompt.", 403)
    if (r := limited(f"write:{u['id']}", 120, 60, "saves")):
        return r
    if not isinstance(d.get("expected_version"), int):
        return err("expected_version is required so edits cannot overwrite each other.")
    if (m := prompt_error(d)):
        return err(m)
    title = (d.get("title") if d.get("title") is not None else row["title"]).strip() or row["title"]
    text = (d.get("body") if d.get("body") is not None else row["body"]).strip()
    if not text:
        return err("Prompt text cannot be empty.")
    desc = d.get("description") if "description" in d else row["description"]
    tags = d["tags"] if d.get("tags") is not None else tags_map([pid])[pid]
    local, remote = embeddings(title, text, desc, tags)
    new_v, ts = row["current_version"] + 1, dbm.now()
    changed = c.run("UPDATE prompts SET title=%s, body=%s, description=%s, category=%s, target_model=%s, difficulty=%s, visibility=%s, "
                    "current_version=%s, embedding=%s, embedding_ai=%s, updated_at=%s WHERE id=%s AND current_version=%s",
                    (title, text, desc or None, d.get("category") or row["category"], d.get("target_model") or row["target_model"],
                     d.get("difficulty") or row["difficulty"], d.get("visibility") or row["visibility"], new_v, local, remote, ts, pid, d["expected_version"]))
    if not changed:
        return err("This prompt was changed somewhere else. Reload it and try again.", 409)
    c.run("INSERT INTO prompt_versions (id,prompt_id,version_number,title,body,description,change_summary,author_id,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
          (dbm.new_id(), pid, new_v, title, text, desc or None, (d.get("change_summary") or "Edited").strip() or "Edited", u["id"], ts))
    if d.get("tags") is not None:
        save_tags(pid, tags)
    return jsonify(prompt=shape([get_visible(pid, u["id"])], u["id"])[0])


@bp.delete("/api/prompts/<pid>")
@login_required
def delete_prompt(pid):
    u = current_user()
    row = get_visible(pid, u["id"])
    if not row:
        return err("Prompt not found.", 404)
    if row["author_id"] != u["id"]:
        return err("Only the author can delete this prompt.", 403)
    conn().run("DELETE FROM prompts WHERE id = %s", (pid,))
    return jsonify(ok=True)


@bp.get("/api/prompts/<pid>/diff")
@login_required
def diff_versions(pid):
    u = current_user()
    row = get_visible(pid, u["id"])
    if not row:
        return err("Prompt not found.", 404)

    def side(v):
        if v == "current":
            return {"version": row["current_version"], "title": row["title"], "body": row["body"]}
        if not str(v).isdigit():
            return None
        r = conn().one("SELECT version_number, title, body FROM prompt_versions WHERE prompt_id = %s AND version_number = %s", (pid, int(v)))
        return {"version": r["version_number"], "title": r["title"], "body": r["body"]} if r else None
    a, b = side(request.args.get("a", "")), side(request.args.get("b", "current"))
    if not a or not b:
        return err("Version not found.", 404)
    return jsonify(a=a, b=b, ops=ai.line_diff(a["body"], b["body"]))


@bp.post("/api/prompts/<pid>/rollback")
@login_required
def rollback(pid):
    u, c = current_user(), conn()
    row = get_visible(pid, u["id"])
    if not row:
        return err("Prompt not found.", 404)
    if row["author_id"] != u["id"]:
        return err("Only the author can restore versions.", 403)
    v = body().get("version")
    old = c.one("SELECT * FROM prompt_versions WHERE prompt_id = %s AND version_number = %s", (pid, v)) if isinstance(v, int) else None
    if not old:
        return err("Version not found.", 404)
    new_v, ts = row["current_version"] + 1, dbm.now()
    local, remote = embeddings(old["title"], old["body"], old["description"], tags_map([pid])[pid])
    if not c.run("UPDATE prompts SET title=%s, body=%s, description=%s, current_version=%s, embedding=%s, embedding_ai=%s, updated_at=%s WHERE id=%s AND current_version=%s",
                 (old["title"], old["body"], old["description"], new_v, local, remote, ts, pid, row["current_version"])):
        return err("This prompt was changed somewhere else. Reload it and try again.", 409)
    c.run("INSERT INTO prompt_versions (id,prompt_id,version_number,title,body,description,change_summary,author_id,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
          (dbm.new_id(), pid, new_v, old["title"], old["body"], old["description"], f"Restored version {v}", u["id"], ts))
    return jsonify(prompt=shape([get_visible(pid, u["id"])], u["id"])[0])


@bp.post("/api/prompts/<pid>/favorite")
@login_required
def favorite(pid):
    u, c = current_user(), conn()
    value = body().get("value")
    if not isinstance(value, bool):
        return err("value must be true or false.")
    if not get_visible(pid, u["id"]):
        return err("Prompt not found.", 404)
    c.run("DELETE FROM favorites WHERE prompt_id = %s AND user_id = %s", (pid, u["id"]))
    if value:
        c.run("INSERT INTO favorites (prompt_id, user_id) VALUES (%s,%s)", (pid, u["id"]))
    return jsonify(is_favorite=value)


@bp.post("/api/prompts/<pid>/vote")
@login_required
def vote(pid):
    u, c = current_user(), conn()
    row = get_visible(pid, u["id"])
    if not row or row["visibility"] != "PUBLIC":
        return err("Only public prompts can be upvoted.", 404)
    if row["author_id"] == u["id"]:
        return err("You cannot upvote your own prompt.", 400)
    had = c.one("SELECT 1 AS x FROM votes WHERE prompt_id = %s AND user_id = %s", (pid, u["id"]))
    c.run("DELETE FROM votes WHERE prompt_id = %s AND user_id = %s", (pid, u["id"]))
    if not had:
        c.run("INSERT INTO votes (prompt_id, user_id) VALUES (%s,%s)", (pid, u["id"]))
    c.run("UPDATE prompts SET upvotes_count = (SELECT COUNT(*) FROM votes WHERE prompt_id = %s) WHERE id = %s", (pid, pid))
    return jsonify(voted=not had, upvotes_count=c.one("SELECT upvotes_count FROM prompts WHERE id = %s", (pid,))["upvotes_count"])


@bp.post("/api/prompts/<pid>/fork")
@login_required
def fork(pid):
    u, c = current_user(), conn()
    row = get_visible(pid, u["id"])
    if not row:
        return err("Prompt not found.", 404)
    ws = workspace_of(u["id"])
    new = insert_prompt(u["id"], ws["id"], {"title": f"Copy of {row['title']}"[:200], "body": row["body"], "description": row["description"],
                                            "category": row["category"], "target_model": row["target_model"], "difficulty": row["difficulty"],
                                            "visibility": "PRIVATE"}, tags_map([pid])[pid])
    c.run("UPDATE prompts SET forks_count = forks_count + 1 WHERE id = %s", (pid,))
    return jsonify(prompt=shape([get_visible(new, u["id"])], u["id"])[0]), 201


@bp.get("/api/tags")
@login_required
def my_tags():
    rows = conn().all("SELECT t.name, COUNT(*) AS n FROM tags t JOIN prompt_tags pt ON pt.tag_id = t.id JOIN prompts p ON p.id = pt.prompt_id "
                      "WHERE p.author_id = %s GROUP BY t.name ORDER BY n DESC, t.name LIMIT 50", (current_user()["id"],))
    return jsonify(tags=rows)


# ---------- collections ----------
def _coll_visible(cid, uid):
    return conn().one("SELECT * FROM collections c WHERE c.id = %s AND (c.author_id = %s OR (c.is_private = %s AND c.workspace_id IN "
                      "(SELECT workspace_id FROM memberships WHERE user_id = %s)))", (cid, uid, False, uid))


def _coll(r):
    return {"id": r["id"], "name": r["name"], "description": r["description"], "color": r["color"], "is_private": bool(r["is_private"]),
            "prompt_count": r.get("prompt_count", 0), "is_owner": r.get("is_owner", True)}


@bp.get("/api/collections")
@login_required
def list_collections():
    u = current_user()
    rows = conn().all("SELECT c.*, (SELECT COUNT(*) FROM collection_prompts cp WHERE cp.collection_id = c.id) AS prompt_count FROM collections c "
                      "WHERE c.author_id = %s OR (c.is_private = %s AND c.workspace_id IN (SELECT workspace_id FROM memberships WHERE user_id = %s)) "
                      "ORDER BY c.created_at DESC", (u["id"], False, u["id"]))
    return jsonify(collections=[_coll(dict(r, is_owner=r["author_id"] == u["id"])) for r in rows])


@bp.post("/api/collections")
@login_required
def create_collection():
    u, d = current_user(), body()
    name = str(d.get("name", "")).strip()
    if not name or len(name) > 100:
        return err("A collection name up to 100 characters is required.")
    if len(str(d.get("description") or "")) > 1000 or not HEX.match(str(d.get("color", "#2A9D8A"))):
        return err("Description is too long or the colour is not a hex value.")
    ws, cid = workspace_of(u["id"]), dbm.new_id()
    conn().run("INSERT INTO collections (id,workspace_id,author_id,name,description,color,is_private,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
               (cid, ws["id"], u["id"], name, d.get("description") or None, d.get("color", "#2A9D8A"), bool(d.get("is_private", True)), dbm.now()))
    return jsonify(collection=_coll(conn().one("SELECT *, 0 AS prompt_count FROM collections WHERE id = %s", (cid,)))), 201


@bp.get("/api/collections/<cid>")
@login_required
def get_collection(cid):
    u = current_user()
    c = _coll_visible(cid, u["id"])
    if not c:
        return err("Collection not found.", 404)
    vis, params = visible_sql(u["id"])
    rows = conn().all(f"SELECT {COLS} {FROM} JOIN collection_prompts cp ON cp.prompt_id = p.id WHERE cp.collection_id = %s AND {vis} ORDER BY cp.sort_order, p.title", [cid] + params)
    return jsonify(collection=_coll(dict(c, prompt_count=len(rows), is_owner=c["author_id"] == u["id"])), prompts=shape(rows, u["id"]))


@bp.put("/api/collections/<cid>")
@login_required
def update_collection(cid):
    u, d = current_user(), body()
    c = conn().one("SELECT * FROM collections WHERE id = %s AND author_id = %s", (cid, u["id"]))
    if not c:
        return err("Collection not found.", 404)
    name = str(d.get("name", c["name"])).strip()
    if not name or len(name) > 100 or len(str(d.get("description") or "")) > 1000:
        return err("Check the name and description length.")
    conn().run("UPDATE collections SET name=%s, description=%s, is_private=%s WHERE id=%s",
               (name, d.get("description", c["description"]) or None, bool(d.get("is_private", c["is_private"])), cid))
    return jsonify(ok=True)


@bp.delete("/api/collections/<cid>")
@login_required
def delete_collection(cid):
    if not conn().run("DELETE FROM collections WHERE id = %s AND author_id = %s", (cid, current_user()["id"])):
        return err("Collection not found.", 404)
    return jsonify(ok=True)


@bp.post("/api/collections/<cid>/prompts")
@login_required
def collection_add(cid):
    u, pid = current_user(), body().get("prompt_id")
    if not conn().one("SELECT id FROM collections WHERE id = %s AND author_id = %s", (cid, u["id"])):
        return err("Collection not found.", 404)
    if not isinstance(pid, str) or not get_visible(pid, u["id"]):
        return err("Prompt not found.", 404)
    if not conn().one("SELECT id FROM collection_prompts WHERE collection_id = %s AND prompt_id = %s", (cid, pid)):
        conn().run("INSERT INTO collection_prompts (id,collection_id,prompt_id,sort_order) VALUES (%s,%s,%s,0)", (dbm.new_id(), cid, pid))
    return jsonify(ok=True)


@bp.delete("/api/collections/<cid>/prompts/<pid>")
@login_required
def collection_remove(cid, pid):
    if not conn().one("SELECT id FROM collections WHERE id = %s AND author_id = %s", (cid, current_user()["id"])):
        return err("Collection not found.", 404)
    conn().run("DELETE FROM collection_prompts WHERE collection_id = %s AND prompt_id = %s", (cid, pid))
    return jsonify(ok=True)
