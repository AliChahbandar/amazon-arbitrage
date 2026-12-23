"""Common interface for market-data sources. The API and sample adapters return RAW Keepa-shaped product
dicts so the same decoding path (`arb.market.from_keepa`) runs for real and sample data. The Keepa export
adapter returns ready MarketData, one list per code, because one barcode can match several listings.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

log = logging.getLogger("arb.sources")


class MarketSource(Protocol):
    name: str
    is_mock: bool

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, Any]:
        """Return {requested code: raw product, or a list of MarketData}. Codes that are not found are absent.
        Must never raise for a single bad code or a failed batch."""
        ...

    def status(self) -> dict[str, Any]:
        ...


NO_KEY_MESSAGE = (
    "No Keepa data yet, so there are no real Amazon prices or sales to work from. "
    "Upload a Keepa Product Viewer export (Keepa Pro) on the Suppliers page, "
    "or add KEEPA_API_KEY to .env if you have the API plan."
)


class NoMarketData(RuntimeError):
    """No Keepa export and no Keepa key. Raised instead of falling back to invented data."""

    def __init__(self, message: str = NO_KEY_MESSAGE):
        super().__init__(message)


def get_market_source() -> MarketSource:
    """Keepa API when a key is configured, otherwise the Keepa Pro exports in data/uploads/keepa/.
    Sample data only when ARB_FORCE_MOCK=true asks for it."""
    from ..paths import keepa_export_files
    from ..settings import get_env

    env = get_env()
    if env.mock_mode:
        from .mock import MockSource

        return MockSource()
    if env.keepa_api_key:
        from .keepa_source import KeepaSource

        return KeepaSource(env.keepa_api_key, domain=env.keepa_domain)
    if keepa_export_files():
        from .keepa_export import KeepaExportSource

        return KeepaExportSource()
    raise NoMarketData()
