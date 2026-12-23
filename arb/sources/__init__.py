"""Pluggable data-source adapters. See docs/SOURCES.md for what is built and what was skipped."""
from .base import MarketSource, NoMarketData, get_market_source

__all__ = ["MarketSource", "NoMarketData", "get_market_source"]
