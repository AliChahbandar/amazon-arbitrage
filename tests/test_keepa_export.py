"""Keepa Pro Product Viewer exports as market data. The file layout follows a real export of 2026-12-23;
the numbers below are made up for the test."""
import datetime as dt

import pytest
from openpyxl import Workbook

from arb.sources.keepa_export import COLUMNS, ExportFormatError, KeepaExportSource, canonical_code, read_export

HEADER = ["Locale", "Image"] + list(COLUMNS.values()) + ["Package: Dimension (cm³)", "Referral Fee %"]


def listing(**values):
    row = {h: None for h in HEADER}
    row.update({"Locale": "com", "Categories: Root": "Beauty & Personal Care", "Is HazMat": "no"})
    for key, value in values.items():
        row[COLUMNS.get(key, key)] = value
    return row


SINGLE = listing(
    asin="B0TESTSNGL", title="Test Brand Repair Shampoo 10 fl oz", brand="Test Brand", imported_by="0012345678905",
    upc="012345678905", ean="0012345678905", buybox_now=24.0, buybox_avg90=25.0, amazon_oos90=0.25,
    offers_new=3, offers_fba=None, offers_fbm=3, offers_total=4, bought_past_month=None, rank_drops30=12,
    rank_now=20000, rank_avg90=22000, pkg_length_cm=25.4, pkg_width_cm=12.7, pkg_height_cm=5.08,
    pkg_weight_g=453.592, number_of_items=1, package_quantity=1, last_update=dt.datetime(2026, 12, 23, 15, 36),
)
THREE_PACK = listing(
    asin="B0TEST3PCK", title="Test Brand Repair Shampoo 10 fl oz (Pack of 3)", brand="Test Brand",
    imported_by="0012345678905", upc="012345678905", buybox_now=40.0, buybox_avg90=41.0, amazon_oos90=1,
    offers_new=2, offers_fba=2, offers_fbm=None, offers_total=2, bought_past_month=100,
    pkg_length_cm=26, pkg_width_cm=20, pkg_height_cm=8, pkg_weight_g=1500, number_of_items=3, package_quantity=3,
    hazardous_materials="Proper Shipping Name: AEROSOLS; United Nations Regulatory Id: UN1950; "
                        "Transportation Regulatory Class: 2.1;",
)
NO_DIMS = listing(asin="B0TESTNODM", title="Other Hair Oil", brand="Other", imported_by="0098765432109",
                  new_now=9.5, new_avg90=10.0, offers_new=1, offers_fbm=1, root="Health & Household")


def write_export(path, rows, header=HEADER):
    wb = Workbook()
    ws = wb.active
    ws.title = "2026-12-23"
    ws.append(header)
    for row in rows:
        ws.append([row.get(h) for h in header])
    ws.append(["Exported on 2026-12-23 21:50 (UTC) by Keepa.com"])  # the footer Keepa adds
    wb.save(path)
    return path


@pytest.fixture()
def export(tmp_path):
    return write_export(tmp_path / "KeepaExport-test.xlsx", [SINGLE, THREE_PACK, NO_DIMS])


def test_reads_rows_and_skips_the_footer(export):
    rows = read_export(export)
    assert [r["ASIN"] for r in rows] == ["B0TESTSNGL", "B0TEST3PCK", "B0TESTNODM"]


def test_missing_required_columns_is_refused(tmp_path):
    path = write_export(tmp_path / "bad.xlsx", [SINGLE], header=["Locale", "ASIN", "Title"])
    with pytest.raises(ExportFormatError, match="Imported by Code"):
        read_export(path)
    with pytest.raises(ExportFormatError, match="Excel"):
        read_export(tmp_path / "export.csv")


def test_row_conversion(export, cfg):
    source = KeepaExportSource([export], cfg)
    assert source.errors == [] and source.listings == 3
    by_asin = {m.asin: m for m in source.lookup(["0012345678905"])["0012345678905"]}
    single, pack = by_asin["B0TESTSNGL"], by_asin["B0TEST3PCK"]

    assert single.price_today == 24.0 and single.price_avg90 == 25.0 and single.price_source == "buybox"
    assert single.price_low90 is None                      # the export has no 90-day low
    assert single.fba_offers == 0 and single.total_offers == 4   # an empty FBA count means none
    assert single.amazon_instock_pct_90 == 75.0            # "Amazon: 90 days OOS" is a fraction
    assert single.monthly_sold == 12 and "floor" in single.monthly_sold_source
    assert (single.length_in, single.width_in, single.height_in, single.weight_lb) == (10.0, 5.0, 2.0, 1.0)
    assert not single.dims_estimated and not single.is_hazmat
    assert single.category_key == "health_beauty"          # root category matched by name

    assert pack.monthly_sold == 100 and "bought in past month" in pack.monthly_sold_source
    assert pack.amazon_instock_pct_90 == 0.0 and pack.fba_offers == 2
    assert pack.is_hazmat and pack.hazmat_type == "AEROSOLS, class 2.1"   # listed materials count, even with "Is HazMat: no"
    assert pack.number_of_items == 3 and pack.package_quantity == 3

    quiet = KeepaExportSource([write_export(export.parent / "quiet.xlsx", [{**SINGLE, "Sales Rank: Drops last 30 days": 0}])], cfg)
    still = quiet.lookup(["0012345678905"])["0012345678905"][0]
    assert still.monthly_sold == 0 and "no sales-rank drops" in still.monthly_sold_source   # evidence of no sales

    other = source.lookup(["0098765432109"])["0098765432109"][0]
    assert other.price_source == "new" and other.price_avg90 == 10.0
    assert other.dims_estimated                             # no package size in the file
    assert other.monthly_sold is None                        # no sales columns at all: unknown, not zero
    assert other.category_key == "health_beauty"


def test_upc12_and_ean13_find_the_same_listing(export, cfg):
    source = KeepaExportSource([export], cfg)
    assert canonical_code("012345678905") == canonical_code("0012345678905") == "00012345678905"
    assert len(source.lookup(["012345678905"])["012345678905"]) == 2
    assert source.lookup(["0000000000000"]) == {}
    assert source.lookup(["0012345678905"], with_offers=True) == {}   # the export already has offer counts


def test_newer_export_replaces_the_same_listing(tmp_path, cfg):
    old = write_export(tmp_path / "old.xlsx", [SINGLE])
    newer = write_export(tmp_path / "new.xlsx", [{**SINGLE, "Buy Box: 90 days avg.": 30.0}])
    hits = KeepaExportSource([old, newer], cfg).lookup(["0012345678905"])["0012345678905"]
    assert len(hits) == 1 and hits[0].price_avg90 == 30.0


def test_best_of_several_listings_is_kept(export, cfg, today, db_session):
    from sqlalchemy import select

    from arb.db import get_or_create_supplier
    from arb.models import Deal, SupplierItem
    from arb.pipeline import ItemInput, analyze, analyze_best, run_pipeline

    source = KeepaExportSource([export], cfg)
    candidates = source.lookup(["0012345678905"])["0012345678905"]
    item = ItemInput(code="0012345678905", title="Test Brand Repair Shampoo 10oz", brand="Test Brand", each_cost=6.0)
    results = [analyze(item, m, cfg, today) for m in candidates]
    expected = max(results, key=lambda r: (r.status == "pass", r.score))
    assert analyze_best(item, candidates, cfg, today).market.asin == expected.market.asin

    supplier = get_or_create_supplier(db_session, "Qogita")
    db_session.add(SupplierItem(supplier_id=supplier.id, source="pricelist", code="0012345678905",
                                title=item.title, brand=item.brand, each_cost=6.0, case_pack=1, moq_units=1))
    db_session.add(SupplierItem(supplier_id=supplier.id, source="pricelist", code="0011111111116",
                                title="Not on Amazon", brand="X", each_cost=2.0, case_pack=1, moq_units=1))
    db_session.flush()
    run = run_pipeline(db_session, cfg, source, today=today)
    deals = db_session.scalars(select(Deal)).all()
    assert run.source == "keepa_export" and run.not_found == 1
    assert [d.asin for d in deals] == [expected.market.asin]


def test_exports_on_disk_become_the_market_source(export, tmp_path, monkeypatch):
    import shutil

    from arb.settings import get_env, reset_env_cache
    from arb.sources.base import NoMarketData, get_market_source

    monkeypatch.setenv("ARB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARB_FORCE_MOCK", "false")
    monkeypatch.setenv("KEEPA_API_KEY", "")
    reset_env_cache()
    try:
        assert not get_env().has_market_data
        with pytest.raises(NoMarketData, match="Keepa Product Viewer export"):
            get_market_source()
        folder = tmp_path / "data" / "uploads" / "keepa"
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(export, folder / export.name)
        assert get_env().has_market_data
        assert get_market_source().name == "keepa_export"
    finally:
        monkeypatch.undo()
        reset_env_cache()


def test_a_listing_with_no_sales_is_skipped(export, cfg, today):
    from arb.pipeline import ItemInput, analyze

    item = ItemInput(code="0012345678905", title="Test Brand Repair Shampoo 10oz", brand="Test Brand", each_cost=6.0)
    row = {**SINGLE, "Sales Rank: Drops last 30 days": 0, "Amazon: 90 days OOS": 1}
    quiet = KeepaExportSource([write_export(export.parent / "quiet.xlsx", [row])], cfg)
    result = analyze(item, quiet.lookup([item.code])[item.code][0], cfg, today)
    assert result.status == "skip" and result.reasons == [
        "About 0 sales a month (no sales-rank drops in 30 days and no 'bought in past month'); the minimum is 1."]


def test_pack_qty_default_reads_every_line_as_one_item(tmp_path):
    from arb.sources.distributor import ColumnMapping, parse_price_list

    path = tmp_path / "list.csv"
    path.write_text("GTIN,Name,Price,Unit\n0012345678905,Ivory Bar Soap 4oz - Pack of 18,2.66,18\n", encoding="utf-8")
    mapping = ColumnMapping(supplier="Q", columns={"upc": "GTIN", "title": "Name", "unit_cost": "Price", "case_pack": "Unit"},
                            pack_qty_default=1)
    item = parse_price_list(path, mapping).items[0]
    assert item.pack_qty == 1 and item.each_cost == 2.66 and item.case_pack == 18


def test_testers_and_samples_are_skipped(export, cfg, today):
    from arb.pipeline import ItemInput, analyze
    item = ItemInput(code="0012345678905", title="Test Brand Repair Shampoo 10oz Tester", brand="Test Brand", each_cost=6.0)
    source = KeepaExportSource([export], cfg)
    result = analyze(item, source.lookup([item.code])[item.code][0], cfg, today)
    assert result.status == "skip" and "testers" in result.reasons[0]
