"""Common interface for market-data sources. The API and sample adapters return RAW Keepa-shaped product
dicts so the same decoding path (`arb.market.from_keepa`) runs for real and sample data. The Keepa upload
adapter returns ready MarketData.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

from ..settings import get_env

log = logging.getLogger("arb.sources")


class MarketSource(Protocol):
    name: str
    is_mock: bool

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, Any]:
        """Return {requested code: raw product or MarketData}. Codes that are not found are absent.
        Must never raise for a single bad code or a failed batch."""
        ...

    def status(self) -> dict[str, Any]:
        ...


NO_KEY_MESSAGE = (
    "No Keepa data yet, so there are no real Amazon prices or sales to work from. "
    "Upload a Keepa Product Viewer export (Keepa Pro) on the Settings page, "
    "or add KEEPA_API_KEY to .env if you have the API plan."
)


class NoMarketData(RuntimeError):
    """No Keepa upload and no Keepa key. Raised instead of falling back to invented data."""

    def __init__(self, message: str = NO_KEY_MESSAGE):
        super().__init__(message)


def market_mode(session: Any = None) -> str:
    """Where market data comes from: 'api' (Keepa key), 'upload' (Keepa exports uploaded by hand), 'sample'
    (only when ARB_FORCE_MOCK=true asks for invented data) or 'none' (nothing to price deals with)."""
    env = get_env()
    if env.force_mock:
        return "sample"
    if env.keepa_api_key:
        return "api"
    from .keepa_upload import has_keepa_uploads

    try:
        if session is not None:
            return "upload" if has_keepa_uploads(session) else "none"
        from ..db import session_scope

        with session_scope() as own:
            return "upload" if has_keepa_uploads(own) else "none"
    except Exception as exc:   # no database yet
        log.debug("Could not check for Keepa uploads: %s", exc)
        return "none"


def get_market_source(session: Any = None) -> MarketSource:
    """The Keepa API when a key is configured, else uploaded Keepa exports. Sample data only when
    ARB_FORCE_MOCK=true asks for it; with no data at all this raises NoMarketData rather than invent prices."""
    env = get_env()
    mode = market_mode(session)
    if mode == "api":
        from .keepa_source import KeepaSource

        return KeepaSource(env.keepa_api_key, domain=env.keepa_domain)
    if mode == "upload":
        from .keepa_upload import KeepaUploadSource

        return KeepaUploadSource(session)
    if mode == "sample":
        from .mock import MockSource

        return MockSource()
    raise NoMarketData()
