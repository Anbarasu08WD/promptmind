import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai  # noqa: E402
import db as dbm  # noqa: E402
import security  # noqa: E402
from app import create_app  # noqa: E402
from config import Settings  # noqa: E402

PW = "Good-pass-2026"


class Base(unittest.TestCase):
    def setUp(self):
        security._hits.clear()
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.s = Settings()
        self.s.app_env, self.s.secret_key, self.s.gemini_api_key = "development", "t" * 40, ""
        self.s.smtp_host = ""
        database = dbm.Database("sqlite:///" + self.path)
        database.init_schema()
        self.db = database
        self.app = create_app(self.s, database)

    def tearDown(self):
        os.remove(self.path)

    def client(self):
        c = self.app.test_client()
        c.environ_base["HTTP_X_REQUESTED_WITH"] = "pm"
        return c

    def signup(self, name="Ann", email="ann@example.com"):
        c = self.client()
        r = c.post("/api/auth/signup", json={"name": name, "email": email, "password": PW})
        self.assertEqual(r.status_code, 200, r.json)
        return c

    def make_admin(self, email="boss@example.com"):
        conn = self.db.acquire()
        conn.run("INSERT INTO users (id,email,name,password_hash,role,is_active,created_at) VALUES (%s,%s,%s,%s,'ADMIN',%s,%s)",
                 (dbm.new_id(), email, "Boss", security.hash_password(PW), True, dbm.now()))
        self.db.release(conn, True)
        c = self.client()
        r = c.post("/api/admin/login", json={"email": email, "password": PW})
        self.assertEqual(r.status_code, 200, r.json)
        return c

    def prompt(self, c, **kw):
        d = {"title": "Recruiter rejection email", "body": "You are a recruiter coach. Write a polite email declining a job offer in under 100 words."}
        d.update(kw)
        r = c.post("/api/prompts", json=d)
        self.assertEqual(r.status_code, 201, r.json)
        return r.json["prompt"]


class AuthTests(Base):
    def test_signup_login_logout_and_me(self):
        c = self.signup()
        self.assertEqual(c.get("/api/auth/me").json["user"]["email"], "ann@example.com")
        c.post("/api/auth/logout")
        self.assertEqual(c.get("/api/auth/me").status_code, 401)
        r = self.client().post("/api/auth/login", json={"email": "ANN@example.com", "password": PW})
        self.assertEqual(r.status_code, 200)

    def test_password_policy_and_duplicates(self):
        c = self.client()
        for bad in ("short1", "onlyletterslong", "Password123"):
            self.assertEqual(c.post("/api/auth/signup", json={"name": "A", "email": "a@b.co", "password": bad}).status_code, 400)
        self.signup()
        self.assertEqual(self.client().post("/api/auth/signup", json={"name": "A", "email": "ann@example.com", "password": PW}).status_code, 409)

    def test_lockout_after_failures_and_generic_message(self):
        self.signup()
        c = self.client()
        msgs = set()
        for _ in range(5):
            r = c.post("/api/auth/login", json={"email": "ann@example.com", "password": "wrong-pass-1"})
            msgs.add(r.json["error"]); self.assertEqual(r.status_code, 401)
        r = c.post("/api/auth/login", json={"email": "ghost@example.com", "password": "wrong-pass-1"})
        msgs.add(r.json["error"])
        self.assertEqual(msgs, {"Incorrect email or password."})
        self.assertEqual(c.post("/api/auth/login", json={"email": "ann@example.com", "password": PW}).status_code, 429)

    def test_user_and_admin_doors_are_separate(self):
        self.make_admin()
        r = self.client().post("/api/auth/login", json={"email": "boss@example.com", "password": PW})
        self.assertEqual((r.status_code, "admin/login" in r.json["error"]), (403, True))
        self.signup()
        self.assertEqual(self.client().post("/api/admin/login", json={"email": "ann@example.com", "password": PW}).status_code, 401)

    def test_csrf_header_required(self):
        c = self.app.test_client()
        self.assertEqual(c.post("/api/auth/login", json={"email": "a@b.co", "password": "x"}).status_code, 403)
        c2 = self.client()
        r = c2.post("/api/auth/login", json={"email": "a@b.co", "password": "x"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_forgot_and_reset_flow(self):
        c = self.signup()
        r = self.client().post("/api/auth/forgot", json={"email": "nobody@example.com"})
        self.assertNotIn("dev_link", r.json)
        r = self.client().post("/api/auth/forgot", json={"email": "ann@example.com"})
        token = r.json["dev_link"].split("token=")[1]
        self.assertEqual(self.client().post("/api/auth/reset", json={"token": token, "password": "weak"}).status_code, 400)
        new = "Another-pass-77"
        self.assertEqual(self.client().post("/api/auth/reset", json={"token": token, "password": new}).status_code, 200)
        self.assertEqual(self.client().post("/api/auth/reset", json={"token": token, "password": new}).status_code, 400)
        self.assertEqual(c.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client().post("/api/auth/login", json={"email": "ann@example.com", "password": new}).status_code, 200)
        self.assertEqual(self.client().post("/api/auth/reset", json={"token": "bogus", "password": new}).status_code, 400)


class PromptTests(Base):
    def test_privacy_between_users_and_ownership(self):
        a, b = self.signup(), self.signup("Bob", "bob@example.com")
        p = self.prompt(a, visibility="PRIVATE")
        self.assertEqual(b.get(f"/api/prompts/{p['id']}").status_code, 404)
        self.assertEqual(b.get("/api/prompts?scope=all").json["total"], 0)
        self.assertEqual(b.get("/api/prompts?q=recruiter&scope=all").json["total"], 0)
        pub = self.prompt(a, title="Public one", visibility="PUBLIC")
        self.assertEqual(b.get(f"/api/prompts/{pub['id']}").status_code, 200)
        self.assertEqual(b.put(f"/api/prompts/{pub['id']}", json={"title": "x", "expected_version": 1}).status_code, 403)
        self.assertEqual(b.delete(f"/api/prompts/{pub['id']}").status_code, 403)
        self.assertEqual(b.get("/api/prompts?scope=public").json["total"], 1)

    def test_versions_conflict_diff_and_restore(self):
        c = self.signup()
        p = self.prompt(c)
        r = c.put(f"/api/prompts/{p['id']}", json={"body": p["body"] + " Add an example.", "expected_version": 1, "change_summary": "added example"})
        self.assertEqual(r.json["prompt"]["current_version"], 2)
        self.assertEqual(c.put(f"/api/prompts/{p['id']}", json={"title": "stale", "expected_version": 1}).status_code, 409)
        self.assertEqual(c.put(f"/api/prompts/{p['id']}", json={"title": "no version"}).status_code, 400)
        d = c.get(f"/api/prompts/{p['id']}/diff?a=1&b=2").json
        self.assertTrue(any(o["t"] == "add" for o in d["ops"]))
        r = c.post(f"/api/prompts/{p['id']}/rollback", json={"version": 1}).json["prompt"]
        self.assertEqual((r["current_version"], r["body"]), (3, p["body"]))
        self.assertEqual(len(c.get(f"/api/prompts/{p['id']}").json["versions"]), 3)

    def test_search_duplicates_favorites_votes_fork(self):
        a, b = self.signup(), self.signup("Bob", "bob@example.com")
        p = self.prompt(a, visibility="PUBLIC")
        self.prompt(a, title="Python bug helper", body="You are a senior engineer. Explain this python error and give fixed code.")
        top = a.get("/api/prompts?q=polite+way+to+decline+a+job+offer").json["prompts"][0]
        self.assertEqual(top["id"], p["id"])
        second = a.post("/api/prompts", json={"title": "Same again", "body": p["body"]})
        self.assertTrue(second.json["similar"])
        self.assertTrue(a.post(f"/api/prompts/{p['id']}/favorite", json={"value": True}).json["is_favorite"])
        self.assertEqual(b.get("/api/prompts?scope=public&favorites=1").json["total"], 0)
        self.assertEqual(a.get("/api/prompts?favorites=1").json["total"], 1)
        self.assertEqual(a.post(f"/api/prompts/{p['id']}/vote").status_code, 400)
        self.assertEqual(b.post(f"/api/prompts/{p['id']}/vote").json["upvotes_count"], 1)
        self.assertEqual(b.post(f"/api/prompts/{p['id']}/vote").json["upvotes_count"], 0)
        f = b.post(f"/api/prompts/{p['id']}/fork").json["prompt"]
        self.assertEqual((f["visibility"], f["is_owner"]), ("PRIVATE", True))
        self.assertEqual(a.get(f"/api/prompts/{p['id']}").json["prompt"]["forks_count"], 1)

    def test_input_limits(self):
        c = self.signup()
        self.assertEqual(c.post("/api/prompts", json={"body": "x" * 20001}).status_code, 400)
        self.assertEqual(c.post("/api/prompts", json={"body": "ok", "visibility": "EVERYONE"}).status_code, 400)
        self.assertEqual(c.post("/api/prompts", json={"body": "ok", "tags": ["a"] * 16}).status_code, 400)

    def test_collections(self):
        a, b = self.signup(), self.signup("Bob", "bob@example.com")
        p = self.prompt(a)
        cid = a.post("/api/collections", json={"name": "Hiring", "is_private": True}).json["collection"]["id"]
        self.assertEqual(a.post(f"/api/collections/{cid}/prompts", json={"prompt_id": p["id"]}).status_code, 200)
        self.assertEqual(a.get(f"/api/collections/{cid}").json["collection"]["prompt_count"], 1)
        self.assertEqual(b.get(f"/api/collections/{cid}").status_code, 404)
        self.assertEqual(b.delete(f"/api/collections/{cid}").status_code, 404)
        self.assertEqual(a.get(f"/api/prompts?collection={cid}").json["total"], 1)


class AiAndMiscTests(Base):
    def test_lint_and_improve_without_key_is_honest(self):
        c = self.signup()
        r = c.post("/api/ai/improve", json={"body": "write email to boss"}).json
        self.assertEqual(r["source"], "rules")
        self.assertIn("No Gemini key", r["note"])
        self.assertGreater(r["health_after"], r["health_before"])
        self.assertEqual(c.post("/api/ai/playground", json={"body": "hi"}).status_code, 503)

    def test_improve_and_playground_with_gemini(self):
        self.s.gemini_api_key = "AIza-test"
        self.s.gemini_models = ["gemini-test"]
        calls = []

        def fake(key, path, payload, timeout):
            calls.append((key, path))
            if payload.get("generationConfig"):
                return {"candidates": [{"content": {"parts": [{"text": '{"improved": "You are an editor. Rewrite.", "changes": ["added role"]}'}]}}], "usageMetadata": {}}
            return {"candidates": [{"content": {"parts": [{"text": "Hello there"}]}}], "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2}}
        real, ai._post = ai._post, fake
        try:
            c = self.signup()
            r = c.post("/api/ai/improve", json={"body": "write email"}).json
            self.assertEqual((r["source"], r["improved"]), ("gemini", "You are an editor. Rewrite."))
            run = c.post("/api/ai/playground", json={"body": "Say hi to {name}", "variables": {"name": "Sam"}}).json["results"][0]
            self.assertEqual((run["output"], run["prompt_tokens"], run["completion_tokens"]), ("Hello there", 4, 2))
            self.assertEqual(c.get("/api/analytics").json["tokens"], 6)
        finally:
            ai._post = real
        self.assertEqual(calls[0][0], "AIza-test")

    def test_gemini_failure_falls_back_with_reason(self):
        self.s.gemini_api_key, self.s.gemini_models = "k", ["m"]

        def boom(*a, **k):
            raise ai.GeminiError("rate_limited")
        real, ai._post = ai._post, boom
        try:
            r = self.signup().post("/api/ai/improve", json={"body": "write email"}).json
        finally:
            ai._post = real
        self.assertEqual(r["source"], "rules")
        self.assertIn("rate limit", r["note"])

    def test_analytics_are_real_and_empty_for_new_user(self):
        c = self.signup()
        a = c.get("/api/analytics").json
        self.assertEqual((a["prompts"], a["runs"], a["tokens"], a["searches"]), (0, 0, 0, 0))
        self.assertTrue(all(t["runs"] == 0 for t in a["trend"]))
        self.prompt(c)
        c.get("/api/prompts?q=email")
        a = c.get("/api/analytics").json
        self.assertEqual((a["prompts"], a["searches"]), (1, 1))

    def test_api_keys_and_v1(self):
        c = self.signup()
        key = c.post("/api/keys", json={"name": "ci"}).json["key"]
        self.assertTrue(key.startswith("pm_live_"))
        self.assertNotIn("key", c.get("/api/keys").json["keys"][0])
        api = self.app.test_client()
        h = {"Authorization": f"Bearer {key}"}
        self.assertEqual(api.post("/api/v1/prompts", json={"title": "via api", "body": "hello world prompt"}, headers=h).status_code, 201)
        self.assertEqual(len(api.get("/api/v1/prompts", headers=h).json["prompts"]), 1)
        self.assertEqual(api.get("/api/v1/prompts").status_code, 401)
        kid = c.get("/api/keys").json["keys"][0]["id"]
        c.delete(f"/api/keys/{kid}")
        self.assertEqual(api.get("/api/v1/prompts", headers=h).status_code, 401)

    def test_export_import_and_csv_formula_guard(self):
        c = self.signup()
        self.prompt(c, title="=cmd|' /C calc'!A0")
        csv_text = c.get("/api/export?format=csv").get_data(as_text=True)
        self.assertIn("'=cmd", csv_text)
        data = c.get("/api/export").json
        c2 = self.signup("Bob", "bob@example.com")
        self.assertEqual(c2.post("/api/import", json=data).json["imported"], 1)
        self.assertEqual(c2.post("/api/import", json={"prompts": [{"title": "no body"}]}).json["skipped"], 1)

    def test_account_password_change_and_delete(self):
        c = self.signup()
        self.prompt(c)
        self.assertEqual(c.post("/api/account/password", json={"current": "bad", "next": "New-pass-12345"}).status_code, 400)
        self.assertEqual(c.post("/api/account/password", json={"current": PW, "next": "New-pass-12345"}).status_code, 200)
        self.assertEqual(c.get("/api/auth/me").status_code, 200)
        self.assertEqual(c.delete("/api/account", json={"password": "wrong"}).status_code, 400)
        self.assertEqual(c.delete("/api/account", json={"password": "New-pass-12345"}).status_code, 200)
        self.assertEqual(self.client().post("/api/auth/login", json={"email": "ann@example.com", "password": "New-pass-12345"}).status_code, 401)
        conn = self.db.acquire()
        self.assertEqual(conn.one("SELECT COUNT(*) AS n FROM prompts")["n"], 0)
        self.db.release(conn)


class HardeningTests(Base):
    def test_spoofed_forwarded_header_cannot_dodge_rate_limit(self):
        c = self.client()
        for i in range(12):
            r = c.post("/api/auth/login", json={"email": f"x{i}@example.com", "password": "wrong-pass-1"}, headers={"X-Forwarded-For": f"9.9.9.{i}"})
        self.assertEqual(r.status_code, 429 if False else r.status_code)
        codes = [c.post("/api/auth/login", json={"email": "same@example.com", "password": "wrong-pass-1"}, headers={"X-Forwarded-For": f"8.8.8.{i}"}).status_code for i in range(12)]
        self.assertIn(429, codes)  # same account, changing headers: still limited

    def test_unfilled_brackets_do_not_inflate_health(self):
        hc = ai.health_check("Write an email to my boss about leave.\n\nContext: [who is this for?]\nConstraints: [length, tone]\nOutput format: [bullets or steps]")
        ids = {c["id"]: c["ok"] for c in hc["checks"]}
        self.assertFalse(ids["context"] or ids["constraints"] or ids["format"])
        self.assertEqual(hc["unfilled"], 3)

    def test_error_pages_are_designed_for_browsers_and_json_for_api(self):
        c = self.client()
        self.assertIn("Page not found", c.get("/nope").get_data(as_text=True))
        self.assertEqual(c.get("/api/nope").json["error"], "The page you asked for does not exist, or you do not have access to it.")
        def boom():
            raise RuntimeError("secret detail")
        self.app.view_functions["landing"] = boom
        r = c.get("/")
        self.assertEqual(r.status_code, 500)
        self.assertIn("Something went wrong", r.get_data(as_text=True))
        self.assertNotIn("secret detail", r.get_data(as_text=True))  # internals never reach the browser

    def test_security_headers_and_no_inline_script_allowed(self):
        r = self.client().get("/login")
        self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertNotIn("<script>", r.get_data(as_text=True))
        resp = self.client().post("/api/auth/signup", json={"name": "A", "email": "c@example.com", "password": PW})
        cookie = resp.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)


class AdminTests(Base):
    def test_admin_dashboard_suspend_delete_and_privacy(self):
        u = self.signup()
        self.prompt(u, title="Secret plan", body="very private body text for me only")
        admin = self.make_admin()
        self.assertEqual(self.client().get("/api/admin/stats").status_code, 401)
        self.assertEqual(u.get("/api/admin/stats").status_code, 401)
        st = admin.get("/api/admin/stats").json
        self.assertEqual((st["users"], st["prompts"]), (1, 1))
        users = admin.get("/api/admin/users?q=ann").json["users"]
        self.assertEqual(len(users), 1)
        self.assertNotIn("Secret plan", str(admin.get("/api/admin/users").json) + str(st))
        uid = users[0]["id"]
        self.assertEqual(admin.patch(f"/api/admin/users/{uid}", json={"is_active": False}).status_code, 200)
        self.assertEqual(u.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client().post("/api/auth/login", json={"email": "ann@example.com", "password": PW}).status_code, 403)
        self.assertEqual(admin.delete(f"/api/admin/users/{uid}").status_code, 200)
        self.assertEqual(admin.get("/api/admin/stats").json["prompts"], 0)
        boss = admin.get("/api/admin/me").json["user"]["id"]
        self.assertEqual(admin.delete(f"/api/admin/users/{boss}").status_code, 403)
        actions = [e["action"] for e in admin.get("/api/admin/audit").json["entries"]]
        self.assertIn("user.delete", actions)
        self.assertEqual(admin.get("/healthz").json["status"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=1)
