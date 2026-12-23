"""Pack-size math: cost of ONE AMAZON UNIT = supplier each cost x Amazon pack / supplier pack."""
import pytest

from arb.packsize import each_cost, pack_adjusted_unit_cost, parse_pack_qty, resolve_pack


@pytest.mark.parametrize("title, expected", [
    ("Old Spice High Endurance Deodorant 3 oz (Pack of 2)", (2, "pack")),
    ("Rubbermaid Brilliance Containers 3.2 Cup, 2 Pack", (2, "pack")),
    ("VASELINE IC ADV REPAIR 20.3OZ 3PK", (3, "pack")),
    ("Dove Beauty Bar Sensitive Skin 3.75 oz, 14 Bars", (14, "pack")),
    ("Tovolo Sphere Ice Molds Set of 2", (2, "pack")),
    ("Colgate Total Toothpaste Twin Pack", (2, "pack")),
    ("Tide PODS Laundry Detergent Pacs, 42 Count", (42, "count")),
    ("LEGO Classic Brick Box, 484 Pieces", (484, "count")),
    ("Hot Wheels 20-Car Gift Pack of 1:64 Scale Vehicles", (None, "none")),   # "Pack of 1:64" is a scale
    ("OXO Good Grips Swivel Peeler", (None, "none")),
    ("", (None, "none")),
])
def test_parse_pack_qty(title, expected):
    assert parse_pack_qty(title) == expected


def test_each_cost_from_case():
    assert each_cost(25.80, 12) == pytest.approx(2.15)
    assert each_cost(None, 12, unit_cost=3.40) == 3.40
    assert each_cost(48.0, None) == 48.0          # no case pack given: the price is for one unit
    assert each_cost(None, 12) is None
    assert each_cost(0, 12) is None


def test_single_supplier_unit_into_amazon_two_pack():
    r = resolve_pack("OLD SPICE HE DEO PURE SPORT 3OZ", "Old Spice High Endurance Deodorant Pure Sport 3 oz (Pack of 2)",
                     keepa_number_of_items=2)
    assert (r.amazon_pack_qty, r.supplier_pack_qty, r.multiplier) == (2, 1, 2.0)
    assert r.needs_bundling and not r.ambiguous
    # $25.80 case of 12 -> $2.15 each -> $4.30 per Amazon 2-pack
    assert pack_adjusted_unit_cost(each_cost(25.80, 12), r) == pytest.approx(4.30)


def test_six_pack_of_tea_multiplies_cost_by_six():
    r = resolve_pack("YOGI TEA BEDTIME 16CT", "Yogi Tea Bedtime Herbal Tea, 16 Tea Bags (Pack of 6)", keepa_number_of_items=6)
    assert r.multiplier == 6.0 and not r.ambiguous
    assert pack_adjusted_unit_cost(3.05, r) == pytest.approx(18.30)


def test_same_pack_on_both_sides_is_not_multiplied():
    r = resolve_pack("VASELINE IC ADV REPAIR 20.3OZ 3PK", "Vaseline Intensive Care Lotion 20.3 oz (Pack of 3)", keepa_number_of_items=3)
    assert r.multiplier == 1.0 and not r.needs_bundling and not r.ambiguous
    r = resolve_pack("DOVE BAR SENSITIVE 3.75OZ 14 BARS", "Dove Beauty Bar Sensitive Skin 3.75 oz, 14 Bars", keepa_number_of_items=14)
    assert r.multiplier == 1.0


def test_catalog_item_count_matching_supplier_number_is_one_unit():
    # 20 cars in one box: the catalog says 20 items, and the supplier line says "20 CAR"
    r = resolve_pack("HOT WHEELS 20 CAR GIFT PACK", "Hot Wheels 20-Car Gift Pack of 1:64 Scale Vehicles", keepa_number_of_items=20)
    assert r.multiplier == 1.0 and not r.ambiguous


def test_numbers_inside_sizes_do_not_count_as_a_pack():
    # "3IN1" and "28OZ" must not be read as "the supplier also says 3"
    r = resolve_pack("SUAVE KIDS 3IN1 WATERMELON 28OZ", "Suave Kids 3 in 1 Shampoo Watermelon 28 oz (Pack of 3)", keepa_number_of_items=3)
    assert r.multiplier == 3.0


def test_catalog_only_multipack_is_flagged_and_costed_conservatively():
    r = resolve_pack("ACME WIDGET", "Acme Widget Deluxe", keepa_number_of_items=4)
    assert r.ambiguous and r.multiplier == 4.0
    assert "check the listing" in r.reason


def test_count_matching_item_count_is_one_tub():
    r = resolve_pack("TIDE PODS ORIGINAL 42CT TUB", "Tide PODS Laundry Detergent Pacs Original Scent, 42 Count", keepa_number_of_items=42)
    assert r.multiplier == 1.0 and not r.ambiguous


def test_different_counts_are_flagged():
    r = resolve_pack("TIDE PODS ORIGINAL 81CT", "Tide PODS Laundry Detergent Pacs, 42 Count")
    assert r.ambiguous and "different sizes" in r.reason


def test_supplier_multipack_against_single_listing_is_flagged():
    r = resolve_pack("SOAP 6 PACK", "Acme Soap Bar 4 oz", supplier_pack_qty=None)
    assert r.supplier_pack_qty == 6 and r.multiplier == pytest.approx(1 / 6)
    assert r.ambiguous and "split" in r.reason


def test_explicit_supplier_pack_quantity_wins():
    r = resolve_pack("SOAP BARS", "Acme Soap Bar 4 oz (Pack of 6)", supplier_pack_qty=3)
    assert r.multiplier == 2.0


@pytest.mark.parametrize("supplier_title, amazon_title, multiplier", [
    ("Tampax Cardboard Tampons Regular Absorbency - Pack of 24", "Tampax Cardboard Tampons, 20 Count, Pack of 4", 4),
    ("Mr. Pumice PUMI Bar Medium Grit - Assorted Colors - 24 Pack", "Mr. Pumice PUMI Bar Medium Grit 24 Pack Display", 24),
    ("Bigen Permanent Powder Hair Color Dark Auburn 6 Pack 0.21 Ounce", "#37 Dark Auburn Bigen Permanent Powder - 6 Pack", 6),
    ("Vaseline Cocoa Shimmer Jelly Stick 1.4 Oz - Pack of 12", "Vaseline Cocoa Shimmer Jelly Stick 3-Pack", 3),
])
def test_a_price_for_one_item_is_never_divided_by_pack_words(supplier_title, amazon_title, multiplier):
    pack = resolve_pack(supplier_title, amazon_title, supplier_pack_qty=1)
    assert pack.multiplier == multiplier and pack.needs_bundling


def test_amazons_stated_pack_beats_a_pieces_count_in_the_title():
    # Amazon's size field says "(Pack of 6)"; the title's "(6 Pieces)" alone would read as one item of 6 pieces
    title = "Got2B Glued Blasting Freeze Spray 2 Ounce (6 Pieces)"
    pack = resolve_pack("Got2B Glued Blasting Freeze Hair Spray - Pack of 6", title, keepa_number_of_items=6,
                        supplier_pack_qty=1, listing_pack_qty=6)
    assert pack.multiplier == 6 and not pack.ambiguous and "(Pack of 6)" in pack.reason
    one_set = resolve_pack("Speed O Guide 8 Piece Universal Clipper Comb", "8pc Speed O Guide Clipper Comb (8 Pieces)",
                           keepa_number_of_items=8, supplier_pack_qty=1, listing_pack_qty=1)
    assert one_set.multiplier == 1


def test_one_item_supplier_against_a_box_of_pieces():
    from arb.packsize import resolve_pack

    box = resolve_pack("Cococare Cocoa Butter Lip Balm 0.15 oz", "Cococare Cocoa Butter Lip Balm 0.15oz (24 Pieces)",
                       keepa_number_of_items=24, supplier_pack_qty=1)
    assert box.multiplier == 24 and box.ambiguous and "box of 24" in box.reason
    same = resolve_pack("Personna Hair Shaper Blades 60 Count", "Personna Hair Shaper Blades, 60 Count",
                        keepa_number_of_items=60, supplier_pack_qty=1)
    assert same.multiplier == 1                              # both sides say 60 count: the same item


def test_pieces_in_the_title_alone_is_priced_as_a_box():
    from arb.packsize import resolve_pack

    box = resolve_pack("Cococare Cocoa Butter Lip Balm 0.15 oz", "Cococare Cocoa Butter Lip Balm 0.15oz (24 Pieces)",
                       keepa_number_of_items=1, supplier_pack_qty=1)
    assert box.multiplier == 24 and box.ambiguous


def test_a_counter_display_counts_every_unit():
    from arb.packsize import parse_pack_qty

    assert parse_pack_qty("Vaseline Lip Therapy Original Mini Counter Display 2-Packs (12 Jars)") == (12, "pack")
    assert parse_pack_qty("Dial Soap 4 oz, 2-Pack (6 bars)") == (2, "pack")     # no display: first stated pack wins
