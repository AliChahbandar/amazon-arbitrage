"""Prep-center cost per unit from the published rates in `config/prep_centers.yaml`."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .config import Config
from .fees import money


class PrepCost(BaseModel):
    center_key: str
    center_name: str
    state: str | None = None
    base_fee: float = 0.0            # per-unit prep / FNSKU label at our volume tier
    extras: float = 0.0              # poly bag, bundling, hazmat handling
    minimum_allocation: float = 0.0  # share of a monthly minimum we would not reach
    monthly_fee_allocation: float = 0.0
    setup_allocation: float = 0.0
    total: float = 0.0
    sales_tax_pct: float = 0.0
    eligible: bool = True
    priced: bool = True
    notes: list[str] = []


def _tier_price(tiers: list[dict[str, Any]] | None, units: int) -> tuple[float | None, int]:
    """Price at a monthly volume, plus the smallest volume the center publishes a price for."""
    if not tiers:
        return None, 0
    ordered = sorted(tiers, key=lambda t: t["min_units"])
    floor = int(ordered[0]["min_units"])
    price = ordered[0]["price"]
    for tier in ordered:
        if units >= tier["min_units"]:
            price = tier["price"]
    return float(price), floor


def prep_cost_per_unit(
    center_key: str,
    cfg: Config,
    *,
    needs_polybag: bool = False,
    is_bundle: bool = False,
    hazmat: bool = False,
    monthly_units: int | None = None,
) -> PrepCost:
    center = cfg.prep_centers[center_key]
    assumptions = cfg.costs.prep
    units = int(monthly_units or assumptions.assumed_monthly_units)
    notes: list[str] = []
    result = PrepCost(
        center_key=center_key,
        center_name=center["name"],
        state=center.get("state"),
        sales_tax_pct=float(center.get("state_sales_tax_pct") or 0.0),
    )

    tiers = (center.get("unit_tiers") or {}).get(assumptions.customer_type)
    price, floor_units = _tier_price(tiers, units)
    if price is None:
        result.priced = False
        result.eligible = False
        result.notes = [f"No published {assumptions.customer_type.replace('_', ' ')} price; ask for a quote."]
        return result

    billable_units = units
    required = max(int(center.get("monthly_minimum_units") or 0), floor_units)
    if required > units:
        result.eligible = False
        billable_units = required
        notes.append(f"Needs {required:,} units/month; we assume {units:,}.")

    if center.get("price_is_floor"):
        result.eligible = False
        notes.append("Published price is a 'starting at' floor, not a quote. Ask for a real price.")

    extras = 0.0
    if needs_polybag:
        fee = center.get("polybag_fee")
        if fee is None:
            notes.append("Poly bag fee not published.")
        else:
            extras += float(fee)
    if is_bundle:
        fee = center.get("bundle_fee")
        if fee is None:
            notes.append("Bundling fee not published.")
        else:
            extras += float(fee)
    if hazmat:
        fee = center.get("hazmat_fee")
        if fee is None:
            notes.append("Hazmat fee not published; ask whether they take hazmat and what it costs.")
        else:
            extras += float(fee)

    per_unit = price + extras
    # Paying for units we do not send: spread the shortfall over the units we do send.
    minimum_allocation = 0.0
    if billable_units > units:
        minimum_allocation += price * (billable_units - units) / units
    min_usd = float(center.get("monthly_minimum_usd") or 0.0)
    if min_usd > 0:
        shortfall = min_usd - per_unit * units
        if shortfall > 0:
            minimum_allocation += shortfall / units
            notes.append(f"${min_usd:,.0f} monthly minimum is not reached at {units:,} units.")

    monthly_fee = float(center.get("monthly_fee") or 0.0) / units
    setup = float(center.get("setup_fee") or 0.0) / (units * assumptions.amortize_setup_fee_months)

    result.base_fee = money(price)
    result.extras = money(extras)
    result.minimum_allocation = money(minimum_allocation)
    result.monthly_fee_allocation = money(monthly_fee)
    result.setup_allocation = money(setup)
    result.total = money(per_unit + minimum_allocation + monthly_fee + setup)
    result.notes = notes
    return result


def compare_prep_centers(
    cfg: Config, *, needs_polybag: bool = False, is_bundle: bool = False, hazmat: bool = False
) -> list[PrepCost]:
    """All centers, cheapest usable one first; unpriced and ineligible ones last."""
    rows = [
        prep_cost_per_unit(key, cfg, needs_polybag=needs_polybag, is_bundle=is_bundle, hazmat=hazmat)
        for key in cfg.prep_centers
    ]
    return sorted(rows, key=lambda r: (not r.priced, not r.eligible, r.total))
