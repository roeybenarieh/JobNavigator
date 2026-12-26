"""Loads .env secrets only. All other config lives in the settings DB table."""
import os
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://jobnavigator:password@db:5432/jobnavigator")
# Empty default = no auth on first run; a shipped sentinel key would be a security hole and
# breaks the documented blank-key first sign-in.
INITIAL_API_KEY = os.getenv("INITIAL_API_KEY", "")
