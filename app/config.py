import os
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN", "")
ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
DB_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///bot.db")
DOMAINS = {x.strip().lower() for x in os.getenv("ALLOWED_MEDIA_DOMAINS", "").split(",") if x.strip()}
API_URL = os.getenv("TELEGRAM_API_URL", "")
MAX_MB = int(os.getenv("MAX_MB") or (2000 if API_URL else 49))
