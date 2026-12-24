import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")


APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
if APP_ENV not in {"development", "production"}:
    raise RuntimeError("APP_ENV must be 'development' or 'production'.")


DEBUG = os.environ.get("FLASK_DEBUG", "0").strip().lower() in {
    "1", "true", "yes", "on"
}
if APP_ENV == "production" and DEBUG:
    raise RuntimeError("Debug mode must be disabled in production.")


SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    if APP_ENV == "production":
        raise RuntimeError("Set a random SECRET_KEY before starting in production.")

    SECRET_KEY = secrets.token_hex(32)
elif len(SECRET_KEY) < 32 or SECRET_KEY.isspace():
    raise RuntimeError("SECRET_KEY must be a long, randomly generated secret.")


SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = APP_ENV == "production"


MAX_CONTENT_LENGTH = 16 * 1024
