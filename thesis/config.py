import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")

# Local development remains the default. Do not expose this prototype
# to the public internet without implementing access control and CSRF protection.
APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
if APP_ENV not in {"development", "production"}:
    raise RuntimeError("APP_ENV must be 'development' or 'production'.")

# Debug is opt-in, even in development.
DEBUG = os.environ.get("FLASK_DEBUG", "0").strip().lower() in {
    "1", "true", "yes", "on"
}
if APP_ENV == "production" and DEBUG:
    raise RuntimeError("Debug mode must be disabled in production.")

# Use a secret generated outside source control. For local testing only,
# allow a random per-process key if no environment variable was supplied.
SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    if APP_ENV == "production":
        raise RuntimeError("Set a random SECRET_KEY before starting in production.")

    SECRET_KEY = secrets.token_hex(32)
elif len(SECRET_KEY) < 32 or SECRET_KEY.isspace():
    raise RuntimeError("SECRET_KEY must be a long, randomly generated secret.")

# Flask's default session cookie is signed, not encrypted.
# Secure is enabled in production, which requires HTTPS.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = APP_ENV == "production"

# Limit oversized request bodies. This does not replace server-side field validation.
MAX_CONTENT_LENGTH = 16 * 1024
