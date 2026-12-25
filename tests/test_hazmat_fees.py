"""Hazmat (dangerous goods): Amazon's own fulfillment and storage rates, and the prep center's surcharge."""
import datetime as dt

import pytest

from arb import fees as F
from arb.fees import Dimensions
from arb.margin import ProfitInput, compute_economics, compute_profit
from arb.market import MarketData
from arb.pipeline import ItemInput, analyze_market
from arb.prep import prep_cost_per_unit
from arb.scoring import is_dangerous_goods

NON_PEAK = dt.date(2026, 6, 15)
PEAK = dt.date(2026, 11, 20)
TODAY = dt.date(2026, 6, 1)

DEODORANT = Dimensions(5.6, 2.6, 1.4, 0.24)     # large standard, 3.84 oz billed
DETERGENT = Dimensions(8.5, 6.5, 5.0, 2.4)      # large standard, 2.4 lb billed
BLISTER = Dimensions(5.9, 3.6, 0.7, 0.11)       # small standard, 1.76 oz
BULKY = Dimensions(11.8, 9.6, 8.4, 5.9)         # small bulky, 6.85 lb dimensional


def market(**overrides):
    base = dict(asin="B0TEST0001", title="Tequila Noir Perfume for Men 3.3 oz", brand="Tequila",
                category_key="health_beauty", price_today=24.97, price_avg90=24.97, price_low90=23.50,
                price_high90=25.50, amazon_instock_pct_90=3.0, fba_offers=4, monthly_sold=1350,
                length_in=5.6, width_in=2.6, height_in=1.4, weight_lb=0.24)
    base.update(overrides)
    return MarketData(**base)


def test_hazmat_fulfillment_fee_non_peak(cfg):
    fee = F.fulfillment_fee(7.99, DEODORANT, NON_PEAK, cfg.fees, dangerous_goods=True)
    assert (fee.card_id, fee.size_tier, fee.fee) == ("us_2026_dg_nonpeak", "large_standard", 3.73)  # 2.91 normally
    assert F.fulfillment_fee(19.99, DETERGENT, NON_PEAK, cfg.fees, dangerous_goods=True).fee == 6.56  # 2.25-2.5 lb row
    assert F.fulfillment_fee(12.99, BLISTER, NON_PEAK, cfg.fees, dangerous_goods=True).fee == 4.29   # 2 oz or less
    # 3.6 lb = 57.6 oz: base $7.43 + 3 intervals of 4 oz above 3 lb x $0.08
    assert F.fulfillment_fee(24.99, Dimensions(10, 8, 4, 3.6), NON_PEAK, cfg.fees, dangerous_goods=True).fee == 7.67


def test_hazmat_fulfillment_fee_at_peak(cfg):
    fee = F.fulfillment_fee(7.99, DEODORANT, PEAK, cfg.fees, dangerous_goods=True)
    assert (fee.card_id, fee.fee) == ("us_2026_dg_peak", 4.32)
    assert F.fulfillment_fee(19.99, DETERGENT, PEAK, cfg.fees, dangerous_goods=True).fee == 7.35
    # small bulky: $9.83 + 6 lb above the first x $0.38
    assert F.fulfillment_fee(17.92, BULKY, PEAK, cfg.fees, dangerous_goods=True).fee == pytest.approx(9.83 + 6 * 0.38)


def test_normal_items_keep_the_normal_card(cfg):
    assert F.fulfillment_fee(7.99, DEODORANT, NON_PEAK, cfg.fees).fee == 2.91
    assert F.rate_card_for(PEAK, cfg.fees)["id"] == "us_2026_peak"


def test_hazmat_2027_card_is_an_estimate_built_like_the_normal_one(cfg):
    card = F.rate_card_for(dt.date(2027, 1, 15), cfg.fees, dangerous_goods=True)
    assert card["id"] == "us_2027_dg_estimated" and card["estimated"] is True
    # 2026 hazmat non-peak plus the same announced increases as the normal 2027 card
    assert card["small_standard"][0]["fees"] == [3.60, 4.69, 5.25]       # 3.40+0.20, 4.29+0.40, 4.55+0.70


def test_hazmat_storage(cfg):
    # 0.1599 cu ft for one month: the half-month floor. June at $0.99 -> $0.08; November at $3.63 -> $0.29
    june = F.storage_fee_per_unit(DETERGENT, "large_standard", dt.date(2026, 6, 1), 1.0, cfg.fees, dangerous_goods=True)
    november = F.storage_fee_per_unit(DETERGENT, "large_standard", dt.date(2026, 11, 1), 1.0, cfg.fees,
                                      dangerous_goods=True)
    assert (june, november) == (0.08, 0.29)


def test_hazmat_tables_have_a_source_and_date(cfg):
    rows = [r for r in F.audit_fees(cfg.fees, today=dt.date(2026, 12, 23)) if "Dangerous goods" in r["name"]]
    assert len(rows) == 4                                                  # three fee cards and the storage rates
    assert all(r["source_url"] and r["checked"] for r in rows)


def test_prep_center_hazmat_charge(cfg):
    assert prep_cost_per_unit("oregon_prep_center", cfg, hazmat=True).extras == 1.25
    assert prep_cost_per_unit("oregon_prep_center", cfg).extras == 0.0
    assert prep_cost_per_unit("ready_set_prep_n_pack", cfg, hazmat=True).extras == 0.0   # included in its unit price
    unpublished = prep_cost_per_unit("montana_prep_solutions", cfg, hazmat=True)
    assert unpublished.extras == 0.0 and any("Hazmat" in n for n in unpublished.notes)


def test_hazmat_profit_uses_hazmat_fees(cfg):
    args = dict(sale_price=7.99, unit_cost=3.15, category_key="health_beauty", length_in=5.6, width_in=2.6,
                height_in=1.4, weight_lb=0.24, sell_start=dt.date(2026, 6, 1), months_to_sell=1.0)
    normal = compute_profit(ProfitInput(**args), cfg)
    hazmat = compute_profit(ProfitInput(**args, dangerous_goods=True), cfg)
    assert (hazmat.fba_fee, hazmat.fuel_surcharge) == (3.73, 0.13)        # 2.91 and 0.10 normally
    extra = (hazmat.fba_fee - normal.fba_fee) + (hazmat.fuel_surcharge - normal.fuel_surcharge) + (
        hazmat.storage - normal.storage)
    assert hazmat.net_profit == pytest.approx(normal.net_profit - extra)
    assert hazmat.rate_cards[0].startswith("Dangerous goods")
    assert any("dangerous-goods" in n for n in hazmat.notes)


def test_every_scenario_and_prep_center_is_priced_as_hazmat(cfg):
    kw = dict(cfg=cfg, unit_cost=3.15, category_key="health_beauty", dims=DEODORANT, price_avg90=7.99,
              price_today=7.99, price_low90=7.99, sell_start=dt.date(2026, 6, 1), months_to_sell=1.0)
    normal, hazmat = compute_economics(**kw), compute_economics(**kw, dangerous_goods=True)
    for scenario in ("base", "today", "pessimistic", "self_prep"):
        assert getattr(hazmat, scenario).fba_fee == 3.73, scenario
    oregon = lambda econ: next(c for c in econ.prep_comparison if c.center_key == "oregon_prep_center")  # noqa: E731
    assert oregon(hazmat).prep_per_unit == pytest.approx(oregon(normal).prep_per_unit + 1.25)


def test_what_counts_as_hazmat(cfg):
    assert is_dangerous_goods(market(is_hazmat=True, hazmat_type="PERFUMERY PRODUCTS"), cfg.rules)
    # Amazon's catalog was checked and says no: a word in the title does not change what Amazon charges
    assert not is_dangerous_goods(market(), cfg.rules)
    # no hazmat data at all: go by the title
    assert is_dangerous_goods(market(hazmat_checked=False), cfg.rules)
    assert not is_dangerous_goods(market(title="Wet Brush Pro Detangler", hazmat_checked=False), cfg.rules)


def test_a_hazmat_listing_is_priced_and_flagged_as_hazmat(cfg):
    m = market(is_hazmat=True, hazmat_type="PERFUMERY PRODUCTS")
    item = ItemInput(code="0661646259995", title=m.title, brand=m.brand, each_cost=7.95)
    result = analyze_market(item, m, cfg, today=TODAY)
    assert result.econ.base.rate_cards[0].startswith("Dangerous goods")
    flag = next(f for f in result.flags if f.key == "hazmat")
    assert "dangerous-goods fees" in flag.detail
    plain = analyze_market(item, market(), cfg, today=TODAY)
    assert not plain.econ.base.rate_cards[0].startswith("Dangerous goods")
    assert result.econ.base.net_profit < plain.econ.base.net_profit
