"""Normalised market snapshot of one Amazon listing, built from a raw Keepa product object."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from pydantic import BaseModel

from . import keepa_decode as K
from .config import Config

MM_PER_IN = 25.4
GRAMS_PER_LB = 453.592

# Used only when the catalog has no package dimensions. Deliberately on the heavy side.
FALLBACK_DIMS = {"length_in": 10.0, "width_in": 8.0, "height_in": 4.0, "weight_lb": 1.5}


class MarketData(BaseModel):
    asin: str
    title: str = ""
    brand: str = ""
    upcs: list[str] = []
    root_category_id: int | None = None
    root_category_name: str = ""
    category_key: str = "other"

    price_today: float | None = None
    price_avg90: float | None = None
    price_low90: float | None = None
    price_high90: float | None = None
    price_source: str = "buybox"        # buybox | new
    price_drop_pct_90: float = 0.0      # how far today's price sits below the 90-day average

    amazon_instock_pct_90: float = 0.0
    fba_offers: int | None = None
    total_offers: int | None = None
    monthly_sold: int | None = None
    monthly_sold_source: str = ""
    sales_rank: int | None = None
    sales_rank_avg90: int | None = None

    length_in: float = FALLBACK_DIMS["length_in"]
    width_in: float = FALLBACK_DIMS["width_in"]
    height_in: float = FALLBACK_DIMS["height_in"]
    weight_lb: float = FALLBACK_DIMS["weight_lb"]
    dims_estimated: bool = False

    number_of_items: int | None = None
    package_quantity: int | None = None
    listing_pack_qty: int | None = None      # Amazon's size field, "2 Ounce (Pack of 6)" -> 6
    is_hazmat: bool = False
    hazmat_type: str | None = None
    hazmat_checked: bool = True         # False when the data had no hazmat field (some Keepa exports)
    last_update: dt.datetime | None = None
    from_upload: bool = False           # from a Keepa Pro export uploaded by hand, not the API
    is_sample: bool = False


def is_asin(code: str) -> bool:
    return bool(re.fullmatch(r"[A-Z0-9]{10}", code.strip().upper())) and not code.strip().isdigit()


def normalize_code(code: Any) -> str:
    """Clean a UPC/EAN/ASIN cell: strips spaces, dashes and the '.0' Excel adds; keeps leading zeros."""
    if code is None:
        return ""
    text = str(code).strip()
    if not text or text.lower() == "nan":
        return ""
    if re.fullmatch(r"\d+\.0", text):
        text = text[:-2]
    if re.fullmatch(r"[\d.]+e\+?\d+", text.lower()):  # scientific notation from a spreadsheet
        try:
            text = str(int(float(text)))
        except ValueError:
            return ""
    text = re.sub(r"[\s\-]", "", text).upper()
    if text.isdigit() and len(text) == 11:  # leading zero lost by a spreadsheet
        text = "0" + text
    return text


def is_valid_code(code: str) -> bool:
    return is_asin(code) or (code.isdigit() and len(code) in (8, 12, 13, 14))


def detect_category(root_category_id: int | None, title: str, cfg: Config, root_name: str = "") -> str:
    """Map an Amazon root category (and the title, for household vs personal care) to one of our categories."""
    text = f" {title.lower()} "

    def keyword_hit(key: str) -> bool:
        return any(re.search(rf"\b{re.escape(word)}s?\b", text) for word in cfg.categories[key].get("keywords", []))

    matched = None
    root = root_name.strip().lower()
    for key, cat in cfg.categories.items():
        if root_category_id is not None and root_category_id in (cat.get("keepa_root_categories") or []):
            matched = key
            break
        # a Keepa Product Viewer export gives the root category by name, not by id
        if root_category_id is None and root and root in [n.lower() for n in (cat.get("keepa_root_names") or [])]:
            matched = key
            break
    # Amazon files cleaning products under Health & Household, so the title decides.
    if matched in (None, "health_beauty") and "household" in cfg.categories and keyword_hit("household"):
        return "household"
    if matched:
        return matched
    name = root_name.lower()
    for key, cat in cfg.categories.items():
        if name and name in str(cat.get("amazon_category", "")).lower():
            return key
    for key in cfg.categories:
        if key != "other" and keyword_hit(key):
            return key
    return "other"


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def from_keepa(product: dict[str, Any], cfg: Config, *, now: dt.datetime | None = None) -> MarketData:
    """Build a MarketData from a raw Keepa product. Prefers the `stats` object, falls back to `csv` history."""
    now = now or dt.datetime.now(dt.timezone.utc)
    stats = product.get("stats") or {}
    csv = product.get("csv") or []

    def history(index: int, *, price: bool = True) -> K.History:
        raw = csv[index] if index < len(csv) else None
        return K.decode_history(raw, triple=index in K.TRIPLE_TYPES, is_price=price)

    buybox, new = history(K.CSV_BUY_BOX_SHIPPING), history(K.CSV_NEW)

    # --- prices: Buy Box first, lowest new offer as a fallback
    source = "buybox"
    today = None
    bb_price = stats.get("buyBoxPrice")
    if isinstance(bb_price, (int, float)) and bb_price > 0:
        shipping = stats.get("buyBoxShipping") or 0
        today = round((bb_price + max(shipping, 0)) / 100.0, 2)
    today = today or K.stat_price(stats, "current", K.CSV_BUY_BOX_SHIPPING) or K.latest_value(buybox)
    avg90 = K.stat_price(stats, "avg90", K.CSV_BUY_BOX_SHIPPING) or K.weighted_average(buybox, 90, now)
    low90 = K.stat_price(stats, "minInInterval", K.CSV_BUY_BOX_SHIPPING) or K.window_min(buybox, 90, now)
    high90 = K.stat_price(stats, "maxInInterval", K.CSV_BUY_BOX_SHIPPING) or K.window_max(buybox, 90, now)
    if avg90 is None:
        source = "new"
        today = today or K.stat_price(stats, "current", K.CSV_NEW) or K.latest_value(new)
        avg90 = K.stat_price(stats, "avg90", K.CSV_NEW) or K.weighted_average(new, 90, now)
        low90 = K.stat_price(stats, "minInInterval", K.CSV_NEW) or K.window_min(new, 90, now)
        high90 = K.stat_price(stats, "maxInInterval", K.CSV_NEW) or K.window_max(new, 90, now)

    drop = 0.0
    if avg90 and today and avg90 > 0:
        drop = round(max((avg90 - today) / avg90 * 100.0, 0.0), 1)

    # --- Amazon's own presence on the listing
    oos = stats.get("outOfStockPercentage90")
    if isinstance(oos, list) and len(oos) > K.CSV_AMAZON and oos[K.CSV_AMAZON] is not None and oos[K.CSV_AMAZON] >= 0:
        amazon_pct = round(100.0 - float(oos[K.CSV_AMAZON]), 1)
    else:
        amazon_pct = K.in_stock_pct(history(K.CSV_AMAZON), 90, now)

    # --- competition
    fba = stats.get("offerCountFBA")
    total = stats.get("totalOfferCount")
    count_new = K.stat_number(stats, "current", K.CSV_COUNT_NEW)
    if count_new is None:
        count_new = K.latest_value(history(K.CSV_COUNT_NEW, price=False))
    fba_offers = int(fba) if isinstance(fba, (int, float)) and fba >= 0 else (int(count_new) if count_new is not None else None)
    total_offers = int(total) if isinstance(total, (int, float)) and total >= 0 else (int(count_new) if count_new is not None else None)

    # --- velocity
    monthly, monthly_source = None, ""
    if _positive(product.get("monthlySold")):
        monthly, monthly_source = int(product["monthlySold"]), "Keepa 'bought in past month'"
    elif _positive(stats.get("salesRankDrops30")):
        monthly, monthly_source = int(stats["salesRankDrops30"]), "sales-rank drops in 30 days (a floor)"
    rank = K.stat_number(stats, "current", K.CSV_SALES_RANK)
    rank_avg = K.stat_number(stats, "avg90", K.CSV_SALES_RANK)

    # --- package
    length = _positive(product.get("packageLength"))
    width = _positive(product.get("packageWidth"))
    height = _positive(product.get("packageHeight"))
    weight = _positive(product.get("packageWeight")) or _positive(product.get("itemWeight"))
    dims: dict[str, float] = dict(FALLBACK_DIMS)
    estimated = not all((length, width, height, weight))
    if not estimated:
        dims = {
            "length_in": round(length / MM_PER_IN, 2),
            "width_in": round(width / MM_PER_IN, 2),
            "height_in": round(height / MM_PER_IN, 2),
            "weight_lb": round(weight / GRAMS_PER_LB, 3),
        }

    hazmat_type = product.get("hazardousMaterialType")
    hazmat_list = product.get("hazardousMaterials")
    is_hazmat = bool(hazmat_list) or (hazmat_type not in (None, 0, "", "None"))

    tree = product.get("categoryTree") or []
    root_id = product.get("rootCategory")
    root_name = tree[0].get("name", "") if tree and isinstance(tree[0], dict) else ""
    title = product.get("title") or ""
    last = product.get("lastUpdate")

    return MarketData(
        asin=product.get("asin") or "",
        title=title,
        brand=product.get("brand") or product.get("manufacturer") or "",
        upcs=[str(c) for c in (product.get("upcList") or []) + (product.get("eanList") or [])],
        root_category_id=root_id if isinstance(root_id, int) and root_id > 0 else None,
        root_category_name=root_name,
        category_key=detect_category(root_id if isinstance(root_id, int) else None, title, cfg, root_name),
        price_today=today,
        price_avg90=avg90,
        price_low90=low90,
        price_high90=high90,
        price_source=source,
        price_drop_pct_90=drop,
        amazon_instock_pct_90=amazon_pct,
        fba_offers=fba_offers,
        total_offers=total_offers,
        monthly_sold=monthly,
        monthly_sold_source=monthly_source,
        sales_rank=int(rank) if rank else None,
        sales_rank_avg90=int(rank_avg) if rank_avg else None,
        dims_estimated=estimated,
        number_of_items=int(product["numberOfItems"]) if _positive(product.get("numberOfItems")) else None,
        package_quantity=int(product["packageQuantity"]) if _positive(product.get("packageQuantity")) else None,
        is_hazmat=is_hazmat,
        hazmat_type=str(hazmat_type) if is_hazmat and hazmat_type else None,
        last_update=K.keepa_minutes_to_datetime(last) if isinstance(last, int) and last > 0 else None,
        is_sample=bool(product.get("isSample")),
        **dims,
    )
