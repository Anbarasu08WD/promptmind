"""Starts the app on a scratch SQLite file with a ready admin account, for the browser check."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db as dbm, security
from app import create_app
from config import Settings

path = "/tmp/browser_test.db"
if os.path.exists(path):
    os.remove(path)
s = Settings(); s.app_url = "http://127.0.0.1:5055"; s.app_env, s.secret_key, s.gemini_api_key, s.smtp_host = "development", "b" * 40, "", ""
database = dbm.Database("sqlite:///" + path); database.init_schema()
c = database.acquire()
c.run("INSERT INTO users (id,email,name,password_hash,role,is_active,created_at) VALUES (%s,%s,%s,%s,'ADMIN',%s,%s)",
      (dbm.new_id(), "boss@example.com", "Site Admin", security.hash_password("Admin-pass-2026"), True, dbm.now()))
database.release(c, True)
app = create_app(s, database)
app.run(host="127.0.0.1", port=5055, threaded=True)
