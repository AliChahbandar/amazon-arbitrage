"""Common interface for market-data sources. Adapters return RAW Keepa-shaped product dicts so the
same decoding path (`arb.market.from_keepa`) runs for real and sample data.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

from ..settings import get_env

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


def market_mode(session: Any = None) -> str:
    """Where market data comes from: 'api' (Keepa key), 'upload' (Keepa exports uploaded by hand) or 'sample'."""
    env = get_env()
    if env.force_mock:
        return "sample"
    if env.keepa_api_key:
        return "api"
    from .keepa_upload import has_keepa_uploads

    try:
        if session is not None:
            return "upload" if has_keepa_uploads(session) else "sample"
        from ..db import session_scope

        with session_scope() as own:
            return "upload" if has_keepa_uploads(own) else "sample"
    except Exception as exc:   # no database yet
        log.debug("Could not check for Keepa uploads: %s", exc)
        return "sample"


def get_market_source(session: Any = None) -> MarketSource:
    """The Keepa API when a key is configured, else uploaded Keepa exports, else the built-in sample data."""
    env = get_env()
    mode = market_mode(session)
    if mode == "api":
        from .keepa_source import KeepaSource

        return KeepaSource(env.keepa_api_key, domain=env.keepa_domain)
    if mode == "upload":
        from .keepa_upload import KeepaUploadSource

        return KeepaUploadSource(session)
    from .mock import MockSource

    return MockSource()
