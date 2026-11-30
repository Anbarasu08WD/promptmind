"""Settings read from environment variables (and an optional .env file next to this file)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_env_file():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()


def env(name, default=""):
    return os.environ.get(name, default)


class Settings:
    def __init__(self):
        self.app_env = env("APP_ENV", "development")  # development | production
        self.database_url = env("DATABASE_URL", "")
        self.secret_key = env("SECRET_KEY", "")
        self.app_url = env("APP_URL", "http://localhost:5000").rstrip("/")
        self.operator_name = env("OPERATOR_NAME", "PromptMind")
        self.contact_email = env("CONTACT_EMAIL", "")
        self.trust_proxy = env("TRUST_PROXY", "0") == "1"  # only set when behind a reverse proxy you control
        self.gemini_api_key = env("GEMINI_API_KEY", "")
        models = [m.strip() for m in env("GEMINI_MODELS", env("GEMINI_MODEL", "gemini-3.5-flash")).split(",") if m.strip()]
        self.gemini_models = list(dict.fromkeys(models))[:3]
        self.ai_provider = env("AI_PROVIDER", "local")  # local | gemini (gemini also sends text for search embeddings)
        self.gemini_embed_model = env("GEMINI_EMBED_MODEL", "gemini-embedding-001")
        self.smtp_host = env("SMTP_HOST")
        self.smtp_port = int(env("SMTP_PORT", "587") or 587)
        self.smtp_user = env("SMTP_USER")
        self.smtp_password = env("SMTP_PASSWORD")
        self.smtp_from = env("SMTP_FROM", env("SMTP_USER"))

    @property
    def production(self):
        return self.app_env == "production"

    def validate(self):
        if self.production:
            if len(self.secret_key) < 32:
                raise RuntimeError("SECRET_KEY must be at least 32 random characters in production")
            if not self.database_url.startswith(("postgres://", "postgresql://")):
                raise RuntimeError("Set DATABASE_URL to your PostgreSQL connection string in production")
