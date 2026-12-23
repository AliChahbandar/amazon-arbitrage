"""Reports: the category comparison and the deal exports."""
from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Config
from .models import Deal
from .paths import reports_dir
from .scoring import WEEKS_PER_MONTH


class CategoryRow(BaseModel):
    key: str
    label: str
    deals_found: int = 0
    deals_pass: int = 0
    deals_fail: int = 0
    deals_skip: int = 0
    pass_rate_pct: float = 0.0
    # averages over the PASSING deals (what we would actually buy)
    avg_net_profit: float = 0.0
    avg_margin_pct: float = 0.0
    avg_roi_pct: float = 0.0
    avg_pess_profit: float = 0.0
    avg_weeks_to_sell: float = 0.0
    avg_monthly_units: float = 0.0
    # averages over every deal found, so a category of traps is visible
    all_avg_margin_pct: float = 0.0
    all_avg_roi_pct: float = 0.0
    monthly_profit_potential: float = 0.0
    gating_difficulty: int = 1
    gating_notes: str = ""
    seasonal: bool = False
    rank_score: float = 0.0
    rank: int = 0


def _avg(values: list[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


def category_comparison(session: Session, cfg: Config) -> list[CategoryRow]:
    """Rank categories by average net margin, ROI, sell-through speed and gating difficulty."""
    deals = session.scalars(select(Deal)).all()
    rows: list[CategoryRow] = []
    for key, cat in cfg.categories.items():
        mine = [d for d in deals if d.category_key == key]
        if not mine and key == "other":
            continue
        passing = [d for d in mine if d.status == "pass"]
        row = CategoryRow(
            key=key, label=cat["label"], deals_found=len(mine), deals_pass=len(passing),
            deals_fail=sum(1 for d in mine if d.status == "fail"), deals_skip=sum(1 for d in mine if d.status == "skip"),
            pass_rate_pct=round(len(passing) / len(mine) * 100, 1) if mine else 0.0,
            avg_net_profit=_avg([d.net_profit for d in passing]),
            avg_margin_pct=_avg([d.margin_pct for d in passing]),
            avg_roi_pct=_avg([d.roi_pct for d in passing]),
            avg_pess_profit=_avg([d.pess_profit for d in passing]),
            avg_weeks_to_sell=_avg([d.months_to_sell * WEEKS_PER_MONTH for d in passing]),
            avg_monthly_units=_avg([d.my_monthly_share for d in passing]),
            all_avg_margin_pct=_avg([d.margin_pct for d in mine]),
            all_avg_roi_pct=_avg([d.roi_pct for d in mine]),
            monthly_profit_potential=round(sum(d.net_profit * d.my_monthly_share for d in passing), 2),
            gating_difficulty=int(cat.get("gating_difficulty", 1)),
            gating_notes=str(cat.get("gating_notes", "")).strip(),
            seasonal=bool((cat.get("seasonality") or {}).get("seasonal")),
        )
        rows.append(row)

    # Rank score: margin and ROI first (like the deal score), then speed, then how easy it is to get in.
    for row in rows:
        if not row.deals_pass:
            row.rank_score = 0.0
            continue
        margin = min(row.avg_margin_pct / 35.0, 1.0)
        roi = min(row.avg_roi_pct / 100.0, 1.0)
        speed = min(row.avg_monthly_units / 150.0, 1.0)
        ease = (5 - row.gating_difficulty) / 4.0
        # One passing deal is not a pattern: shrink the score when the sample is small (1 deal x0.33, 5 deals x0.71).
        confidence = row.deals_pass / (row.deals_pass + 2)
        row.rank_score = round((35 * margin + 35 * roi + 15 * speed + 15 * ease) * confidence, 1)
    rows.sort(key=lambda r: (r.rank_score, r.monthly_profit_potential), reverse=True)
    for position, row in enumerate(rows, start=1):
        row.rank = position
    return rows


DEAL_COLUMNS = [
    "status", "score", "net_profit", "margin_pct", "roi_pct", "pess_profit", "today_profit", "fbm_profit",
    "title", "brand", "asin", "code", "category_key", "supplier_name", "sale_price", "price_today", "unit_cost",
    "landed_cost", "monthly_sold", "my_monthly_share", "fba_offers", "amazon_instock_pct", "qty_suggested",
    "min_order_units", "min_order_cost", "months_to_sell", "review_status", "reviewed_by",
]


def deal_rows(session: Session, *, status: str | None = None) -> list[dict[str, Any]]:
    query = select(Deal).order_by(Deal.net_profit.desc())
    if status:
        query = query.where(Deal.status == status)
    out = []
    for deal in session.scalars(query).all():
        row = {col: getattr(deal, col) for col in DEAL_COLUMNS}
        row["flags"] = "; ".join(f["label"] for f in deal.flags or [])
        row["reasons"] = " ".join(deal.reasons or [])
        base = (deal.econ or {}).get("base", {})
        for cost in ("referral_fee", "fba_fee", "fuel_surcharge", "inbound_placement", "freight_to_prep", "prep_fees",
                     "ship_to_amazon", "storage", "returns_reserve", "defect_buffer", "seller_plan", "sales_tax"):
            row[cost] = base.get(cost, 0.0)
        out.append(row)
    return out


def write_reports(session: Session, cfg: Config, directory: Path | None = None) -> dict[str, Path]:
    """Write deals.csv, categories.csv and summary.md. Returns the paths."""
    directory = directory or reports_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = dt.date.today().isoformat()
    paths: dict[str, Path] = {}

    rows = deal_rows(session)
    paths["deals"] = directory / f"deals_{stamp}.csv"
    with paths["deals"].open("w", newline="", encoding="utf-8-sig") as fh:   # BOM: Excel reads it as UTF-8
        fields = list(rows[0].keys()) if rows else DEAL_COLUMNS
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    cats = category_comparison(session, cfg)
    paths["categories"] = directory / f"categories_{stamp}.csv"
    with paths["categories"].open("w", newline="", encoding="utf-8-sig") as fh:
        fields = list(CategoryRow.model_fields.keys())
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(c.model_dump() for c in cats)

    passing = [r for r in rows if r["status"] == "pass"]
    sample = any(d.is_sample for d in session.scalars(select(Deal).limit(5)).all())
    lines = [f"# Deal report, {stamp}", ""]
    if sample:
        lines += ["> SAMPLE DATA (mock mode). None of these are real offers.", ""]
    lines += [
        f"- Deals analysed: {len(rows)}",
        f"- Passing every filter: {len(passing)}",
        f"- Failed on the numbers: {sum(1 for r in rows if r['status'] == 'fail')}",
        f"- Skipped (Amazon on listing, too many sellers, price falling): {sum(1 for r in rows if r['status'] == 'skip')}",
        "",
        "## Top deals by net profit per unit",
        "",
        "| Net profit | Margin | ROI | Pessimistic | Score | Product | Supplier | Flags |",
        "|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for r in passing[:25]:
        lines.append(
            f"| ${r['net_profit']:.2f} | {r['margin_pct']:.0f}% | {r['roi_pct']:.0f}% | ${r['pess_profit']:.2f} | "
            f"{r['score']:.0f} | {r['title'][:60]} | {r['supplier_name']} | {r['flags']} |"
        )
    lines += ["", "## Categories", "", "| Rank | Category | Passing | Avg margin | Avg ROI | Avg weeks to sell | Gating (1-5) |",
              "|---:|---|---:|---:|---:|---:|---:|"]
    for c in cats:
        lines.append(f"| {c.rank} | {c.label} | {c.deals_pass}/{c.deals_found} | {c.avg_margin_pct:.0f}% | "
                     f"{c.avg_roi_pct:.0f}% | {c.avg_weeks_to_sell:.1f} | {c.gating_difficulty} |")
    paths["summary"] = directory / f"summary_{stamp}.md"
    paths["summary"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    return paths
