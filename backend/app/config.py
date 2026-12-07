"""Environment-driven settings for PayPal REST v2 Engine (no hardcoded credentials)."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


def _load_dotenv_if_present() -> None:
    """Populate unset env vars from a repository-local .env file when developing locally."""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    """Validated runtime configuration for PayPal REST API and local SQLite ledger."""

    paypal_mode: str
    paypal_client_id: str
    paypal_client_secret: str
    paypal_webhook_id: str
    paypal_me_handle: str
    local_hmac_secret: str
    db_path: str

    @property
    def base_url(self) -> str:
        return "https://api-m.paypal.com" if self.paypal_mode == "live" else "https://api-m.sandbox.paypal.com"

    @property
    def is_live_api_configured(self) -> bool:
        return bool(self.paypal_client_id and self.paypal_client_secret)


def load_settings() -> Settings:
    """Build current settings snapshot from environment variables."""
    _load_dotenv_if_present()
    mode = os.getenv("PAYPAL_MODE", "sandbox").strip().lower()
    if mode not in {"sandbox", "live"}:
        mode = "sandbox"
    return Settings(
        paypal_mode=mode,
        paypal_client_id=os.getenv("PAYPAL_CLIENT_ID", "").strip(),
        paypal_client_secret=os.getenv("PAYPAL_CLIENT_SECRET", "").strip(),
        paypal_webhook_id=os.getenv("PAYPAL_WEBHOOK_ID", "").strip(),
        paypal_me_handle=os.getenv("PAYPAL_ME_HANDLE", "").strip().lstrip("@"),
        local_hmac_secret=os.getenv("LOCAL_HMAC_SECRET", "sandbox-local-hmac-dev-key"),
        db_path=os.getenv("PAYPAL_LEDGER_DB", "paypal_ledger.db").strip() or "paypal_ledger.db",
    )
