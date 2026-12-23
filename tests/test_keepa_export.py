"""Reading a Keepa Pro Product Viewer export (CSV or Excel) into MarketData."""
import csv
import datetime as dt

import pytest

from arb.keepa_export import KeepaExportError, parse_keepa_export

CAPTURED = dt.datetime(2026, 12, 23, 15, 0)

HEADERS = [
    "Locale", "Image", "Title", "Sales Rank: Current", "Sales Rank: 90 days avg.", "Sales Rank: Drops last 30 days",
    "Bought in past month", "Buy Box 🚚: Current", "Buy Box 🚚: 90 days avg.", "Buy Box 🚚: Lowest 90 days",
    "Buy Box 🚚: Highest 90 days", "Amazon: 90 days OOS", "New: Current", "New: 90 days avg.",
    "New Offer Count: Current", "Count of retrieved live offers: New, FBA", "Categories: Root", "ASIN",
    "Product Codes: EAN", "Product Codes: UPC", "Brand", "Package: Length (cm)", "Package: Width (cm)",
    "Package: Height (cm)", "Package: Weight (g)", "Package: Quantity", "Number of Items",
]

MASK = {
    "Locale": "com", "Title": "JMsolution Active Pink Snail Brightening Mask 10 Sheets", "Sales Rank: Current": "73,035",
    "Sales Rank: 90 days avg.": "70,120", "Sales Rank: Drops last 30 days": "95", "Bought in past month": "200+",
    "Buy Box 🚚: Current": "$ 14.90", "Buy Box 🚚: 90 days avg.": "$ 14.76", "Buy Box 🚚: Lowest 90 days": "$ 13.50",
    "Buy Box 🚚: Highest 90 days": "$ 15.99", "Amazon: 90 days OOS": "100 %", "New: Current": "$ 14.90",
    "New: 90 days avg.": "$ 14.80", "New Offer Count: Current": "3", "Count of retrieved live offers: New, FBA": "2",
    "Categories: Root": "Beauty & Personal Care", "ASIN": "B07WHF67QY", "Product Codes: EAN": "8809505547711",
    "Product Codes: UPC": "737798456725, 0737798456732", "Brand": "JMsolution", "Package: Length (cm)": "17.8",
    "Package: Width (cm)": "12.7", "Package: Height (cm)": "3", "Package: Weight (g)": "250",
    "Package: Quantity": "1", "Number of Items": "10",
}

NO_BUYBOX = {
    "Locale": "com", "Title": "Norpro Egg Slicer", "Sales Rank: Current": "65,392", "Buy Box 🚚: Current": "-",
    "New: Current": "$ 9.99", "New: 90 days avg.": "$ 10.49", "New Offer Count: Current": "7",
    "Categories: Root": "Home & Kitchen", "ASIN": "B00055TYRO", "Product Codes: UPC": "028901051709", "Brand": "Norpro",
}


def write_export(path, rows, headers=HEADERS):
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({h: row.get(h, "") for h in headers})
    return path


@pytest.fixture()
def parsed(cfg, tmp_path):
    path = write_export(tmp_path / "keepa.csv", [MASK, NO_BUYBOX, {"Title": "row without an ASIN"}])
    return parse_keepa_export(path, cfg, captured_at=CAPTURED)


def by_asin(parsed):
    return {m.asin: m for m in parsed.products}


def test_reads_prices_sales_and_competition(parsed):
    m = by_asin(parsed)["B07WHF67QY"]
    assert m.title.startswith("JMsolution") and m.brand == "JMsolution"
    assert (m.price_today, m.price_avg90, m.price_low90, m.price_high90) == (14.90, 14.76, 13.50, 15.99)
    assert m.price_source == "buybox"
    assert m.sales_rank == 73035 and m.sales_rank_avg90 == 70120
    assert m.monthly_sold == 200 and "bought in past month" in m.monthly_sold_source
    assert m.fba_offers == 2 and m.total_offers == 3
    assert m.amazon_instock_pct_90 == 0.0            # Amazon out of stock 100% of the time
    assert m.price_drop_pct_90 == 0.0                # today is above the 90-day average


def test_reads_codes_category_and_package(parsed):
    m = by_asin(parsed)["B07WHF67QY"]
    assert set(m.upcs) == {"8809505547711", "737798456725", "0737798456732"}
    assert m.category_key == "health_beauty"
    assert (m.length_in, m.width_in, m.height_in, m.weight_lb) == (7.01, 5.0, 1.18, 0.551)
    assert m.dims_estimated is False
    assert m.number_of_items == 10 and m.package_quantity == 1


def test_marks_the_data_as_an_upload_from_its_upload_time(parsed):
    m = by_asin(parsed)["B07WHF67QY"]
    assert m.from_upload is True and m.last_update == CAPTURED
    assert m.hazmat_checked is False                 # this export has no hazmat column


def test_falls_back_to_the_lowest_new_offer_without_a_buy_box(parsed):
    m = by_asin(parsed)["B00055TYRO"]
    assert m.price_source == "new"
    assert (m.price_today, m.price_avg90) == (9.99, 10.49)
    assert m.fba_offers == 7                         # no FBA count in the export: all sellers, the safer guess
    assert m.monthly_sold is None
    assert m.dims_estimated is True
    assert m.category_key == "kitchen_home"


def test_rows_without_an_asin_are_skipped(parsed):
    assert len(parsed.products) == 2 and parsed.skipped == 1


def test_hazmat_column_is_read_when_present(cfg, tmp_path):
    headers = HEADERS + ["Hazardous Materials"]
    path = write_export(tmp_path / "keepa.csv", [{**MASK, "Hazardous Materials": "Flammable"}, {**NO_BUYBOX}], headers)
    products = {m.asin: m for m in parse_keepa_export(path, cfg, captured_at=CAPTURED).products}
    assert products["B07WHF67QY"].is_hazmat is True and products["B07WHF67QY"].hazmat_checked is True
    assert products["B00055TYRO"].is_hazmat is False and products["B00055TYRO"].hazmat_checked is True


def test_sales_rank_drops_stand_in_when_bought_in_past_month_is_missing(cfg, tmp_path):
    path = write_export(tmp_path / "keepa.csv", [{**MASK, "Bought in past month": ""}])
    m = parse_keepa_export(path, cfg, captured_at=CAPTURED).products[0]
    assert m.monthly_sold == 95 and "drops" in m.monthly_sold_source


def test_an_export_without_asins_or_prices_is_refused(cfg, tmp_path):
    path = write_export(tmp_path / "keepa.csv", [{"Title": "x"}], ["Title", "Brand"])
    with pytest.raises(KeepaExportError) as err:
        parse_keepa_export(path, cfg, captured_at=CAPTURED)
    assert "ASIN" in str(err.value) and "price" in str(err.value)
