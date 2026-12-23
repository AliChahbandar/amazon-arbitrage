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


# Column names exactly as Keepa's Product Viewer exported them on 2026-12-23 (values below are made up).
REAL_HEADERS = [
    "Locale", "Image", "Title", "Sales Rank: Current", "Sales Rank: 90 days avg.", "Sales Rank: Drops last 30 days",
    "Monthly Sales Trends: Bought in past month", "Buy Box: Current", "Buy Box: 90 days avg.", "Buy Box: 90 days OOS",
    "Buy Box: Buy Box Seller", "Buy Box: % Amazon 90 days", "Buy Box: Standard Deviation 90 days", "Amazon: Current",
    "Amazon: 90 days OOS", "New: Current", "New: 90 days avg.", "FBA Pick&Pack Fee", "Referral Fee %",
    "Total Offer Count", "New Offer Count: Current", "New FBA Offer Count: Current", "New FBM Offer Count: Current",
    "Categories: Root", "ASIN", "Imported by Code", "Product Codes: UPC", "Product Codes: EAN", "Product Codes: GTIN",
    "Brand", "Number of Items", "Package: Dimension (cm\N{SUPERSCRIPT THREE})", "Package: Length (cm)",
    "Package: Width (cm)", "Package: Height (cm)", "Package: Weight (g)", "Package: Quantity", "Hazardous Materials",
    "Is HazMat",
]

REAL_ROW = {
    "Locale": "com", "Title": "Body Butter 4.4 oz", "Sales Rank: Current": "1118", "Sales Rank: 90 days avg.": "1679",
    "Sales Rank: Drops last 30 days": "41", "Monthly Sales Trends: Bought in past month": "600", "Buy Box: Current": "7.73",
    "Buy Box: 90 days avg.": "8.50", "Buy Box: 90 days OOS": "0 %", "Buy Box: Standard Deviation 90 days": "0.90",
    "Amazon: 90 days OOS": "100 %", "New: Current": "7.73", "New: 90 days avg.": "8.42", "Total Offer Count": "8",
    "New Offer Count: Current": "8", "New FBA Offer Count: Current": "2", "New FBM Offer Count: Current": "6",
    "Categories: Root": "Beauty & Personal Care", "ASIN": "B004KU9PN4", "Imported by Code": "0000001018158",
    "Product Codes: UPC": "010181000058, 698798480107", "Product Codes: EAN": "0010181000058", "Brand": "Example",
    "Number of Items": "1", "Package: Length (cm)": "16.1", "Package: Width (cm)": "6.3", "Package: Height (cm)": "2.4",
    "Package: Weight (g)": "130", "Package: Quantity": "1", "Hazardous Materials": "", "Is HazMat": "no",
}


def test_reads_keepas_real_column_names(cfg, tmp_path):
    aerosol = {**REAL_ROW, "ASIN": "B000AEROSL", "Is HazMat": "yes", "Hazardous Materials": "Flammable aerosol",
               "Imported by Code": "0012345678905"}
    parsed = parse_keepa_export(write_export(tmp_path / "real.csv", [REAL_ROW, aerosol], REAL_HEADERS), cfg,
                                captured_at=CAPTURED)
    assert not {"bought", "fba_offers", "hazmat", "imported"} & set(parsed.missing)
    m = by_asin(parsed)["B004KU9PN4"]
    assert m.monthly_sold == 600 and "bought in past month" in m.monthly_sold_source
    assert (m.fba_offers, m.total_offers) == (2, 8)
    assert m.hazmat_checked and not m.is_hazmat
    assert m.upcs[0] == "0000001018158"                        # the code we pasted in comes first
    assert m.amazon_instock_pct_90 == 0.0
    hazmat = by_asin(parsed)["B000AEROSL"]
    assert hazmat.is_hazmat and hazmat.hazmat_type == "Flammable aerosol"


def test_the_90_day_low_is_estimated_from_the_spread(cfg, tmp_path):
    """Keepa's export has no 90-day low, only the Buy Box standard deviation. One deviation under the average
    stands in for it, so the pessimistic case is not simply today's price."""
    parsed = parse_keepa_export(write_export(tmp_path / "real.csv", [REAL_ROW], REAL_HEADERS), cfg, captured_at=CAPTURED)
    m = parsed.products[0]
    assert m.price_low90 == pytest.approx(7.60)                  # 8.50 - 0.90
    assert m.price_high90 == pytest.approx(9.40)
    no_spread = {**REAL_ROW, "Buy Box: Standard Deviation 90 days": "-"}
    plain = parse_keepa_export(write_export(tmp_path / "plain.csv", [no_spread], REAL_HEADERS), cfg, captured_at=CAPTURED)
    assert plain.products[0].price_low90 is None


def test_amazons_own_pack_size_is_read(cfg, tmp_path):
    headers = REAL_HEADERS + ["Size"]
    six = {**REAL_ROW, "ASIN": "B08W24PYQS", "Size": "2 Ounce (Pack of 6)"}
    one = {**REAL_ROW, "Size": "12 Fl Oz (Pack of 1)"}
    parsed = by_asin(parse_keepa_export(write_export(tmp_path / "size.csv", [six, one], headers), cfg, captured_at=CAPTURED))
    assert parsed["B08W24PYQS"].listing_pack_qty == 6
    assert parsed["B004KU9PN4"].listing_pack_qty == 1
