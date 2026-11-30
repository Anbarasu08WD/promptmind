"""Command line tasks: python manage.py init-db | create-admin | reindex"""
import getpass
import json
import sys

import ai
import db as dbm
import security
from config import Settings


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    s = Settings()
    if not s.database_url:
        sys.exit("Set DATABASE_URL in .env first (postgresql://user:password@localhost:5432/promptmind).")
    database = dbm.Database(s.database_url)
    if cmd == "init-db":
        database.init_schema()
        print("Database tables are ready. Existing data was not touched.")
    elif cmd == "create-admin":
        database.init_schema()
        email = input("Admin email: ").strip().lower()
        name = input("Admin name: ").strip() or "Administrator"
        pw = getpass.getpass("Password (10+ characters, letters and numbers): ")
        if getpass.getpass("Repeat password: ") != pw:
            sys.exit("Passwords do not match.")
        if (msg := security.password_error(pw, email, name)):
            sys.exit(msg)
        conn = database.acquire()
        try:
            if conn.one("SELECT id FROM users WHERE email = %s", (email,)):
                sys.exit("That email already exists. Use a different email for the admin account.")
            conn.run("INSERT INTO users (id,email,name,password_hash,role,is_active,created_at) VALUES (%s,%s,%s,%s,'ADMIN',%s,%s)",
                     (dbm.new_id(), email, name, security.hash_password(pw), True, dbm.now()))
            database.release(conn, True)
        except BaseException:
            database.release(conn, False)
            raise
        print(f"Admin created. Sign in at /admin/login as {email}.")
    elif cmd == "reindex":
        conn = database.acquire()
        try:
            rows = conn.all("SELECT id, title, body, description FROM prompts")
            for r in rows:
                text = f"{r['title']}\n{r['description'] or ''}\n{r['body']}"
                remote = None
                if s.ai_provider == "gemini" and s.gemini_api_key:
                    try:
                        remote = json.dumps(ai.gemini_embed(s, text))
                    except ai.GeminiError:
                        pass
                conn.run("UPDATE prompts SET embedding = %s, embedding_ai = %s WHERE id = %s", (json.dumps(ai.local_embed(text)), remote, r["id"]))
            database.release(conn, True)
            print(f"Re-indexed {len(rows)} prompts.")
        except BaseException:
            database.release(conn, False)
            raise
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
