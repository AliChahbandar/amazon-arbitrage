"""Read a Keepa Pro Product Viewer export (CSV or Excel) into MarketData, one per Amazon listing.

The Keepa website lets you paste a list of codes, load the products and export a table. Its column names carry
emoji and units ("Buy Box 🚚: 90 days avg.", "Package: Weight (g)"), so columns are found by pattern, not by exact
name. Anything the export leaves out falls back the same way the API decoder does, or is flagged.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from .config import Config
from .market import FALLBACK_DIMS, MarketData, detect_category, is_valid_code, normalize_code
from .sources.distributor import read_table


class KeepaExportError(ValueError):
    pass


# Amazon US root categories by the name Keepa shows, so the category ids in categories.yaml apply.
ROOT_CATEGORY_IDS = {
    "toys & games": 165793011,
    "home & kitchen": 1055398,
    "kitchen & dining": 284507,
    "beauty & personal care": 3760911,
    "health & household": 3760901,
    "grocery & gourmet food": 16310101,
    "pet supplies": 2619533011,
}

# field -> patterns tried in order against the cleaned header (lowercase, emoji and extra spaces removed)
PATTERNS: dict[str, list[str]] = {
    "asin": [r"^asin$"],
    "title": [r"^title$"],
    "brand": [r"^brand$", r"^manufacturer$"],
    "root": [r"^categories: root$", r"^root category$"],
    "imported": [r"^imported by code$"],          # the code we pasted into Product Viewer
    "upc": [r"^product codes: upc$", r"^upc$"],
    "ean": [r"^product codes: ean$", r"^ean$"],
    "gtin": [r"^product codes: gtin$", r"^gtin$"],
    "imported": [r"^imported by code$"],           # the code Product Viewer was given that found this listing
    "bb_now": [r"^buy box\b[^:]*: current$"],
    "bb_avg90": [r"^buy box\b[^:]*: 90 days avg\.?$"],
    "bb_low90": [r"^buy box\b[^:]*: (lowest|low|min) 90 days$", r"^buy box\b[^:]*: 90 days (lowest|low|min)$"],
    "bb_high90": [r"^buy box\b[^:]*: (highest|high|max) 90 days$", r"^buy box\b[^:]*: 90 days (highest|high|max)$"],
    "bb_sd90": [r"^buy box\b[^:]*: standard deviation 90 days$"],
    "new_now": [r"^new: current$"],
    "new_avg90": [r"^new: 90 days avg\.?$"],
    "new_low90": [r"^new: (lowest|low|min) 90 days$", r"^new: 90 days (lowest|low|min)$"],
    "new_high90": [r"^new: (highest|high|max) 90 days$", r"^new: 90 days (highest|high|max)$"],
    "rank_now": [r"^sales rank: current$"],
    "rank_avg90": [r"^sales rank: 90 days avg\.?$"],
    "rank_drops30": [r"^sales rank: drops last 30 days$"],
    "bought": [r"^(monthly sales trends: )?bought in past month$"],
    "fba_offers": [r"^count of retrieved live offers: new, fba$", r"^new fba offer count: current$",
                   r"^new offer count fba: current$"],
    "fbm_offers": [r"^count of retrieved live offers: new, fbm$", r"^new fbm offer count: current$",
                   r"^new offer count fbm: current$"],
    "offers": [r"^new offer count: current$", r"^total offer count: current$", r"^total offer count$"],
    "amazon_oos90": [r"^amazon: 90 days oos$", r"^amazon: out of stock percentage 90 days$"],
    "length": [r"^package: length \((cm|mm|in|inch|inches)\)$"],
    "width": [r"^package: width \((cm|mm|in|inch|inches)\)$"],
    "height": [r"^package: height \((cm|mm|in|inch|inches)\)$"],
    "weight": [r"^package: weight \((g|kg|lb|lbs|oz)\)$"],
    "item_weight": [r"^item: weight \((g|kg|lb|lbs|oz)\)$"],
    "package_quantity": [r"^package: quantity$"],
    "number_of_items": [r"^number of items$"],
    "size": [r"^size$"],
    "hazmat": [r"^hazardous materials$", r"^dangerous goods$"],     # a description, e.g. "AEROSOLS, class 2.1"
    "hazmat_flag": [r"^is hazmat$", r"^hazmat$"],                 # yes / no
}
# Columns that only help: an export without them still imports. "missing" lists only the ones that matter.
OPTIONAL = {"bb_low90", "bb_high90", "new_low90", "new_high90", "gtin", "imported", "fbm_offers", "item_weight",
            "hazmat_flag", "bb_sd90", "size"}

TO_INCHES = {"cm": 1 / 2.54, "mm": 1 / 25.4, "in": 1.0, "inch": 1.0, "inches": 1.0}
TO_POUNDS = {"g": 1 / 453.592, "kg": 2.20462, "lb": 1.0, "lbs": 1.0, "oz": 1 / 16}
NO_VALUES = {"", "-", "nan", "none", "n/a", "no", "false", "0"}


@dataclass
class ParsedExport:
    products: list[MarketData]
    skipped: int = 0
    missing: list[str] = field(default_factory=list)   # fields the export has no column for


def clean_header(name: Any) -> str:
    text = str(name).lower()
    text = re.sub(r"[^a-z0-9%:,.()&/ ]+", " ", text)
    text = re.sub(r"\s*:\s*", ": ", text)
    return re.sub(r"\s+", " ", text).strip()


def find_columns(columns: list[str]) -> dict[str, str]:
    cleaned = {col: clean_header(col) for col in columns}
    found: dict[str, str] = {}
    for key, patterns in PATTERNS.items():
        for pattern in patterns:
            match = next((col for col, clean in cleaned.items() if re.search(pattern, clean)), None)
            if match is not None:
                found[key] = match
                break
    return found


def number(value: Any) -> float | None:
    """'$ 1,234.50', '25 %', '200+', '-' -> a float, or None when empty."""
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in NO_VALUES - {"0", "no", "false"}:
        return None
    text = re.sub(r"[^0-9.\-]", "", text.replace(",", ""))
    if text in ("", "-", ".", "-."):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _amazon_instock_pct(value: Any) -> float:
    """Keepa's 'Amazon: 90 days OOS' is the share of the 90 days Amazon was OUT of stock. Excel exports hold a
    fraction (0.87 = 87%), CSV exports a percentage ("87 %"). Returns how often Amazon WAS in stock, 0-100."""
    oos = number(value)
    if oos is None:
        return 0.0
    if "%" not in str(value) and 0 <= oos <= 1:
        oos *= 100.0
    return round(min(max(100.0 - oos, 0.0), 100.0), 1)


def _unit(column: str) -> str:
    match = re.search(r"\(([a-z]+)\)\s*$", clean_header(column))
    return match.group(1) if match else ""


def _codes(*cells: Any) -> list[str]:
    out: list[str] = []
    for cell in cells:
        if cell is None or (isinstance(cell, float) and pd.isna(cell)):
            continue
        for part in re.split(r"[,;|\s]+", str(cell)):
            code = normalize_code(part)
            if code and is_valid_code(code) and code not in out:
                out.append(code)
    return out


def parse_keepa_export(path: Path, cfg: Config, *, captured_at: dt.datetime) -> ParsedExport:
    table = read_table(Path(path))
    cols = find_columns([str(c) for c in table.columns])
    problems = []
    if "asin" not in cols:
        problems.append("an ASIN column")
    if not any(k in cols for k in ("bb_avg90", "bb_now", "new_avg90", "new_now")):
        problems.append("a price column (Buy Box or New, current or 90 days avg.)")
    if problems:
        raise KeepaExportError(
            "This does not look like a Keepa export: it has no " + " and no ".join(problems)
            + ". In Keepa's Product Viewer, export the table with those columns shown."
        )
    missing = [key for key in PATTERNS if key not in cols and key not in OPTIONAL]

    products: list[MarketData] = []
    skipped = 0
    for _, row in table.iterrows():
        def cell(key: str) -> Any:
            col = cols.get(key)
            if col is None:
                return None
            value = row[col]
            return None if value is None or (isinstance(value, float) and pd.isna(value)) else value

        asin = normalize_code(cell("asin"))
        if not asin or len(asin) != 10:
            skipped += 1
            continue
        market = _row_to_market(asin, cell, cols, cfg, captured_at)
        if market is None:
            skipped += 1
            continue
        products.append(market)
    return ParsedExport(products=products, skipped=skipped, missing=missing)


def _row_to_market(asin: str, cell, cols: dict[str, str], cfg: Config, captured_at: dt.datetime) -> MarketData | None:
    source = "buybox"
    today, avg90 = number(cell("bb_now")), number(cell("bb_avg90"))
    low90, high90 = number(cell("bb_low90")), number(cell("bb_high90"))
    spread = number(cell("bb_sd90"))
    if not avg90 and not today:
        source, spread = "new", None
        today, avg90 = number(cell("new_now")), number(cell("new_avg90"))
        low90, high90 = number(cell("new_low90")), number(cell("new_high90"))
    avg90 = avg90 or today          # no 90-day average in the export: today's price is the best we have
    if not avg90 or avg90 <= 0:
        return None
    if spread and spread > 0:
        # Product Viewer exports no 90-day low or high, only the standard deviation: one deviation either side
        # of the average stands in, so the pessimistic case is more than today's price.
        low90 = low90 if low90 is not None else round(max(avg90 - spread, 0.01), 2)
        high90 = high90 if high90 is not None else round(avg90 + spread, 2)
    drop = round(max((avg90 - today) / avg90 * 100.0, 0.0), 1) if today else 0.0

    amazon_pct = _amazon_instock_pct(cell("amazon_oos90"))

    offers = number(cell("offers"))
    if offers is None and "offers" in cols:
        offers = 0.0                # Keepa leaves offer counts blank when there are none
    fba, fbm = number(cell("fba_offers")), number(cell("fbm_offers"))
    if fba is None and "fba_offers" in cols and offers is not None and fbm is not None:
        # Keepa leaves the FBA count blank when there are none: then every New offer is an FBM one.
        fba = max(offers - fbm, 0)
    fba_offers = int(fba) if fba is not None else (int(offers) if offers is not None else None)

    monthly, monthly_source = None, ""
    bought, drops = number(cell("bought")), number(cell("rank_drops30"))
    if bought and bought > 0:
        monthly, monthly_source = int(bought), "Keepa 'bought in past month' (export)"
    elif drops and drops > 0:
        monthly, monthly_source = int(drops), "sales-rank drops in 30 days (a floor)"
    elif drops == 0 and "rank_drops30" in cols:
        monthly, monthly_source = 0, "no sales-rank drops in 30 days and no 'bought in past month'"
    rank, rank_avg = number(cell("rank_now")), number(cell("rank_avg90"))

    dims: dict[str, float] = dict(FALLBACK_DIMS)
    sizes = {k: number(cell(k)) for k in ("length", "width", "height", "weight")}
    weight_col = cols.get("weight")
    if not (sizes["weight"] and sizes["weight"] > 0) and number(cell("item_weight")):
        sizes["weight"], weight_col = number(cell("item_weight")), cols["item_weight"]   # item weight: a little light
    estimated = not all(v and v > 0 for v in sizes.values())
    if not estimated:
        dims = {
            f"{k}_in": round(sizes[k] * TO_INCHES.get(_unit(cols[k]), 1.0), 2) for k in ("length", "width", "height")
        }
        dims["weight_lb"] = round(sizes["weight"] * TO_POUNDS.get(_unit(weight_col or ""), 1.0), 3)

    hazmat_value = str(cell("hazmat") or "").strip()
    flagged = str(cell("hazmat_flag") or "").strip().lower() in {"yes", "true", "1"}
    is_hazmat = (bool(hazmat_value) and hazmat_value.lower() not in NO_VALUES) or flagged
    hazmat_value = hazmat_value if hazmat_value.lower() not in NO_VALUES else ("Keepa: Is HazMat = yes" if flagged else "")

    title = str(cell("title") or "")
    root_name = str(cell("root") or "").strip()
    root_id = ROOT_CATEGORY_IDS.get(root_name.lower())
    items, pkg = number(cell("number_of_items")), number(cell("package_quantity"))
    stated = re.search(r"\(pack of (\d+)\)", str(cell("size") or ""), re.IGNORECASE)
    return MarketData(
        asin=asin,
        title=title,
        brand=str(cell("brand") or ""),
        upcs=_codes(cell("imported"), cell("upc"), cell("ean"), cell("gtin")),
        root_category_id=root_id,
        root_category_name=root_name,
        category_key=detect_category(root_id, title, cfg, root_name),
        price_today=today,
        price_avg90=avg90,
        price_low90=low90,
        price_high90=high90,
        price_source=source,
        price_drop_pct_90=drop,
        amazon_instock_pct_90=amazon_pct,
        fba_offers=fba_offers,
        total_offers=int(offers) if offers is not None else fba_offers,
        monthly_sold=monthly,
        monthly_sold_source=monthly_source,
        sales_rank=int(rank) if rank else None,
        sales_rank_avg90=int(rank_avg) if rank_avg else None,
        dims_estimated=estimated,
        number_of_items=int(items) if items and items > 0 else None,
        package_quantity=int(pkg) if pkg and pkg > 0 else None,
        listing_pack_qty=int(stated.group(1)) if stated and int(stated.group(1)) > 0 else None,
        is_hazmat=is_hazmat,
        hazmat_type=hazmat_value if is_hazmat else None,
        hazmat_checked="hazmat" in cols or "hazmat_flag" in cols,
        last_update=captured_at,
        from_upload=True,
        **dims,
    )
