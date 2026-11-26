"""Pluggable data-source adapters. See docs/SOURCES.md for what is built and what was skipped."""
from .base import MarketSource, get_market_source

__all__ = ["MarketSource", "get_market_source"]
