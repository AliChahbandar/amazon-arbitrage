"""Distributor price-list importer and watchlist."""
import pytest
from sqlalchemy import select

from arb.db import get_or_create_supplier
from arb.models import PriceList, SupplierItem
from arb.sources import mock_data
from arb.sources.distributor import (
    ColumnMapping, guess_mapping, import_price_list, list_mappings, load_mapping, parse_money, parse_price_list, save_mapping,
)
from arb.sources.watchlist import import_watchlist, read_watchlist


@pytest.fixture()
def samples(tmp_path):
    mock_data.write_sample_files(tmp_path)
    return tmp_path


def test_parse_money():
    assert parse_money("$1,234.50") == 1234.50
    assert parse_money(" 12.00 ") == 12.0
    assert parse_money("") is None and parse_money("CALL") is None and parse_money("0") is None and parse_money(None) is None


def test_csv_with_case_pricing_and_bad_rows(samples, session_dirs):
    result = parse_price_list(samples / "northeast_hba_pricelist.csv", load_mapping("sample_northeast_hba"))
    assert result.total_rows == 32 and len(result.items) == 30
    # the two bad rows are reported with their spreadsheet row number and a reason, and nothing else is lost
    assert sorted(e.reason.split(" (")[0] for e in result.errors) == ["missing or invalid UPC/ASIN", "missing or zero cost"]
    assert all(e.row > 1 for e in result.errors)
    first = result.items[0]
    assert first.code == mock_data.make_upc(1) and len(first.code) == 12 and first.code.startswith("0")   # leading zero kept
    assert first.case_pack == 12 and first.case_cost == pytest.approx(37.80)
    assert first.each_cost == pytest.approx(3.15)                  # $37.80 case / 12
    assert first.moq_units == 12                                   # MOQ of 1 case = 12 units


def test_xlsx_with_unit_pricing_and_moq_in_units(samples, session_dirs):
    result = parse_price_list(samples / "great_lakes_toys_pricelist.xlsx", load_mapping("sample_great_lakes_toys"))
    assert len(result.items) == 18 and not result.errors
    lego = next(i for i in result.items if i.brand == "LEGO")
    assert (lego.each_cost, lego.case_pack, lego.moq_units, lego.case_cost) == (21.40, 4, 4, None)
    assert len(lego.code) == 12


def test_csv_with_dollar_signs(samples, session_dirs):
    result = parse_price_list(samples / "pacific_home_pricelist.csv", load_mapping("sample_pacific_home"))
    assert len(result.items) == 17 and not result.errors
    laundress = next(i for i in result.items if i.brand == "The Laundress")
    assert laundress.case_cost == pytest.approx(103.50) and laundress.each_cost == pytest.approx(17.25)


def test_mapping_is_guessed_from_headers(samples):
    guessed = guess_mapping(["Barcode", "Item Description", "Vendor", "Case Qty", "Case $", "Min Cases"])
    assert guessed.columns["upc"] == "Barcode" and guessed.columns["title"] == "Item Description"
    assert guessed.columns["case_pack"] == "Case Qty" and guessed.columns["case_cost"] == "Case $"
    assert guessed.columns["moq"] == "Min Cases" and guessed.moq_unit == "cases"
    result = parse_price_list(samples / "heartland_grocery_pet_pricelist.csv", None)
    assert len(result.items) == 18
    unit_priced = guess_mapping(["UPC", "Product Name", "Unit Price", "Min Order Qty"])
    assert unit_priced.columns["unit_cost"] == "Unit Price" and unit_priced.moq_unit == "units"


def test_wrong_mapping_gives_a_clear_error(samples, session_dirs):
    with pytest.raises(ValueError, match="not found"):
        parse_price_list(samples / "pacific_home_pricelist.csv", load_mapping("sample_northeast_hba"))
    with pytest.raises(ValueError, match="UPC or ASIN"):
        parse_price_list(samples / "pacific_home_pricelist.csv", ColumnMapping(columns={"title": "item", "case_cost": "case_price"}))
    with pytest.raises(ValueError, match="Unsupported"):
        (samples / "list.pdf").write_text("x")
        parse_price_list(samples / "list.pdf", None)


def test_mappings_are_saved_one_per_supplier(session_dirs):
    assert {"sample_northeast_hba", "sample_great_lakes_toys", "sample_pacific_home"} <= set(list_mappings())
    assert "_template" not in list_mappings()
    path = save_mapping("Acme Wholesale Co.", ColumnMapping(supplier="Acme", columns={"upc": "UPC", "unit_cost": "Price"}, moq_unit="units"))
    assert path.name == "acme_wholesale_co.yaml"
    assert load_mapping("acme_wholesale_co").columns["unit_cost"] == "Price"
    path.unlink()


def test_import_replaces_previous_items_and_records_the_file(samples, db_session, session_dirs):
    supplier = get_or_create_supplier(db_session, "Northeast HBA Wholesale (SAMPLE)", is_sample=True)
    path = samples / "northeast_hba_pricelist.csv"
    mapping = load_mapping("sample_northeast_hba")
    record, result = import_price_list(db_session, supplier, path, mapping, username="ali", keep_copy=False)
    assert (record.rows_total, record.rows_imported, record.rows_skipped, record.uploaded_by) == (32, 30, 2, "ali")
    assert len(record.errors) == 2
    import_price_list(db_session, supplier, path, mapping, username="partner", keep_copy=False)    # a newer list
    db_session.flush()
    assert len(db_session.scalars(select(SupplierItem).where(SupplierItem.supplier_id == supplier.id)).all()) == 30
    assert len(db_session.scalars(select(PriceList)).all()) == 2
    db_session.refresh(supplier)
    assert sorted(n.username for n in supplier.notes_log if n.kind == "pricelist") == ["ali", "partner"]   # who imported what


def test_watchlist(samples, db_session):
    items, errors = read_watchlist(samples / "watchlist.csv")
    assert len(items) == 4 and not errors                 # B0NOTREAL1 is a well-formed ASIN; the run reports it as not found
    (samples / "bad.csv").write_text("code,cost,notes\n123,4.00,too short\nB0SMPL0001,,no cost\nB0SMPL0002,5.5,ok\n")
    items, errors = read_watchlist(samples / "bad.csv")
    assert [i["code"] for i in items] == ["B0SMPL0002"] and [e.row for e in errors] == [2, 3]
    count, _ = import_watchlist(db_session, samples / "watchlist.csv")
    db_session.flush()
    assert count == 4 and len(db_session.scalars(select(SupplierItem).where(SupplierItem.source == "watchlist")).all()) == 4


def test_price_per_item_mapping_ignores_pack_words_in_names(tmp_path):
    """Qogita prices one barcode. "Pack of 24" in its product name is the carton, not what the price buys."""
    path = tmp_path / "qogita.csv"
    path.write_text("GTIN,Name,Price,Unit\n"
                    "0073010280120,Tampax Cardboard Tampons Regular - Pack of 24,4.15,5\n"
                    "0695645066018,Mr. Pumice PUMI Bar Medium Grit - 24 Pack,1.06,24\n", encoding="utf-8")
    columns = {"upc": "GTIN", "title": "Name", "unit_cost": "Price", "moq": "Unit"}
    per_item = parse_price_list(path, ColumnMapping(columns=columns, moq_unit="units", price_is_per_item=True))
    assert [i.pack_qty for i in per_item.items] == [1, 1]
    plain = parse_price_list(path, ColumnMapping(columns=columns, moq_unit="units"))
    assert [i.pack_qty for i in plain.items] == [None, None]


def test_the_qogita_mapping_prices_one_item():
    assert load_mapping("qogita").price_is_per_item is True


def test_stock_at_the_price_is_read_when_mapped(tmp_path):
    path = tmp_path / "qogita.csv"
    path.write_text("GTIN,Name,Price,Unit,Stock\n0309978695516,Revlon ColorSilk 51 Light Brown,0.61,9,9\n"
                    "0073010280120,Tampax Cardboard,4.15,5,\n", encoding="utf-8")
    columns = {"upc": "GTIN", "title": "Name", "unit_cost": "Price", "moq": "Unit", "stock": "Stock"}
    items = parse_price_list(path, ColumnMapping(columns=columns, moq_unit="units")).items
    assert [i.stock_units for i in items] == [9, None]
    assert load_mapping("qogita").column("stock") == "Lowest Priced Offer Inventory"


def test_stock_is_stored_with_the_item(tmp_path, db_session):
    path = tmp_path / "stock.csv"
    path.write_text("UPC,Name,Price,Stock\n0309978695516,Revlon ColorSilk,0.61,9\n", encoding="utf-8")
    supplier = get_or_create_supplier(db_session, "Stock Test")
    columns = {"upc": "UPC", "title": "Name", "unit_cost": "Price", "stock": "Stock"}
    import_price_list(db_session, supplier, path, ColumnMapping(columns=columns, moq_unit="units"), keep_copy=False)
    item = db_session.scalars(select(SupplierItem).where(SupplierItem.supplier_id == supplier.id)).one()
    assert item.stock_units == 9
