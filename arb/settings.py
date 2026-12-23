"""Secrets and machine-specific settings, read from `.env` (git-ignored). Never import keys from anywhere else."""
from __future__ import annotations

import os
from functools import lru_cache

from dotenv import load_dotenv
from pydantic import BaseModel

from .paths import ROOT, data_dir


class Env(BaseModel):
    # data sources
    keepa_api_key: str = ""
    keepa_domain: str = "US"
    force_mock: bool = False

    # Amazon SP-API (off until the seller account is live)
    spapi_enabled: bool = False
    spapi_refresh_token: str = ""
    spapi_lwa_client_id: str = ""
    spapi_lwa_client_secret: str = ""
    spapi_seller_id: str = ""
    spapi_marketplace_id: str = "ATVPDKIKX0DER"
    spapi_endpoint: str = "https://sellingpartnerapi-na.amazon.com"

    # dashboard
    session_secret: str = ""
    user1_name: str = ""
    user1_password: str = ""
    user2_name: str = ""
    user2_password: str = ""
    https_only: bool = False
    database_url: str = ""

    # outbound email (only used when a person clicks Send)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = ""
    smtp_use_ssl: bool = False

    # business details used to pre-fill settings on first run
    business_name: str = ""
    business_address: str = ""
    business_phone: str = ""
    business_email: str = ""

    @property
    def mock_mode(self) -> bool:
        """Invented sample data, only when ARB_FORCE_MOCK=true asks for it (the test suite does).
        A missing Keepa key never falls back to it: with no key there is simply no market data."""
        return self.force_mock

    @property
    def has_market_data(self) -> bool:
        from .paths import keepa_export_files

        return self.mock_mode or bool(self.keepa_api_key) or bool(keepa_export_files())

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from_email)

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{data_dir() / 'arb.db'}"


def _flag(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@lru_cache
def get_env() -> Env:
    load_dotenv(ROOT / ".env", override=False)
    g = os.environ.get
    return Env(
        keepa_api_key=g("KEEPA_API_KEY", "").strip(),
        keepa_domain=g("KEEPA_DOMAIN", "US").strip() or "US",
        force_mock=_flag(g("ARB_FORCE_MOCK")),
        spapi_enabled=_flag(g("SPAPI_ENABLED")),
        spapi_refresh_token=g("SPAPI_REFRESH_TOKEN", "").strip(),
        spapi_lwa_client_id=g("SPAPI_LWA_CLIENT_ID", "").strip(),
        spapi_lwa_client_secret=g("SPAPI_LWA_CLIENT_SECRET", "").strip(),
        spapi_seller_id=g("SPAPI_SELLER_ID", "").strip(),
        spapi_marketplace_id=g("SPAPI_MARKETPLACE_ID", "ATVPDKIKX0DER").strip() or "ATVPDKIKX0DER",
        spapi_endpoint=g("SPAPI_ENDPOINT", "https://sellingpartnerapi-na.amazon.com").strip(),
        session_secret=g("SESSION_SECRET", "").strip(),
        user1_name=g("USER1_NAME", "").strip(),
        user1_password=g("USER1_PASSWORD", ""),
        user2_name=g("USER2_NAME", "").strip(),
        user2_password=g("USER2_PASSWORD", ""),
        https_only=_flag(g("HTTPS_ONLY")),
        database_url=g("DATABASE_URL", "").strip(),
        smtp_host=g("SMTP_HOST", "").strip(),
        smtp_port=int(g("SMTP_PORT", "587") or 587),
        smtp_username=g("SMTP_USERNAME", "").strip(),
        smtp_password=g("SMTP_PASSWORD", ""),
        smtp_from_email=g("SMTP_FROM_EMAIL", "").strip(),
        smtp_from_name=g("SMTP_FROM_NAME", "").strip(),
        smtp_use_ssl=_flag(g("SMTP_USE_SSL")),
        business_name=g("BUSINESS_NAME", "").strip(),
        business_address=g("BUSINESS_ADDRESS", "").strip(),
        business_phone=g("BUSINESS_PHONE", "").strip(),
        business_email=g("BUSINESS_EMAIL", "").strip(),
    )


def reset_env_cache() -> None:
    get_env.cache_clear()
