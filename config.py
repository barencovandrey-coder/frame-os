import os

DATABASE_URL = os.environ["DATABASE_URL"]
TG_API_ID = int(os.getenv("TG_API_ID") or 0)
TG_API_HASH = os.getenv("TG_API_HASH", "")
SESSION_KEY = os.environ["SESSION_ENCRYPTION_KEY"]
BOOTSTRAP_TOKEN = os.getenv("FRAME_API_TOKEN")
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
SCHEDULER = os.getenv("SCHEDULER_ENABLED", "1") == "1"
# Интервалы по умолчанию (минуты); пользователь меняет их через API
DEFAULTS = {"subs_minutes": 360, "stats_minutes": 180, "posts_minutes": 15}
