"""Fee engine, checked by hand against the rate cards in config/fees.yaml."""
import datetime as dt

import pytest

from arb import fees as F
from arb.fees import Dimensions

NON_PEAK = dt.date(2026, 6, 15)
PEAK = dt.date(2026, 11, 20)

DEODORANT = Dimensions(5.6, 2.6, 1.4, 0.24)     # $7.99 stick deodorant
DETERGENT = Dimensions(8.5, 6.5, 5.0, 2.4)      # $19.99 tub of laundry pods
TOY = Dimensions(6.9, 6.6, 4.9, 0.85)           # $14.99 toddler toy in a roomy box


def test_money_rounds_half_up():
    assert F.money(0.425) == 0.43
    assert F.money(2.2485) == 2.25
    assert F.money(0.10185) == 0.10


@pytest.mark.parametrize("dims, tier", [
    (Dimensions(5.9, 3.6, 0.7, 0.11), "small_standard"),     # flat blister pack
    (Dimensions(5.9, 3.6, 0.8, 0.11), "large_standard"),     # 0.05 in too thick for small standard
    (Dimensions(5.9, 3.6, 0.7, 1.10), "large_standard"),     # over 16 oz
    (DEODORANT, "large_standard"),
    (Dimensions(18.0, 14.0, 8.0, 19.9), "large_standard"),
    (Dimensions(11.8, 9.6, 8.4, 5.9), "small_bulky"),        # shortest side over 8 in
    (Dimensions(40.0, 20.0, 8.0, 30.0), "large_bulky"),       # too long for small bulky; 46 lb dimensional
    (Dimensions(48.0, 20.0, 10.0, 30.0), "extra_large"),      # 69 lb dimensional weight breaks the 50 lb limit
    (Dimensions(70.0, 20.0, 10.0, 30.0), "extra_large"),
    (Dimensions(20.0, 14.0, 8.0, 60.0), "extra_large"),      # over 50 lb
])
def test_size_tier(cfg, dims, tier):
    assert F.classify_size_tier(dims, cfg.fees) == tier


def test_shipping_weight_uses_dimensional_weight_for_large_standard(cfg):
    # 6.9 x 6.6 x 4.9 / 139 = 1.6054 lb, well above the 0.85 lb on the scale
    assert F.shipping_weight_lb(TOY, "large_standard", cfg.fees) == pytest.approx(1.6054, abs=1e-3)
    # small standard is billed on unit weight only
    assert F.shipping_weight_lb(Dimensions(5.9, 3.6, 0.7, 0.11), "small_standard", cfg.fees) == 0.11


@pytest.mark.parametrize("price, band", [(9.99, 0), (10.00, 1), (50.00, 1), (50.01, 2), (7.99, 0), (120.0, 2)])
def test_price_band(cfg, price, band):
    assert F.price_band_index(price, cfg.fees) == band


def test_deodorant_799_fulfillment_fee(cfg):
    """Large standard, 3.84 oz billed (unit weight beats 2.35 oz dimensional), under-$10 band."""
    fee = F.fulfillment_fee(7.99, DEODORANT, NON_PEAK, cfg.fees)
    assert (fee.size_tier, fee.price_band, fee.card_id) == ("large_standard", "under_10", "us_2026_nonpeak")
    assert fee.fee == 2.91
    assert F.fuel_surcharge(fee.fee, NON_PEAK, cfg.fees) == 0.10      # 2.91 x 3.5% = 0.10185
    peak = F.fulfillment_fee(7.99, DEODORANT, PEAK, cfg.fees)
    assert peak.fee == 3.15 and peak.card_id == "us_2026_peak"
    assert F.fuel_surcharge(peak.fee, PEAK, cfg.fees) == 0.11         # 3.15 x 3.5% = 0.11025


def test_detergent_1999_fulfillment_fee(cfg):
    """Large standard, 2.4 lb billed (dimensional is 1.99 lb), $10-$50 band, 2.25+ to 2.5 lb row."""
    fee = F.fulfillment_fee(19.99, DETERGENT, NON_PEAK, cfg.fees)
    assert fee.fee == 6.10 and fee.price_band == "10_to_50"
    assert F.fuel_surcharge(fee.fee, NON_PEAK, cfg.fees) == 0.21      # 6.10 x 3.5% = 0.2135
    assert F.fulfillment_fee(19.99, DETERGENT, PEAK, cfg.fees).fee == 6.49
    assert F.fuel_surcharge(6.49, PEAK, cfg.fees) == 0.23             # 6.49 x 3.5% = 0.22715


def test_toy_1499_at_peak_fulfillment_fee(cfg):
    """Large standard, 1.61 lb dimensional weight billed, $10-$50 band, 1.5+ to 1.75 lb row at peak."""
    fee = F.fulfillment_fee(14.99, TOY, PEAK, cfg.fees)
    assert fee.fee == 5.89 and fee.card_id == "us_2026_peak"
    assert F.fuel_surcharge(fee.fee, PEAK, cfg.fees) == 0.21          # 5.89 x 3.5% = 0.20615
    assert F.fulfillment_fee(14.99, TOY, NON_PEAK, cfg.fees).fee == 5.57


def test_large_standard_over_three_pounds(cfg):
    # 3.6 lb = 57.6 oz: base $6.97 + 3 intervals of 4 oz above 48 oz x $0.08 = $7.21
    fee = F.fulfillment_fee(24.99, Dimensions(10, 8, 4, 3.6), NON_PEAK, cfg.fees)
    assert fee.fee == 7.21
    # exactly 3 lb still uses the last table row
    assert F.fulfillment_fee(24.99, Dimensions(10, 8, 4, 3.0), NON_PEAK, cfg.fees).fee == 6.67


def test_bulky_fee(cfg):
    # small bulky, 5.9 lb unit vs 11.8 x 9.6 x 8.4 / 139 = 6.85 lb dimensional: $7.55 + 6 lb above the first x $0.38
    fee = F.fulfillment_fee(17.92, Dimensions(11.8, 9.6, 8.4, 5.9), NON_PEAK, cfg.fees)
    assert fee.size_tier == "small_bulky" and fee.fee == pytest.approx(7.55 + 6 * 0.38)


def test_rate_card_by_date(cfg):
    assert F.rate_card_for(dt.date(2026, 10, 14), cfg.fees)["id"] == "us_2026_nonpeak"
    assert F.rate_card_for(dt.date(2026, 10, 15), cfg.fees)["id"] == "us_2026_peak"
    assert F.rate_card_for(dt.date(2027, 1, 14), cfg.fees)["id"] == "us_2026_peak"
    card = F.rate_card_for(dt.date(2027, 1, 15), cfg.fees)
    assert card["id"] == "us_2027_estimated" and card["estimated"] is True
    # 2027 = 2026 non-peak + announced uplift: small standard 2 oz, $10-$50: 3.32 + 0.40
    assert card["small_standard"][0]["fees"] == [2.63, 3.72, 4.28]
    assert F.is_peak(PEAK, cfg.fees) and not F.is_peak(NON_PEAK, cfg.fees)


def test_fuel_surcharge_starts_april_17_2026(cfg):
    assert F.fuel_surcharge(5.00, dt.date(2026, 4, 16), cfg.fees) == 0.0
    assert F.fuel_surcharge(5.00, dt.date(2026, 4, 17), cfg.fees) == 0.18   # 0.175 rounds half up


def test_referral_fees(cfg):
    hb, grocery, toys = cfg.category("health_beauty"), cfg.category("grocery"), cfg.category("toys")
    assert F.referral_fee(7.99, hb) == 0.64        # 8% at $10.00 or less
    assert F.referral_fee(10.00, hb) == 0.80
    assert F.referral_fee(10.01, hb) == 1.50       # 15% on the whole price above $10
    assert F.referral_fee(15.00, grocery) == 1.20  # 8% at $15.00 or less
    assert F.referral_fee(15.01, grocery) == 2.25
    assert F.referral_fee(14.99, toys) == 2.25
    assert F.referral_fee(1.50, toys) == 0.30      # category minimum
    assert F.referral_fee(19.99, cfg.category("household")) == 3.00


def test_storage_fee(cfg):
    # 0.1599 cu ft. One month in June at $0.78: the half-month floor applies -> 0.78 x 0.1599 x 0.5 = $0.06
    assert F.storage_fee_per_unit(DETERGENT, "large_standard", dt.date(2026, 6, 1), 1.0, cfg.fees) == 0.06
    # Same unit in November at $2.40 -> 2.40 x 0.1599 x 0.5 = $0.19
    assert F.storage_fee_per_unit(DETERGENT, "large_standard", dt.date(2026, 11, 1), 1.0, cfg.fees) == 0.19
    # Four months starting in June: average unit sits two months -> about 0.78 x 0.1599 x 2 = $0.25
    assert F.storage_fee_per_unit(DETERGENT, "large_standard", dt.date(2026, 6, 1), 4.0, cfg.fees) == pytest.approx(0.25, abs=0.01)
    # Stock that takes a year picks up the aged-inventory surcharge
    slow = F.storage_fee_per_unit(DETERGENT, "large_standard", dt.date(2026, 2, 1), 12.0, cfg.fees)
    assert slow > 0.78 * DETERGENT.volume_cubic_ft * 6 * 1.2


def test_inbound_placement(cfg):
    assert F.inbound_placement_fee("large_standard", 0.24, cfg.fees) == 0.30               # mid of 0.20-0.40
    assert F.inbound_placement_fee("large_standard", 2.4, cfg.fees, estimate="high") == 0.60
    assert F.inbound_placement_fee("large_standard", 2.4, cfg.fees, estimate="low") == 0.34
    assert F.inbound_placement_fee("small_standard", 0.11, cfg.fees) == 0.23               # mid of 0.14-0.32
    assert F.inbound_placement_fee("extra_large", 60, cfg.fees) == 0.0


def test_every_fee_block_has_a_source_and_date(cfg):
    rows = F.audit_fees(cfg.fees, today=dt.date(2026, 11, 26))
    assert len(rows) >= 8
    assert all(row["source_url"] and row["checked"] for row in rows)
    assert any(row["estimated"] for row in rows)                     # the 2027 card is flagged as an estimate
    assert all(row["stale"] for row in F.audit_fees(cfg.fees, today=dt.date(2027, 6, 1)))


def test_a_derived_rate_card_is_built_once(cfg, monkeypatch):
    """Every product needs hundreds of fee lookups; rebuilding the derived (peak) card each time made a
    10,000-product run take a quarter of an hour."""
    derived = next(c for c in cfg.fees["fulfillment_rate_cards"] if "derived_from" in c)
    day = F._as_date(derived["effective_from"])
    first = F.rate_card_for(day, cfg.fees)
    calls, real = [], F.copy.deepcopy
    monkeypatch.setattr(F.copy, "deepcopy", lambda obj, *a: calls.append(1) or real(obj, *a))
    for _ in range(50):
        assert F.rate_card_for(day, cfg.fees) == first
    assert calls == []


def test_a_changed_fee_file_is_not_served_from_the_cache(cfg):
    import copy

    derived = next(c for c in cfg.fees["fulfillment_rate_cards"] if "derived_from" in c)
    day = F._as_date(derived["effective_from"])
    before = F.rate_card_for(day, cfg.fees)
    changed = copy.deepcopy(cfg.fees)
    next(c for c in changed["fulfillment_rate_cards"] if c["id"] == derived["id"])["uplift"]["small_standard"] = [9, 9, 9]
    after = F.rate_card_for(day, changed)
    assert after["small_standard"][0]["fees"] != before["small_standard"][0]["fees"]
