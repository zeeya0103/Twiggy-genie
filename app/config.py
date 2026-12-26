"""Settings, all overridable through environment variables (see .env.example)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def database_url() -> str:
    url = os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'twiggy.db'}")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


BASE_URL = (os.getenv("BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "http://localhost:8000").rstrip("/")
CONFIRMATION_TTL = int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
TOKEN_TTL = int(os.getenv("TOKEN_TTL_SECONDS", str(30 * 24 * 3600)))
SIM_STEP_SECONDS = float(os.getenv("SIM_STEP_SECONDS", "20"))
LARGE_ORDER_LIMIT = 2000
TRAVEL_KMPH = 20.0
# The dataset marks closed restaurants with is_open=false. Opening hours are
# additionally enforced (in IST) only when this is switched on.
ENFORCE_OPEN_HOURS = os.getenv("ENFORCE_OPEN_HOURS", "false").lower() == "true"

LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "")
# USD per million tokens, used only for the cost column in the evals.
LLM_PRICE_IN = float(os.getenv("LLM_PRICE_IN", "0"))
LLM_PRICE_OUT = float(os.getenv("LLM_PRICE_OUT", "0"))
