"""Watchlist: a CSV of UPCs / ASINs with a cost we already know (columns: code, cost, notes)."""
from __future__ import annotations

import csv
import logging
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..db import get_or_create_supplier
from ..market import is_valid_code, normalize_code
from ..models import SupplierItem
from .distributor import RowError, parse_money

log = logging.getLogger("arb.watchlist")

WATCHLIST_SUPPLIER = "Watchlist"


def read_watchlist(path: Path) -> tuple[list[dict], list[RowError]]:
    items, errors = [], []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for number, row in enumerate(csv.DictReader(fh), start=2):
            try:
                lowered = {str(k).strip().lower(): v for k, v in row.items() if k}
                code = normalize_code(lowered.get("code") or lowered.get("upc") or lowered.get("asin"))
                if not code or not is_valid_code(code):
                    raise ValueError(f"invalid code {lowered.get('code')!r}")
                cost = parse_money(lowered.get("cost"))
                if cost is None:
                    raise ValueError("missing cost")
                items.append({"code": code, "cost": cost, "notes": (lowered.get("notes") or "").strip()})
            except Exception as exc:
                errors.append(RowError(row=number, reason=str(exc), raw=str(row)[:200]))
    return items, errors


def import_watchlist(session: Session, path: Path, *, is_sample: bool = False) -> tuple[int, list[RowError]]:
    """Replace the watchlist items with the contents of the file."""
    items, errors = read_watchlist(path)
    supplier = get_or_create_supplier(session, WATCHLIST_SUPPLIER, is_sample=is_sample, kind="watchlist")
    session.execute(delete(SupplierItem).where(SupplierItem.supplier_id == supplier.id))
    for item in items:
        session.add(
            SupplierItem(
                supplier_id=supplier.id, source="watchlist", code=item["code"], title="", each_cost=item["cost"],
                case_pack=1, moq_units=1, notes=item["notes"][:400],
            )
        )
    return len(items), errors
