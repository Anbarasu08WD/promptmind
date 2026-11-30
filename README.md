# PromptMind (Python edition)

A prompt library with version history, keyword plus similarity search, a live prompt health check, AI improvement
with side-by-side review (Gemini, or built-in rules when no key is set), a playground, collections, an API and a
separate administrator area. Stack: Python (Flask), PostgreSQL, plain HTML, CSS and JavaScript. There is no build step.

## Setup on Windows (about 15 minutes)

### 1. Install PostgreSQL and create the database
Install PostgreSQL 14 or newer from postgresql.org. Open "SQL Shell (psql)" and run:

    CREATE USER promptmind WITH PASSWORD 'choose-a-password';
    CREATE DATABASE promptmind OWNER promptmind;

### 2. Install the Python packages
Open the project folder in VS Code, open a terminal, then:

    python -m venv venv
    venv\Scripts\activate
    pip install -r requirements.txt

If pip cannot find `psycopg2-binary` for your Python version, install Python 3.12 or 3.13 and repeat.

### 3. Create `.env`
Copy `.env.example` to a new file named `.env` in the same folder as `run.py`. Fill in at least `DATABASE_URL`
(with the password you chose) and `SECRET_KEY`. Add `GEMINI_API_KEY` to turn on AI features. The comments in the
file explain every setting.

### 4. Create the tables

    python manage.py init-db

This only creates missing tables. It never deletes data.

### 5. Bring over your existing data (optional but recommended)

    python migrate_from_old.py "C:\path\to\old\promptmind\prisma\dev.db"

It copies users, workspaces, prompts, versions, tags, collections, favorites, votes, runs, search history and API
keys. The old file is opened read-only and is never changed. Rows already present are skipped, so running it twice
is safe. Old passwords and API keys keep working. All migrated accounts become normal users (nobody is made an admin).
Accounts that never had a password must use "Forgot your password?".

### 6. Create the administrator

    python manage.py create-admin

Administrators sign in at `/admin/login`. They cannot sign in on the normal login page, and normal users cannot open
the admin area.

### 7. Start the site

    python run.py

Open http://127.0.0.1:5000. Stop it with Ctrl+C.

## How it behaves
- One login for users on the home flow (`/login`). A separate login and dashboard for administrators (`/admin`).
- Passwords need 10+ characters with a letter and a number. Five wrong attempts lock the account for 15 minutes.
  Show/hide password is built into every password field.
- Forgot password: the link works once and expires in 30 minutes. With `SMTP_HOST` set it is emailed. In development
  without SMTP, the link is shown on the page and printed in the console so you can test without an email server.
  Resetting a password signs the account out everywhere.
- The admin dashboard shows account details and counts only. It never shows prompt text.
- Improve: with `GEMINI_API_KEY` it rewrites with Gemini; otherwise it uses built-in rules. The screen always says which
  one was used. You review a line-by-line comparison and choose whether to apply it.

## Going live
1. Set `APP_ENV=production`, a strong `SECRET_KEY`, your `APP_URL` (https), `OPERATOR_NAME` and `CONTACT_EMAIL`.
   The site refuses to start in production without a long secret and a PostgreSQL `DATABASE_URL`.
2. Serve it with a production server instead of `run.py`: `waitress-serve --listen=127.0.0.1:5000 wsgi:app`
   behind a web server that provides HTTPS (for example Nginx, Caddy or your host's built-in proxy).
3. Set `TRUST_PROXY=1` only if that proxy is yours, so client addresses are read correctly for rate limits.
4. Connect your custom domain at your host or DNS provider. This cannot be done from inside the app.
5. Have a lawyer review `/privacy` and `/terms`, and back up the PostgreSQL database regularly (`pg_dump`).
6. Rate-limit counters are kept in memory. If you run several server processes, move them to Redis or similar.

## Tests
    python tests/test_api.py

Runs 23 end-to-end tests (login, lockout, forgot password, privacy between users, versions, search, AI paths, admin).
The tests use a temporary SQLite file so they need no database setup; the app itself uses PostgreSQL.
`tests/browser_check.js` is an optional Playwright script that clicks through the real site.

## Deploy on Vercel
1. Push this folder to GitHub (the .gitignore already keeps .env, venv and databases out).
2. Create a hosted PostgreSQL database (for example Neon or Supabase) and copy its pooled connection string.
3. On your computer, put that string in .env as DATABASE_URL, then run `python manage.py init-db`, `python migrate_from_old.py <old dev.db>` (optional) and `python manage.py create-admin`.
4. At vercel.com/new import the repository. Vercel detects Flask automatically.
5. In the project settings add the environment variables: APP_ENV=production, DATABASE_URL, SECRET_KEY (a NEW random 32+ character value), APP_URL (your Vercel or custom domain), OPERATOR_NAME, CONTACT_EMAIL, GEMINI_API_KEY, GEMINI_MODEL, AI_PROVIDER, TRUST_PROXY=1, DB_POOL_MAX=3, and the SMTP_* values so password-reset emails can be sent.
6. Deploy, then open your site and test sign-up, login, forgot password and the admin login.
