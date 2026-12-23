"""Filters, flags, buy quantity and score."""
import datetime as dt

import pytest

from arb.fees import Dimensions
from arb.margin import compute_economics
from arb.market import MarketData
from arb.packsize import PackResolution
from arb.scoring import (
    build_flags, evaluate, exceeds_spend_filter, is_gated_brand, my_share_of_sales, score_deal, suggest_quantity,
    title_similarity,
)

TODAY = dt.date(2026, 6, 1)


def market(**overrides):
    base = dict(asin="B0TEST0001", title="Chef'n FreshForce Citrus Juicer Lemon", brand="Chef'n", category_key="kitchen_home",
                price_today=24.97, price_avg90=24.97, price_low90=23.50, price_high90=25.50, amazon_instock_pct_90=3.0,
                fba_offers=4, monthly_sold=1350, length_in=10.4, width_in=3.6, height_in=2.7, weight_lb=0.7)
    base.update(overrides)
    return MarketData(**base)


def econ_for(cfg, m, unit_cost=7.95, sell_start=TODAY, months=1.75):
    return compute_economics(
        cfg=cfg, unit_cost=unit_cost, category_key=m.category_key,
        dims=Dimensions(m.length_in, m.width_in, m.height_in, m.weight_lb), price_avg90=m.price_avg90,
        price_today=m.price_today, price_low90=m.price_low90, sell_start=sell_start, months_to_sell=months,
    )


def test_a_good_deal_passes(cfg):
    m = market()
    status, reasons = evaluate(m, econ_for(cfg, m), cfg.rules)
    assert (status, reasons) == ("pass", [])


@pytest.mark.parametrize("overrides, word", [
    ({"amazon_instock_pct_90": 30.1}, "Amazon itself"),
    ({"fba_offers": 16}, "FBA offers"),
    ({"price_drop_pct_90": 15.1}, "below its 90-day average"),
])
def test_skip_rules(cfg, overrides, word):
    m = market(**overrides)
    status, reasons = evaluate(m, econ_for(cfg, m), cfg.rules)
    assert status == "skip" and word in reasons[0]


def test_skip_rule_boundaries_are_inclusive(cfg):
    m = market(amazon_instock_pct_90=30.0, fba_offers=15, price_drop_pct_90=15.0)
    assert evaluate(m, econ_for(cfg, m), cfg.rules)[0] == "pass"


def test_thin_margin_fails_with_every_reason(cfg):
    m = market()
    status, reasons = evaluate(m, econ_for(cfg, m, unit_cost=13.0), cfg.rules)
    text = " ".join(reasons)
    assert status == "fail"
    assert "Net profit" in text and "ROI" in text and "Net margin" in text


def test_must_survive_the_pessimistic_case(cfg):
    m = market(price_low90=14.00)                       # healthy on average, but it has sold much lower
    econ = econ_for(cfg, m)
    assert econ.base.net_profit >= 2 and econ.pessimistic.net_profit < 0
    status, reasons = evaluate(m, econ, cfg.rules)
    assert status == "fail" and "pessimistic" in reasons[0]
    relaxed = cfg.rules.model_copy(deep=True)
    relaxed.thresholds.require_pessimistic_profit = False
    assert evaluate(m, econ, relaxed)[0] == "pass"


def test_my_share_of_sales():
    assert my_share_of_sales(1350, 4) == 270            # 1350 / (4 FBA offers + me)
    assert my_share_of_sales(900, 0) == 900
    assert my_share_of_sales(None, 4) == 0 and my_share_of_sales(0, 4) == 0


def test_buy_quantity_is_six_to_eight_weeks_in_whole_cases(cfg):
    # 100 units a month = 23.0 a week. 6 weeks = 138 -> 11 cases of 12 = 132. 8 weeks = 184 -> 15 cases = 180.
    plan = suggest_quantity(100, cfg.rules, case_pack_amazon_units=12, moq_amazon_units=12)
    assert (plan.qty_low, plan.qty_high, plan.qty_suggested) == (132, 180, 180)
    assert plan.months_to_sell == 1.8 and plan.weeks_of_stock == pytest.approx(7.8, abs=0.05)
    assert not plan.moq_exceeds_stock


def test_supplier_minimum_above_eight_weeks_is_flagged_not_hidden(cfg):
    plan = suggest_quantity(20, cfg.rules, case_pack_amazon_units=24, moq_amazon_units=240)
    assert plan.moq_exceeds_stock and plan.qty_suggested == 240 and plan.min_order_units == 240
    assert plan.months_to_sell == 12.0


def test_quantity_without_a_sales_estimate_is_the_minimum(cfg):
    plan = suggest_quantity(0, cfg.rules, case_pack_amazon_units=6, moq_amazon_units=6, default_months=1.75)
    assert plan.qty_suggested == 6 and plan.months_to_sell == 1.75


def test_spend_filter_is_off_by_default(cfg):
    assert cfg.rules.spend_filter.enabled is False
    assert not exceeds_spend_filter(250_000, cfg.rules)            # no cap on spending
    assert exceeds_spend_filter(3000.01, cfg.rules, limit=3000) and not exceeds_spend_filter(3000, cfg.rules, limit=3000)
    on = cfg.rules.model_copy(deep=True)
    on.spend_filter.enabled = True
    assert exceeds_spend_filter(3500, on) and not exceeds_spend_filter(2500, on)


def test_gated_brand_matching(cfg):
    assert is_gated_brand("Tide", "Tide PODS Laundry Detergent", cfg.rules) == "Tide"
    assert is_gated_brand("", "LEGO Classic Brick Box", cfg.rules) == "LEGO"        # brand missing, title starts with it
    assert is_gated_brand("all", "all Free Clear Laundry Detergent", cfg.rules) == "all"
    assert is_gated_brand("Zyliss", "Zyliss opener for all can sizes", cfg.rules) is None   # "all" only on the brand field
    assert is_gated_brand("Chef'n", "Chef'n FreshForce Citrus Juicer", cfg.rules) is None


def test_title_similarity():
    assert title_similarity("ZYLISS LOCK N LIFT CAN OPENER", "Zyliss", "Zyliss Lock N' Lift Manual Can Opener") > 0.6
    assert title_similarity("REGEN MSC CRM 1.7Z JAR", "Olay", "Olay Regenerist Micro-Sculpting Cream Face Moisturizer 1.7 oz") < 0.45


def flag_keys(cfg, m, *, pack=None, today=TODAY, arrival=None, supplier_title="", cost=7.95):
    econ = econ_for(cfg, m, unit_cost=cost, sell_start=arrival or today)
    plan = suggest_quantity(my_share_of_sales(m.monthly_sold, m.fba_offers), cfg.rules)
    flags = build_flags(m, pack or PackResolution(), econ, plan, cfg, supplier_title=supplier_title,
                        supplier_brand=m.brand, today=today, arrival=arrival or today)
    return {f.key: f for f in flags}


def test_flags_warn_but_do_not_skip(cfg):
    gated = market(brand="Tide", title="Tide PODS Laundry Detergent Pacs", category_key="household")
    assert "gated_brand" in flag_keys(cfg, gated)
    assert evaluate(gated, econ_for(cfg, gated), cfg.rules)[0] == "pass"            # flagged, still listed
    assert "hazmat" in flag_keys(cfg, market(is_hazmat=True, hazmat_type="ORM-D"))
    assert "hazmat" in flag_keys(cfg, market(title="Secret Dry Spray Antiperspirant Aerosol"))
    assert "fuzzy_match" in flag_keys(cfg, market(), supplier_title="ASSTD KITCHEN ITEM 12/CS")
    assert "fuzzy_match" not in flag_keys(cfg, market(), supplier_title="CHEFN FRESHFORCE CITRUS JUICER LEMON")
    assert "pack_size" in flag_keys(cfg, market(), pack=PackResolution(ambiguous=True, reason="unclear"))
    assert "pack_multiplier" in flag_keys(cfg, market(), pack=PackResolution(multiplier=3, amazon_pack_qty=3, needs_bundling=True))
    assert "dims_missing" in flag_keys(cfg, market(dims_estimated=True))
    assert "gated_category" in flag_keys(cfg, market(category_key="grocery", brand="Twinings", title="Twinings Tea"))
    assert "expiration" in flag_keys(cfg, market(category_key="pet"))
    assert not {"hazmat", "gated_brand", "fuzzy_match", "pack_size", "seasonal_timing"} & set(flag_keys(cfg, market()))


def test_seasonal_timing_flag_for_toys_that_miss_the_holiday(cfg):
    toy = market(category_key="toys", brand="ThinkFun", title="ThinkFun Gravity Maze")
    late = flag_keys(cfg, toy, today=dt.date(2026, 11, 26), arrival=dt.date(2026, 12, 19))
    assert late["seasonal_timing"].level == "danger" and "Dec 10" in late["seasonal_timing"].detail
    in_time = flag_keys(cfg, toy, today=dt.date(2026, 10, 1), arrival=dt.date(2026, 10, 24))
    assert "seasonal_timing" not in in_time and "seasonal" in in_time
    spring = flag_keys(cfg, toy, today=dt.date(2026, 3, 1), arrival=dt.date(2026, 3, 24))
    assert "seasonal_timing" not in spring and "seasonal" not in spring


def test_score_weights_and_range(cfg):
    w = cfg.rules.scoring.weights
    assert w.margin + w.roi + w.velocity + w.competition + w.stability == 100
    assert w.margin + w.roi >= 60                                   # margin and ROI weigh most
    m = market()
    plan = suggest_quantity(my_share_of_sales(m.monthly_sold, m.fba_offers), cfg.rules)
    good, parts = score_deal(m, econ_for(cfg, m), plan, cfg.rules)
    bad, _ = score_deal(m, econ_for(cfg, m, unit_cost=13.0), plan, cfg.rules)
    assert 0 <= bad < good <= 100
    assert good == pytest.approx(sum(parts.values()), abs=0.2)
    crowded, _ = score_deal(market(fba_offers=15), econ_for(cfg, m), plan, cfg.rules)
    assert crowded < good


# ---- fast sellers: a lower ROI and margin bar for products that sell very often ----

def bars(cfg, **thresholds):
    """Rules with ROI 25% / margin 12%, and 20% / 10% for 1,000+ bought a month, unless overridden."""
    values = dict(min_roi_pct=25.0, min_margin_pct=12.0, fast_seller_monthly_sold=1000,
                  fast_seller_min_roi_pct=20.0, fast_seller_min_margin_pct=10.0)
    values.update(thresholds)
    return cfg.rules.model_copy(update={"thresholds": cfg.rules.thresholds.model_copy(update=values)})


def test_the_fast_seller_bar_is_off_unless_set(cfg):
    assert cfg.rules.thresholds.fast_seller_monthly_sold == 0          # existing setups keep one bar


def test_a_fast_seller_passes_at_the_lower_bar(cfg):
    m = market(monthly_sold=1350)
    econ = econ_for(cfg, m, unit_cost=11.0)
    assert 20 < econ.base.roi_pct < 25 and 10 < econ.base.margin_pct < 12      # between the two bars
    assert evaluate(m, econ, bars(cfg)) == ("pass", [])


@pytest.mark.parametrize("sold", [999, None])
def test_a_slower_or_unknown_seller_needs_the_normal_bar(cfg, sold):
    m = market(monthly_sold=sold)
    econ = econ_for(cfg, m, unit_cost=11.0)
    status, reasons = evaluate(m, econ, bars(cfg))
    assert status == "fail"
    assert f"ROI {econ.base.roi_pct:.1f}% is under 25%." in reasons
    assert f"Net margin {econ.base.margin_pct:.1f}% is under 12%." in reasons


def test_the_fast_seller_cutoff_is_inclusive(cfg):
    m = market(monthly_sold=1000)
    assert evaluate(m, econ_for(cfg, m, unit_cost=11.0), bars(cfg))[0] == "pass"


def test_a_fast_seller_under_the_lower_bar_says_which_bar(cfg):
    m = market(monthly_sold=1350)
    econ = econ_for(cfg, m, unit_cost=11.6)
    status, reasons = evaluate(m, econ, bars(cfg))
    assert status == "fail"
    assert f"ROI {econ.base.roi_pct:.1f}% is under 20% (the bar for 1,000+ bought a month)." in reasons
    assert f"Net margin {econ.base.margin_pct:.1f}% is under 10% (the bar for 1,000+ bought a month)." in reasons


def test_the_fast_seller_bar_is_never_stricter(cfg):
    m = market(monthly_sold=1350)
    econ = econ_for(cfg, m, unit_cost=11.0)
    loose = bars(cfg, min_roi_pct=20.0, min_margin_pct=10.0, fast_seller_min_roi_pct=40.0, fast_seller_min_margin_pct=30.0)
    assert evaluate(m, econ, loose) == ("pass", [])


def test_self_prep_uses_the_same_fast_seller_bar(cfg):
    from arb.scoring import self_prep_passes

    fast, slow = market(monthly_sold=1350), market(monthly_sold=900)
    econ = econ_for(cfg, fast, unit_cost=11.4)
    assert 20 < econ.self_prep.roi_pct < 25 and econ.base.roi_pct < 20
    assert self_prep_passes("fail", econ, bars(cfg), fast) is True
    assert self_prep_passes("fail", econ, bars(cfg), slow) is False


def test_passing_on_the_fast_seller_bar_is_flagged(cfg):
    from arb.scoring import fast_seller_flag

    m = market(monthly_sold=1350)
    flag = fast_seller_flag(m, econ_for(cfg, m, unit_cost=11.0), bars(cfg))
    assert flag.key == "fast_seller_bar" and flag.level == "info"
    assert "1,350 bought a month" in flag.detail
    assert fast_seller_flag(m, econ_for(cfg, m, unit_cost=9.0), bars(cfg)) is None          # clears the normal bar anyway


# ---- accuracy: no sign of sales, too good to be true ----

def test_a_listing_with_no_sign_of_sales_fails_when_required(cfg):
    m = market(monthly_sold=None)
    econ = econ_for(cfg, m)
    assert evaluate(m, econ, cfg.rules)[0] == "pass"                           # off unless set
    status, reasons = evaluate(m, econ, bars(cfg, require_sales_estimate=True))
    assert status == "fail"
    assert any(r.startswith("No sign it sells") for r in reasons)
    assert evaluate(market(monthly_sold=40), econ, bars(cfg, require_sales_estimate=True))[0] == "pass"


def test_self_prep_also_needs_a_sign_of_sales(cfg):
    from arb.scoring import self_prep_passes

    m = market(monthly_sold=None)
    econ = econ_for(cfg, m)
    assert self_prep_passes("fail", econ, bars(cfg), m) is True
    assert self_prep_passes("fail", econ, bars(cfg, require_sales_estimate=True), m) is False


def test_a_deal_that_looks_too_good_is_flagged(cfg):
    from arb.scoring import too_good_flag

    m = market()
    cheap = econ_for(cfg, m, unit_cost=2.0)
    assert cheap.base.roi_pct >= 200
    flag = too_good_flag(cheap, bars(cfg, too_good_roi_pct=200.0))
    assert flag.key == "too_good" and flag.level == "warn" and "pack" in flag.detail
    assert too_good_flag(econ_for(cfg, m), bars(cfg, too_good_roi_pct=200.0)) is None       # an ordinary deal
    assert too_good_flag(cheap, bars(cfg, too_good_roi_pct=0.0)) is None                    # 0 = off


def test_supplier_stock_below_the_suggested_buy_is_flagged(cfg):
    from arb.scoring import QuantityPlan, low_stock_flag

    plan = QuantityPlan(qty_low=30, qty_high=40, min_order_units=6)
    flag = low_stock_flag(9, 1.0, plan)
    assert flag.key == "low_stock" and flag.label == "Only 9 in stock"
    assert "9 available at this price" in flag.detail
    assert low_stock_flag(12, 6.0, plan).detail.startswith("Only 12 available at this price, enough for 2 Amazon units")
    assert low_stock_flag(500, 1.0, plan) is None
    assert low_stock_flag(None, 1.0, plan) is None
