"""Self-prep: the team labels and ships to Amazon themselves. Shown next to the prep-center numbers."""
import datetime as dt

import pytest
from sqlalchemy import select

from arb import pipeline
from arb.fees import Dimensions
from arb.margin import compute_economics
from arb.market import MarketData
from arb.models import Deal, Supplier
from arb.pipeline import ItemInput, analyze_market
from arb.sources.mock import MockSource

TODAY = dt.date(2026, 11, 26)

DEODORANT = dict(
    unit_cost=3.15, category_key="health_beauty", dims=Dimensions(5.6, 2.6, 1.4, 0.24),
    price_avg90=7.99, price_today=7.99, price_low90=7.99, sell_start=dt.date(2026, 6, 1), months_to_sell=1.0,
)


def with_resale_certificate(cfg):
    copy = cfg.model_copy(deep=True)
    copy.costs.sales_tax.has_resale_certificate = True
    return copy


def test_self_prep_breakdown_by_hand(cfg):
    s = compute_economics(cfg=cfg, **DEODORANT).self_prep
    assert s.scenario == "self_prep"
    assert s.prep_fees == 0.15            # labels, bags, boxes, tape; our own time is not counted
    assert s.freight_to_prep == 0.12      # supplier ships to us instead of a prep center: 0.24 lb x $0.50
    assert s.ship_to_amazon == 0.10       # same partnered-carrier rate as from a prep center
    assert s.sales_tax == 0.24            # 7.5% Florida tax on 3.15, while we have no resale certificate
    assert (s.referral_fee, s.fba_fee, s.fuel_surcharge, s.inbound_placement) == (0.64, 2.91, 0.10, 0.30)
    assert s.total_costs == 8.03
    assert s.net_profit == -0.04
    assert s.landed_cost == 4.06
    assert s.roi_pct == -1.0
    assert s.prep_center == "Ourselves"


def test_self_prep_pays_no_sales_tax_with_a_resale_certificate(cfg):
    s = compute_economics(cfg=with_resale_certificate(cfg), **DEODORANT).self_prep
    assert s.sales_tax == 0.0


def test_self_prep_supplies_and_labor_come_from_settings(cfg):
    copy = cfg.model_copy(deep=True)
    copy.costs.self_prep.supplies_per_unit = 0.20
    copy.costs.self_prep.labor_per_unit = 0.50
    assert compute_economics(cfg=copy, **DEODORANT).self_prep.prep_fees == 0.70


def test_price_that_includes_shipping_drops_supplier_freight_everywhere(cfg):
    econ = compute_economics(cfg=cfg, price_includes_shipping=True, **DEODORANT)
    for breakdown in (econ.base, econ.today, econ.pessimistic, econ.fbm, econ.self_prep):
        assert breakdown.freight_to_prep == 0.0, breakdown.scenario
    assert econ.self_prep.landed_cost == 3.94


def test_self_prep_never_suggested_as_the_cheapest_prep_center(cfg):
    econ = compute_economics(cfg=cfg, **DEODORANT)
    assert econ.cheapest_prep_key in cfg.prep_centers


def mask_market(**overrides):
    values = dict(
        asin="B07WHF67QY", title="JMsolution Active Pink Snail Brightening Mask 10 Sheets", brand="JMsolution",
        category_key="health_beauty", price_today=13.90, price_avg90=13.90, price_low90=13.50, price_high90=14.90,
        fba_offers=3, total_offers=3, monthly_sold=200, sales_rank=73035, length_in=7.0, width_in=5.0,
        height_in=1.2, weight_lb=0.55,
    )
    values.update(overrides)
    return MarketData(**values)


def test_item_that_only_works_self_prepped_fails_but_is_a_self_prep_winner(cfg):
    item = ItemInput(code="8809505547711", title="JM Solution Active Pink Snail Mask 10ea", each_cost=4.13,
                     price_includes_shipping=True)
    result = analyze_market(item, mask_market(), with_resale_certificate(cfg), dt.date(2026, 6, 1))
    assert result.status == "fail"
    assert result.econ.self_prep.roi_pct >= cfg.rules.thresholds.min_roi_pct
    assert result.self_prep_pass is True


def test_skipped_listing_is_never_a_self_prep_winner(cfg):
    item = ItemInput(code="8809505547711", title="JM Solution Active Pink Snail Mask 10ea", each_cost=4.13,
                     price_includes_shipping=True)
    result = analyze_market(item, mask_market(fba_offers=40), with_resale_certificate(cfg), dt.date(2026, 6, 1))
    assert result.status == "skip"
    assert result.self_prep_pass is False


@pytest.fixture()
def run(db_session, cfg):
    pipeline.ensure_sample_data(db_session)
    result = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    return result


def test_a_run_stores_self_prep_numbers_on_every_deal(db_session, run):
    deals = db_session.scalars(select(Deal)).all()
    assert deals
    for deal in deals:
        assert deal.self_prep_profit == deal.econ["self_prep"]["net_profit"]
        assert deal.self_prep_roi_pct == deal.econ["self_prep"]["roi_pct"]
        if deal.status == "skip":
            assert deal.self_prep_pass is False


def test_supplier_price_that_includes_shipping_reaches_the_run(db_session, cfg):
    pipeline.ensure_sample_data(db_session)
    supplier = db_session.scalars(select(Supplier).where(Supplier.is_sample.is_(True))).first()
    supplier.price_includes_shipping = True
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    deals = db_session.scalars(select(Deal)).all()
    mine = [d for d in deals if d.supplier_id == supplier.id]
    others = [d for d in deals if d.supplier_id != supplier.id]
    assert mine and others
    assert all(d.econ["base"]["freight_to_prep"] == 0 for d in mine)
    assert any(d.econ["base"]["freight_to_prep"] > 0 for d in others)


def test_rescore_fills_the_self_prep_numbers(db_session, cfg, run):
    for deal in db_session.scalars(select(Deal)).all():
        deal.self_prep_profit, deal.self_prep_roi_pct = 0.0, 0.0
    pipeline.rescore_deals(db_session, cfg, today=TODAY)
    assert all(d.self_prep_roi_pct != 0.0 for d in db_session.scalars(select(Deal)).all())


def test_a_run_flags_low_supplier_stock(cfg):
    from tests.test_filters import market as filter_market

    m = filter_market(monthly_sold=1350)
    item = ItemInput(code="012345678905", title=m.title, brand=m.brand, each_cost=7.95, stock_units=9)
    result = analyze_market(item, m, cfg, today=TODAY)
    assert "low_stock" in {f.key for f in result.flags}
    plenty = analyze_market(item.model_copy(update={"stock_units": 5000}), m, cfg, today=TODAY)
    assert "low_stock" not in {f.key for f in plenty.flags}
