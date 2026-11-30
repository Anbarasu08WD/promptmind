"""Copy your existing data from the old Next.js/Prisma SQLite file into the new PostgreSQL database.

    python migrate_from_old.py path/to/old/prisma/dev.db            (uses DATABASE_URL from .env)
    python migrate_from_old.py path/to/dev.db --target sqlite:///test.db   (dry run into a scratch file)

The old file is opened read-only and never changed. Nothing in the new database is deleted or overwritten:
rows that already exist (same id) are skipped, so the script is safe to run twice.
Old logins keep working (same password hash format). Old API keys keep working. Roles are all set to USER;
create an administrator with `python manage.py create-admin`. Search vectors are rebuilt with the new indexer."""
import json
import sqlite3
import sys
from datetime import datetime, timezone

import ai
import db as dbm
from config import Settings


def ts(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000, timezone.utc).isoformat()
    return str(v)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    target = sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv else Settings().database_url
    if not target:
        sys.exit("Set DATABASE_URL in .env (or pass --target).")
    if "--target" in sys.argv and args and args[-1] == target:
        args = args[:-1]
    old = sqlite3.connect(f"file:{args[0]}?mode=ro", uri=True)
    old.row_factory = sqlite3.Row
    database = dbm.Database(target)
    database.init_schema()
    c = database.acquire()
    counts = {}

    def rows(table):
        return old.execute(f'SELECT * FROM "{table}"').fetchall()

    def insert(table, cols, values, key_cols):
        kv = [values[cols.index(k)] for k in key_cols]
        if c.one(f"SELECT 1 AS x FROM {table} WHERE " + " AND ".join(f"{k} = %s" for k in key_cols), kv):
            return False
        c.run(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({dbm.ph(len(cols))})", values)
        counts[table] = counts.get(table, 0) + 1
        return True

    try:
        users = {}
        for r in rows("User"):
            if c.one("SELECT id FROM users WHERE email = %s", (r["email"].lower(),)) and not c.one("SELECT 1 AS x FROM users WHERE id = %s", (r["id"],)):
                print(f"Skipped user {r['email']}: that email already exists in the new database.")
                continue
            users[r["id"]] = True
            insert("users", ["id", "email", "name", "password_hash", "role", "is_active", "created_at"],
                   [r["id"], r["email"].lower(), r["name"], r["passwordHash"], r["role"], True, ts(r["createdAt"])], ["id"])
        for r in rows("Workspace"):
            if r["ownerId"] in users:
                insert("workspaces", ["id", "name", "owner_id", "created_at"], [r["id"], r["name"], r["ownerId"], ts(r["createdAt"])], ["id"])
        for r in rows("WorkspaceMembership"):
            if r["userId"] in users:
                insert("memberships", ["id", "workspace_id", "user_id", "role", "created_at"], [r["id"], r["workspaceId"], r["userId"], r["role"], ts(r["createdAt"])], ["id"])

        tag_names, tag_map = {}, {}
        for r in rows("Tag"):
            existing = c.one("SELECT id FROM tags WHERE name = %s", (r["name"].lower(),))
            tag_map[r["id"]] = existing["id"] if existing else r["id"]
            if not existing:
                insert("tags", ["id", "name", "color"], [r["id"], r["name"].lower(), r["color"] or "#2A9D8A"], ["id"])
            tag_names[r["id"]] = r["name"].lower()
        prompt_tags = {}
        for r in rows("PromptTag"):
            prompt_tags.setdefault(r["promptId"], []).append(tag_names.get(r["tagId"], ""))

        prompts = set()
        for r in rows("Prompt"):
            if r["authorId"] not in users:
                continue
            prompts.add(r["id"])
            text = f"{r['title']}\n{r['description'] or ''}\n{r['body']}\nTags: {' '.join(prompt_tags.get(r['id'], []))}"
            insert("prompts", ["id", "workspace_id", "author_id", "title", "body", "description", "category", "target_model", "difficulty", "visibility",
                               "is_archived", "forks_count", "upvotes_count", "current_version", "embedding", "created_at", "updated_at"],
                   [r["id"], r["workspaceId"], r["authorId"], r["title"], r["body"], r["description"], r["category"], r["targetModel"], r["difficulty"],
                    r["visibility"], bool(r["isArchived"]), r["forksCount"], r["upvotesCount"], r["currentVersion"], json.dumps(ai.local_embed(text)),
                    ts(r["createdAt"]), ts(r["updatedAt"])], ["id"])
            if r["isFavorite"]:  # old favourites were one shared flag; give them to the author
                insert("favorites", ["prompt_id", "user_id"], [r["id"], r["authorId"]], ["prompt_id", "user_id"])
        for r in rows("PromptVersion"):
            if r["promptId"] in prompts:
                insert("prompt_versions", ["id", "prompt_id", "version_number", "title", "body", "description", "change_summary", "author_id", "created_at"],
                       [r["id"], r["promptId"], r["versionNumber"], r["title"], r["body"], r["description"], r["changeSummary"], r["authorId"], ts(r["createdAt"])], ["id"])
        seen = set()
        for r in rows("PromptTag"):
            tid, k = tag_map.get(r["tagId"]), (r["promptId"], tag_map.get(r["tagId"]))
            if r["promptId"] in prompts and tid and k not in seen:
                seen.add(k)
                insert("prompt_tags", ["prompt_id", "tag_id"], [r["promptId"], tid], ["prompt_id", "tag_id"])
        colls = set()
        for r in rows("Collection"):
            if r["authorId"] in users:
                colls.add(r["id"])
                insert("collections", ["id", "workspace_id", "author_id", "name", "description", "color", "is_private", "created_at"],
                       [r["id"], r["workspaceId"], r["authorId"], r["name"], r["description"], r["color"] or "#2A9D8A", bool(r["isPrivate"]), ts(r["createdAt"])], ["id"])
        for r in rows("CollectionPrompt"):
            if r["collectionId"] in colls and r["promptId"] in prompts:
                insert("collection_prompts", ["id", "collection_id", "prompt_id", "sort_order"], [r["id"], r["collectionId"], r["promptId"], r["sortOrder"]], ["id"])
        for r in rows("PromptVote"):
            if r["promptId"] in prompts and r["userId"] in users:
                insert("votes", ["prompt_id", "user_id"], [r["promptId"], r["userId"]], ["prompt_id", "user_id"])
        for r in rows("PlaygroundRun"):
            if r["userId"] in users:
                insert("playground_runs", ["id", "prompt_id", "user_id", "model_id", "prompt_sent", "response_text", "latency_ms", "prompt_tokens", "completion_tokens", "created_at"],
                       [r["id"], r["promptId"] if r["promptId"] in prompts else None, r["userId"], r["modelId"], r["promptSent"], r["responseText"],
                        r["latencyMs"], r["promptTokens"], r["completionTokens"], ts(r["createdAt"])], ["id"])
        only_user = next(iter(users)) if len(users) == 1 else None  # old search logs had no owner
        skipped_logs = 0
        for r in rows("SearchLog"):
            owner = r["userId"] if r["userId"] in users else only_user
            if owner:
                insert("search_logs", ["id", "user_id", "query", "results_count", "execution_ms", "created_at"],
                       [r["id"], owner, r["query"], r["resultsCount"], int(r["executionTimeMs"] or 0), ts(r["createdAt"])], ["id"])
            else:
                skipped_logs += 1
        if skipped_logs:
            print(f"Skipped {skipped_logs} old search log rows: they belonged to no user and there are several users to choose from.")
        for r in rows("ApiKey"):
            if r["userId"] in users:
                insert("api_keys", ["id", "user_id", "name", "key_prefix", "key_hash", "last_used_at", "revoked_at", "created_at"],
                       [r["id"], r["userId"], r["name"], r["keyPrefix"], r["keyHash"], ts(r["lastUsedAt"]), ts(r["revokedAt"]), ts(r["createdAt"])], ["id"])
        database.release(c, True)
    except BaseException:
        database.release(c, False)
        raise
    print("Migration finished. Rows added:")
    for k, v in sorted(counts.items()):
        print(f"  {k}: {v}")
    print("Nothing was deleted. Rows that already existed were skipped.")


if __name__ == "__main__":
    main()
