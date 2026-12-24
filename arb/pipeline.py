"""The deal-finding run: supplier costs + market data -> full economics -> filters, flags, score, quantity.

One bad row or one failed API call never stops a run: every item is analysed inside its own try block and
problems are collected on the Run record.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

try:  # file lock between processes; not available on Windows, where the thread lock still applies
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import eligibility
from .config import Config, load_config
from .db import get_or_create_supplier
from .fees import Dimensions, _as_date
from .margin import DealEconomics, compute_economics
from .market import MarketData, from_keepa, normalize_code
from .models import Deal, Run, Supplier, SupplierItem, utcnow
from .paths import data_dir
from .packsize import PackResolution, pack_adjusted_unit_cost, resolve_pack
from .scoring import (
    Flag, QuantityPlan, build_flags, evaluate, fast_seller_flag, my_share_of_sales, score_deal, self_prep_passes,
    suggest_quantity,
)
from .settings import get_env
from .sources.base import MarketSource, get_market_source

log = logging.getLogger("arb.pipeline")


class ItemInput(BaseModel):
    supplier_id: int = 0
    supplier_name: str = ""
    code: str
    title: str = ""
    brand: str = ""
    each_cost: float
    case_pack: int = 1
    moq_units: int = 1
    pack_qty: int | None = None
    is_sample: bool = False
    price_includes_shipping: bool = False


class DealResult(BaseModel):
    item: ItemInput
    market: MarketData
    pack: PackResolution
    econ: DealEconomics
    plan: QuantityPlan
    flags: list[Flag]
    status: str
    reasons: list[str]
    score: float
    score_parts: dict[str, float]
    unit_cost: float
    min_order_cost: float
    arrival: dt.date
    effective_monthly_sold: float | None = None
    self_prep_pass: bool = False


def misses_season(category: dict[str, Any], today: dt.date, arrival: dt.date) -> bool:
    season = category.get("seasonality") or {}
    if not season.get("seasonal") or not season.get("season_inbound_cutoff"):
        return False
    cutoff, season_end = _as_date(season["season_inbound_cutoff"]), _as_date(season.get("season_end"))
    in_season = cutoff - dt.timedelta(days=120) <= today and (season_end is None or today <= season_end)
    return in_season and arrival > cutoff


_NOT_FOR_SALE = re.compile(r"\b(?:testers?|samples?|complimentary|not for (?:re)?sale)\b", re.I)


def analyze(item: ItemInput, product: dict[str, Any] | MarketData, cfg: Config, today: dt.date | None = None) -> DealResult:
    """Full analysis of one supplier item against one Amazon listing: a raw Keepa API product, or market data
    that is already decoded (uploaded Keepa exports)."""
    market = product if isinstance(product, MarketData) else from_keepa(product, cfg)
    return analyze_market(item, market, cfg, today)


def analyze_market(item: ItemInput, market: MarketData, cfg: Config, today: dt.date | None = None) -> DealResult:
    """Full analysis of one supplier item against already-decoded market data."""
    today = today or dt.date.today()
    if not market.price_avg90 or market.price_avg90 <= 0:
        raise ValueError(f"no price history for {market.asin or item.code}")

    category = cfg.category(market.category_key)
    arrival = today + dt.timedelta(days=cfg.costs.lead_time.total_days)

    pack = resolve_pack(
        item.title, market.title, keepa_number_of_items=market.number_of_items,
        keepa_package_quantity=market.package_quantity, supplier_pack_qty=item.pack_qty,
    )
    unit_cost = pack_adjusted_unit_cost(item.each_cost, pack)

    # Velocity. A holiday item that lands after the season sells at off-season speed.
    monthly = float(market.monthly_sold) if market.monthly_sold else None
    if monthly and misses_season(category, today, arrival):
        monthly *= float(category["seasonality"].get("offseason_velocity_factor", 1.0))
    share = my_share_of_sales(monthly, market.fba_offers)

    plan = suggest_quantity(
        share, cfg.rules,
        case_pack_amazon_units=item.case_pack / pack.multiplier,
        moq_amazon_units=item.moq_units / pack.multiplier,
        default_months=cfg.costs.scenario.default_months_to_sell,
    )
    econ = compute_economics(
        cfg=cfg, unit_cost=unit_cost, category_key=market.category_key,
        dims=Dimensions(market.length_in, market.width_in, market.height_in, market.weight_lb),
        price_avg90=market.price_avg90, price_today=market.price_today, price_low90=market.price_low90,
        sell_start=arrival, months_to_sell=plan.months_to_sell, is_bundle=pack.needs_bundling,
        price_includes_shipping=item.price_includes_shipping,
    )
    flags = build_flags(
        market, pack, econ, plan, cfg, supplier_title=item.title, supplier_brand=item.brand, today=today, arrival=arrival,
    )
    status, reasons = evaluate(market, econ, cfg.rules)
    not_for_sale = _NOT_FOR_SALE.search(f"{item.title} {market.title}")
    if not_for_sale:
        reasons = [f"'{not_for_sale.group(0)}' in the title: Amazon does not allow testers, samples or "
                   f"not-for-resale items to be sold as new."] + (reasons if status == "skip" else [])
        status = "skip"
    if status == "pass" and (fast := fast_seller_flag(market, econ, cfg.rules)):
        flags.append(fast)
    score, parts = score_deal(market, econ, plan, cfg.rules)
    return DealResult(
        item=item, market=market, pack=pack, econ=econ, plan=plan, flags=flags, status=status, reasons=reasons,
        score=score, score_parts=parts, unit_cost=unit_cost,
        min_order_cost=round(plan.min_order_units * econ.base.landed_cost, 2), arrival=arrival,
        effective_monthly_sold=monthly, self_prep_pass=self_prep_passes(status, econ, cfg.rules, market),
    )


def quick_check(
    code: str, cost: float, cfg: Config | None = None, source: MarketSource | None = None, *,
    case_pack: int = 1, moq_units: int = 1, pack_qty: int | None = None, today: dt.date | None = None,
) -> DealResult | None:
    """Instant full breakdown for a pasted UPC/ASIN and a cost. Returns None when the code is not found."""
    cfg = cfg or load_config()
    source = source or get_market_source()
    code = normalize_code(code)
    found = source.lookup([code])
    if code not in found:
        return None
    item = ItemInput(code=code, each_cost=cost, case_pack=case_pack, moq_units=moq_units, pack_qty=pack_qty,
                     supplier_name="Quick check", is_sample=source.is_mock)
    return analyze(item, found[code], cfg, today)


def _apply(deal: Deal, result: DealResult, run_id: int | None) -> None:
    base = result.econ.base
    deal.run_id = run_id
    deal.supplier_name = result.item.supplier_name
    deal.asin = result.market.asin
    deal.title = result.market.title or result.item.title
    deal.brand = result.market.brand or result.item.brand
    deal.category_key = result.market.category_key
    deal.status = result.status
    deal.reasons = result.reasons
    deal.flags = [f.model_dump() for f in result.flags]
    deal.score = result.score
    deal.score_parts = result.score_parts
    deal.net_profit = base.net_profit
    deal.margin_pct = base.margin_pct
    deal.roi_pct = base.roi_pct
    deal.pess_profit = result.econ.pessimistic.net_profit
    deal.today_profit = result.econ.today.net_profit
    deal.fbm_profit = result.econ.fbm.net_profit
    if result.econ.self_prep is not None:
        deal.self_prep_profit = result.econ.self_prep.net_profit
        deal.self_prep_roi_pct = result.econ.self_prep.roi_pct
    deal.self_prep_pass = result.self_prep_pass
    deal.sale_price = base.sale_price
    deal.price_today = result.market.price_today or 0.0
    deal.unit_cost = result.unit_cost
    deal.landed_cost = base.landed_cost
    deal.monthly_sold = result.market.monthly_sold
    deal.my_monthly_share = result.plan.my_monthly_share
    deal.fba_offers = result.market.fba_offers
    deal.amazon_instock_pct = result.market.amazon_instock_pct_90
    deal.qty_low = result.plan.qty_low
    deal.qty_high = result.plan.qty_high
    deal.qty_suggested = result.plan.qty_suggested
    deal.case_pack_amazon_units = result.plan.order_increment
    deal.min_order_units = result.plan.min_order_units
    deal.min_order_cost = result.min_order_cost
    deal.months_to_sell = result.plan.months_to_sell
    deal.econ = result.econ.model_dump(mode="json")
    deal.market = result.market.model_dump(mode="json")
    deal.pack = result.pack.model_dump(mode="json")
    deal.is_sample = result.item.is_sample
    deal.updated_at = utcnow()


def _item_input(item: SupplierItem, supplier: Supplier, is_sample: bool) -> ItemInput:
    return ItemInput(
        supplier_id=supplier.id, supplier_name=supplier.name, code=item.code, title=item.title, brand=item.brand,
        each_cost=item.each_cost, case_pack=item.case_pack or 1, moq_units=item.moq_units or 1,
        pack_qty=item.pack_qty, is_sample=is_sample, price_includes_shipping=bool(supplier.price_includes_shipping),
    )


# ------------------------------------------------------------------ one run at a time
_THREAD_LOCK = threading.Lock()


@contextmanager
def run_slot(*, blocking: bool = False) -> Iterator[bool]:
    """Yield True when this caller may run the deal finder now.

    Only one run happens at a time, across threads (the dashboard and its scheduler) and across processes
    (`./run serve` and `./run watch`). With blocking=False a busy slot yields False straight away.
    """
    if not _THREAD_LOCK.acquire(blocking=blocking):
        yield False
        return
    handle = None
    try:
        if fcntl is not None:
            handle = open(data_dir() / "run.lock", "a+")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                handle.close()
                handle = None
                yield False
                return
        yield True
    finally:
        if handle is not None:
            fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()
        _THREAD_LOCK.release()


def run_pipeline(
    session: Session,
    cfg: Config | None = None,
    source: MarketSource | None = None,
    *,
    today: dt.date | None = None,
    username: str = "cli",
) -> Run:
    """Analyse every supplier item and store the results. Review decisions on existing deals are kept.

    All market lookups happen before the first database write, so a long Keepa run (which can wait minutes
    for tokens) never holds the database locked while the dashboard is in use.
    """
    cfg = cfg or load_config()
    source = source or get_market_source(session)
    today = today or dt.date.today()
    started = utcnow()
    errors: list[str] = []

    rows = session.execute(select(SupplierItem, Supplier).join(Supplier, SupplierItem.supplier_id == Supplier.id)).all()
    if not source.is_mock:
        # real data: sample suppliers and their deals drop out as soon as a Keepa key is present
        rows = [(item, supplier) for item, supplier in rows if not supplier.is_sample]

    codes = list(dict.fromkeys(item.code for item, _ in rows))
    try:
        products = source.lookup(codes) if codes else {}
    except Exception as exc:  # adapters should not raise, but a run must survive one that does
        log.exception("Market lookup failed")
        errors.append(f"Market lookup failed: {exc}")
        products = {}

    results: dict[tuple[int, str], tuple[SupplierItem, Supplier, DealResult]] = {}
    not_found = 0
    for item, supplier in rows:
        try:
            product = products.get(item.code)
            if product is None:
                not_found += 1
                continue
            result = analyze(_item_input(item, supplier, supplier.is_sample or source.is_mock), product, cfg, today)
            results[(supplier.id, item.code)] = (item, supplier, result)
        except Exception as exc:
            log.warning("Item %s from %s failed: %s", item.code, supplier.name, exc)
            errors.append(f"{supplier.name} / {item.code}: {exc}")

    # Second, more expensive pass: live offer counts only for deals that already passed (saves Keepa tokens).
    passing_keys = [key for key, (_, _, result) in results.items() if result.status == "pass"]
    if passing_keys and not source.is_mock:
        try:
            refined = source.lookup(list(dict.fromkeys(key[1] for key in passing_keys)), with_offers=True)
        except Exception as exc:
            errors.append(f"Offer refinement failed: {exc}")
            refined = {}
        for key in passing_keys:
            item, supplier, _ = results[key]
            product = refined.get(item.code)
            if product is None:
                continue
            try:
                results[key] = (item, supplier, analyze(_item_input(item, supplier, False), product, cfg, today))
            except Exception as exc:
                errors.append(f"{supplier.name} / {item.code} (offers): {exc}")

    # Third pass, when SP-API is connected: Amazon says whether our account may sell each deal that makes money.
    # Anything it has not confirmed is held back. Asked before the first write: a big first check takes minutes.
    answers = _check_sellable(session, [result for _, _, result in results.values()], errors)
    refused = _refused(session, [result for _, _, result in results.values()], answers)

    # ---- database writes start here
    run = Run(source=source.name, triggered_by=username, started_at=started, items_total=len(rows))
    session.add(run)
    session.flush()
    if not source.is_mock:
        session.execute(delete(Deal).where(Deal.is_sample.is_(True)))

    existing = {(d.supplier_id, d.code): d for d in session.scalars(select(Deal)).all()}
    now = utcnow()
    new_pass = 0
    passing: list[Deal] = []
    left_out = 0
    for key, (_, _, result) in results.items():
        deal = existing.get(key)
        if result.market.asin in refused:            # Amazon says no: not shown anywhere in the app
            left_out += 1
            if deal is not None:
                session.delete(deal)
            continue
        if deal is None:
            deal = Deal(supplier_id=key[0], code=key[1])
            session.add(deal)
            existing[key] = deal
        new_pass += _track_passing(deal, result, now)
        if result.status == "pass":
            passing.append(deal)
        _apply(deal, result, run.id)
        if answers is not None and result.market.asin in answers:
            deal.econ = {**deal.econ, "restriction": answers[result.market.asin].as_json()}
    if answers is not None:
        eligibility.save(session, answers)

    _apply_official_fees(session, [deal for deal in passing if deal.status == "pass"], errors)

    # A deal whose supplier line is gone is removed. One whose line is still there but could not be looked up this
    # time (Keepa down, out of tokens, a bad answer) keeps its last numbers and the team's review, with a warning.
    on_price_lists = {(supplier.id, item.code) for item, supplier in rows}
    for key, deal in existing.items():
        if key in results or deal.id is None:
            continue
        if key in on_price_lists:
            _mark_stale(deal)
        else:
            session.delete(deal)

    session.flush()
    deals = session.scalars(select(Deal)).all()
    run.deals_total = len(deals)
    run.deals_pass = sum(1 for d in deals if d.status == "pass")
    run.not_found = not_found
    run.not_sellable = left_out
    run.new_pass = new_pass
    errors.extend(getattr(source, "errors", []) or [])
    run.errors = errors[:300]
    run.finished_at = utcnow()
    log.info("Run %s: %s items, %s deals, %s pass (%s new), %s not found, %s left out (Amazon says no), %s errors",
             run.id, run.items_total, run.deals_total, run.deals_pass, new_pass, not_found, left_out, len(errors))
    return run


def _track_passing(deal: Deal, result: DealResult, now: dt.datetime) -> bool:
    """Keep `passing_since` current. Returns True when the deal starts passing now. Call before `_apply`."""
    if result.status != "pass":
        deal.passing_since = None
        return False
    if deal.status != "pass" or deal.passing_since is None:
        deal.passing_since = now
        return True
    return False


def rescore_deals(session: Session, cfg: Config | None = None, *, today: dt.date | None = None) -> int:
    """Re-price every stored deal from the market data saved with it, after a settings change.

    Nothing is looked up: a Keepa run spends tokens and can wait minutes for them, which saving a setting must not
    do. Prices, offers and sales stay as of the last run; costs, fees, filters and scores follow the new settings.
    Returns how many deals were recalculated.
    """
    cfg = cfg or load_config()
    today = today or dt.date.today()
    rows = session.execute(select(SupplierItem, Supplier).join(Supplier, SupplierItem.supplier_id == Supplier.id)).all()
    lines = {(supplier.id, item.code): (item, supplier) for item, supplier in rows}
    now = utcnow()
    done = 0
    deals = session.scalars(select(Deal)).all()
    # Amazon's stored answers (no new calls here): a settings change must not bring back a deal we cannot sell.
    checking = eligibility.get_checker() is not None
    known = eligibility.cached(session, [deal.asin for deal in deals]) if checking else {}
    for deal in deals:
        if eligibility.cant_sell(known.get(deal.asin)):
            session.delete(deal)                     # Amazon says no: not shown anywhere in the app
            continue
        line = lines.get((deal.supplier_id, deal.code))
        if line is None or not deal.market:
            continue
        item, supplier = line
        try:
            market = MarketData.model_validate(deal.market)
            result = analyze_market(_item_input(item, supplier, deal.is_sample), market, cfg, today)
        except Exception as exc:  # one bad deal never stops the rest
            log.warning("Could not recalculate %s from %s: %s", deal.code, deal.supplier_name, exc)
            continue
        answer = known.get(result.market.asin)
        if checking and eligibility.needs_check(result):
            eligibility.gate(result, answer or eligibility.not_checked())
        # what the last real run added on top of the analysis stays until the next real run
        official = {k: v for k, v in (deal.econ or {}).items() if k == "official_fees"}
        stale = [f for f in (deal.flags or []) if f.get("key") == "stale"]
        _track_passing(deal, result, now)
        _apply(deal, result, deal.run_id)
        deal.econ = {**deal.econ, **official, **({"restriction": answer.as_json()} if answer else {})}
        deal.flags = [*stale, *deal.flags]
        done += 1
    return done


def _mark_stale(deal: Deal) -> None:
    """Warn that a deal was not refreshed by the last run. Put first, so the deals table shows it."""
    flags = list(deal.flags or [])
    if any(f.get("key") == "stale" for f in flags):
        return
    since = (deal.updated_at or utcnow()).replace(tzinfo=dt.timezone.utc).astimezone()
    flags.insert(0, Flag(
        key="stale", label="Not refreshed", level="warn",
        detail=f"The last run could not look this item up, so these numbers are from {since:%b %d %H:%M}. "
               "Check the run's problems on the Activity page.",
    ).model_dump())
    deal.flags = flags


def _check_sellable(session: Session, results: list[DealResult], errors: list[str]) -> dict[str, eligibility.Answer] | None:
    """Ask Amazon about every result worth buying and hold back the ones it has not confirmed. None when SP-API is off.

    Fails closed: if the check itself breaks, every deal it was meant to cover is held back as not verified.
    """
    try:
        checker = eligibility.get_checker()
    except Exception as exc:
        errors.append(f"Amazon approval check could not start: {exc}")
        checker, broken = None, str(exc)[:200]
    else:
        broken = ""
    if checker is None and not broken:
        return None
    candidates = [result for result in results if eligibility.needs_check(result)]
    asins = [result.market.asin for result in candidates if result.market.asin]
    try:
        answers = eligibility.lookup(session, asins, checker, errors=errors) if checker is not None else {}
    except Exception as exc:
        log.exception("Amazon approval check failed")
        errors.append(f"Amazon approval check failed: {exc}")
        answers, broken = {}, str(exc)[:200]
    held = 0
    for result in candidates:
        answer = answers.get(result.market.asin) or eligibility.not_checked(
            f"The Amazon check failed: {broken}" if broken else "No ASIN to check on Amazon.")
        held += eligibility.gate(result, answer)
    log.info("Amazon approval: %s deals checked, %s held back", len(candidates), held)
    return answers


def _refused(session: Session, results: list[DealResult], answers: dict[str, eligibility.Answer] | None) -> set[str]:
    """ASINs Amazon says our account can't sell: this run's answers, and stored ones for deals not asked about.

    Those deals are left out of the app altogether, whether or not they make the money rules. Nothing when SP-API
    is off. "Needs approval" and "not verified" answers are not refusals: those deals stay, held back.
    """
    if answers is None:
        return set()
    asins = {result.market.asin for result in results if result.market.asin}
    known = eligibility.cached(session, asins - answers.keys())
    known.update(answers)
    return {asin for asin in asins if eligibility.cant_sell(known.get(asin))}


def _apply_official_fees(session: Session, deals: list[Deal], errors: list[str]) -> None:
    """When SP-API is on: Amazon's own fee estimate for passing deals. Never fatal."""
    env = get_env()
    if not env.spapi_enabled or not deals:
        return
    try:
        from .sources.spapi import SpApiClient

        client = SpApiClient(env)
        if not client.enabled:
            return
        official = client.fees_estimates([(d.asin, d.sale_price) for d in deals if d.asin])
        for deal in deals:
            if deal.asin in official:
                deal.econ = {**(deal.econ or {}), "official_fees": official[deal.asin]}
    except Exception as exc:
        errors.append(f"SP-API fee step failed: {exc}")


# ---------------------------------------------------------------- sample data
def ensure_sample_data(session: Session) -> bool:
    """Mock mode: load the sample suppliers, price lists and watchlist once, when nothing has been imported."""
    if session.scalar(select(SupplierItem).limit(1)) is not None:
        return False
    from .paths import data_dir
    from .sources import mock_data
    from .sources.distributor import import_price_list, load_mapping
    from .sources.watchlist import import_watchlist

    directory = data_dir() / "sample"
    price_lists = {key: directory / f"{key}_pricelist.{'xlsx' if key == 'great_lakes_toys' else 'csv'}"
                   for key in mock_data.SUPPLIERS}
    if not all(path.exists() for path in [*price_lists.values(), directory / "watchlist.csv"]):
        mock_data.write_sample_files(directory)   # the files ship with the code; only write them when one is missing
    category_map = {
        "northeast_hba": "health_beauty,household", "great_lakes_toys": "toys",
        "pacific_home": "kitchen_home,household", "heartland_grocery_pet": "grocery,pet",
    }
    for key, name in mock_data.SUPPLIERS.items():
        supplier = get_or_create_supplier(session, name, is_sample=True, categories=category_map[key])
        supplier.notes = "SAMPLE supplier for mock mode. Not a real company."
        path: Path = price_lists[key]
        import_price_list(session, supplier, path, load_mapping(f"sample_{key}"), username="sample-data",
                          mapping_name=f"sample_{key}", keep_copy=False)
    import_watchlist(session, directory / "watchlist.csv", is_sample=True)
    return True


def clear_sample_data(session: Session) -> int:
    """Remove sample suppliers (with their items, deals, notes, price lists and emails), every sample deal,
    and the runs that only ever analysed sample data."""
    from .sources.mock import MockSource

    removed = 0
    for supplier in session.scalars(select(Supplier).where(Supplier.is_sample.is_(True))).all():
        session.execute(delete(Deal).where(Deal.supplier_id == supplier.id))
        session.execute(delete(SupplierItem).where(SupplierItem.supplier_id == supplier.id))
        session.delete(supplier)   # notes, price lists and emails go with it (cascade)
        removed += 1
    session.execute(delete(Deal).where(Deal.is_sample.is_(True)))
    session.flush()
    still_used = select(Deal.run_id).where(Deal.run_id.is_not(None))
    session.execute(delete(Run).where(Run.source == MockSource.name, Run.id.not_in(still_used)))
    return removed
