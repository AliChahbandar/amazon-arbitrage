"""End-to-end run on sample data, failure isolation, order planner and category report."""
import datetime as dt

import pytest
from sqlalchemy import delete, select

from arb import pipeline
from arb.models import Deal, Supplier, SupplierItem
from arb.planner import PlanCandidate, candidate_from_deal, plan_order
from arb.reports import category_comparison, write_reports
from arb.sources.mock import MockSource

TODAY = dt.date(2026, 11, 26)


@pytest.fixture()
def run(db_session, cfg):
    pipeline.ensure_sample_data(db_session)
    result = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    return result


def test_mock_run_end_to_end(db_session, cfg, run):
    deals = db_session.scalars(select(Deal)).all()
    assert run.items_total >= 85 and len(deals) >= 80
    assert len({d.asin for d in deals}) >= 50                       # 50+ distinct sample products
    assert run.not_found == 2                                       # a discontinued item and a bad watchlist code
    assert run.errors == [] and run.finished_at is not None
    statuses = {d.status for d in deals}
    assert statuses == {"pass", "fail", "skip"}
    assert 8 <= run.deals_pass <= 30
    assert {d.category_key for d in deals} >= {"toys", "kitchen_home", "health_beauty", "household", "grocery", "pet"}
    assert all(d.is_sample for d in deals)


def test_every_deal_carries_its_full_cost_breakdown(db_session, run):
    for deal in db_session.scalars(select(Deal)).all():
        base = deal.econ["base"]
        assert {"pessimistic", "today", "fbm", "prep_comparison"} <= set(deal.econ)
        for key in ("referral_fee", "fba_fee", "fuel_surcharge", "prep_fees", "freight_to_prep", "ship_to_amazon", "returns_reserve"):
            assert base[key] > 0, (deal.title, key)
        assert deal.net_profit == pytest.approx(base["sale_price"] - base["total_costs"], abs=0.011)
        assert deal.landed_cost > deal.unit_cost


def test_the_sample_traps_are_caught(db_session, run):
    by_brand = {}
    for d in db_session.scalars(select(Deal).where(Deal.supplier_name != "Watchlist")).all():
        by_brand[d.brand] = d
    assert by_brand["LEGO"].status == "skip" and "Amazon itself" in by_brand["LEGO"].reasons[0]          # Amazon on listing
    assert by_brand["Neutrogena"].status == "skip" and "FBA offers" in by_brand["Neutrogena"].reasons[0]  # too many sellers
    assert by_brand["Cuisipro"].status == "skip" and "below its 90-day average" in " ".join(by_brand["Cuisipro"].reasons)
    assert by_brand["Degree"].status == "fail" and by_brand["Degree"].net_profit < 0                     # thin-margin trap
    yogi = by_brand["Yogi"]                                                                              # pack-size mismatch
    assert yogi.unit_cost == pytest.approx(18.30) and yogi.status == "fail"
    assert any(f["key"] == "pack_multiplier" for f in yogi.flags)
    assert any(f["key"] == "hazmat" for f in by_brand["Axe"].flags)
    assert any(f["key"] == "gated_brand" for f in by_brand["Gillette"].flags) and by_brand["Gillette"].status == "pass"
    assert any(f["key"] == "fuzzy_match" for f in by_brand["Olay"].flags)
    assert any(f["key"] == "dims_missing" for f in by_brand["Bentgo"].flags)
    toys = [d for d in by_brand.values() if d.category_key == "toys"]
    assert all(any(f["key"] == "seasonal_timing" for f in d.flags) for d in toys)     # ordered Nov 26, lands after Dec 10
    assert by_brand["Ravensburger"].status == "fail" and "pessimistic" in by_brand["Ravensburger"].reasons[0]


def test_loading_sample_data_leaves_existing_sample_files_alone(db_session, session_dirs):
    """The sample files are committed to git; rewriting them on every first run leaves a modified file behind."""
    import os

    from arb.sources import mock_data

    files = mock_data.write_sample_files(session_dirs["data"] / "sample")
    old = 1_500_000_000_000_000_000
    for path in files:
        os.utime(path, ns=(old, old))
    assert pipeline.ensure_sample_data(db_session)
    assert [path.stat().st_mtime_ns for path in files] == [old] * len(files)


def test_rerun_keeps_review_decisions(db_session, cfg, run):
    deal = db_session.scalars(select(Deal).where(Deal.status == "pass")).first()
    deal.review_status, deal.reviewed_by, deal.review_note = "approved", "ali", "order 5 cases"
    db_session.flush()
    second = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="partner")
    db_session.flush()
    again = db_session.get(Deal, deal.id)
    assert (again.review_status, again.reviewed_by, again.review_note) == ("approved", "ali", "order 5 cases")
    assert again.run_id == second.id and second.deals_total == run.deals_total


def test_one_failing_item_never_stops_a_run(db_session, cfg, monkeypatch):
    pipeline.ensure_sample_data(db_session)
    real = pipeline.analyze

    def flaky(item, product, cfg, today=None):
        if item.brand == "Olay":
            raise RuntimeError("corrupt product data")
        return real(item, product, cfg, today)

    monkeypatch.setattr(pipeline, "analyze", flaky)
    result = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY)
    assert len(result.errors) == 1 and "corrupt product data" in result.errors[0]
    assert result.deals_total >= 80 and result.deals_pass >= 8


def test_a_failed_api_call_never_stops_a_run(db_session, cfg):
    class DeadSource:
        name, is_mock, errors = "dead", True, []

        def lookup(self, codes, *, with_offers=False):
            raise ConnectionError("Keepa is unreachable")

        def status(self):
            return {}

    pipeline.ensure_sample_data(db_session)
    result = pipeline.run_pipeline(db_session, cfg, DeadSource(), today=TODAY)
    assert result.finished_at is not None and result.deals_total == 0
    assert any("unreachable" in e for e in result.errors)


class _DeadSource:
    name, is_mock = "dead", True

    def __init__(self):
        self.errors = []

    def lookup(self, codes, *, with_offers=False):
        raise ConnectionError("Keepa is unreachable")

    def status(self):
        return {}


def test_a_failed_lookup_keeps_deals_and_review_notes(db_session, cfg, run):
    deal = db_session.scalars(select(Deal).where(Deal.status == "pass")).first()
    deal.review_status, deal.reviewed_by, deal.review_note = "approved", "ali", "order 5 cases"
    profit = deal.net_profit
    db_session.flush()
    result = pipeline.run_pipeline(db_session, cfg, _DeadSource(), today=TODAY)
    db_session.flush()
    again = db_session.get(Deal, deal.id)
    assert again is not None and result.deals_total == run.deals_total
    assert (again.review_status, again.review_note, again.net_profit) == ("approved", "order 5 cases", profit)
    assert again.flags[0]["key"] == "stale"                                  # first, so the row shows it
    pipeline.run_pipeline(db_session, cfg, _DeadSource(), today=TODAY)
    assert sum(f["key"] == "stale" for f in db_session.get(Deal, deal.id).flags) == 1
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY)       # a good run clears the warning
    assert not any(f["key"] == "stale" for f in db_session.get(Deal, deal.id).flags)


def test_rescore_follows_new_settings_and_keeps_the_rest(db_session, cfg, run):
    deal = db_session.scalars(select(Deal).where(Deal.status == "pass")).first()
    deal.review_status, deal.review_note = "approved", "order 5 cases"
    deal.flags = [{"key": "stale", "label": "Not refreshed"}, *deal.flags]
    deal.econ = {**deal.econ, "official_fees": {"total": 4.10}}
    run_id = deal.run_id
    db_session.flush()
    stricter = cfg.model_copy(deep=True)
    stricter.rules.thresholds.min_net_profit = 500
    assert pipeline.rescore_deals(db_session, stricter, today=TODAY) == run.deals_total
    db_session.flush()
    again = db_session.get(Deal, deal.id)
    assert again.status == "fail" and again.passing_since is None and "under $500.00" in again.reasons[0]
    assert (again.review_status, again.review_note, again.run_id) == ("approved", "order 5 cases", run_id)
    assert again.flags[0]["key"] == "stale"
    assert again.econ["official_fees"] == {"total": 4.10}


def test_a_deal_goes_when_its_price_list_line_goes(db_session, cfg, run):
    deal = db_session.scalars(select(Deal).where(Deal.supplier_name != "Watchlist")).first()
    db_session.execute(delete(SupplierItem).where(SupplierItem.supplier_id == deal.supplier_id, SupplierItem.code == deal.code))
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY)
    db_session.flush()
    assert db_session.get(Deal, deal.id) is None


def test_real_data_run_drops_sample_suppliers(db_session, cfg):
    pipeline.ensure_sample_data(db_session)
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY)

    class LiveLikeSource(MockSource):
        is_mock = False

    real = Supplier(slug="real_supplier", name="Real Supplier")
    db_session.add(real)
    db_session.flush()
    sample_code = db_session.scalars(select(SupplierItem)).first().code
    db_session.add(SupplierItem(supplier_id=real.id, code=sample_code, each_cost=3.0, case_pack=12, moq_units=12))
    result = pipeline.run_pipeline(db_session, cfg, LiveLikeSource(), today=TODAY)
    db_session.flush()
    deals = db_session.scalars(select(Deal)).all()
    assert result.items_total == 1 and len(deals) == 1 and deals[0].supplier_id == real.id


def test_quick_check(cfg):
    source = MockSource()
    result = pipeline.quick_check("B0SMPL0014", 6.40, cfg, source, case_pack=6, moq_units=6, today=TODAY)
    assert result.market.brand == "Schick" and result.status == "pass"
    assert result.econ.base.net_profit > 2 and result.plan.qty_suggested % 6 == 0
    assert pipeline.quick_check("B0NOTREAL1", 5.0, cfg, source) is None


# ------------------------------------------------------------------ order planner
def candidate(deal_id, *, landed, profit, share, case=12, minimum=12, pess=None, title=None):
    return PlanCandidate(deal_id=deal_id, title=title or f"Deal {deal_id}", landed_cost=landed, net_profit=profit,
                         pess_profit=profit * 0.6 if pess is None else pess, base_storage=0.05, pess_storage=0.10,
                         sale_price=landed * 2.5, my_monthly_share=share, order_increment=case, min_order_units=minimum,
                         length_in=6, width_in=4, height_in=2, weight_lb=0.5)


def test_planner_puts_everything_in_one_great_deal_when_that_is_best(cfg):
    great = candidate(1, landed=10.0, profit=8.0, share=2000)       # 80% ROI and it can absorb the money
    okay = candidate(2, landed=10.0, profit=3.0, share=2000)
    plan = plan_order([great, okay], 3000, cfg, start=dt.date(2026, 6, 1))
    assert [line.deal_id for line in plan.lines] == [1]
    assert plan.total_spend == 3000 and plan.unspent == 0
    assert plan.lines[0].share_of_spend_pct == 100
    assert any("one item" in note for note in plan.notes)           # plain risk note, not a block
    assert any("single deal" in note for note in plan.notes)
    assert plan.expected_profit == pytest.approx(300 * (8.0 + 0.05) - 300 * 0.00, abs=30)


def test_planner_spreads_when_deeper_stock_earns_less(cfg):
    fast_small = candidate(1, landed=10.0, profit=8.0, share=40)    # great, but only 40 units a month for us
    solid = candidate(2, landed=10.0, profit=4.0, share=400)
    plan = plan_order([fast_small, solid], 5000, cfg, start=dt.date(2026, 6, 1))
    spent = {line.deal_id: line for line in plan.lines}
    assert set(spent) == {1, 2}
    assert spent[1].units <= 40 / 4.345 * cfg.rules.planner.max_weeks_of_stock + 12
    assert plan.total_spend <= 5000 and plan.total_spend >= 4800
    assert plan.best_single is not None and plan.best_single.expected_profit <= plan.expected_profit


def test_planner_totals_and_limits(cfg):
    deals = [candidate(i, landed=8.0 + i, profit=3.0 + i, share=120, case=6, minimum=6) for i in range(1, 5)]
    plan = plan_order(deals, 2500, cfg, start=dt.date(2026, 6, 1))
    assert plan.total_spend <= 2500
    assert plan.total_spend == pytest.approx(sum(line.spend for line in plan.lines), abs=0.02)
    assert plan.expected_profit == pytest.approx(sum(line.expected_profit for line in plan.lines), abs=0.02)
    assert plan.roi_pct == pytest.approx(plan.expected_profit / plan.total_spend * 100, abs=0.1)
    assert all(line.units % 6 == 0 for line in plan.lines)          # whole supplier cases only
    assert plan.pessimistic_profit < plan.expected_profit
    assert plan.weeks_to_sell_all >= plan.avg_weeks_to_sell > 0


def test_planner_edge_cases(cfg):
    big_minimum = candidate(1, landed=20.0, profit=6.0, share=300, case=24, minimum=240)     # $4,800 opening order
    plan = plan_order([big_minimum], 1000, cfg, start=dt.date(2026, 6, 1))
    assert plan.lines == [] and plan.unspent == 1000 and "smallest minimum order" in plan.notes[0]
    assert "no passing deals" in plan_order([], 1000, cfg).notes[0]
    assert "above zero" in plan_order([big_minimum], 0, cfg).notes[0]
    losing = candidate(2, landed=10.0, profit=-1.0, share=300)
    assert plan_order([losing], 1000, cfg).lines == []


def test_planner_on_the_sample_deals(db_session, cfg, run):
    candidates = [candidate_from_deal(d) for d in db_session.scalars(select(Deal).where(Deal.status == "pass")).all()]
    for budget in (1000, 3000, 5000, 50_000):
        plan = plan_order(candidates, budget, cfg)
        assert 0 < plan.total_spend <= budget and plan.expected_profit > 0 and plan.lines


# ------------------------------------------------------------------ reports
def test_category_comparison(db_session, cfg, run):
    rows = category_comparison(db_session, cfg)
    by_key = {r.key: r for r in rows}
    assert set(by_key) >= {"toys", "kitchen_home", "health_beauty", "household", "grocery", "pet"}
    assert [r.rank for r in rows] == list(range(1, len(rows) + 1))
    assert rows[0].rank_score >= rows[-1].rank_score
    kitchen = by_key["kitchen_home"]
    assert kitchen.deals_pass >= 3 and kitchen.avg_margin_pct >= 15 and kitchen.avg_roi_pct >= 30
    assert kitchen.avg_weeks_to_sell > 0 and kitchen.gating_difficulty == 1
    assert by_key["toys"].gating_difficulty == 4 and by_key["toys"].seasonal
    assert sum(r.deals_found for r in rows) == run.deals_total


def test_reports_are_written(db_session, cfg, run, tmp_path):
    paths = write_reports(db_session, cfg, tmp_path)
    assert set(paths) == {"deals", "categories", "summary"} and all(p.exists() for p in paths.values())
    header = paths["deals"].read_text(encoding="utf-8-sig").splitlines()[0]
    assert header.startswith("status,score,net_profit,margin_pct,roi_pct,pess_profit")     # margin first
    summary = paths["summary"].read_text(encoding="utf-8")
    assert "SAMPLE DATA" in summary and "Top deals by net profit per unit" in summary


def test_reports_keep_any_character_in_a_title(db_session, cfg, run, tmp_path):
    """Amazon titles carry characters the Windows default encoding cannot write, such as a star."""
    deal = db_session.scalars(select(Deal).where(Deal.status == "pass")).first()
    deal.title = "Star ★ Sticker Set, Ø 2 cm, 100 Count"
    db_session.flush()
    paths = write_reports(db_session, cfg, tmp_path)
    assert "Star ★ Sticker Set" in paths["deals"].read_text(encoding="utf-8-sig")
    assert "Star ★ Sticker Set" in paths["summary"].read_text(encoding="utf-8")


def test_the_planner_weeks_limit_can_be_set_per_plan(db_session, cfg, today):
    from arb.planner import PlanCandidate, plan_order

    slow = PlanCandidate(deal_id=1, title="Slow seller", landed_cost=5.0, net_profit=10.0, pess_profit=9.0, base_storage=0.1,
                         sale_price=30.0, my_monthly_share=10.0, length_in=6, width_in=4, height_in=2, weight_lb=0.5)
    short = plan_order([slow], 10_000, cfg, max_weeks=8)
    long = plan_order([slow], 10_000, cfg, max_weeks=26)
    assert short.lines[0].units == int(10 / 4.345 * 8) and short.lines[0].weeks_to_sell <= 8
    assert long.lines[0].units > short.lines[0].units


def test_the_planner_can_cap_the_share_of_money_in_one_item(cfg):
    from arb.planner import PlanCandidate, plan_order

    def item(i, profit):
        return PlanCandidate(deal_id=i, title=f"Item {i}", landed_cost=10.0, net_profit=profit, pess_profit=profit - 1,
                             base_storage=0.1, sale_price=40.0, my_monthly_share=500.0, length_in=6, width_in=4,
                             height_in=2, weight_lb=0.5)
    best, other, pricey = item(1, 20.0), item(2, 8.0), item(3, 30.0).model_copy(update={"min_order_units": 50})
    piled = plan_order([best, other], 1000, cfg, max_share_pct=100)
    assert [line.deal_id for line in piled.lines] == [1]                       # no cap: the best item takes it all
    spread = plan_order([best, other, pricey], 1000, cfg, max_share_pct=40)
    assert max(line.spend for line in spread.lines) <= 400 + 1e-6               # no item over 40% of $1,000
    assert 3 not in [line.deal_id for line in spread.lines]                    # its $500 minimum order breaks the cap
