"""Filters, flags, buy quantity and the 0-100 score. Thresholds and weights live in `config/rules.yaml`.

SCORE WEIGHTS (defaults): net margin 30, ROI 30, velocity 15, competition 12.5, price stability 12.5.
Each component is scaled 0-1 against the "full marks" values in rules.yaml and multiplied by its weight.
Margin and ROI carry 60 of the 100 points on purpose: the system is margin first.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from pydantic import BaseModel

from .config import Config, Rules
from .fees import _as_date
from .margin import DealEconomics
from .market import MarketData
from .packsize import PackResolution

WEEKS_PER_MONTH = 4.345


class Flag(BaseModel):
    key: str
    label: str
    level: str = "warn"      # info | warn | danger
    detail: str = ""


class QuantityPlan(BaseModel):
    my_monthly_share: float = 0.0
    qty_low: int = 0             # about 6 weeks of stock, in Amazon units
    qty_high: int = 0            # about 8 weeks
    qty_suggested: int = 0
    min_order_units: int = 1     # supplier MOQ expressed in Amazon units
    order_increment: int = 1     # one supplier case, in Amazon units
    weeks_of_stock: float = 0.0
    months_to_sell: float = 0.0
    moq_exceeds_stock: bool = False
    note: str = ""


def my_share_of_sales(monthly_sold: float | None, fba_offers: int | None) -> float:
    """My share of sales = estimated monthly sales / (FBA offers + 1)."""
    if not monthly_sold or monthly_sold <= 0:
        return 0.0
    return monthly_sold / ((fba_offers or 0) + 1)


def suggest_quantity(
    my_monthly_share: float,
    rules: Rules,
    *,
    case_pack_amazon_units: float = 1,
    moq_amazon_units: float = 1,
    default_months: float = 1.75,
) -> QuantityPlan:
    """6 to 8 weeks of stock, in whole supplier cases, never below the supplier MOQ."""
    increment = max(int(math.floor(case_pack_amazon_units)), 1)
    min_units = max(int(math.ceil(moq_amazon_units / increment)) * increment, increment)
    plan = QuantityPlan(my_monthly_share=round(my_monthly_share, 1), min_order_units=min_units, order_increment=increment)
    if my_monthly_share <= 0:
        plan.qty_low = plan.qty_high = plan.qty_suggested = min_units
        plan.months_to_sell = default_months
        plan.note = "No sales estimate, so only the supplier minimum is suggested."
        return plan
    weekly = my_monthly_share / WEEKS_PER_MONTH
    low_raw = weekly * rules.buy_quantity.weeks_of_stock_min
    high_raw = weekly * rules.buy_quantity.weeks_of_stock_max
    plan.qty_low = max(int(math.floor(low_raw / increment)) * increment, increment)
    plan.qty_high = max(int(math.floor(high_raw / increment)) * increment, plan.qty_low)
    suggested = plan.qty_high
    if min_units > plan.qty_high:
        plan.moq_exceeds_stock = True
        suggested = min_units
        plan.note = (
            f"Supplier minimum ({min_units} units) is more than {rules.buy_quantity.weeks_of_stock_max:g} weeks of stock."
        )
    plan.qty_suggested = suggested
    plan.weeks_of_stock = round(suggested / weekly, 1)
    plan.months_to_sell = round(max(suggested / my_monthly_share, 0.25), 2)
    return plan


def _norm(text: str) -> str:
    """Lower case, accents dropped ("Lancôme" -> "lancome"), punctuation to spaces."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9 ]+", " ", plain.lower())


def title_similarity(supplier_title: str, supplier_brand: str, amazon_title: str) -> float:
    """0-1 similarity between a supplier line and the Amazon title (token overlap blended with sequence ratio)."""
    a, b = _norm(f"{supplier_brand} {supplier_title}"), _norm(amazon_title)
    if not a.strip() or not b.strip():
        return 0.0
    ta, tb = set(a.split()), set(b.split())
    overlap = len(ta & tb) / max(len(ta), 1)
    return round(0.6 * overlap + 0.4 * SequenceMatcher(None, a, b).ratio(), 3)


def is_gated_brand(brand: str, title: str, rules: Rules) -> str | None:
    """Return the gated brand name when the listing's brand (or the first words of its title) matches."""
    brand_norm = _norm(brand).strip()
    title_norm = f" {_norm(title)} "
    for gated in rules.flags.gated_brands:
        g = _norm(gated).strip()
        if not g:
            continue
        if brand_norm == g:
            return gated
        # single short words like "all" are matched on the brand field only
        if len(g) > 3 and title_norm.startswith(f" {g} "):
            return gated
    return None


def hazmat_word(title: str, rules: Rules) -> str | None:
    """The first hazmat keyword (aerosol, perfume, ...) in a title, if any."""
    low = title.lower()
    return next((w for w in rules.flags.hazmat_keywords if re.search(rf"\b{re.escape(w)}\b", low)), None)


def is_dangerous_goods(market: MarketData, rules: Rules) -> bool:
    """Price this listing with Amazon's hazmat fees? Amazon's own classification decides when the data has it;
    only when it is missing does a hazmat word in the title count."""
    if market.is_hazmat:
        return True
    return not market.hazmat_checked and hazmat_word(market.title, rules) is not None


def build_flags(
    market: MarketData,
    pack: PackResolution,
    econ: DealEconomics,
    plan: QuantityPlan,
    cfg: Config,
    *,
    supplier_title: str,
    supplier_brand: str,
    today: dt.date,
    arrival: dt.date,
) -> list[Flag]:
    rules = cfg.rules
    category = cfg.category(market.category_key)
    flags: list[Flag] = []

    word = hazmat_word(market.title, rules)
    if market.is_hazmat or word:
        if market.is_hazmat:
            detail = f"Catalog marks this as dangerous goods ({market.hazmat_type})."
        else:
            detail = f"Title contains '{word}'. Needs dangerous-goods approval and costs more to fulfil."
        if is_dangerous_goods(market, rules):
            detail += " Profit is worked out with Amazon's dangerous-goods fees and the prep center's hazmat charge."
        else:
            detail += " Amazon's catalog does not list it as dangerous goods, so normal fees are used."
        flags.append(Flag(key="hazmat", label="Hazmat", level="danger", detail=detail))

    elif not market.hazmat_checked:
        flags.append(Flag(
            key="hazmat_unchecked", label="Hazmat not checked", level="info",
            detail="The Keepa export had no hazmat column. Check the listing in Seller Central before buying.",
        ))

    if market.from_upload and market.last_update is not None:
        age = (today - market.last_update.date()).days
        if age > rules.keepa_upload.max_age_days:
            flags.append(Flag(
                key="keepa_old", label=f"Keepa data {age} days old", level="warn",
                detail=f"Prices and sales come from a Keepa export uploaded {market.last_update:%b %d}. "
                       "Export these codes from Keepa again before ordering.",
            ))

    gated = is_gated_brand(market.brand, market.title, rules)
    if gated:
        flags.append(Flag(
            key="gated_brand", label="Gated brand", level="warn",
            detail=f"{gated} usually needs brand approval: invoices from an authorized distributor. See the brand lookup under Suppliers.",
        ))
    elif int(category.get("gating_difficulty", 1)) >= 4:
        flags.append(Flag(key="gated_category", label="Often gated", level="warn", detail=str(category.get("gating_notes", "")).strip()))

    if supplier_title:
        similarity = title_similarity(supplier_title, supplier_brand, market.title)
        if similarity < rules.flags.fuzzy_match_threshold:
            flags.append(Flag(
                key="fuzzy_match", label="Fuzzy match", level="warn",
                detail=f"Supplier line '{supplier_title}' only loosely matches the Amazon title (similarity {similarity:.2f}). Confirm it is the same item.",
            ))

    if pack.ambiguous:
        flags.append(Flag(key="pack_size", label="Pack size unclear", level="danger", detail=pack.reason))
    elif pack.multiplier != 1:
        flags.append(Flag(key="pack_multiplier", label=f"{pack.multiplier:g}x pack", level="info", detail=pack.reason))

    season = category.get("seasonality") or {}
    if season.get("seasonal") and season.get("season_inbound_cutoff"):
        cutoff, season_end = _as_date(season["season_inbound_cutoff"]), _as_date(season.get("season_end"))
        if cutoff - dt.timedelta(days=120) <= today and (season_end is None or today <= season_end) and arrival > cutoff:
            flags.append(Flag(
                key="seasonal_timing", label="Misses the season", level="danger",
                detail=(
                    f"Ordered today, stock reaches Amazon about {arrival:%b %d}, after the {cutoff:%b %d} holiday "
                    "cutoff. Sales are estimated at off-season speed and the pessimistic case includes a markdown."
                ),
            ))
        elif cutoff - dt.timedelta(days=120) <= today <= cutoff:
            flags.append(Flag(
                key="seasonal", label="Seasonal", level="info",
                detail=f"Holiday item. Stock must be checked in at Amazon by about {cutoff:%b %d}.",
            ))
    if econ.seasonal_markdown_applied and not any(f.key == "seasonal_timing" for f in flags):
        flags.append(Flag(key="seasonal_markdown", label="Markdown risk", level="warn",
                          detail="Slow sales would leave stock after the season; the pessimistic case assumes a markdown."))

    if category.get("expiration_dated"):
        flags.append(Flag(key="expiration", label="Expiration dated", level="info",
                          detail=str(category.get("expiration_prep_note") or "Check remaining shelf life before buying.")))
    if market.dims_estimated:
        flags.append(Flag(key="dims_missing", label="Size unknown", level="warn",
                          detail="No package dimensions in the catalog. Fees use a conservative default size (10 x 8 x 4 in, 1.5 lb)."))
    if market.price_source != "buybox":
        flags.append(Flag(key="no_buybox", label="No Buy Box history", level="warn",
                          detail="Prices are from the lowest new offer, not the Buy Box."))
    if market.monthly_sold is None:
        flags.append(Flag(key="no_sales_estimate", label="Sales unknown", level="warn",
                          detail="No monthly sales estimate; the quantity is only the supplier minimum."))
    if plan.moq_exceeds_stock:
        flags.append(Flag(key="moq_high", label="MOQ over 8 weeks", level="warn", detail=plan.note))
    if any("estimated 2027" in note for note in econ.base.notes):
        flags.append(Flag(key="fee_estimate", label="2027 fees estimated", level="info",
                          detail="Part of the selling window falls after Jan 15, 2027, where the fee card is an estimate."))
    return flags


@dataclass(frozen=True)
class Bar:
    """The ROI and margin a listing has to clear. Fast sellers get a lower bar, never a higher one."""
    min_roi_pct: float
    min_margin_pct: float
    fast: bool = False
    note: str = ""


def bar_for(market: MarketData, rules: Rules) -> Bar:
    t = rules.thresholds
    cutoff = t.fast_seller_monthly_sold
    if cutoff and market.monthly_sold is not None and market.monthly_sold >= cutoff:
        return Bar(min(t.min_roi_pct, t.fast_seller_min_roi_pct), min(t.min_margin_pct, t.fast_seller_min_margin_pct),
                   fast=True, note=f" (the bar for {cutoff:,}+ bought a month)")
    return Bar(t.min_roi_pct, t.min_margin_pct)


def fast_seller_flag(market: MarketData, econ: DealEconomics, rules: Rules) -> Flag | None:
    """Marks a deal that only clears the bar because it sells very often."""
    bar, t, base = bar_for(market, rules), rules.thresholds, econ.base
    if not bar.fast or (base.roi_pct >= t.min_roi_pct and base.margin_pct >= t.min_margin_pct):
        return None
    return Flag(key="fast_seller_bar", label="Passes on the fast-seller bar", level="info",
                detail=f"{market.monthly_sold:,} bought a month, so it needs {bar.min_roi_pct:g}% ROI and "
                       f"{bar.min_margin_pct:g}% margin instead of {t.min_roi_pct:g}% and {t.min_margin_pct:g}%.")


def evaluate(market: MarketData, econ: DealEconomics, rules: Rules) -> tuple[str, list[str]]:
    """Return (status, reasons). 'skip' = a hard rule about the listing; 'fail' = the money does not work."""
    skip: list[str] = []
    s = rules.skip_rules
    if market.amazon_instock_pct_90 > s.max_amazon_instock_pct_90d:
        skip.append(f"Amazon itself was in stock {market.amazon_instock_pct_90:.0f}% of the last 90 days (limit {s.max_amazon_instock_pct_90d:g}%).")
    if market.fba_offers is not None and market.fba_offers > s.max_fba_offers:
        skip.append(f"{market.fba_offers} FBA offers (limit {s.max_fba_offers}).")
    if market.price_drop_pct_90 > s.max_price_drop_pct_90d:
        skip.append(f"Price is {market.price_drop_pct_90:.0f}% below its 90-day average (limit {s.max_price_drop_pct_90d:g}%).")
    if market.monthly_sold is not None and market.monthly_sold < s.min_monthly_sales:
        skip.append(f"About {market.monthly_sold} sales a month ({market.monthly_sold_source}); the minimum is {s.min_monthly_sales}.")
    if skip:
        return "skip", skip

    fail: list[str] = []
    t = rules.thresholds
    bar = bar_for(market, rules)
    base = econ.base
    if base.net_profit < t.min_net_profit:
        shown = f"-${abs(base.net_profit):.2f}" if base.net_profit < 0 else f"${base.net_profit:.2f}"
        fail.append(f"Net profit {shown} is under ${t.min_net_profit:.2f} per unit.")
    if base.roi_pct < bar.min_roi_pct:
        fail.append(f"ROI {base.roi_pct:.1f}% is under {bar.min_roi_pct:g}%{bar.note}.")
    if base.margin_pct < bar.min_margin_pct:
        fail.append(f"Net margin {base.margin_pct:.1f}% is under {bar.min_margin_pct:g}%{bar.note}.")
    if t.require_pessimistic_profit and econ.pessimistic.net_profit <= 0:
        fail.append(f"Loses ${abs(econ.pessimistic.net_profit):.2f} per unit in the pessimistic case.")
    return ("fail", fail) if fail else ("pass", [])


def too_good_flag(econ: DealEconomics, rules: Rules) -> Flag | None:
    """Wholesale returns this high usually mean the numbers compare different things."""
    limit = rules.thresholds.too_good_roi_pct
    if not limit or econ.base.roi_pct < limit:
        return None
    return Flag(key="too_good", label="Looks too good", level="warn",
                detail=f"ROI {econ.base.roi_pct:.0f}%. That usually means a different pack size, a different product "
                       "or an old supplier price. Check the supplier's offer and the Amazon listing before ordering.")


def low_stock_flag(stock_units: int | None, multiplier: float, plan: QuantityPlan) -> Flag | None:
    """The supplier has fewer units at this price than the suggested buy."""
    if stock_units is None:
        return None
    available = int(stock_units // max(multiplier, 1e-9))
    need = max(plan.qty_low, plan.min_order_units)
    if available >= need:
        return None
    wanted = f"a suggested {plan.qty_low} to {plan.qty_high}" if plan.qty_low else f"a minimum order of {plan.min_order_units}"
    return Flag(key="low_stock", label=f"Only {stock_units} in stock", level="warn",
                detail=f"Only {stock_units} available at this price, enough for {available} Amazon units against {wanted}. "
                       "More would cost more or come from another offer.")


def self_prep_passes(status: str, econ: DealEconomics, rules: Rules, market: MarketData) -> bool:
    """Would the money work if we prepped it ourselves? Listing rules (skip) and the fast-seller bar still apply."""
    s = econ.self_prep
    if status == "skip" or s is None:
        return False
    t = rules.thresholds
    bar = bar_for(market, rules)
    if s.net_profit < t.min_net_profit or s.roi_pct < bar.min_roi_pct or s.margin_pct < bar.min_margin_pct:
        return False
    if t.require_pessimistic_profit:
        # same sale price and fees as the pessimistic case; only the prep, freight-in and tax lines differ
        base = econ.base
        saved = (base.prep_fees + base.freight_to_prep + base.sales_tax) - (s.prep_fees + s.freight_to_prep + s.sales_tax)
        if econ.pessimistic.net_profit + saved <= 0:
            return False
    return True


def _scale(value: float, zero: float, full: float) -> float:
    if full == zero:
        return 0.0
    return min(max((value - zero) / (full - zero), 0.0), 1.0)


def score_deal(market: MarketData, econ: DealEconomics, plan: QuantityPlan, rules: Rules) -> tuple[float, dict[str, float]]:
    """0-100. Margin and ROI weigh most, then velocity, competition and price stability."""
    w, fm = rules.scoring.weights, rules.scoring.full_marks
    base = econ.base
    price_range = 0.0
    if market.price_avg90 and market.price_low90 is not None:
        price_range = max((market.price_avg90 - market.price_low90) / market.price_avg90 * 100.0, 0.0)
    parts = {
        "margin": _scale(base.margin_pct, 0.0, fm.margin_pct),
        "roi": _scale(base.roi_pct, 0.0, fm.roi_pct),
        "velocity": _scale(plan.my_monthly_share, 0.0, fm.monthly_units_my_share),
        "competition": 0.5 if market.fba_offers is None else _scale(
            float(market.fba_offers), float(rules.skip_rules.max_fba_offers), float(fm.fba_offers_best)
        ),
        # no 90-day low (a Keepa Pro export has none): neutral, like an unknown offer count
        "stability": 0.5 if market.price_low90 is None else _scale(price_range, fm.price_range_pct_worst, fm.price_range_pct_best),
    }
    points = {
        "margin": parts["margin"] * w.margin,
        "roi": parts["roi"] * w.roi,
        "velocity": parts["velocity"] * w.velocity,
        "competition": parts["competition"] * w.competition,
        "stability": parts["stability"] * w.stability,
    }
    return round(sum(points.values()), 1), {k: round(v, 1) for k, v in points.items()}


def exceeds_spend_filter(min_order_cost: float, rules: Rules, limit: float | None = None) -> bool:
    """Optional spend filter: hide deals whose minimum order costs more than the limit. Off by default."""
    if limit is None:
        if not rules.spend_filter.enabled:
            return False
        limit = rules.spend_filter.max_min_order_cost
    return min_order_cost > limit
