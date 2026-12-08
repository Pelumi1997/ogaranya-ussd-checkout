"""Environment-based configuration. No credentials are stored in project source."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    admin_api_key: str
    payment_webhook_secret: str
    ussd_provider_token: str
    db_file: Path
    enable_sandbox: bool


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env", override=False)
    keys = {
        "ADMIN_API_KEY": os.environ.get("ADMIN_API_KEY", ""),
        "PAYMENT_WEBHOOK_SECRET": os.environ.get("PAYMENT_WEBHOOK_SECRET", ""),
        "USSD_PROVIDER_TOKEN": os.environ.get("USSD_PROVIDER_TOKEN", ""),
    }
    for name, value in keys.items():
        if len(value) < 24 or value.startswith("REPLACE_"):
            raise RuntimeError(f"{name} is not configured. Run: python scripts/setup_local.py")
    raw_db_file = Path(os.environ.get("DB_FILE", "data/ogaranya.sqlite3"))
    if not raw_db_file.is_absolute():
        raw_db_file = ROOT / raw_db_file
    return Settings(
        admin_api_key=keys["ADMIN_API_KEY"],
        payment_webhook_secret=keys["PAYMENT_WEBHOOK_SECRET"],
        ussd_provider_token=keys["USSD_PROVIDER_TOKEN"],
        db_file=raw_db_file,
        enable_sandbox=os.environ.get("ENABLE_SANDBOX", "false").lower() == "true",
    )
