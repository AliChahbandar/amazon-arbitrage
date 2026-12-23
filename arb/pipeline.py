"""The deal-finding run: supplier costs + market data -> full economics -> filters, flags, score, quantity.

One bad row or one failed API call never stops a run: every item is analysed inside its own try block and
problems are collected on the Run record.
"""
from __future__ import annotations

import datetime as dt
import re
import logging
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import Config, load_config
from .db import get_or_create_supplier
from .fees import Dimensions, _as_date
from .margin import DealEconomics, compute_economics
from .market import MarketData, from_keepa, normalize_code
from .models import Deal, Run, Supplier, SupplierItem, utcnow
from .packsize import PackResolution, pack_adjusted_unit_cost, resolve_pack
from .scoring import Flag, QuantityPlan, build_flags, evaluate, my_share_of_sales, score_deal, suggest_quantity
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


def misses_season(category: dict[str, Any], today: dt.date, arrival: dt.date) -> bool:
    season = category.get("seasonality") or {}
    if not season.get("seasonal") or not season.get("season_inbound_cutoff"):
        return False
    cutoff, season_end = _as_date(season["season_inbound_cutoff"]), _as_date(season.get("season_end"))
    in_season = cutoff - dt.timedelta(days=120) <= today and (season_end is None or today <= season_end)
    return in_season and arrival > cutoff


_NOT_FOR_SALE = re.compile(r"\b(?:testers?|samples?|complimentary|not for (?:re)?sale)\b", re.I)


def analyze(item: ItemInput, product: dict[str, Any] | MarketData, cfg: Config, today: dt.date | None = None) -> DealResult:
    """Full analysis of one supplier item against one Amazon listing (a raw Keepa product or ready MarketData)."""
    today = today or dt.date.today()
    market = product if isinstance(product, MarketData) else from_keepa(product, cfg)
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
    score, parts = score_deal(market, econ, plan, cfg.rules)
    return DealResult(
        item=item, market=market, pack=pack, econ=econ, plan=plan, flags=flags, status=status, reasons=reasons,
        score=score, score_parts=parts, unit_cost=unit_cost,
        min_order_cost=round(plan.min_order_units * econ.base.landed_cost, 2), arrival=arrival,
        effective_monthly_sold=monthly,
    )


def analyze_best(item: ItemInput, found: Any, cfg: Config, today: dt.date | None = None) -> DealResult:
    """One barcode can match several Amazon listings (a single and its multipacks, or a duplicate listing).
    Analyse each and keep the best: a passing deal first, then the highest score."""
    if not isinstance(found, list):
        return analyze(item, found, cfg, today)
    results: list[DealResult] = []
    problems: list[str] = []
    for product in found:
        try:
            results.append(analyze(item, product, cfg, today))
        except Exception as exc:
            problems.append(str(exc))
    if not results:
        raise ValueError("; ".join(dict.fromkeys(problems))[:300] or "no usable Amazon listing")
    return max(results, key=lambda r: (r.status == "pass", r.score))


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
    return analyze_best(item, found[code], cfg, today)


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
        pack_qty=item.pack_qty, is_sample=is_sample,
    )


def run_pipeline(
    session: Session,
    cfg: Config | None = None,
    source: MarketSource | None = None,
    *,
    today: dt.date | None = None,
    username: str = "cli",
) -> Run:
    """Analyse every supplier item and store the results. Review decisions on existing deals are kept."""
    cfg = cfg or load_config()
    source = source or get_market_source()
    today = today or dt.date.today()
    run = Run(source=source.name, triggered_by=username)
    session.add(run)
    session.flush()
    errors: list[str] = []

    rows = session.execute(select(SupplierItem, Supplier).join(Supplier, SupplierItem.supplier_id == Supplier.id)).all()
    if not source.is_mock:
        # real data: sample suppliers and their deals drop out as soon as a Keepa key is present
        rows = [(item, supplier) for item, supplier in rows if not supplier.is_sample]
        session.execute(delete(Deal).where(Deal.is_sample.is_(True)))
    run.items_total = len(rows)

    codes = list(dict.fromkeys(item.code for item, _ in rows))
    try:
        products = source.lookup(codes) if codes else {}
    except Exception as exc:  # adapters should not raise, but a run must survive one that does
        log.exception("Market lookup failed")
        errors.append(f"Market lookup failed: {exc}")
        products = {}

    existing = {(d.supplier_id, d.code): d for d in session.scalars(select(Deal)).all()}
    seen: set[tuple[int, str]] = set()
    passing: list[tuple[SupplierItem, Supplier, Deal]] = []
    not_found = 0

    for item, supplier in rows:
        key = (supplier.id, item.code)
        try:
            product = products.get(item.code)
            if product is None:
                not_found += 1
                continue
            result = analyze_best(_item_input(item, supplier, supplier.is_sample or source.is_mock), product, cfg, today)
            deal = existing.get(key)
            if deal is None:
                deal = Deal(supplier_id=supplier.id, code=item.code)
                session.add(deal)
                existing[key] = deal
            _apply(deal, result, run.id)
            seen.add(key)
            if result.status == "pass":
                passing.append((item, supplier, deal))
        except Exception as exc:
            log.warning("Item %s from %s failed: %s", item.code, supplier.name, exc)
            errors.append(f"{supplier.name} / {item.code}: {exc}")

    # Second, more expensive pass: live offer counts only for deals that already passed (saves Keepa tokens).
    if passing and not source.is_mock:
        try:
            refined = source.lookup([item.code for item, _, _ in passing], with_offers=True)
        except Exception as exc:
            errors.append(f"Offer refinement failed: {exc}")
            refined = {}
        for item, supplier, deal in passing:
            product = refined.get(item.code)
            if product is None:
                continue
            try:
                _apply(deal, analyze_best(_item_input(item, supplier, False), product, cfg, today), run.id)
            except Exception as exc:
                errors.append(f"{supplier.name} / {item.code} (offers): {exc}")

    _apply_spapi(session, [deal for _, _, deal in passing if deal.status == "pass"], errors)

    # deals whose supplier line disappeared or is no longer found are removed
    for key, deal in existing.items():
        if key not in seen and deal.id is not None:
            session.delete(deal)

    session.flush()
    deals = session.scalars(select(Deal)).all()
    run.deals_total = len(deals)
    run.deals_pass = sum(1 for d in deals if d.status == "pass")
    run.not_found = not_found
    errors.extend(getattr(source, "errors", []) or [])
    run.errors = errors[:300]
    run.finished_at = utcnow()
    log.info("Run %s: %s items, %s deals, %s pass, %s not found, %s errors",
             run.id, run.items_total, run.deals_total, run.deals_pass, not_found, len(errors))
    return run


def _apply_spapi(session: Session, deals: list[Deal], errors: list[str]) -> None:
    """When SP-API is on: official fee estimates and gating checks for passing deals. Never fatal."""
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
            extra: dict[str, Any] = {}
            if deal.asin in official:
                extra["official_fees"] = official[deal.asin]
            try:
                restriction = client.listing_restrictions(deal.asin)
                extra["restriction"] = restriction
                if restriction["restricted"]:
                    flags = list(deal.flags or [])
                    flags.append(Flag(key="gated_for_us", label="Gated for our account", level="danger",
                                      detail="; ".join(restriction["reasons"])[:400] or "Approval required.").model_dump())
                    deal.flags = flags
            except Exception as exc:
                errors.append(f"SP-API restrictions {deal.asin}: {exc}")
            if extra:
                deal.econ = {**(deal.econ or {}), **extra}
    except Exception as exc:
        errors.append(f"SP-API step failed: {exc}")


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
    mock_data.write_sample_files(directory)
    category_map = {
        "northeast_hba": "health_beauty,household", "great_lakes_toys": "toys",
        "pacific_home": "kitchen_home,household", "heartland_grocery_pet": "grocery,pet",
    }
    for key, name in mock_data.SUPPLIERS.items():
        supplier = get_or_create_supplier(session, name, is_sample=True, categories=category_map[key])
        supplier.notes = "SAMPLE supplier for mock mode. Not a real company."
        suffix = "xlsx" if key == "great_lakes_toys" else "csv"
        path: Path = directory / f"{key}_pricelist.{suffix}"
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
