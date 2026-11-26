"""Mock market source: serves the built-in sample catalog in raw Keepa format. Used when no Keepa key is set."""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import mock_data


class MockSource:
    name = "mock"
    is_mock = True

    def __init__(self, now: dt.datetime | None = None):
        self._now = now
        self._by_code: dict[str, dict[str, Any]] | None = None
        self.lookups = 0

    def _index(self) -> dict[str, dict[str, Any]]:
        if self._by_code is None:
            self._by_code = {}
            for product in mock_data.build_all(self._now):
                self._by_code[product["asin"]] = product
                for upc in product["upcList"]:
                    self._by_code[upc] = product
        return self._by_code

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, dict[str, Any]]:
        index = self._index()
        self.lookups += len(codes)
        return {code: index[code] for code in codes if code in index}

    def status(self) -> dict[str, Any]:
        return {"source": self.name, "products": len(mock_data.catalog()), "note": "SAMPLE DATA - not real offers"}
