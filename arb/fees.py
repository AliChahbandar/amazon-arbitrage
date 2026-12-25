"""Amazon fee engine: size tier, shipping weight, fulfillment fee, fuel surcharge, referral fee,
storage and inbound placement. Every number comes from `config/fees.yaml` and `config/categories.yaml`.
"""
from __future__ import annotations

import copy
import datetime as dt
import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

OZ_PER_LB = 16.0
CUBIC_IN_PER_CUBIC_FT = 1728.0
DAYS_PER_MONTH = 30.44
_EPS = 1e-9


def money(value: float) -> float:
    """Round to cents, half up (the way a fee statement does)."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _as_date(value: Any) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


@dataclass(frozen=True)
class Dimensions:
    """Packaged product: inches and pounds."""

    length_in: float
    width_in: float
    height_in: float
    weight_lb: float

    @property
    def sorted_sides(self) -> tuple[float, float, float]:
        longest, median, shortest = sorted((self.length_in, self.width_in, self.height_in), reverse=True)
        return longest, median, shortest

    @property
    def volume_cubic_ft(self) -> float:
        return self.length_in * self.width_in * self.height_in / CUBIC_IN_PER_CUBIC_FT

    @property
    def length_plus_girth_in(self) -> float:
        longest, median, shortest = self.sorted_sides
        return longest + 2 * (median + shortest)


def dimensional_weight_lb(dims: Dimensions, fees: dict[str, Any], *, bulky: bool = False) -> float:
    cfg = fees["size_tiers"]
    longest, median, shortest = dims.sorted_sides
    if bulky:
        floor = float(cfg.get("bulky_min_width_height_in", 2))
        median, shortest = max(median, floor), max(shortest, floor)
    return longest * median * shortest / float(cfg["dim_weight_divisor"])


def _tier_cfg(fees: dict[str, Any], tier_id: str) -> dict[str, Any]:
    for tier in fees["size_tiers"]["tiers"]:
        if tier["id"] == tier_id:
            return tier
    raise KeyError(tier_id)


def classify_size_tier(dims: Dimensions, fees: dict[str, Any]) -> str:
    """Return the first size tier whose limits the product fits."""
    longest, median, shortest = dims.sorted_sides
    for tier in fees["size_tiers"]["tiers"]:
        if tier["id"] == "extra_large":
            return "extra_large"
        bulky = tier["id"].endswith("bulky")
        if tier.get("weight_basis") == "unit":
            weight = dims.weight_lb
        else:
            weight = max(dims.weight_lb, dimensional_weight_lb(dims, fees, bulky=bulky))
        if weight > tier["max_weight_lb"] + _EPS:
            continue
        if longest > tier["max_longest_in"] + _EPS or median > tier["max_median_in"] + _EPS:
            continue
        if shortest > tier["max_shortest_in"] + _EPS:
            continue
        limit = tier.get("max_length_plus_girth_in")
        if limit is not None and dims.length_plus_girth_in > limit + _EPS:
            continue
        return tier["id"]
    return "extra_large"


def shipping_weight_lb(dims: Dimensions, tier_id: str, fees: dict[str, Any]) -> float:
    """Weight the fulfillment fee is billed on: unit weight, or the greater of unit and dimensional."""
    tier = _tier_cfg(fees, tier_id)
    if tier.get("weight_basis") == "unit":
        return dims.weight_lb
    if tier_id == "extra_large" and dims.weight_lb > 150:
        return dims.weight_lb
    bulky = tier_id != "large_standard"
    return max(dims.weight_lb, dimensional_weight_lb(dims, fees, bulky=bulky))


def price_band_index(price: float, fees: dict[str, Any]) -> int:
    for idx, band in enumerate(fees["price_bands"]):
        if band["max_price"] is None or price <= band["max_price"] + _EPS:
            return idx
    return len(fees["price_bands"]) - 1


# ------------------------------------------------------------ rate cards
# Resolved derived cards, keyed by the identity of the card and fee table they came from. A run looks a card up
# tens of thousands of times; rebuilding it each time was most of a 13-minute run.
_RESOLVED: dict[tuple[int, int], tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = {}


def _resolve_card(card: dict[str, Any], fees: dict[str, Any]) -> dict[str, Any]:
    """Turn a `derived_from` + `uplift` card into a full card. Callers must not change the result."""
    if "derived_from" not in card:
        return card
    cached = _RESOLVED.get((id(card), id(fees)))
    if cached is not None and cached[0] is card and cached[1] is fees:
        return cached[2]
    if len(_RESOLVED) > 64:
        _RESOLVED.clear()
    out = _build_card(card, fees)
    _RESOLVED[(id(card), id(fees))] = (card, fees, out)
    return out


def _cards(fees: dict[str, Any], dangerous_goods: bool = False) -> list[dict[str, Any]]:
    """The normal fulfillment cards, or the dangerous-goods (hazmat) cards when the fee file has them."""
    if dangerous_goods:
        cards = (fees.get("dangerous_goods") or {}).get("fulfillment_rate_cards")
        if cards:
            return cards
    return fees["fulfillment_rate_cards"]


def _build_card(card: dict[str, Any], fees: dict[str, Any]) -> dict[str, Any]:
    base = next(c for c in [*_cards(fees), *_cards(fees, True)] if c["id"] == card["derived_from"])
    out = copy.deepcopy(base)
    out.update({k: v for k, v in card.items() if k not in {"derived_from", "uplift"}})
    uplift = card.get("uplift", {})

    def add(values: list[float], delta: list[float]) -> list[float]:
        return [money(v + d) for v, d in zip(values, delta)]

    for row in out["small_standard"]:
        row["fees"] = add(row["fees"], uplift.get("small_standard", [0, 0, 0]))
    for row in out["large_standard"]:
        row["fees"] = add(row["fees"], uplift.get("large_standard", [0, 0, 0]))
    over = out["large_standard_over_3lb"]
    over["base"] = add(over["base"], uplift.get("large_standard", [0, 0, 0]))
    for row in out["bulky"].values():
        row["base"] = add(row["base"], uplift.get("bulky", [0, 0, 0]))
    for row in out["extra_large"]:
        row["base"] = add(row["base"], uplift.get("extra_large", [0, 0, 0]))
    return out


def rate_card_for(on_date: dt.date, fees: dict[str, Any], *, dangerous_goods: bool = False) -> dict[str, Any]:
    """The fulfillment rate card in effect on a date (the hazmat card for dangerous goods)."""
    cards = _cards(fees, dangerous_goods)
    chosen = None
    for card in cards:
        start, end = _as_date(card["effective_from"]), _as_date(card.get("effective_to"))
        if start <= on_date and (end is None or on_date <= end):
            chosen = card
            break
    if chosen is None:
        earlier = [c for c in cards if _as_date(c["effective_from"]) <= on_date]
        chosen = max(earlier, key=lambda c: _as_date(c["effective_from"])) if earlier else min(
            cards, key=lambda c: _as_date(c["effective_from"])
        )
    return _resolve_card(chosen, fees)


@dataclass(frozen=True)
class FulfillmentFee:
    fee: float
    size_tier: str
    shipping_weight_lb: float
    price_band: str
    card_id: str
    card_label: str
    estimated: bool


def fulfillment_fee(
    price: float, dims: Dimensions, on_date: dt.date, fees: dict[str, Any], *, dangerous_goods: bool = False
) -> FulfillmentFee:
    tier = classify_size_tier(dims, fees)
    weight_lb = shipping_weight_lb(dims, tier, fees)
    weight_oz = weight_lb * OZ_PER_LB
    band = price_band_index(price, fees)
    card = rate_card_for(on_date, fees, dangerous_goods=dangerous_goods)

    if tier == "small_standard":
        rows = card["small_standard"]
        row = next((r for r in rows if weight_oz <= r["max_oz"] + _EPS), rows[-1])
        fee = row["fees"][band]
    elif tier == "large_standard":
        rows = card["large_standard"]
        row = next((r for r in rows if weight_oz <= r["max_oz"] + _EPS), None)
        if row is not None:
            fee = row["fees"][band]
        else:
            over = card["large_standard_over_3lb"]
            last_oz = rows[-1]["max_oz"]
            intervals = math.ceil((weight_oz - last_oz) / over["interval_oz"] - _EPS)
            fee = over["base"][band] + max(intervals, 0) * over["per_interval"]
    elif tier in ("small_bulky", "large_bulky"):
        row = card["bulky"][tier]
        extra_lb = max(math.ceil(weight_lb - row["first_lb"] - _EPS), 0)
        fee = row["base"][band] + extra_lb * row["per_lb"]
    else:
        rows = card["extra_large"]
        row = next((r for r in rows if r["max_lb"] is None or weight_lb <= r["max_lb"] + _EPS), rows[-1])
        extra_lb = max(math.ceil(weight_lb - row["first_lb"] - _EPS), 0)
        fee = row["base"][band] + extra_lb * row["per_lb"]

    return FulfillmentFee(
        fee=money(fee),
        size_tier=tier,
        shipping_weight_lb=round(weight_lb, 4),
        price_band=fees["price_bands"][band]["id"],
        card_id=card["id"],
        card_label=card.get("label", card["id"]),
        estimated=bool(card.get("estimated")),
    )


def fuel_surcharge(fba_fee: float, on_date: dt.date, fees: dict[str, Any]) -> float:
    cfg = fees.get("fuel_surcharge") or {}
    start, end = _as_date(cfg.get("effective_from")), _as_date(cfg.get("effective_to"))
    if start and on_date < start:
        return 0.0
    if end and on_date > end:
        return 0.0
    return money(fba_fee * float(cfg.get("pct_of_fulfillment_fee", 0)) / 100.0)


def referral_fee(price: float, category: dict[str, Any]) -> float:
    """Percentage of the total sale price or the category minimum, whichever is greater."""
    ref = category["referral"]
    pct = ref["tiers"][-1]["pct"]
    for tier in ref["tiers"]:
        if tier["max_price"] is None or price <= tier["max_price"] + _EPS:
            pct = tier["pct"]
            break
    return money(max(price * pct / 100.0, float(ref.get("min_fee", 0))))


def referral_pct(price: float, category: dict[str, Any]) -> float:
    for tier in category["referral"]["tiers"]:
        if tier["max_price"] is None or price <= tier["max_price"] + _EPS:
            return float(tier["pct"])
    return float(category["referral"]["tiers"][-1]["pct"])


# --------------------------------------------------------------- storage
def storage_rate_per_cubic_ft(
    on_date: dt.date, tier_id: str, fees: dict[str, Any], *, dangerous_goods: bool = False
) -> float:
    rates = fees["storage"]["monthly_per_cubic_foot"]
    if dangerous_goods:
        rates = ((fees.get("dangerous_goods") or {}).get("storage") or {}).get("monthly_per_cubic_foot") or rates
    group = rates["standard"] if tier_id in ("small_standard", "large_standard") else rates["bulky"]
    return float(group["oct_dec"] if on_date.month >= 10 else group["jan_sep"])


def _aged_surcharge(day_index: int, fees: dict[str, Any]) -> tuple[float, float]:
    for band in fees["storage"].get("aged_inventory_surcharge", []):
        if day_index >= band["min_days"] and (band["max_days"] is None or day_index <= band["max_days"]):
            return float(band["per_cubic_foot"]), float(band.get("per_unit_min", 0))
    return 0.0, 0.0


def storage_fee_per_unit(
    dims: Dimensions,
    tier_id: str,
    start: dt.date,
    months_to_sell: float,
    fees: dict[str, Any],
    *,
    min_months: float = 0.5,
    dangerous_goods: bool = False,
) -> float:
    """Average storage cost per unit for stock that arrives on `start` and sells evenly over `months_to_sell`.

    Integrates the monthly rate day by day against a straight-line sell-down, so a batch that takes two
    months costs each unit one month of storage on average, and October-December rates are picked up
    automatically. Stock older than 180 days also pays the aged-inventory surcharge.
    """
    volume = dims.volume_cubic_ft
    days = max(int(round(months_to_sell * DAYS_PER_MONTH)), 1)
    total = 0.0
    for day in range(days):
        remaining = 1.0 - (day + 0.5) / days
        on_date = start + dt.timedelta(days=day)
        daily = storage_rate_per_cubic_ft(on_date, tier_id, fees, dangerous_goods=dangerous_goods) / DAYS_PER_MONTH
        aged_rate, aged_unit_min = _aged_surcharge(day + 1, fees)
        aged_daily = max(aged_rate * volume, aged_unit_min) / DAYS_PER_MONTH
        total += remaining * (daily * volume + aged_daily)
    floor = storage_rate_per_cubic_ft(start, tier_id, fees, dangerous_goods=dangerous_goods) * volume * min_months
    return money(max(total, floor))


# ------------------------------------------------------ inbound placement
def inbound_placement_fee(
    tier_id: str, ship_weight_lb: float, fees: dict[str, Any], *, estimate: str | None = None
) -> float:
    cfg = fees["inbound_placement"]
    if cfg.get("mode") == "amazon_optimized":
        return 0.0
    rows = cfg.get(tier_id)
    if not rows:
        return 0.0
    estimate = estimate or cfg.get("estimate", "mid")
    row = rows[-1]
    for candidate in rows:
        limit = candidate.get("max_lb")
        if limit is None and "max_oz" in candidate:
            limit = candidate["max_oz"] / OZ_PER_LB
        if limit is None or ship_weight_lb <= limit + _EPS:
            row = candidate
            break
    low, high = row["range"]
    if estimate == "low":
        return money(low)
    if estimate == "high":
        return money(high)
    return money((low + high) / 2)


def is_peak(on_date: dt.date, fees: dict[str, Any]) -> bool:
    card = rate_card_for(on_date, fees)
    return bool(card.get("is_peak")) or card["id"].endswith("_peak")


# ------------------------------------------------------------- audit
def audit_fees(fees: dict[str, Any], today: dt.date | None = None) -> list[dict[str, Any]]:
    """Every sourced block with its age and verification state. Used by `arb fees-check`."""
    today = today or dt.date.today()
    stale_after = int(fees.get("meta", {}).get("stale_after_days", 60))
    rows: list[dict[str, Any]] = []

    def add(name: str, block: dict[str, Any]) -> None:
        checked = _as_date(block.get("checked"))
        age = (today - checked).days if checked else None
        rows.append(
            {
                "name": name,
                "source_url": block.get("source_url"),
                "checked": checked,
                "age_days": age,
                "stale": age is None or age > stale_after,
                "verified_against_amazon": bool(block.get("verified_against_amazon")),
                "estimated": bool(block.get("estimated")),
            }
        )

    add("Selling plan fees", fees["selling_plan"])
    add("Size tier definitions", fees["size_tiers"])
    for card in fees["fulfillment_rate_cards"]:
        add(f"Fulfillment card: {card.get('label', card['id'])}", card)
    add("Fuel and logistics surcharge", fees["fuel_surcharge"])
    add("Storage fees", fees["storage"])
    dangerous = fees.get("dangerous_goods") or {}
    for card in dangerous.get("fulfillment_rate_cards", []):
        add(f"Fulfillment card: {card.get('label', card['id'])}", card)
    if dangerous.get("storage"):
        add(dangerous["storage"].get("label", "Dangerous goods storage"), dangerous["storage"])
    add("Inbound placement fees", fees["inbound_placement"])
    return rows
