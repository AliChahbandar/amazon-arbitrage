"""True net profit per unit after every cost. This is the centre of the whole system.

    net_profit = sale_price - unit_cost (pack-size adjusted)
      - referral_fee - fba_fee (tier, weight, price band, season)
      - fuel_surcharge - inbound_placement
      - freight_supplier_to_prep - prep_center_fees
      - shipping_prep_to_amazon - storage (by months to sell)
      - returns_reserve - seller_plan_allocation
      - sales tax on the purchase (only while we have no resale certificate) - defect buffer
    ROI = net_profit / landed_cost;  margin = net_profit / sale_price
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel

from . import fees as F
from .config import Config
from .fees import Dimensions, money
from .prep import PrepCost, compare_prep_centers, prep_cost_per_unit


class CostBreakdown(BaseModel):
    scenario: str = "base"
    sale_price: float
    unit_cost: float
    sales_tax: float = 0.0
    referral_fee: float = 0.0
    referral_pct: float = 0.0
    fba_fee: float = 0.0
    fuel_surcharge: float = 0.0
    inbound_placement: float = 0.0
    freight_to_prep: float = 0.0
    prep_fees: float = 0.0
    ship_to_amazon: float = 0.0
    storage: float = 0.0
    returns_reserve: float = 0.0
    defect_buffer: float = 0.0
    seller_plan: float = 0.0
    fbm_shipping: float = 0.0        # FBM scenario only
    fbm_handling: float = 0.0        # FBM scenario only

    total_costs: float = 0.0
    landed_cost: float = 0.0         # cash out per unit before Amazon pays us
    net_profit: float = 0.0
    roi_pct: float = 0.0
    margin_pct: float = 0.0

    size_tier: str = ""
    shipping_weight_lb: float = 0.0
    price_band: str = ""
    rate_cards: list[str] = []
    months_to_sell: float = 0.0
    prep_center: str = ""
    notes: list[str] = []

    def lines(self) -> list[tuple[str, float]]:
        """Cost lines for display, in the order money leaves."""
        rows = [
            ("Unit cost (pack-size adjusted)", self.unit_cost),
            ("Sales tax on purchase", self.sales_tax),
            ("Freight, supplier to prep center", self.freight_to_prep),
            ("Prep center fees", self.prep_fees),
            ("Shipping, prep center to Amazon", self.ship_to_amazon),
            ("Inbound placement fee", self.inbound_placement),
            ("Referral fee", self.referral_fee),
            ("FBA fulfillment fee", self.fba_fee),
            ("Fuel and logistics surcharge", self.fuel_surcharge),
            ("Storage", self.storage),
            ("FBM shipping and packaging", self.fbm_shipping),
            ("FBM handling", self.fbm_handling),
            ("Returns reserve", self.returns_reserve),
            ("Defect / damage buffer", self.defect_buffer),
            ("Seller plan allocation", self.seller_plan),
        ]
        return [(label, value) for label, value in rows if value or label.startswith("Unit cost")]


class ProfitInput(BaseModel):
    sale_price: float
    unit_cost: float                       # per Amazon sellable unit, already pack-size adjusted
    category_key: str = "other"
    length_in: float
    width_in: float
    height_in: float
    weight_lb: float
    sell_start: dt.date                    # day the stock is available at Amazon
    months_to_sell: float = 1.75
    prep_center_key: str | None = None
    is_bundle: bool = False                # we have to bundle supplier units into one Amazon unit
    placement_estimate: str | None = None  # low | mid | high
    scenario: str = "base"
    price_includes_shipping: bool = False  # the supplier's price already covers delivery to us or the prep center
    dangerous_goods: bool = False          # hazmat: Amazon's dangerous-goods fee card and storage rates

    @property
    def dims(self) -> Dimensions:
        return Dimensions(self.length_in, self.width_in, self.height_in, self.weight_lb)


def _sample_dates(start: dt.date, months: float) -> list[dt.date]:
    days = max(int(round(months * F.DAYS_PER_MONTH)), 1)
    return [start + dt.timedelta(days=d) for d in range(0, days, 7)] or [start]


def _finish(b: CostBreakdown) -> CostBreakdown:
    costs = (
        b.unit_cost + b.sales_tax + b.referral_fee + b.fba_fee + b.fuel_surcharge + b.inbound_placement
        + b.freight_to_prep + b.prep_fees + b.ship_to_amazon + b.storage + b.returns_reserve
        + b.defect_buffer + b.seller_plan + b.fbm_shipping + b.fbm_handling
    )
    b.total_costs = money(costs)
    b.net_profit = money(b.sale_price - costs)
    b.landed_cost = money(
        b.unit_cost + b.sales_tax + b.freight_to_prep + b.prep_fees + b.ship_to_amazon + b.inbound_placement
    )
    b.roi_pct = round(b.net_profit / b.landed_cost * 100, 1) if b.landed_cost > 0 else 0.0
    b.margin_pct = round(b.net_profit / b.sale_price * 100, 1) if b.sale_price > 0 else 0.0
    return b


def _freight_in(inp: ProfitInput, cfg: Config) -> float:
    """Supplier to prep center (or to us when we prep). Nothing when the supplier's price includes delivery."""
    if inp.price_includes_shipping:
        return 0.0
    fr = cfg.costs.freight
    return money(max(inp.weight_lb * fr.supplier_to_prep_per_lb, fr.supplier_to_prep_min_per_unit))


def compute_profit(inp: ProfitInput, cfg: Config, *, prep: PrepCost | None = None) -> CostBreakdown:
    """Full FBA cost breakdown for one unit."""
    fees = cfg.fees
    category = cfg.category(inp.category_key)
    costs = cfg.costs
    dims = inp.dims
    notes: list[str] = []

    # Fulfillment fee and fuel surcharge, averaged over the weeks the stock is expected to sell in,
    # so a batch that sells across a rate-card change is charged a blend of both cards.
    samples = _sample_dates(inp.sell_start, inp.months_to_sell)
    dg = inp.dangerous_goods
    results = [F.fulfillment_fee(inp.sale_price, dims, d, fees, dangerous_goods=dg) for d in samples]
    fba = money(sum(r.fee for r in results) / len(results))
    fuel = money(sum(F.fuel_surcharge(r.fee, d, fees) for r, d in zip(results, samples)) / len(results))
    first = results[0]
    cards = list(dict.fromkeys(r.card_label for r in results))
    if any(r.estimated for r in results):
        notes.append("Part of the selling window uses the estimated 2027 fee card.")
    if dg:
        notes.append("Hazmat: priced with Amazon's dangerous-goods fulfillment and storage rates.")

    center_key = inp.prep_center_key or costs.default_prep_center
    if center_key not in cfg.prep_centers:
        center_key = costs.default_prep_center
    prep = prep or prep_cost_per_unit(
        center_key, cfg, needs_polybag=bool(category.get("needs_polybag")), is_bundle=inp.is_bundle, hazmat=dg
    )
    notes.extend(prep.notes)

    sales_tax = 0.0
    if not costs.sales_tax.has_resale_certificate and prep.sales_tax_pct:
        sales_tax = money(inp.unit_cost * prep.sales_tax_pct / 100.0)

    fr = costs.freight
    freight_in = _freight_in(inp, cfg)
    ship_out = money(max(dims.weight_lb * fr.prep_to_amazon_per_lb, fr.prep_to_amazon_min_per_unit))

    returns_pct = float(category.get("returns_reserve_pct", costs.reserves.returns_reserve_pct_default))
    b = CostBreakdown(
        scenario=inp.scenario,
        sale_price=money(inp.sale_price),
        unit_cost=money(inp.unit_cost),
        sales_tax=sales_tax,
        referral_fee=F.referral_fee(inp.sale_price, category),
        referral_pct=F.referral_pct(inp.sale_price, category),
        fba_fee=fba,
        fuel_surcharge=fuel,
        inbound_placement=F.inbound_placement_fee(
            first.size_tier, first.shipping_weight_lb, fees, estimate=inp.placement_estimate
        ),
        freight_to_prep=freight_in,
        prep_fees=prep.total,
        ship_to_amazon=ship_out,
        storage=F.storage_fee_per_unit(
            dims, first.size_tier, inp.sell_start, inp.months_to_sell, fees,
            min_months=costs.scenario.min_storage_months, dangerous_goods=dg,
        ),
        returns_reserve=money(inp.sale_price * returns_pct / 100.0),
        defect_buffer=money(inp.unit_cost * costs.reserves.defect_buffer_pct / 100.0),
        seller_plan=money(fees["selling_plan"]["professional_monthly_fee"] / costs.seller_plan.expected_monthly_units),
        size_tier=first.size_tier,
        shipping_weight_lb=first.shipping_weight_lb,
        price_band=first.price_band,
        rate_cards=cards,
        months_to_sell=round(inp.months_to_sell, 2),
        prep_center=prep.center_name,
        notes=notes,
    )
    return _finish(b)


def compute_fbm(inp: ProfitInput, cfg: Config) -> CostBreakdown:
    """Fulfilled-by-merchant comparison: we ship each order ourselves, no FBA, storage or placement fees."""
    category = cfg.category(inp.category_key)
    costs = cfg.costs
    dims = inp.dims
    prep = prep_cost_per_unit(inp.prep_center_key or costs.default_prep_center, cfg)
    sales_tax = 0.0
    if not costs.sales_tax.has_resale_certificate and prep.sales_tax_pct:
        sales_tax = money(inp.unit_cost * prep.sales_tax_pct / 100.0)
    returns_pct = float(category.get("returns_reserve_pct", costs.reserves.returns_reserve_pct_default))
    b = CostBreakdown(
        scenario="fbm",
        sale_price=money(inp.sale_price),
        unit_cost=money(inp.unit_cost),
        sales_tax=sales_tax,
        referral_fee=F.referral_fee(inp.sale_price, category),
        referral_pct=F.referral_pct(inp.sale_price, category),
        freight_to_prep=_freight_in(inp, cfg),
        fbm_shipping=money(costs.fbm.shipping_base + dims.weight_lb * costs.fbm.shipping_per_lb + costs.fbm.packaging_per_unit),
        fbm_handling=money(costs.fbm.handling_per_unit),
        returns_reserve=money(inp.sale_price * returns_pct / 100.0),
        defect_buffer=money(inp.unit_cost * costs.reserves.defect_buffer_pct / 100.0),
        seller_plan=money(cfg.fees["selling_plan"]["professional_monthly_fee"] / costs.seller_plan.expected_monthly_units),
        months_to_sell=round(inp.months_to_sell, 2),
        notes=["FBM: we ship every order. No Prime badge, so expect a lower Buy Box share."],
    )
    return _finish(b)


def self_prep_cost(cfg: Config) -> PrepCost:
    """Our own prep: supplies (and our time, if a rate is set). Sales tax at our own county's rate."""
    sp = cfg.costs.self_prep
    return PrepCost(
        center_key="self_prep", center_name=sp.location, base_fee=money(sp.labor_per_unit),
        extras=money(sp.supplies_per_unit), total=money(sp.supplies_per_unit + sp.labor_per_unit),
        sales_tax_pct=sp.sales_tax_pct,
        notes=[] if sp.labor_per_unit else ["Self-prep: our own time is not counted."],
    )


def compute_self_prep(inp: ProfitInput, cfg: Config) -> CostBreakdown:
    """FBA, but we label and pack ourselves and ship straight to Amazon: no prep-center fees."""
    return compute_profit(inp.model_copy(update={"scenario": "self_prep"}), cfg, prep=self_prep_cost(cfg))


class PrepComparison(BaseModel):
    center_key: str
    center_name: str
    state: str | None
    prep_per_unit: float
    net_profit: float
    roi_pct: float
    eligible: bool
    priced: bool
    is_default: bool
    notes: list[str] = []


class DealEconomics(BaseModel):
    base: CostBreakdown                # 90-day average Buy Box
    today: CostBreakdown               # today's Buy Box
    pessimistic: CostBreakdown         # 90-day low, slower sales, seasonal markdown
    fbm: CostBreakdown
    self_prep: CostBreakdown | None = None   # 90-day average, we prep ourselves (None on deals stored before it existed)
    prep_comparison: list[PrepComparison] = []
    cheapest_prep_key: str | None = None
    cheapest_prep_gain: float = 0.0    # extra profit per unit vs the default center
    seasonal_markdown_applied: bool = False


def seasonal_markdown_applies(category: dict[str, Any], sell_start: dt.date, pessimistic_months: float) -> bool:
    """Pessimistic case for seasonal goods: does slow-moving stock outlive the season it was bought for?"""
    season = category.get("seasonality") or {}
    if not season.get("seasonal") or not season.get("season_end"):
        return False
    season_end = F._as_date(season["season_end"])
    window_end = sell_start + dt.timedelta(days=int(pessimistic_months * F.DAYS_PER_MONTH))
    bought_for_this_season = season_end - dt.timedelta(days=150) <= sell_start <= season_end + dt.timedelta(days=45)
    return bought_for_this_season and window_end > season_end


def compute_economics(
    *,
    cfg: Config,
    unit_cost: float,
    category_key: str,
    dims: Dimensions,
    price_avg90: float,
    price_today: float | None,
    price_low90: float | None,
    sell_start: dt.date,
    months_to_sell: float | None = None,
    is_bundle: bool = False,
    with_prep_comparison: bool = True,
    price_includes_shipping: bool = False,
    dangerous_goods: bool = False,
) -> DealEconomics:
    """Base, today, pessimistic, FBM and self-prep scenarios plus the prep-center comparison for one deal."""
    costs = cfg.costs
    category = cfg.category(category_key)
    months = float(months_to_sell or costs.scenario.default_months_to_sell)
    common: dict[str, Any] = dict(
        unit_cost=unit_cost, category_key=category_key, length_in=dims.length_in, width_in=dims.width_in,
        height_in=dims.height_in, weight_lb=dims.weight_lb, sell_start=sell_start, is_bundle=is_bundle,
        price_includes_shipping=price_includes_shipping, dangerous_goods=dangerous_goods,
    )
    base = compute_profit(ProfitInput(sale_price=price_avg90, months_to_sell=months, scenario="base", **common), cfg)
    today_price = price_today if price_today and price_today > 0 else price_avg90
    today = compute_profit(ProfitInput(sale_price=today_price, months_to_sell=months, scenario="today", **common), cfg)

    pess_months = months * costs.scenario.pessimistic_time_multiplier
    pess_price = min(p for p in (price_low90, price_avg90, today_price) if p and p > 0)
    markdown = seasonal_markdown_applies(category, sell_start, pess_months)
    notes: list[str] = []
    if markdown:
        pct = float(category["seasonality"].get("post_season_markdown_pct", 0))
        pess_price = pess_price * (1 - pct / 100.0)
        notes.append(f"Post-season markdown of {pct:g}% applied to the 90-day low.")
    pessimistic = compute_profit(
        ProfitInput(
            sale_price=money(pess_price), months_to_sell=pess_months, scenario="pessimistic",
            placement_estimate=cfg.fees["inbound_placement"].get("pessimistic_estimate", "high"), **common,
        ),
        cfg,
    )
    pessimistic.notes = notes + pessimistic.notes

    fbm = compute_fbm(ProfitInput(sale_price=price_avg90, months_to_sell=months, scenario="fbm", **common), cfg)
    self_prep = compute_self_prep(ProfitInput(sale_price=price_avg90, months_to_sell=months, **common), cfg)

    comparison: list[PrepComparison] = []
    cheapest_key, gain = None, 0.0
    if with_prep_comparison:
        default_key = costs.default_prep_center
        for pc in compare_prep_centers(
            cfg, needs_polybag=bool(category.get("needs_polybag")), is_bundle=is_bundle, hazmat=dangerous_goods,
        ):
            if not pc.priced:
                comparison.append(PrepComparison(
                    center_key=pc.center_key, center_name=pc.center_name, state=pc.state, prep_per_unit=0.0,
                    net_profit=0.0, roi_pct=0.0, eligible=False, priced=False,
                    is_default=pc.center_key == default_key, notes=pc.notes,
                ))
                continue
            alt = compute_profit(
                ProfitInput(sale_price=price_avg90, months_to_sell=months, prep_center_key=pc.center_key, **common),
                cfg, prep=pc,
            )
            comparison.append(PrepComparison(
                center_key=pc.center_key, center_name=pc.center_name, state=pc.state, prep_per_unit=pc.total,
                net_profit=alt.net_profit, roi_pct=alt.roi_pct, eligible=pc.eligible, priced=True,
                is_default=pc.center_key == default_key, notes=pc.notes,
            ))
        usable = [c for c in comparison if c.priced and c.eligible]
        if usable:
            best = max(usable, key=lambda c: c.net_profit)
            cheapest_key = best.center_key
            gain = money(best.net_profit - base.net_profit)

    return DealEconomics(
        base=base, today=today, pessimistic=pessimistic, fbm=fbm, self_prep=self_prep, prep_comparison=comparison,
        cheapest_prep_key=cheapest_key, cheapest_prep_gain=gain, seasonal_markdown_applied=markdown,
    )
