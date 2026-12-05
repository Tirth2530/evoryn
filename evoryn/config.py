"""Runtime configuration. Everything comes from environment variables (see .env.example)."""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # dotenv is optional
    pass

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("EVORYN_DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "evoryn.db"
GENERATED_DIR = DATA_DIR / "generated_agents"
GENERATED_DIR.mkdir(parents=True, exist_ok=True)


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def flag(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


# Identity
SEED_PREFIX = env("EVORYN_SEED_PREFIX", "evoryn-dev-seed-change-me")  # see production_problems()
AGENTVERSE_API_KEY = env("AGENTVERSE_API_KEY")
USE_MAILBOX = flag("EVORYN_MAILBOX", True)
NETWORK = env("EVORYN_NETWORK", "testnet")

# Reasoning engine
LLM_PROVIDER = env("LLM_PROVIDER", "openai")  # openai | asi1
OPENAI_API_KEY = env("OPENAI_API_KEY")
OPENAI_MODEL = env("OPENAI_MODEL", "gpt-6.2-sol")
OPENAI_SEARCH_MODEL = env("OPENAI_SEARCH_MODEL", "gpt-6.2-sol")
ASI1_API_KEY = env("ASI1_API_KEY")
ASI1_MODEL = env("ASI1_MODEL", "asi1-mini")

# Email (real): SMTP to send, IMAP to read back and search inbox
SMTP_HOST = env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(env("SMTP_PORT", "465"))
SMTP_USER = env("SMTP_USER")
SMTP_PASSWORD = env("SMTP_PASSWORD")
IMAP_HOST = env("IMAP_HOST", "imap.gmail.com")

# Twilio (real): SMS + outbound voice
TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN")
TWILIO_FROM_NUMBER = env("TWILIO_FROM_NUMBER")

# Payments
PAYMENT_RAIL = env("EVORYN_PAYMENT_RAIL", "auto")  # auto | fet_testnet | ledger_sim
USER_FEE_FET = env("EVORYN_USER_FEE_FET", "0")  # >0 makes EVORYN request payment from the ASI:One user
FET_DENOM = "atestfet" if NETWORK == "testnet" else "afet"

# Dashboard
DASHBOARD_PORT = int(env("EVORYN_DASHBOARD_PORT", "8787"))
BASE_PORT = int(env("EVORYN_BASE_PORT", "8100"))

# Demo identity of the user (used for confirmations, never sent anywhere without approval)
USER_EMAIL = env("EVORYN_USER_EMAIL")
USER_PHONE = env("EVORYN_USER_PHONE")


def capabilities() -> dict[str, bool]:
    """Which real integrations are configured right now. Shown to users and judges honestly."""
    return {
        "llm": bool(OPENAI_API_KEY or ASI1_API_KEY),
        "web_search": bool(OPENAI_API_KEY),
        "email_send": bool(SMTP_USER and SMTP_PASSWORD),
        "email_read": bool(SMTP_USER and SMTP_PASSWORD and IMAP_HOST),
        "sms": bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER),
        "voice": bool(TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_NUMBER and OPENAI_API_KEY),
        "agentverse": bool(AGENTVERSE_API_KEY),
        "stripe_test": env("STRIPE_SECRET_KEY").startswith(("sk_test_", "rk_test_")),
        "booking": bool(env("CALCOM_API_KEY") and env("CALCOM_EVENT_TYPE_ID")),
    }


DEFAULT_SEED = "evoryn-dev-seed-change-me"


def production_problems() -> list[str]:
    """Settings that must not reach a public deployment. run.py refuses to publish while any are present."""
    probs = []
    if SEED_PREFIX == DEFAULT_SEED or len(SEED_PREFIX) < 24:
        probs.append("EVORYN_SEED_PREFIX is the default or too short: agent keys would be guessable")
    if flag("EVORYN_PUBLISH", False) and not AGENTVERSE_API_KEY:
        probs.append("EVORYN_PUBLISH is on but AGENTVERSE_API_KEY is missing")
    if not env("EVORYN_OWNER_ADDRESS") and (env("SMTP_USER") or env("TWILIO_ACCOUNT_SID")):
        probs.append("EVORYN_OWNER_ADDRESS is not set: connected email/phone accounts stay unusable (fails closed) until it is")
    if env("EVORYN_DASHBOARD_HOST", "127.0.0.1") not in {"127.0.0.1", "localhost"} and not env("EVORYN_DASHBOARD_TOKEN"):
        probs.append("dashboard exposed beyond localhost without an explicit token")
    if flag("EVORYN_CHAOS", False):
        probs.append("EVORYN_CHAOS (demo sabotage) must be off")
    if env("EVORYN_ALLOW_WEAK_SANDBOX").lower() in {"1", "true", "yes"}:
        probs.append("weak sandbox allowed: generated code would run without isolation")
    if flag("EVORYN_DIRECT_NO_APPROVAL", False):
        probs.append("EVORYN_DIRECT_NO_APPROVAL (operator debug: direct hires skip the approval card) must be off")
    k = env("EVORYN_GRANT_KEY")
    if k and len(k) < 32:
        probs.append("EVORYN_GRANT_KEY shorter than 32 characters")
    return probs


SOFT_PROBLEMS = ("EVORYN_OWNER_ADDRESS is not set",)


def blocking_problems() -> list[str]:
    """The subset that must stop publishing. A missing owner fails closed (nobody can use the connected accounts),
    so it is reported but does not block: you need to publish once to learn your ASI:One address."""
    return [p for p in production_problems() if not p.startswith(SOFT_PROBLEMS)]


def owners() -> set[str]:
    """EVORYN_OWNER_ADDRESS may list several addresses, comma separated (ASI:One can use a different sender address
    per chat)."""
    return {a.strip() for a in env("EVORYN_OWNER_ADDRESS").split(",") if a.strip()}


def is_owner(addr: str | None) -> bool:
    return bool(addr) and addr in owners()
