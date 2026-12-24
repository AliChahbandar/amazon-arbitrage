"""Order planner: the best way to spend an amount of money, whether that is one deal or several.

There is no cap and nothing forces a split. Money is added one supplier case at a time to whichever deal
earns the most extra profit per extra dollar. Buying deeper into one item makes it take longer to sell, so
storage (and, past six months, the aged-inventory surcharge) rises and the next case earns less; that is the
only thing that pushes money to a second deal. If one great deal absorbs the whole budget, the plan says so
and adds a plain note about the risk.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel

from .config import Config
from .fees import Dimensions, money, storage_fee_per_unit
from .scoring import WEEKS_PER_MONTH


class PlanCandidate(BaseModel):
    """What the planner needs to know about one passing deal."""

    deal_id: int
    title: str
    asin: str = ""
    supplier_name: str = ""
    category_key: str = "other"
    landed_cost: float             # cash out per unit (cost, tax, freight, prep, shipping, placement)
    net_profit: float              # per unit at the suggested quantity
    pess_profit: float
    base_storage: float            # storage included in net_profit
    pess_storage: float = 0.0
    sale_price: float
    my_monthly_share: float
    order_increment: int = 1       # one supplier case, in Amazon units
    min_order_units: int = 1
    length_in: float
    width_in: float
    height_in: float
    weight_lb: float
    size_tier: str = "large_standard"
    warnings: list[str] = []       # labels of this deal's serious flags, shown on the plan line


class PlanLine(BaseModel):
    deal_id: int
    title: str
    asin: str
    supplier_name: str
    category_key: str
    units: int
    cases: float
    spend: float
    share_of_spend_pct: float
    profit_per_unit: float
    expected_profit: float
    pessimistic_profit: float
    revenue: float
    roi_pct: float
    margin_pct: float
    weeks_to_sell: float
    weeks_of_stock_flag: str = ""
    warnings: list[str] = []


class OrderPlan(BaseModel):
    budget: float
    lines: list[PlanLine] = []
    total_spend: float = 0.0
    unspent: float = 0.0
    expected_profit: float = 0.0
    pessimistic_profit: float = 0.0
    revenue: float = 0.0
    roi_pct: float = 0.0
    margin_pct: float = 0.0
    weeks_to_sell_all: float = 0.0
    avg_weeks_to_sell: float = 0.0
    notes: list[str] = []
    best_single: PlanLine | None = None


def candidate_from_deal(deal: Any) -> PlanCandidate:
    """Build a planner candidate from a stored Deal row."""
    econ, market = deal.econ or {}, deal.market or {}
    base, pess = econ.get("base", {}), econ.get("pessimistic", {})
    return PlanCandidate(
        deal_id=deal.id, title=deal.title, asin=deal.asin, supplier_name=deal.supplier_name,
        category_key=deal.category_key, landed_cost=deal.landed_cost, net_profit=deal.net_profit,
        pess_profit=deal.pess_profit, base_storage=float(base.get("storage", 0.0)),
        pess_storage=float(pess.get("storage", 0.0)), sale_price=deal.sale_price,
        my_monthly_share=deal.my_monthly_share, order_increment=max(deal.case_pack_amazon_units or 1, 1),
        min_order_units=max(deal.min_order_units or 1, 1),
        length_in=float(market.get("length_in", 10)), width_in=float(market.get("width_in", 8)),
        height_in=float(market.get("height_in", 4)), weight_lb=float(market.get("weight_lb", 1.5)),
        size_tier=str(base.get("size_tier") or "large_standard"),
        warnings=[f["label"] for f in (deal.flags or []) if f.get("level") == "danger"],
    )


class _Evaluator:
    """Profit of a candidate as a function of how many units we buy."""

    def __init__(self, cfg: Config, start: dt.date):
        self.cfg = cfg
        self.start = start
        self._cache: dict[tuple[int, int, bool], float] = {}

    def months(self, c: PlanCandidate, units: int) -> float:
        if c.my_monthly_share <= 0:
            return self.cfg.costs.scenario.default_months_to_sell
        return max(units / c.my_monthly_share, 0.25)

    def profit_per_unit(self, c: PlanCandidate, units: int, *, pessimistic: bool = False) -> float:
        key = (c.deal_id, units, pessimistic)
        if key not in self._cache:
            months = self.months(c, units)
            if pessimistic:
                months *= self.cfg.costs.scenario.pessimistic_time_multiplier
            storage = storage_fee_per_unit(
                Dimensions(c.length_in, c.width_in, c.height_in, c.weight_lb), c.size_tier, self.start, months,
                self.cfg.fees, min_months=self.cfg.costs.scenario.min_storage_months,
            )
            if pessimistic:
                self._cache[key] = c.pess_profit + c.pess_storage - storage
            else:
                self._cache[key] = c.net_profit + c.base_storage - storage
        return self._cache[key]

    def total(self, c: PlanCandidate, units: int, *, pessimistic: bool = False) -> float:
        return units * self.profit_per_unit(c, units, pessimistic=pessimistic) if units > 0 else 0.0


def _line(c: PlanCandidate, units: int, ev: _Evaluator, total_spend: float, cfg: Config) -> PlanLine:
    spend = units * c.landed_cost
    per_unit = ev.profit_per_unit(c, units)
    profit = units * per_unit
    revenue = units * c.sale_price
    weeks = ev.months(c, units) * WEEKS_PER_MONTH
    flag = ""
    if weeks > cfg.rules.buy_quantity.weeks_of_stock_max + 0.5:
        flag = f"{weeks:.0f} weeks of stock (over the usual {cfg.rules.buy_quantity.weeks_of_stock_max:g})"
    return PlanLine(
        deal_id=c.deal_id, title=c.title, asin=c.asin, supplier_name=c.supplier_name, category_key=c.category_key,
        units=units, cases=round(units / c.order_increment, 1), spend=money(spend),
        share_of_spend_pct=round(spend / total_spend * 100, 1) if total_spend > 0 else 0.0,
        profit_per_unit=money(per_unit), expected_profit=money(profit),
        pessimistic_profit=money(ev.total(c, units, pessimistic=True)), revenue=money(revenue),
        roi_pct=round(profit / spend * 100, 1) if spend > 0 else 0.0,
        margin_pct=round(profit / revenue * 100, 1) if revenue > 0 else 0.0,
        weeks_to_sell=round(weeks, 1), weeks_of_stock_flag=flag, warnings=c.warnings,
    )


def _allocate(candidates: list[PlanCandidate], budget: float, ev: _Evaluator, max_units: dict[int, int]) -> dict[int, int]:
    """Greedy: keep adding the case (or opening order) with the best extra profit per extra dollar."""
    units: dict[int, int] = {c.deal_id: 0 for c in candidates}
    remaining = budget
    while True:
        best: tuple[float, PlanCandidate, int] | None = None
        for c in candidates:
            current = units[c.deal_id]
            step = c.min_order_units if current == 0 else c.order_increment
            new_units = current + step
            if new_units > max_units[c.deal_id]:
                continue
            cost = step * c.landed_cost
            if cost <= 0 or cost > remaining + 1e-9:
                continue
            gain = ev.total(c, new_units) - ev.total(c, current)
            if gain <= 0:
                continue
            ratio = gain / cost
            if best is None or ratio > best[0]:
                best = (ratio, c, step)
        if best is None:
            return units
        _, chosen, step = best
        units[chosen.deal_id] += step
        remaining -= step * chosen.landed_cost


def plan_order(candidates: list[PlanCandidate], budget: float, cfg: Config, *, start: dt.date | None = None,
               max_weeks: float | None = None, max_share_pct: float | None = None) -> OrderPlan:
    """Best use of `budget` across the candidate deals, buying at most `max_weeks` of stock of any one item and
    spending at most `max_share_pct` of the budget on any one item (an item whose minimum order costs more is left out)."""
    plan = OrderPlan(budget=money(budget))
    if budget <= 0:
        plan.notes.append("Enter an amount above zero.")
        return plan
    candidates = [c for c in candidates if c.net_profit > 0 and c.landed_cost > 0]
    if not candidates:
        plan.notes.append("There are no passing deals to plan with yet.")
        plan.unspent = money(budget)
        return plan

    start = start or dt.date.today() + dt.timedelta(days=cfg.costs.lead_time.total_days)
    ev = _Evaluator(cfg, start)
    max_weeks = max_weeks or cfg.rules.planner.max_weeks_of_stock
    max_units: dict[int, int] = {}
    for c in candidates:
        if c.my_monthly_share > 0:
            cap = int(c.my_monthly_share / WEEKS_PER_MONTH * max_weeks)
            max_units[c.deal_id] = max(cap, c.min_order_units)
        else:
            max_units[c.deal_id] = c.min_order_units   # no sales estimate: never go past the supplier minimum

    share = max_share_pct if max_share_pct is not None else cfg.rules.planner.max_share_per_item_pct
    item_budget = budget * min(max(share, 1.0), 100.0) / 100.0
    if item_budget < budget:
        for c in candidates:
            max_units[c.deal_id] = min(max_units[c.deal_id], int((item_budget + 1e-9) // c.landed_cost))
    affordable = [c for c in candidates if c.min_order_units * c.landed_cost <= item_budget + 1e-9]
    if not affordable and item_budget < budget and any(c.min_order_units * c.landed_cost <= budget + 1e-9 for c in candidates):
        plan.unspent = money(budget)
        plan.notes.append(f"Every minimum order costs more than {share:g}% of ${budget:,.0f}. Raise the amount or the "
                          "most one item may take.")
        return plan
    if not affordable:
        cheapest = min(candidates, key=lambda c: c.min_order_units * c.landed_cost)
        plan.unspent = money(budget)
        plan.notes.append(
            f"${budget:,.0f} does not cover the smallest minimum order. The cheapest is "
            f"${cheapest.min_order_units * cheapest.landed_cost:,.0f} ({cheapest.title[:60]})."
        )
        return plan

    # Greedy can be led astray by a large opening order, so also try leaving each deal out and keep the best.
    best_units, best_profit = None, float("-inf")
    pools = [affordable] + ([[c for c in affordable if c.deal_id != skip.deal_id] for skip in affordable] if len(affordable) <= 25 else [])
    for pool in pools:
        if not pool:
            continue
        allocation = _allocate(pool, budget, ev, max_units)
        profit = sum(ev.total(c, allocation[c.deal_id]) for c in pool)
        if profit > best_profit + 1e-9:
            best_units, best_profit = allocation, profit
    by_id = {c.deal_id: c for c in affordable}
    chosen = {deal_id: n for deal_id, n in (best_units or {}).items() if n > 0}
    total_spend = sum(n * by_id[i].landed_cost for i, n in chosen.items())
    # Leftover dollars can end up as a unit or two of something. An order that small is not worth placing,
    # so lines under 2% of the spend are dropped and the money is reported as unspent.
    if len(chosen) > 1:
        crumbs = [i for i, n in chosen.items() if n * by_id[i].landed_cost < 0.02 * total_spend]
        for i in crumbs:
            del chosen[i]
        total_spend = sum(n * by_id[i].landed_cost for i, n in chosen.items())

    plan.lines = sorted((_line(by_id[i], n, ev, total_spend, cfg) for i, n in chosen.items()),
                        key=lambda line: line.spend, reverse=True)
    plan.total_spend = money(total_spend)
    plan.unspent = money(budget - total_spend)
    plan.expected_profit = money(sum(line.expected_profit for line in plan.lines))
    plan.pessimistic_profit = money(sum(line.pessimistic_profit for line in plan.lines))
    plan.revenue = money(sum(line.revenue for line in plan.lines))
    plan.roi_pct = round(plan.expected_profit / plan.total_spend * 100, 1) if plan.total_spend else 0.0
    plan.margin_pct = round(plan.expected_profit / plan.revenue * 100, 1) if plan.revenue else 0.0
    if plan.lines:
        plan.weeks_to_sell_all = max(line.weeks_to_sell for line in plan.lines)
        plan.avg_weeks_to_sell = round(sum(line.weeks_to_sell * line.spend for line in plan.lines) / plan.total_spend, 1)

    # Best single deal, for comparison
    single_best: PlanLine | None = None
    for c in affordable:
        allocation = _allocate([c], budget, ev, max_units)
        n = allocation[c.deal_id]
        if n <= 0:
            continue
        line = _line(c, n, ev, n * c.landed_cost, cfg)
        if single_best is None or line.expected_profit > single_best.expected_profit:
            single_best = line
    plan.best_single = single_best

    # Plain-language notes
    limit = cfg.rules.planner.concentration_warning_pct
    for line in plan.lines:
        if line.share_of_spend_pct > limit and len(plan.lines) >= 1:
            plan.notes.append(
                f"{line.share_of_spend_pct:.0f}% of the money is in one item ({line.title[:60]}). That is where the "
                f"profit is, but if its price drops or it sells slower than expected, most of this order is affected. "
                f"In the pessimistic case this line makes ${line.pessimistic_profit:,.2f}."
            )
            break
    if len(plan.lines) == 1:
        plan.notes.append("The best use of this amount is a single deal; nothing else earns more per dollar.")
    if plan.unspent > max(0.05 * budget, 25):
        plan.notes.append(
            f"${plan.unspent:,.2f} is left unspent: every remaining case either costs more than what is left "
            f"or would push an item past {max_weeks:g} weeks of stock."
        )
    for line in plan.lines:
        if line.warnings:
            plan.notes.append(f"{line.title[:60]} carries a warning: {', '.join(line.warnings).lower()}. Open its breakdown before ordering.")
    for line in plan.lines:
        if line.weeks_of_stock_flag:
            plan.notes.append(f"{line.title[:60]}: {line.weeks_of_stock_flag}. Storage for the extra weeks is included.")
    if plan.pessimistic_profit < 0:
        plan.notes.append(f"In the pessimistic case this order loses ${abs(plan.pessimistic_profit):,.2f}.")
    return plan
