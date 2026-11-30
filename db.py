"""Small database layer. PostgreSQL (psycopg2) in production; SQLite only for automated tests.
All SQL in the app uses %s placeholders and sticks to syntax both engines accept."""
import os
import sqlite3
import uuid
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, password_hash TEXT,
  role TEXT NOT NULL DEFAULT 'USER', is_active {BOOL} NOT NULL DEFAULT {T},
  failed_logins INTEGER NOT NULL DEFAULT 0, locked_until {TS}, session_version INTEGER NOT NULL DEFAULT 1,
  created_at {TS} NOT NULL, last_login_at {TS});
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, owner_id TEXT NOT NULL, created_at {TS} NOT NULL);
CREATE TABLE IF NOT EXISTS memberships (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, role TEXT NOT NULL DEFAULT 'MEMBER',
  created_at {TS} NOT NULL, UNIQUE (workspace_id, user_id));
CREATE TABLE IF NOT EXISTS prompts (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  author_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, title TEXT NOT NULL, body TEXT NOT NULL,
  description TEXT, category TEXT NOT NULL DEFAULT 'General', target_model TEXT NOT NULL DEFAULT 'All Models',
  difficulty TEXT NOT NULL DEFAULT 'Intermediate', visibility TEXT NOT NULL DEFAULT 'PRIVATE',
  is_archived {BOOL} NOT NULL DEFAULT {F}, forks_count INTEGER NOT NULL DEFAULT 0,
  upvotes_count INTEGER NOT NULL DEFAULT 0, current_version INTEGER NOT NULL DEFAULT 1,
  embedding TEXT, embedding_ai TEXT, created_at {TS} NOT NULL, updated_at {TS} NOT NULL);
CREATE INDEX IF NOT EXISTS idx_prompts_author ON prompts(author_id);
CREATE INDEX IF NOT EXISTS idx_prompts_visibility ON prompts(visibility);
CREATE TABLE IF NOT EXISTS prompt_versions (
  id TEXT PRIMARY KEY, prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
  version_number INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, description TEXT,
  change_summary TEXT, author_id TEXT NOT NULL, created_at {TS} NOT NULL, UNIQUE (prompt_id, version_number));
CREATE TABLE IF NOT EXISTS tags (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT NOT NULL DEFAULT '#2A9D8A');
CREATE TABLE IF NOT EXISTS prompt_tags (
  prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
  tag_id TEXT NOT NULL REFERENCES tags(id) ON DELETE CASCADE, PRIMARY KEY (prompt_id, tag_id));
CREATE TABLE IF NOT EXISTS collections (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  author_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, description TEXT,
  color TEXT NOT NULL DEFAULT '#2A9D8A', is_private {BOOL} NOT NULL DEFAULT {T}, created_at {TS} NOT NULL);
CREATE TABLE IF NOT EXISTS collection_prompts (
  id TEXT PRIMARY KEY, collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE, sort_order INTEGER NOT NULL DEFAULT 0,
  UNIQUE (collection_id, prompt_id));
CREATE TABLE IF NOT EXISTS favorites (
  prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, PRIMARY KEY (prompt_id, user_id));
CREATE TABLE IF NOT EXISTS votes (
  prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, PRIMARY KEY (prompt_id, user_id));
CREATE TABLE IF NOT EXISTS playground_runs (
  id TEXT PRIMARY KEY, prompt_id TEXT REFERENCES prompts(id) ON DELETE SET NULL,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, model_id TEXT NOT NULL, prompt_sent TEXT NOT NULL,
  response_text TEXT NOT NULL, latency_ms INTEGER NOT NULL DEFAULT 0, prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0, created_at {TS} NOT NULL);
CREATE INDEX IF NOT EXISTS idx_runs_user ON playground_runs(user_id);
CREATE TABLE IF NOT EXISTS search_logs (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, query TEXT NOT NULL,
  results_count INTEGER NOT NULL DEFAULT 0, execution_ms INTEGER NOT NULL DEFAULT 0, created_at {TS} NOT NULL);
CREATE INDEX IF NOT EXISTS idx_search_user ON search_logs(user_id);
CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL,
  key_prefix TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE, last_used_at {TS}, revoked_at {TS}, created_at {TS} NOT NULL);
CREATE TABLE IF NOT EXISTS password_resets (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE, expires_at {TS} NOT NULL, used_at {TS}, created_at {TS} NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log (
  id TEXT PRIMARY KEY, actor_id TEXT, action TEXT NOT NULL, target TEXT, detail TEXT, created_at {TS} NOT NULL);
"""


def now():
    return datetime.now(timezone.utc).isoformat()


def new_id():
    return uuid.uuid4().hex


def ph(n):
    """n comma-separated placeholders for an IN (...) list."""
    return ",".join(["%s"] * n)


def _norm(row):
    for k, v in row.items():
        if isinstance(v, datetime):
            row[k] = v.isoformat()
    return row


class Conn:
    def __init__(self, raw, is_pg):
        self.raw, self.is_pg = raw, is_pg

    def _cur(self, sql, params):
        cur = self.raw.cursor()
        cur.execute(sql if self.is_pg else sql.replace("%s", "?"), tuple(params))
        return cur

    def all(self, sql, params=()):
        cur = self._cur(sql, params)
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [_norm(dict(zip(cols, r))) for r in cur.fetchall()]

    def one(self, sql, params=()):
        rows = self.all(sql, params)
        return rows[0] if rows else None

    def run(self, sql, params=()):
        return self._cur(sql, params).rowcount

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()


class Database:
    def __init__(self, url):
        self.url = url
        self.is_pg = url.startswith(("postgres://", "postgresql://"))
        if self.is_pg:
            from psycopg2.pool import ThreadedConnectionPool  # imported lazily so tests need no driver

            self.pool = ThreadedConnectionPool(1, int(os.environ.get("DB_POOL_MAX", "10")), dsn=url)
        else:
            self.path = url.replace("sqlite:///", "", 1)

    def acquire(self):
        if self.is_pg:
            return Conn(self.pool.getconn(), True)
        raw = sqlite3.connect(self.path, timeout=15)
        raw.execute("PRAGMA foreign_keys=ON")
        return Conn(raw, False)

    def release(self, conn, ok=True):
        try:
            conn.commit() if ok else conn.rollback()
        finally:
            if self.is_pg:
                self.pool.putconn(conn.raw)
            else:
                conn.raw.close()

    def init_schema(self):
        conn = self.acquire()
        ddl = SCHEMA.format(
            TS="TIMESTAMPTZ" if self.is_pg else "TEXT",
            BOOL="BOOLEAN" if self.is_pg else "INTEGER",
            T="TRUE" if self.is_pg else "1",
            F="FALSE" if self.is_pg else "0",
        )
        try:
            for stmt in [s.strip() for s in ddl.split(";") if s.strip()]:
                conn.run(stmt)
            self.release(conn, True)
        except Exception:
            self.release(conn, False)
            raise
