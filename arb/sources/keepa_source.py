"""Keepa API adapter (primary data source). Uses the official `keepa` Python package.

Token handling: Keepa gives a bucket of tokens that refills every minute. A plain product costs
1 token; `buybox` adds 2 per product and `offers` adds 6 per page of 10 offers. This adapter checks the
bucket before each batch and WAITS for the refill instead of failing. `offers` is requested only when the
caller asks for it, which the pipeline does only for deals that already passed the cheaper filters.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Callable

from ..market import is_asin

log = logging.getLogger("arb.sources.keepa")

BATCH_LIMIT = 100
TOKENS_PER_PRODUCT = 1
TOKENS_BUYBOX = 2
TOKENS_PER_OFFER_PAGE = 6


def estimate_tokens(n_products: int, *, buybox: bool, offers: int | None) -> int:
    per = TOKENS_PER_PRODUCT + (TOKENS_BUYBOX if buybox and not offers else 0)
    if offers:
        per += TOKENS_PER_OFFER_PAGE * math.ceil(offers / 10)
    return n_products * per


class TokenBucket:
    """Tracks Keepa tokens and sleeps until enough have refilled."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.tokens_left = 0
        self.refill_rate = 1          # tokens per minute
        self.refill_in_ms = 60_000
        self._sleep = sleep
        self._clock = clock
        self._stamp = clock()
        self.total_waited = 0.0

    def update(self, tokens_left: int | None, refill_rate: int | None, refill_in_ms: int | None) -> None:
        if tokens_left is not None:
            self.tokens_left = int(tokens_left)
        if refill_rate:
            self.refill_rate = max(int(refill_rate), 1)
        if refill_in_ms is not None:
            self.refill_in_ms = max(int(refill_in_ms), 0)
        self._stamp = self._clock()

    def seconds_until(self, needed: int) -> float:
        """Seconds to wait before `needed` tokens are available (0 if they already are)."""
        deficit = needed - self.tokens_left
        if deficit <= 0:
            return 0.0
        refills = math.ceil(deficit / self.refill_rate)
        elapsed = self._clock() - self._stamp
        return max(self.refill_in_ms / 1000.0 + (refills - 1) * 60.0 - elapsed, 0.0) + 1.0

    def wait_for(self, needed: int, max_wait: float = 3600.0) -> bool:
        wait = self.seconds_until(needed)
        if wait <= 0:
            return True
        if wait > max_wait:
            log.warning("Keepa: need %s tokens, would wait %.0fs (over the %.0fs cap); skipping batch", needed, wait, max_wait)
            return False
        log.info("Keepa: waiting %.0fs for %s tokens (have %s)", wait, needed, self.tokens_left)
        self._sleep(wait)
        self.total_waited += wait
        self.tokens_left += math.ceil(wait / 60.0) * self.refill_rate
        self._stamp = self._clock()
        return True

    def spend(self, tokens: int) -> None:
        self.tokens_left -= tokens


class KeepaSource:
    name = "keepa"
    is_mock = False

    def __init__(self, api_key: str, *, domain: str = "US", api: Any = None, bucket: TokenBucket | None = None):
        self.domain = domain
        self.bucket = bucket or TokenBucket()
        self.errors: list[str] = []
        self.tokens_used = 0
        if api is not None:
            self.api = api
        else:
            import keepa  # official package; imported lazily so mock mode never needs it

            self.api = keepa.Keepa(api_key, timeout=30.0, logging_level="WARNING")
        self._sync_status()

    def _sync_status(self) -> None:
        try:
            self.api.update_status()
            status = getattr(self.api, "status", None)
            tokens = getattr(self.api, "tokens_left", None)
            rate = getattr(status, "refillRate", None) if status is not None else None
            refill = getattr(status, "refillIn", None) if status is not None else None
            if isinstance(status, dict):
                rate, refill = status.get("refillRate"), status.get("refillIn")
            self.bucket.update(tokens, rate, refill)
        except Exception as exc:  # network or key problem: keep going, the batch call will report it
            log.warning("Keepa: could not read token status: %s", exc)

    def status(self) -> dict[str, Any]:
        return {
            "source": self.name,
            "tokens_left": self.bucket.tokens_left,
            "refill_rate_per_min": self.bucket.refill_rate,
            "tokens_used": self.tokens_used,
            "errors": self.errors[-5:],
        }

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, dict[str, Any]]:
        asins = [c for c in dict.fromkeys(codes) if is_asin(c)]
        upcs = [c for c in dict.fromkeys(codes) if not is_asin(c)]
        found: dict[str, dict[str, Any]] = {}
        for group, code_is_asin in ((asins, True), (upcs, False)):
            for start in range(0, len(group), BATCH_LIMIT):
                batch = group[start:start + BATCH_LIMIT]
                found.update(self._query_batch(batch, code_is_asin, with_offers))
        return found

    def _query_batch(self, batch: list[str], code_is_asin: bool, with_offers: bool) -> dict[str, dict[str, Any]]:
        offers = 20 if with_offers else None
        cost = estimate_tokens(len(batch), buybox=True, offers=offers)
        if not self.bucket.wait_for(cost):
            self.errors.append(f"Skipped {len(batch)} codes: not enough Keepa tokens")
            return {}
        try:
            responses = self.api.query(
                batch, stats=90, domain=self.domain, history=True, offers=offers, buybox=not with_offers,
                product_code_is_asin=code_is_asin, progress_bar=False, wait=False, raw=True,
            )
        except Exception as exc:
            message = f"Keepa batch of {len(batch)} failed: {exc}"
            log.error(message)
            self.errors.append(message)
            self._sync_status()
            return {}

        out: dict[str, dict[str, Any]] = {}
        for response in responses:
            try:
                payload = response.json() if hasattr(response, "json") else response
            except Exception as exc:
                self.errors.append(f"Keepa returned unreadable data: {exc}")
                continue
            self.bucket.update(payload.get("tokensLeft"), payload.get("refillRate"), payload.get("refillIn"))
            self.tokens_used += int(payload.get("tokensConsumed") or 0)
            for product in payload.get("products") or []:
                if not product or not product.get("asin"):
                    continue
                if not product.get("title") and not product.get("csv"):
                    continue  # Keepa returns a stub for codes it does not know
                self._index(product, batch, code_is_asin, out)
        return out

    @staticmethod
    def _index(product: dict[str, Any], batch: list[str], code_is_asin: bool, out: dict[str, dict[str, Any]]) -> None:
        """File a product under the code that was asked for. A UPC can map to several ASINs; keep the best seller."""
        if code_is_asin:
            out[product["asin"]] = product
            return
        known = {str(c).lstrip("0") for c in (product.get("upcList") or []) + (product.get("eanList") or [])}
        for code in batch:
            if code.lstrip("0") in known:
                current = out.get(code)
                if current is None or (product.get("monthlySold") or 0) > (current.get("monthlySold") or 0):
                    out[code] = product
