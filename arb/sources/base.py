"""Common interface for market-data sources. Adapters return RAW Keepa-shaped product dicts so the
same decoding path (`arb.market.from_keepa`) runs for real and sample data.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

log = logging.getLogger("arb.sources")


class MarketSource(Protocol):
    name: str
    is_mock: bool

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, dict[str, Any]]:
        """Return {requested code: raw product}. Codes that are not found are simply absent.
        Must never raise for a single bad code or a failed batch."""
        ...

    def status(self) -> dict[str, Any]:
        ...


def get_market_source() -> MarketSource:
    """Keepa when a key is configured, otherwise the built-in sample data."""
    from ..settings import get_env

    env = get_env()
    if env.mock_mode:
        from .mock import MockSource

        return MockSource()
    from .keepa_source import KeepaSource

    return KeepaSource(env.keepa_api_key, domain=env.keepa_domain)
