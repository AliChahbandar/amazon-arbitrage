"""Keepa data uploaded by hand: Keepa Pro exports stored in the database and served like the API.

The newest upload wins for each Amazon listing. Codes are matched without leading zeros, so a UPC, the same UPC
written as a 13- or 14-digit GTIN, and the EAN all find the listing.
"""
from __future__ import annotations

import datetime as dt
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import Config
from ..keepa_export import parse_keepa_export
from ..market import MarketData, is_valid_code, normalize_code
from ..models import KeepaCode, KeepaSnapshot, KeepaUpload, SupplierItem, utcnow

log = logging.getLogger("arb.sources.keepa_upload")

CHUNK = 500   # SQLite allows a limited number of query parameters


def match_key(code: Any) -> str:
    clean = normalize_code(code)
    return clean.lstrip("0") if clean.isdigit() else clean


def _chunks(values: list[Any]) -> Iterator[list[Any]]:
    for start in range(0, len(values), CHUNK):
        yield values[start:start + CHUNK]


def import_keepa_export(
    session: Session, path: Path, cfg: Config, *, filename: str, username: str = "",
    captured_at: dt.datetime | None = None, stored_path: str = "",
) -> KeepaUpload:
    """Read one export and store it. Raises KeepaExportError when the file is not a usable Keepa export."""
    captured_at = captured_at or utcnow()
    parsed = parse_keepa_export(path, cfg, captured_at=captured_at)
    record = KeepaUpload(
        filename=filename, stored_path=stored_path, uploaded_by=username, uploaded_at=captured_at,
        rows_total=len(parsed.products) + parsed.skipped, products=len(parsed.products), skipped=parsed.skipped,
        missing=parsed.missing,
    )
    session.add(record)
    session.flush()

    newest = {m.asin: m for m in parsed.products}   # a listing twice in one file: the last row wins
    asins = list(newest)
    existing: dict[str, KeepaSnapshot] = {}
    for chunk in _chunks(asins):
        existing.update({s.asin: s for s in session.scalars(select(KeepaSnapshot).where(KeepaSnapshot.asin.in_(chunk)))})
        session.execute(delete(KeepaCode).where(KeepaCode.asin.in_(chunk)))
    for asin, market in newest.items():
        snapshot = existing.get(asin)
        if snapshot is None:
            snapshot = KeepaSnapshot(asin=asin)
            session.add(snapshot)
        snapshot.upload_id = record.id
        snapshot.captured_at = captured_at
        snapshot.monthly_sold = market.monthly_sold or 0
        snapshot.market = market.model_dump(mode="json")
    session.flush()
    codes = []
    for asin, market in newest.items():
        for key in dict.fromkeys(match_key(c) for c in [asin, *market.upcs]):
            if key:
                codes.append(KeepaCode(match=key, asin=asin))
    session.add_all(codes)
    session.flush()
    return record


def delete_keepa_upload(session: Session, upload_id: int) -> None:
    """Remove an upload and the listings it still holds. Listings a newer upload replaced stay."""
    asins = list(session.scalars(select(KeepaSnapshot.asin).where(KeepaSnapshot.upload_id == upload_id)))
    for chunk in _chunks(asins):
        session.execute(delete(KeepaCode).where(KeepaCode.asin.in_(chunk)))
    session.execute(delete(KeepaSnapshot).where(KeepaSnapshot.upload_id == upload_id))
    record = session.get(KeepaUpload, upload_id)
    if record is not None:
        if record.stored_path:
            Path(record.stored_path).unlink(missing_ok=True)
        session.delete(record)


def has_keepa_uploads(session: Session) -> bool:
    return session.scalar(select(KeepaSnapshot.asin).limit(1)) is not None


def keepa_upload_summary(session: Session) -> dict[str, Any]:
    products = session.scalar(select(func.count(KeepaSnapshot.asin))) or 0
    newest = session.scalar(select(func.max(KeepaSnapshot.captured_at)))
    oldest = session.scalar(select(func.min(KeepaSnapshot.captured_at)))
    uploads = session.scalars(select(KeepaUpload).order_by(KeepaUpload.uploaded_at.desc())).all()
    held = dict(session.execute(
        select(KeepaSnapshot.upload_id, func.count(KeepaSnapshot.asin)).group_by(KeepaSnapshot.upload_id)
    ).all())
    return {"products": products, "newest": newest, "oldest": oldest, "uploads": uploads, "held": held}


def keepa_codes_for_supplier(
    session: Session, supplier_id: int, *, skip_fresh_days: int | None = None, now: dt.datetime | None = None,
) -> list[str]:
    """The supplier's codes to paste into Keepa's Product Viewer: valid, once each, in price-list order."""
    codes = []
    for raw in session.scalars(select(SupplierItem.code).where(SupplierItem.supplier_id == supplier_id).order_by(SupplierItem.id)):
        code = normalize_code(raw)
        if code and is_valid_code(code):
            codes.append(code)
    codes = list(dict.fromkeys(codes))
    if skip_fresh_days is None or not codes:
        return codes
    since = (now or utcnow()) - dt.timedelta(days=skip_fresh_days)
    fresh: set[str] = set()
    keys = list({match_key(c) for c in codes})
    for chunk in _chunks(keys):
        rows = session.execute(
            select(KeepaCode.match).join(KeepaSnapshot, KeepaSnapshot.asin == KeepaCode.asin)
            .where(KeepaCode.match.in_(chunk), KeepaSnapshot.captured_at >= since)
        )
        fresh.update(match for (match,) in rows)
    return [c for c in codes if match_key(c) not in fresh]


class KeepaUploadSource:
    """Market data from uploaded Keepa exports. Spends nothing; numbers are as of each upload."""

    name = "keepa_upload"
    is_mock = False

    def __init__(self, session: Session | None = None):
        self._session = session
        self.errors: list[str] = []

    @contextmanager
    def _use_session(self) -> Iterator[Session]:
        if self._session is not None:
            yield self._session
            return
        from ..db import session_scope

        with session_scope() as session:
            yield session

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, MarketData]:
        wanted = {code: match_key(code) for code in dict.fromkeys(codes)}
        found: dict[str, MarketData] = {}
        with self._use_session() as session:
            by_key: dict[str, list[str]] = {}
            for chunk in _chunks(list(set(wanted.values()) - {""})):
                for match, asin in session.execute(select(KeepaCode.match, KeepaCode.asin).where(KeepaCode.match.in_(chunk))):
                    by_key.setdefault(match, []).append(asin)
            snapshots: dict[str, KeepaSnapshot] = {}
            for chunk in _chunks(list({a for asins in by_key.values() for a in asins})):
                snapshots.update({s.asin: s for s in session.scalars(select(KeepaSnapshot).where(KeepaSnapshot.asin.in_(chunk)))})
            for code, key in wanted.items():
                candidates = [snapshots[a] for a in by_key.get(key, []) if a in snapshots]
                if not candidates:
                    continue
                best = max(candidates, key=lambda s: s.monthly_sold or 0)
                try:
                    found[code] = MarketData.model_validate(best.market)
                except Exception as exc:   # one bad stored row never stops a run
                    self.errors.append(f"Stored Keepa data for {best.asin} is unreadable: {exc}")
        return found

    def status(self) -> dict[str, Any]:
        with self._use_session() as session:
            summary = keepa_upload_summary(session)
        return {
            "source": self.name, "products": summary["products"],
            "newest": summary["newest"], "oldest": summary["oldest"], "errors": self.errors[-5:],
        }
