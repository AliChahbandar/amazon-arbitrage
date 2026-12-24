"""Amazon Selling Partner API adapter. OFF until the seller account is live (SPAPI_ENABLED=true in .env).

Two calls are used:
  * Product Fees API `getMyFeesEstimates` - official fee estimates, up to 20 items per request, throttled.
    When it fails or is off, the config fee model in `arb.fees` is used.
  * Listings Restrictions API `getListingsRestrictions` - may our account sell this ASIN new? A deal only passes
    once Amazon says yes (see `arb.eligibility`).

Setup steps are in docs/SPAPI_SETUP.md. Nothing in here lists, buys or changes anything on Amazon.
"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from ..settings import Env, get_env

log = logging.getLogger("arb.sources.spapi")

LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"
FEES_BATCH_LIMIT = 20
FEES_MIN_INTERVAL = 2.1          # getMyFeesEstimates: 0.5 requests per second
RESTRICTIONS_MIN_INTERVAL = 0.25  # getListingsRestrictions: 5 requests per second


class SpApiDisabled(RuntimeError):
    pass


class SpApiClient:
    def __init__(self, env: Env | None = None, *, client: httpx.Client | None = None, sleep=time.sleep):
        self.env = env or get_env()
        self._client = client or httpx.Client(timeout=30.0, transport=httpx.HTTPTransport(retries=3))
        self._sleep = sleep
        self._token: str | None = None
        self._token_expiry = 0.0
        self._last_call: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        e = self.env
        return bool(e.spapi_enabled and e.spapi_refresh_token and e.spapi_lwa_client_id and e.spapi_lwa_client_secret)

    def _require(self) -> None:
        if not self.enabled:
            raise SpApiDisabled("SP-API is off. Set SPAPI_ENABLED=true and the LWA credentials in .env.")

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        response = self._client.post(
            LWA_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": self.env.spapi_refresh_token,
                "client_id": self.env.spapi_lwa_client_id,
                "client_secret": self.env.spapi_lwa_client_secret,
            },
        )
        response.raise_for_status()
        payload = response.json()
        self._token = payload["access_token"]
        self._token_expiry = time.time() + int(payload.get("expires_in", 3600))
        return self._token

    def _throttle(self, key: str, interval: float) -> None:
        wait = self._last_call.get(key, 0.0) + interval - time.monotonic()
        if wait > 0:
            self._sleep(wait)
        self._last_call[key] = time.monotonic()

    def _request(self, method: str, path: str, *, throttle: tuple[str, float], **kwargs: Any) -> dict[str, Any]:
        self._require()
        for attempt in range(4):
            self._throttle(*throttle)
            response = self._client.request(
                method, self.env.spapi_endpoint + path,
                headers={"x-amz-access-token": self._access_token(), "content-type": "application/json"},
                **kwargs,
            )
            if response.status_code == 429:  # throttled: back off and retry
                self._sleep(2.0 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError(f"SP-API still throttled after retries: {path}")

    # ------------------------------------------------------------------ fees
    def fees_estimates(self, items: list[tuple[str, float]]) -> dict[str, dict[str, float]]:
        """Official fee estimates for [(asin, price)]. Returns {asin: {referral_fee, fba_fee, total}}.
        ASINs that fail are left out so the caller falls back to the config model."""
        out: dict[str, dict[str, float]] = {}
        for start in range(0, len(items), FEES_BATCH_LIMIT):
            batch = items[start:start + FEES_BATCH_LIMIT]
            body = [
                {
                    "IdType": "ASIN",
                    "IdValue": asin,
                    "FeesEstimateRequest": {
                        "MarketplaceId": self.env.spapi_marketplace_id,
                        "IsAmazonFulfilled": True,
                        "Identifier": f"arb-{asin}",
                        "PriceToEstimateFees": {"ListingPrice": {"CurrencyCode": "USD", "Amount": round(price, 2)}},
                    },
                }
                for asin, price in batch
            ]
            try:
                payload = self._request("POST", "/products/fees/v0/feesEstimate", throttle=("fees", FEES_MIN_INTERVAL), json=body)
            except SpApiDisabled:
                raise
            except Exception as exc:  # a failed batch never stops a run
                log.warning("SP-API fee estimate batch failed: %s", exc)
                continue
            for entry in payload if isinstance(payload, list) else payload.get("payload", []):
                out.update(self._parse_fee_entry(entry))
        return out

    @staticmethod
    def _parse_fee_entry(entry: dict[str, Any]) -> dict[str, dict[str, float]]:
        if entry.get("Status") != "Success":
            return {}
        asin = (entry.get("FeesEstimateIdentifier") or {}).get("IdValue")
        estimate = entry.get("FeesEstimate") or {}
        fees = {"referral_fee": 0.0, "fba_fee": 0.0, "total": float((estimate.get("TotalFeesEstimate") or {}).get("Amount", 0.0))}
        for detail in estimate.get("FeeDetailList") or []:
            amount = float((detail.get("FinalFee") or {}).get("Amount", 0.0))
            if detail.get("FeeType") == "ReferralFee":
                fees["referral_fee"] = amount
            elif detail.get("FeeType") == "FBAFees":
                fees["fba_fee"] = amount
        return {asin: fees} if asin else {}

    # ---------------------------------------------------------- restrictions
    def listing_restrictions(self, asin: str, condition: str = "new_new") -> dict[str, Any]:
        """May our account list this ASIN in this condition? Raises when Amazon could not be asked.

        Returns {'verdict': 'sell' | 'apply' | 'blocked', 'restricted': bool, 'reasons': [...], 'apply_url': str}.
        """
        payload = self._request(
            "GET", "/listings/2021-08-01/restrictions", throttle=("restrictions", RESTRICTIONS_MIN_INTERVAL),
            params={
                "asin": asin, "sellerId": self.env.spapi_seller_id, "marketplaceIds": self.env.spapi_marketplace_id,
                "conditionType": condition,
            },
        )
        return parse_restrictions(payload)

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "endpoint": self.env.spapi_endpoint, "marketplace": self.env.spapi_marketplace_id}


def parse_restrictions(payload: dict[str, Any]) -> dict[str, Any]:
    """Read a getListingsRestrictions answer.

    No restrictions: we can sell it. APPROVAL_REQUIRED only: Amazon takes an application ("Apply to sell").
    NOT_ELIGIBLE, ASIN_NOT_FOUND or any code we do not know: we cannot sell it.
    """
    restrictions = payload.get("restrictions") or []
    reasons = [reason for item in restrictions for reason in item.get("reasons") or []]
    messages = list(dict.fromkeys(r.get("message", "").strip() for r in reasons if r.get("message", "").strip()))
    codes = {str(r.get("reasonCode") or "").upper() for r in reasons}
    apply_url = next((link.get("resource", "") for r in reasons if str(r.get("reasonCode") or "").upper() == "APPROVAL_REQUIRED"
                      for link in r.get("links") or [] if link.get("resource")), "")
    if not restrictions:
        verdict = "sell"
    elif codes == {"APPROVAL_REQUIRED"}:
        verdict = "apply"
    else:
        verdict = "blocked"
    return {"verdict": verdict, "restricted": verdict != "sell", "reasons": messages, "apply_url": apply_url}
