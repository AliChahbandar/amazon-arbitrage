"""Full per-unit profit, checked line by line by hand."""
import datetime as dt

import pytest

from arb.fees import Dimensions
from arb.margin import ProfitInput, compute_economics, compute_fbm, compute_profit, seasonal_markdown_applies
from arb.prep import compare_prep_centers, prep_cost_per_unit


def profit(cfg, **kwargs):
    return compute_profit(ProfitInput(**kwargs), cfg)


def test_deodorant_799_full_breakdown(cfg):
    b = profit(cfg, sale_price=7.99, unit_cost=3.15, category_key="health_beauty", length_in=5.6, width_in=2.6,
               height_in=1.4, weight_lb=0.24, sell_start=dt.date(2026, 6, 1), months_to_sell=1.0)
    assert b.referral_fee == 0.64          # 8% of 7.99
    assert b.fba_fee == 2.91               # large standard, 4 oz or less, under $10, non-peak
    assert b.fuel_surcharge == 0.10        # 3.5% of 2.91
    assert b.inbound_placement == 0.30     # middle of $0.20-$0.40
    assert b.freight_to_prep == 0.12       # 0.24 lb x $0.50
    assert b.prep_fees == 1.27             # $1.25 + $60 registration spread over 12 months x 300 units
    assert b.ship_to_amazon == 0.10        # 0.24 lb x $0.40 = 0.096
    assert b.storage == 0.00               # 0.0118 cu ft
    assert b.returns_reserve == 0.16       # 2% of 7.99
    assert b.defect_buffer == 0.03         # 1% of 3.15
    assert b.seller_plan == 0.13           # $39.99 / 300 units
    assert b.sales_tax == 0.0              # Montana prep center
    assert b.total_costs == 8.91
    assert b.net_profit == -0.92           # a $7.99 item loses money at this cost
    assert b.landed_cost == 4.94
    assert b.margin_pct == -11.5 and b.roi_pct == -18.6


def test_detergent_1999_full_breakdown(cfg):
    b = profit(cfg, sale_price=19.99, unit_cost=9.80, category_key="household", length_in=8.5, width_in=6.5,
               height_in=5.0, weight_lb=2.4, sell_start=dt.date(2026, 6, 1), months_to_sell=1.0)
    assert (b.referral_fee, b.fba_fee, b.fuel_surcharge) == (3.00, 6.10, 0.21)
    assert (b.inbound_placement, b.freight_to_prep, b.prep_fees, b.ship_to_amazon) == (0.47, 1.20, 1.27, 0.96)
    assert (b.storage, b.returns_reserve, b.defect_buffer, b.seller_plan) == (0.06, 0.40, 0.10, 0.13)
    assert b.total_costs == 23.70
    assert b.net_profit == -3.71
    assert b.landed_cost == 13.70


def test_toy_1499_at_peak_full_breakdown(cfg):
    b = profit(cfg, sale_price=14.99, unit_cost=4.95, category_key="toys", length_in=6.9, width_in=6.6,
               height_in=4.9, weight_lb=0.85, sell_start=dt.date(2026, 11, 20), months_to_sell=1.0)
    assert b.rate_cards == ["Holiday peak (Oct 15, 2026 - Jan 14, 2027)"]
    assert b.referral_fee == 2.25          # 15% of 14.99
    assert b.fba_fee == 5.89               # dimensional weight 1.61 lb, peak card
    assert b.fuel_surcharge == 0.21
    assert b.inbound_placement == 0.47
    assert b.freight_to_prep == 0.43       # 0.85 lb x $0.50 = 0.425
    assert b.prep_fees == 1.27
    assert b.ship_to_amazon == 0.34
    assert b.storage == 0.15               # 0.129 cu ft x $2.40 x half a month
    assert b.returns_reserve == 0.60       # toys reserve 4%
    assert b.defect_buffer == 0.05
    assert b.seller_plan == 0.13
    assert b.total_costs == 16.74
    assert b.net_profit == -1.75
    assert b.landed_cost == 7.46
    assert b.roi_pct == -23.5 and b.margin_pct == -11.7


def test_profit_identity_holds(cfg):
    b = profit(cfg, sale_price=28.94, unit_cost=10.75, category_key="health_beauty", length_in=3.3, width_in=3.3,
               height_in=3.2, weight_lb=0.42, sell_start=dt.date(2026, 6, 1), months_to_sell=1.75)
    assert b.net_profit == pytest.approx(b.sale_price - b.total_costs, abs=0.005)
    assert b.net_profit > 0
    assert b.roi_pct == pytest.approx(b.net_profit / b.landed_cost * 100, abs=0.06)
    assert sum(value for _, value in b.lines()) == pytest.approx(b.total_costs, abs=0.005)


def test_fee_card_blends_across_a_rate_change(cfg):
    kwargs = dict(sale_price=14.99, unit_cost=4.95, category_key="toys", length_in=6.9, width_in=6.6, height_in=4.9, weight_lb=0.85)
    peak_only = profit(cfg, sell_start=dt.date(2026, 11, 20), months_to_sell=1.0, **kwargs)
    crossing = profit(cfg, sell_start=dt.date(2026, 12, 20), months_to_sell=2.0, **kwargs)
    assert len(crossing.rate_cards) == 2
    assert crossing.fba_fee != peak_only.fba_fee
    assert any("estimated 2027" in note for note in crossing.notes)


def test_sales_tax_only_without_resale_certificate(cfg):
    kwargs = dict(sale_price=24.99, unit_cost=8.00, category_key="kitchen_home", length_in=10.4, width_in=3.6,
                  height_in=2.7, weight_lb=0.7, sell_start=dt.date(2026, 6, 1), months_to_sell=1.0)
    montana = profit(cfg, **kwargs)                                  # default: Montana, no sales tax
    new_york = profit(cfg, prep_center_key="amz_prep", **kwargs)     # 4% state rate
    assert montana.sales_tax == 0.0
    assert new_york.sales_tax == 0.32
    certified = cfg.model_copy(deep=True)
    certified.costs.sales_tax.has_resale_certificate = True
    assert profit(certified, prep_center_key="amz_prep", **kwargs).sales_tax == 0.0


def test_scenarios(cfg):
    econ = compute_economics(
        cfg=cfg, unit_cost=7.95, category_key="kitchen_home", dims=Dimensions(10.4, 3.6, 2.7, 0.7),
        price_avg90=24.97, price_today=25.40, price_low90=23.50, sell_start=dt.date(2026, 6, 1), months_to_sell=1.75,
    )
    assert econ.base.sale_price == 24.97 and econ.today.sale_price == 25.40
    assert econ.pessimistic.sale_price == 23.50
    assert econ.pessimistic.months_to_sell == 3.5                     # twice the time to sell
    assert econ.pessimistic.inbound_placement > econ.base.inbound_placement
    assert econ.pessimistic.net_profit < econ.base.net_profit < econ.today.net_profit
    assert not econ.seasonal_markdown_applied
    # FBM: no FBA fee, storage or placement; we pay to ship each order
    assert econ.fbm.fba_fee == 0 and econ.fbm.storage == 0 and econ.fbm.inbound_placement == 0
    assert econ.fbm.fbm_shipping == pytest.approx(4.25 + 0.7 * 1.10 + 0.45, abs=0.006)


def test_seasonal_markdown_in_pessimistic_case(cfg):
    toys = cfg.category("toys")
    assert seasonal_markdown_applies(toys, dt.date(2026, 12, 19), 3.5)       # lands late, sells into spring
    assert not seasonal_markdown_applies(toys, dt.date(2026, 3, 1), 3.5)     # bought far from the season
    assert not seasonal_markdown_applies(cfg.category("kitchen_home"), dt.date(2026, 12, 19), 3.5)
    econ = compute_economics(
        cfg=cfg, unit_cost=6.0, category_key="toys", dims=Dimensions(10.1, 8.1, 2.8, 1.6),
        price_avg90=29.94, price_today=29.94, price_low90=28.17, sell_start=dt.date(2026, 12, 19), months_to_sell=1.8,
    )
    assert econ.seasonal_markdown_applied
    assert econ.pessimistic.sale_price == pytest.approx(28.17 * 0.70, abs=0.006)   # 30% post-season markdown


def test_fbm_breakdown(cfg):
    b = compute_fbm(ProfitInput(sale_price=19.99, unit_cost=6.0, category_key="kitchen_home", length_in=8.9,
                                width_in=3.4, height_in=2.6, weight_lb=0.58, sell_start=dt.date(2026, 6, 1)), cfg)
    assert b.scenario == "fbm"
    assert b.fbm_shipping == 5.34          # 4.25 + 0.58 x 1.10 + 0.45
    assert b.net_profit == pytest.approx(19.99 - b.total_costs, abs=0.005)


def test_prep_center_costs(cfg):
    assert prep_cost_per_unit("ready_set_prep_n_pack", cfg).total == 1.27
    # Urva: $0.55 x 300 = $165, under the $300 monthly minimum; the $135 shortfall adds $0.45 a unit
    urva = prep_cost_per_unit("urva_prep_center", cfg)
    assert (urva.base_fee, urva.minimum_allocation, urva.total, urva.eligible) == (0.55, 0.45, 1.00, True)
    assert prep_cost_per_unit("urva_prep_center", cfg, monthly_units=600).total == 0.55
    assert prep_cost_per_unit("montana_prep_solutions", cfg).base_fee == 1.25          # 201-1,500 tier
    assert prep_cost_per_unit("montana_prep_solutions", cfg, monthly_units=150).base_fee == 1.49
    assert prep_cost_per_unit("montana_prep_solutions", cfg, needs_polybag=True).extras == 0.20
    dollan = prep_cost_per_unit("dollan_prep_center", cfg)                              # needs 400 units a month
    assert dollan.eligible is False and "400" in " ".join(dollan.notes)
    assert prep_cost_per_unit("heroic_prep", cfg).eligible is False                     # needs 1,000 units a month


def test_prep_comparison_cheapest_vs_default(cfg):
    rows = compare_prep_centers(cfg)
    usable = [r for r in rows if r.priced and r.eligible]
    assert len([r for r in rows if r.priced]) >= 8
    assert usable[0].total <= usable[-1].total
    econ = compute_economics(
        cfg=cfg, unit_cost=7.95, category_key="kitchen_home", dims=Dimensions(10.4, 3.6, 2.7, 0.7),
        price_avg90=24.97, price_today=24.97, price_low90=23.5, sell_start=dt.date(2026, 6, 1), months_to_sell=1.75,
    )
    default = next(c for c in econ.prep_comparison if c.is_default)
    best = next(c for c in econ.prep_comparison if c.center_key == econ.cheapest_prep_key)
    assert default.net_profit == econ.base.net_profit
    assert best.eligible and best.net_profit >= default.net_profit
    assert econ.cheapest_prep_gain == pytest.approx(best.net_profit - default.net_profit, abs=0.006)
