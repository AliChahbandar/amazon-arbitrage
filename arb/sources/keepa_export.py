"""Keepa Product Viewer exports (Keepa Pro, no API key) as the market-data source.

How it is used: paste a supplier's barcodes into keepa.com > Data > Product Viewer (UPC / EAN / GTIN tab),
export with "All active columns" as Excel, and put the file in data/uploads/keepa/ (or upload it on the
Suppliers page). Every export there is read on the next run.

Built from a real export of 2026-12-23 (166 columns). Conventions seen in that file:
  * prices are dollars, shares are fractions (0.71 = 71%), "Amazon: 90 days OOS" is a fraction 0-1;
  * an empty FBA offer count means zero FBA offers (in every such row New offers = FBM offers);
  * one barcode can return several listings (a single and its multipacks); "Imported by Code" holds the
    barcode that found each listing, and the Product Codes columns hold every code Amazon lists for it;
  * the last row is a footer ("Exported on ... by Keepa.com") with no ASIN.
Only .xlsx is read: CSV exports have not been seen yet, so their number format is unknown.
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ..config import Config, load_config
from ..market import FALLBACK_DIMS, GRAMS_PER_LB, MarketData, detect_category, normalize_code
from ..paths import keepa_export_files

log = logging.getLogger("arb.sources.keepa_export")

CM_PER_IN = 2.54

COLUMNS = {
    "asin": "ASIN",
    "title": "Title",
    "brand": "Brand",
    "manufacturer": "Manufacturer",
    "imported_by": "Imported by Code",
    "upc": "Product Codes: UPC",
    "ean": "Product Codes: EAN",
    "gtin": "Product Codes: GTIN",
    "root": "Categories: Root",
    "buybox_now": "Buy Box: Current",
    "buybox_avg90": "Buy Box: 90 days avg.",
    "new_now": "New: Current",
    "new_avg90": "New: 90 days avg.",
    "amazon_oos90": "Amazon: 90 days OOS",
    "offers_new": "New Offer Count: Current",
    "offers_fba": "New FBA Offer Count: Current",
    "offers_fbm": "New FBM Offer Count: Current",
    "offers_total": "Total Offer Count",
    "bought_past_month": "Monthly Sales Trends: Bought in past month",
    "rank_drops30": "Sales Rank: Drops last 30 days",
    "rank_now": "Sales Rank: Current",
    "rank_avg90": "Sales Rank: 90 days avg.",
    "pkg_length_cm": "Package: Length (cm)",
    "pkg_width_cm": "Package: Width (cm)",
    "pkg_height_cm": "Package: Height (cm)",
    "pkg_weight_g": "Package: Weight (g)",
    "item_weight_g": "Item: Weight (g)",
    "number_of_items": "Number of Items",
    "package_quantity": "Package: Quantity",
    "is_hazmat": "Is HazMat",
    "hazardous_materials": "Hazardous Materials",
    "last_update": "Last Update",
}
REQUIRED = ["asin", "title", "imported_by", "buybox_avg90", "new_avg90"]
# Without these the analysis still runs, with a weaker estimate. Re-export with them switched on.
RECOMMENDED = ["pkg_length_cm", "pkg_width_cm", "pkg_height_cm", "pkg_weight_g", "rank_drops30",
               "offers_fba", "amazon_oos90", "number_of_items", "package_quantity", "is_hazmat"]


class ExportFormatError(ValueError):
    pass


def _open(path: Path):
    """Read the file into memory first, so no file handle stays open (Windows cannot delete an open file)."""
    return load_workbook(io.BytesIO(Path(path).read_bytes()), read_only=True, data_only=True)


def canonical_code(code: Any) -> str:
    """One form for UPC-12, EAN-13 and GTIN-14 of the same product: digits zero-padded to 14."""
    text = normalize_code(code)
    return text.zfill(14) if text.isdigit() else text


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() in ("", "-"))


def _number(value: Any) -> float | None:
    if _blank(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[^\d.\-]", "", str(value).replace(",", ""))
    try:
        return float(text)
    except ValueError:
        return None


def _positive(value: Any) -> float | None:
    number = _number(value)
    return number if number is not None and number > 0 else None


def _count(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None and number >= 0 else None


def _codes(value: Any) -> list[str]:
    if _blank(value):
        return []
    return [c for c in (normalize_code(part) for part in re.split(r"[,;\s]+", str(value))) if c]


def _datetime(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value
    if _blank(value):
        return None
    try:
        return dt.datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None


def _hazmat_label(text: str) -> str:
    name = re.search(r"Proper Shipping Name:\s*([^;]+)", text)
    klass = re.search(r"Transportation Regulatory Class:\s*([^;]+)", text)
    parts = [name.group(1).strip() if name else "", f"class {klass.group(1).strip()}" if klass else ""]
    label = ", ".join(p for p in parts if p)
    return label or text.strip()[:80]


def read_export(path: Path) -> list[dict[str, Any]]:
    """Rows of a Keepa Product Viewer export as {header: value}. Raises ExportFormatError if it is not one."""
    if path.suffix.lower() != ".xlsx":
        raise ExportFormatError(f"{path.name}: export from Keepa as Excel (.xlsx); CSV exports are not supported yet")
    workbook = _open(path)
    try:
        sheet = workbook.worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        header = [str(h).strip() if h is not None else "" for h in next(rows, [])]
        missing = [COLUMNS[key] for key in REQUIRED if COLUMNS[key] not in header]
        if missing:
            raise ExportFormatError(
                f"{path.name} is missing {', '.join(missing)}. Export from Product Viewer with 'All active columns'.")
        out = []
        for values in rows:
            row = dict(zip(header, values))
            if _blank(row.get(COLUMNS["asin"])):
                continue  # footer line or an empty row
            out.append(row)
        return out
    finally:
        workbook.close()


def missing_recommended(path: Path) -> list[str]:
    workbook = _open(path)
    try:
        header = {str(h).strip() for h in next(workbook.worksheets[0].iter_rows(values_only=True), []) if h}
    finally:
        workbook.close()
    return [COLUMNS[key] for key in RECOMMENDED if COLUMNS[key] not in header]


def row_to_market(row: dict[str, Any], cfg: Config) -> tuple[MarketData, list[str]]:
    """One export row -> (MarketData, every barcode that points at this listing)."""
    def get(key: str) -> Any:
        return row.get(COLUMNS[key])

    asin = str(get("asin")).strip().upper()
    title = "" if _blank(get("title")) else str(get("title")).strip()
    brand = next((str(v).strip() for v in (get("brand"), get("manufacturer")) if not _blank(v)), "")

    # prices: Buy Box first, lowest new offer as a fallback (same rule as the Keepa API path)
    source = "buybox"
    today = _positive(get("buybox_now"))
    avg90 = _positive(get("buybox_avg90"))
    if avg90 is None:
        source = "new"
        today = today or _positive(get("new_now"))
        avg90 = _positive(get("new_avg90"))
    drop = round(max((avg90 - today) / avg90 * 100.0, 0.0), 1) if avg90 and today else 0.0

    oos = _number(get("amazon_oos90"))
    if oos is not None and oos > 1:  # a percentage rather than a fraction
        oos = oos / 100.0
    amazon_pct = round((1.0 - oos) * 100.0, 1) if oos is not None and 0 <= oos <= 1 else 0.0

    new_offers = _count(get("offers_new"))
    fbm = _count(get("offers_fbm"))
    fba = _count(get("offers_fba"))
    if fba is None:  # Keepa leaves a zero count empty
        fba = max((new_offers or 0) - (fbm or 0), 0)
    total = _count(get("offers_total"))
    if total is None:
        total = new_offers or 0

    monthly, monthly_source = None, ""
    bought = _positive(get("bought_past_month"))
    drops30 = _number(get("rank_drops30"))
    if bought:
        monthly, monthly_source = int(bought), "Keepa 'bought in past month' (Amazon shows a floor, e.g. 100+)"
    elif drops30 is not None and drops30 > 0:
        monthly, monthly_source = int(drops30), "sales-rank drops in 30 days (a floor)"
    elif drops30 == 0:
        # the column is there and shows no drop at all: no sign of a single sale in 30 days
        monthly, monthly_source = 0, "no sales-rank drops in 30 days and no 'bought in past month'"
    rank = _positive(get("rank_now"))
    rank90 = _positive(get("rank_avg90"))

    length, width, height = (_positive(get(k)) for k in ("pkg_length_cm", "pkg_width_cm", "pkg_height_cm"))
    weight = _positive(get("pkg_weight_g")) or _positive(get("item_weight_g"))
    dims: dict[str, float] = dict(FALLBACK_DIMS)
    estimated = not all((length, width, height, weight))
    if not estimated:
        dims = {
            "length_in": round(length / CM_PER_IN, 2),
            "width_in": round(width / CM_PER_IN, 2),
            "height_in": round(height / CM_PER_IN, 2),
            "weight_lb": round(weight / GRAMS_PER_LB, 3),
        }

    materials = "" if _blank(get("hazardous_materials")) else str(get("hazardous_materials"))
    is_hazmat = str(get("is_hazmat") or "").strip().lower() == "yes" or bool(materials)
    hazmat_type = (_hazmat_label(materials) if materials else "Keepa: Is HazMat = yes") if is_hazmat else None

    root_name = "" if _blank(get("root")) else str(get("root")).strip()
    upcs = _codes(get("upc")) + _codes(get("ean")) + _codes(get("gtin"))
    imported = normalize_code(get("imported_by"))
    codes = list(dict.fromkeys(([imported] if imported else []) + upcs))

    number_of_items = _positive(get("number_of_items"))
    package_quantity = _positive(get("package_quantity"))
    market = MarketData(
        asin=asin,
        title=title,
        brand=brand,
        upcs=upcs,
        root_category_id=None,
        root_category_name=root_name,
        category_key=detect_category(None, title, cfg, root_name),
        price_today=round(today, 2) if today else None,
        price_avg90=round(avg90, 2) if avg90 else None,
        price_low90=None,   # the export has no 90-day low; the pessimistic case uses min(today, 90-day average)
        price_high90=None,
        price_source=source,
        price_drop_pct_90=drop,
        amazon_instock_pct_90=amazon_pct,
        fba_offers=fba,
        total_offers=total,
        monthly_sold=monthly,
        monthly_sold_source=monthly_source,
        sales_rank=int(rank) if rank else None,
        sales_rank_avg90=int(rank90) if rank90 else None,
        dims_estimated=estimated,
        number_of_items=int(number_of_items) if number_of_items else None,
        package_quantity=int(package_quantity) if package_quantity else None,
        is_hazmat=is_hazmat,
        hazmat_type=hazmat_type,
        last_update=_datetime(get("last_update")),
        is_sample=False,
        **dims,
    )
    return market, codes


class KeepaExportSource:
    """Market data from the Keepa exports in data/uploads/keepa/. Nothing is fetched from the internet."""

    name = "keepa_export"
    is_mock = False

    def __init__(self, files: list[Path] | None = None, cfg: Config | None = None):
        self.cfg = cfg or load_config()
        self.files = list(files) if files is not None else keepa_export_files()
        self.errors: list[str] = []
        self.listings = 0
        self._by_code: dict[str, dict[str, MarketData]] = {}
        self._load()

    def _load(self) -> None:
        bad_rows = 0
        for path in self.files:  # oldest first: a newer export replaces the same ASIN
            try:
                rows = read_export(path)
            except Exception as exc:
                self.errors.append(f"Keepa export {path.name}: {exc}")
                continue
            for row in rows:
                try:
                    market, codes = row_to_market(row, self.cfg)
                except Exception as exc:
                    bad_rows += 1
                    if bad_rows <= 20:
                        self.errors.append(f"Keepa export {path.name}, ASIN {row.get(COLUMNS['asin'])}: {exc}")
                    continue
                for code in codes:
                    self._by_code.setdefault(canonical_code(code), {})[market.asin] = market
        self.listings = len({m.asin for hits in self._by_code.values() for m in hits.values()})
        if bad_rows > 20:
            self.errors.append(f"Keepa export: {bad_rows - 20} more rows could not be read")
        log.info("Keepa exports: %s files, %s listings, %s barcodes", len(self.files), self.listings, len(self._by_code))

    def lookup(self, codes: list[str], *, with_offers: bool = False) -> dict[str, list[MarketData]]:
        """{requested code: every listing that carries it}. The export already has offer counts, so the
        pipeline's second 'with_offers' pass has nothing to add."""
        if with_offers:
            return {}
        found: dict[str, list[MarketData]] = {}
        for code in codes:
            hits = self._by_code.get(canonical_code(code))
            if hits:
                found[code] = list(hits.values())
        return found

    def status(self) -> dict[str, Any]:
        return {
            "source": self.name,
            "files": [p.name for p in self.files],
            "listings": self.listings,
            "note": f"{len(self.files)} Keepa export(s), {self.listings:,} Amazon listings.",
        }
