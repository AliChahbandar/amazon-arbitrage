"""Distributor price-list importer for CSV and XLSX files.

Each supplier has one saved column mapping in `config/mappings/<name>.yaml`. A bad row is recorded and
skipped; it never stops the import.
"""
from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Any

import pandas as pd
import yaml
from pydantic import BaseModel
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..market import is_valid_code, normalize_code
from ..models import PriceList, Supplier, SupplierItem, SupplierNote
from ..packsize import each_cost
from ..paths import mappings_dir, uploads_dir

log = logging.getLogger("arb.importer")

FIELDS = ["upc", "asin", "title", "brand", "case_pack", "case_cost", "unit_cost", "moq", "pack_qty", "stock"]

# Header words used to guess a mapping when none is saved yet.
SYNONYMS: dict[str, list[str]] = {
    "upc": ["upc", "upc code", "upc_code", "item upc", "barcode", "ean", "gtin", "upc/ean", "unit upc"],
    "asin": ["asin"],
    "title": ["description", "item description", "product name", "title", "item", "product", "name", "item name"],
    "brand": ["brand", "brand name", "brand_name", "mfr", "manufacturer", "vendor"],
    "case_pack": ["case pack", "case qty", "pack", "units/case", "units per case", "case size", "casepack", "inner pack", "qty per case"],
    "case_cost": ["case cost", "case price", "case_price", "case $", "cost per case", "case"],
    "unit_cost": ["unit cost", "unit price", "each", "cost", "price", "wholesale", "wholesale price", "net price", "your cost", "each cost"],
    "moq": ["moq", "min order qty", "min cases", "min_cases", "minimum", "minimum order", "min qty", "min order"],
    "pack_qty": ["retail pack", "sell unit qty", "inner qty"],
    "stock": ["stock", "in stock", "inventory", "qty available", "quantity available", "available qty", "on hand"],
}


class ColumnMapping(BaseModel):
    supplier: str = ""
    sheet: str | int | None = None
    header_row: int = 0
    columns: dict[str, str | None] = {}
    moq_unit: str = "cases"          # cases | units
    # The price buys one retail item (one barcode), whatever pack words the product name has. Marketplaces like
    # Qogita name products "... - Pack of 24" for the carton while pricing a single item.
    price_is_per_item: bool = False
    notes: str = ""

    def column(self, field: str) -> str | None:
        return self.columns.get(field) or None


class ParsedItem(BaseModel):
    row: int
    code: str
    title: str = ""
    brand: str = ""
    case_pack: int = 1
    case_cost: float | None = None
    each_cost: float
    pack_qty: int | None = None
    moq_units: int = 1
    stock_units: int | None = None


class RowError(BaseModel):
    row: int
    reason: str
    raw: str = ""


class ImportResult(BaseModel):
    items: list[ParsedItem] = []
    errors: list[RowError] = []
    total_rows: int = 0
    mapping: ColumnMapping = ColumnMapping()


def list_mappings() -> list[str]:
    return sorted(p.stem for p in mappings_dir().glob("*.yaml") if not p.stem.startswith("_"))


def load_mapping(name_or_path: str | Path) -> ColumnMapping:
    path = Path(name_or_path)
    if not path.exists():
        path = mappings_dir() / f"{name_or_path}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"No column mapping named '{name_or_path}' in {mappings_dir()}")
    return ColumnMapping.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def save_mapping(name: str, mapping: ColumnMapping) -> Path:
    mappings_dir().mkdir(parents=True, exist_ok=True)
    path = mappings_dir() / f"{re.sub(r'[^a-z0-9_]+', '_', name.lower()).strip('_')}.yaml"
    path.write_text(yaml.safe_dump(mapping.model_dump(), sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def guess_mapping(columns: list[str], supplier: str = "") -> ColumnMapping:
    """Match file headers to our fields by name."""
    cleaned = {re.sub(r"\s+", " ", str(c).strip().lower()): str(c) for c in columns}
    chosen: dict[str, str | None] = {}
    used: set[str] = set()
    for field in FIELDS:
        chosen[field] = None
        for synonym in SYNONYMS[field]:
            if synonym in cleaned and cleaned[synonym] not in used:
                chosen[field] = cleaned[synonym]
                used.add(cleaned[synonym])
                break
    moq_col = (chosen.get("moq") or "").lower()
    moq_unit = "units" if chosen.get("unit_cost") and not chosen.get("case_cost") else "cases"
    if "case" in moq_col:
        moq_unit = "cases"
    return ColumnMapping(supplier=supplier, columns=chosen, moq_unit=moq_unit, notes="Guessed from the file headers. Check it.")


def read_table(path: Path, mapping: ColumnMapping | None = None) -> pd.DataFrame:
    """Read a CSV or Excel file with every cell as text (so UPCs keep their leading zeros)."""
    header = mapping.header_row if mapping else 0
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm", ".xls"):
        sheet = mapping.sheet if mapping and mapping.sheet is not None else 0
        return pd.read_excel(path, sheet_name=sheet, header=header, dtype=str)
    if suffix in (".csv", ".txt", ".tsv"):
        sep = "\t" if suffix == ".tsv" else None
        try:
            return pd.read_csv(path, header=header, dtype=str, sep=sep, engine="python", encoding="utf-8-sig")
        except UnicodeDecodeError:
            return pd.read_csv(path, header=header, dtype=str, sep=sep, engine="python", encoding="latin-1")
    raise ValueError(f"Unsupported file type: {suffix} (use .csv or .xlsx)")


def parse_money(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "n/a", "-", "call"}:
        return None
    text = re.sub(r"[^\d.\-]", "", text.replace(",", ""))
    try:
        number = float(text)
    except ValueError:
        return None
    return number if number > 0 else None


def parse_int(value: Any) -> int | None:
    number = parse_money(value)
    return int(round(number)) if number is not None else None


def parse_price_list(path: Path, mapping: ColumnMapping | None = None) -> ImportResult:
    """Read and validate a price list. Returns the good rows and a list of skipped rows with reasons."""
    frame = read_table(path, mapping)
    frame.columns = [str(c).strip() for c in frame.columns]
    if mapping is None or not any(mapping.columns.values()):
        mapping = guess_mapping(list(frame.columns), supplier=mapping.supplier if mapping else "")
    result = ImportResult(total_rows=len(frame), mapping=mapping)

    missing = [f"{field} -> '{col}'" for field, col in mapping.columns.items() if col and col not in frame.columns]
    if missing:
        raise ValueError(f"Mapped columns not found in {path.name}: {', '.join(missing)}. File has: {list(frame.columns)}")
    code_col = mapping.column("upc") or mapping.column("asin")
    if not code_col:
        raise ValueError("The mapping needs a UPC or ASIN column")
    if not (mapping.column("case_cost") or mapping.column("unit_cost")):
        raise ValueError("The mapping needs a case cost or unit cost column")

    first_data_row = mapping.header_row + 2  # spreadsheet row number of the first data line
    for offset, (_, row) in enumerate(frame.iterrows()):
        number = first_data_row + offset
        try:
            def cell(field: str) -> Any:
                col = mapping.column(field)
                return row[col] if col else None

            if row.isna().all():
                continue
            code = normalize_code(cell("upc")) or normalize_code(cell("asin"))
            if not code or not is_valid_code(code):
                raise ValueError(f"missing or invalid UPC/ASIN ({cell('upc')!r})")
            case_pack = parse_int(cell("case_pack")) or 1
            case_cost = parse_money(cell("case_cost"))
            unit = each_cost(case_cost, case_pack, parse_money(cell("unit_cost")))
            if unit is None:
                raise ValueError("missing or zero cost")
            moq = parse_int(cell("moq")) or 1
            moq_units = moq * case_pack if mapping.moq_unit == "cases" else moq
            title = cell("title")
            brand = cell("brand")
            result.items.append(
                ParsedItem(
                    row=number,
                    code=code,
                    title="" if title is None or str(title) == "nan" else str(title).strip()[:400],
                    brand="" if brand is None or str(brand) == "nan" else str(brand).strip()[:120],
                    case_pack=case_pack,
                    case_cost=case_cost,
                    each_cost=round(unit, 4),
                    pack_qty=parse_int(cell("pack_qty")) or (1 if mapping.price_is_per_item else None),
                    moq_units=max(moq_units, 1),
                    stock_units=parse_int(cell("stock")),
                )
            )
        except Exception as exc:  # one bad row never stops the import
            result.errors.append(RowError(row=number, reason=str(exc), raw=" | ".join(str(v) for v in row.tolist())[:200]))
    return result


def import_price_list(
    session: Session,
    supplier: Supplier,
    path: Path,
    mapping: ColumnMapping | None = None,
    *,
    username: str = "cli",
    mapping_name: str = "",
    keep_copy: bool = True,
) -> tuple[PriceList, ImportResult]:
    """Parse a price list and replace the supplier's items with it."""
    result = parse_price_list(path, mapping)
    stored = ""
    if keep_copy:
        target_dir = uploads_dir() / supplier.slug
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / path.name
        if path.resolve() != target.resolve():
            shutil.copy2(path, target)
        stored = str(target)
    record = PriceList(
        supplier_id=supplier.id, filename=path.name, stored_path=stored, mapping_name=mapping_name,
        uploaded_by=username, rows_total=result.total_rows, rows_imported=len(result.items),
        rows_skipped=len(result.errors), errors=[e.model_dump() for e in result.errors][:200],
    )
    session.add(record)
    session.flush()
    session.execute(delete(SupplierItem).where(SupplierItem.supplier_id == supplier.id, SupplierItem.source == "pricelist"))
    for item in result.items:
        session.add(
            SupplierItem(
                supplier_id=supplier.id, price_list_id=record.id, source="pricelist", code=item.code,
                title=item.title, brand=item.brand, case_pack=item.case_pack, case_cost=item.case_cost,
                each_cost=item.each_cost, pack_qty=item.pack_qty, moq_units=item.moq_units,
                stock_units=item.stock_units,
            )
        )
    session.add(
        SupplierNote(
            supplier_id=supplier.id, username=username, kind="pricelist",
            body=f"Imported price list {path.name}: {len(result.items)} items, {len(result.errors)} rows skipped.",
        )
    )
    log.info("Imported %s: %s items, %s skipped", path.name, len(result.items), len(result.errors))
    return record, result
