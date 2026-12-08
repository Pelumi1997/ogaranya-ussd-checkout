"""Create private local credentials; never commit the generated .env file."""
from pathlib import Path
from secrets import token_urlsafe

root = Path(__file__).resolve().parents[1]
path = root / ".env"
if path.exists():
    print(".env already exists; keeping existing credentials unchanged.")
else:
    content = (
        "# Local development only. Do not commit or publish.\n"
        f"ADMIN_API_KEY={token_urlsafe(36)}\n"
        f"PAYMENT_WEBHOOK_SECRET={token_urlsafe(36)}\n"
        f"USSD_PROVIDER_TOKEN={token_urlsafe(36)}\n"
        "ENABLE_SANDBOX=true\n"
        "DB_FILE=data/ogaranya.sqlite3\n"
    )
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    print("Created local .env with secure random secrets (file permissions 600).")
print("Use ADMIN_API_KEY from .env to open the orders page.")
