import os
import sys
from pathlib import Path

from dotenv import load_dotenv


ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
load_dotenv(ROOT / ".env")


def get_database_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError(
            "DATABASE_URL is missing. Copy .env.example to .env and configure PostgreSQL."
        )
    return url


def frontend_origins():
    values = os.environ.get(
        "FRONTEND_ORIGINS",
        "http://localhost:4200,http://127.0.0.1:4200",
    )
    return [origin.strip() for origin in values.split(",") if origin.strip()]


def cookie_secure():
    return os.environ.get("COOKIE_SECURE", "false").strip().lower() == "true"
