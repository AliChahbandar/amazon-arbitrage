"""Keepa decoding: minutes since 2011-01-01, integer cents, -1 for out of stock."""
import datetime as dt

import pytest

from arb import keepa_decode as K
from arb.market import detect_category, from_keepa, is_asin, is_valid_code, normalize_code
from arb.sources import mock_data
from arb.sources.keepa_source import KeepaSource, TokenBucket, estimate_tokens

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def test_keepa_time():
    assert K.keepa_minutes_to_datetime(0) == dt.datetime(2011, 1, 1, tzinfo=UTC)
    assert K.keepa_minutes_to_datetime(60 * 24) == dt.datetime(2011, 1, 2, tzinfo=UTC)
    # Keepa's documented conversion: unix seconds = (keepa minutes + 21564000) * 60
    minutes = 8_364_000
    assert K.keepa_minutes_to_datetime(minutes).timestamp() == (minutes + K.KEEPA_UNIX_OFFSET_MINUTES) * 60
    assert K.datetime_to_keepa_minutes(dt.datetime(2011, 1, 1, 0, 30, tzinfo=UTC)) == 30
    assert K.datetime_to_keepa_minutes(K.keepa_minutes_to_datetime(minutes)) == minutes


def test_prices_are_integer_cents():
    assert K.cents_to_dollars(1999) == 19.99
    assert K.cents_to_dollars(0) == 0.0
    assert K.cents_to_dollars(-1) is None      # out of stock
    assert K.cents_to_dollars(-2) is None      # no data
    assert K.cents_to_dollars(None) is None


def test_decode_history_pairs_and_triples():
    t0 = K.datetime_to_keepa_minutes(NOW - dt.timedelta(days=10))
    pairs = K.decode_history([t0, 1999, t0 + 1440, -1, t0 + 2880, 2149])
    assert [v for _, v in pairs] == [19.99, None, 21.49]
    assert pairs[1][0] - pairs[0][0] == dt.timedelta(days=1)
    # Buy Box history carries shipping: (time, price, shipping)
    triples = K.decode_history([t0, 1799, 399, t0 + 1440, -1, -1, t0 + 2880, 2149, 0], triple=True)
    assert [v for _, v in triples] == [21.98, None, 21.49]
    counts = K.decode_history([t0, 7, t0 + 1440, 9], is_price=False)
    assert [v for _, v in counts] == [7.0, 9.0]
    assert K.decode_history(None) == [] and K.decode_history([]) == []


def test_time_weighted_statistics():
    def at(days_ago):
        return K.datetime_to_keepa_minutes(NOW - dt.timedelta(days=days_ago))

    # $20 for 60 days, out of stock for 10, $10 for the last 20
    history = K.decode_history([at(120), 2000, at(30), -1, at(20), 1000])
    assert K.weighted_average(history, 90, NOW) == pytest.approx((20 * 60 + 10 * 20) / 80, abs=0.01)   # 17.50
    assert K.window_min(history, 90, NOW) == 10.0 and K.window_max(history, 90, NOW) == 20.0
    assert K.in_stock_pct(history, 90, NOW) == pytest.approx(80 / 90 * 100, abs=0.1)
    assert K.latest_value(history) == 10.0
    assert K.weighted_average([], 90, NOW) is None
    # the price in effect before the window still counts inside it
    assert K.window_min(K.decode_history([at(400), 1500]), 90, NOW) == 15.0


def test_stat_helpers_read_cents_and_time_value_pairs():
    stats = {"avg90": [-1, 1850], "minInInterval": [None, [123, 1599]], "current": [-1, -1]}
    assert K.stat_price(stats, "avg90", 1) == 18.50
    assert K.stat_price(stats, "minInInterval", 1) == 15.99
    assert K.stat_price(stats, "current", 1) is None
    assert K.stat_price(stats, "avg90", 30) is None and K.stat_price(None, "avg90", 1) is None


def test_market_data_from_keepa_product(cfg):
    row = next(r for r in mock_data.catalog() if r["brand"] == "Olay")
    market = from_keepa(mock_data.build_product(row, NOW), cfg, now=NOW)
    assert market.asin == row["asin"] and market.upcs == [row["upc"]]
    assert market.category_key == "health_beauty"
    assert market.price_avg90 == pytest.approx(row["avg_price"], rel=0.02)
    assert market.price_low90 <= market.price_avg90 <= market.price_high90
    assert market.amazon_instock_pct_90 == pytest.approx(row["amazon_pct"], abs=1.5)
    assert market.fba_offers == row["fba_offers"] and market.monthly_sold == row["monthly_sold"]
    assert (market.length_in, market.weight_lb) == (pytest.approx(row["L"], abs=0.03), pytest.approx(row["lb"], abs=0.01))
    assert market.price_source == "buybox" and not market.dims_estimated and market.is_sample


def test_market_data_falls_back_to_csv_history_without_stats(cfg):
    row = next(r for r in mock_data.catalog() if r["brand"] == "Olay")
    with_stats = mock_data.build_product(row, NOW)
    without = dict(with_stats)
    without.pop("stats")
    a, b = from_keepa(with_stats, cfg, now=NOW), from_keepa(without, cfg, now=NOW)
    assert b.price_avg90 == pytest.approx(a.price_avg90, abs=0.02)
    assert b.price_low90 == a.price_low90 and b.price_today == a.price_today
    assert b.amazon_instock_pct_90 == pytest.approx(a.amazon_instock_pct_90, abs=1.0)


def test_missing_dimensions_use_a_conservative_default(cfg):
    product = mock_data.build_product(mock_data.catalog()[0], NOW)
    for key in ("packageLength", "packageWidth", "packageHeight", "packageWeight"):
        product[key] = -1
    market = from_keepa(product, cfg, now=NOW)
    assert market.dims_estimated and (market.length_in, market.weight_lb) == (10.0, 1.5)


def test_hazmat_and_dropping_price(cfg):
    rows = {r["brand"]: r for r in mock_data.catalog()}
    assert from_keepa(mock_data.build_product(rows["Axe"], NOW), cfg, now=NOW).is_hazmat
    assert not from_keepa(mock_data.build_product(rows["Olay"], NOW), cfg, now=NOW).is_hazmat
    assert from_keepa(mock_data.build_product(rows["Cuisipro"], NOW), cfg, now=NOW).price_drop_pct_90 > 15


def test_category_detection(cfg):
    assert detect_category(165793011, "Spot It! Card Game", cfg) == "toys"
    assert detect_category(3760901, "Tide PODS Laundry Detergent Pacs", cfg) == "household"
    assert detect_category(3760901, "Scrub Daddy Dish Sponges, 3 Count", cfg) == "household"
    assert detect_category(3760911, "Nizoral Anti-Dandruff Shampoo", cfg) == "health_beauty"
    assert detect_category(2619533011, "KONG Classic Dog Toy", cfg) == "pet"      # root category beats the word "toy"
    assert detect_category(None, "Mystery product", cfg) == "other"


def test_code_cleaning():
    assert normalize_code(" 0 85000-00001 9 ") == "085000000019"
    assert normalize_code("85000000019") == "085000000019"        # leading zero lost in a spreadsheet
    assert normalize_code("850000000190.0") == "850000000190"     # Excel float
    assert normalize_code("8.5e+11") == "850000000000"
    assert normalize_code(None) == "" and normalize_code("nan") == ""
    assert normalize_code("b0smpl0001") == "B0SMPL0001"
    assert is_asin("B0SMPL0001") and not is_asin("0850000000019") and not is_asin("1234567890")
    assert is_valid_code("085000000019") and is_valid_code("B0SMPL0001") and not is_valid_code("N/A")


# ------------------------------------------------------------------ token-aware queue
def test_token_cost_estimate():
    assert estimate_tokens(100, buybox=False, offers=None) == 100
    assert estimate_tokens(100, buybox=True, offers=None) == 300
    assert estimate_tokens(10, buybox=True, offers=20) == 10 * (1 + 12)      # offers already include the Buy Box


def test_token_bucket_waits_instead_of_failing():
    slept = []
    bucket = TokenBucket(sleep=slept.append, clock=lambda: 0.0)
    bucket.update(tokens_left=50, refill_rate=20, refill_in_ms=30_000)
    assert bucket.wait_for(40) and slept == []                    # enough tokens: no wait
    assert bucket.seconds_until(90) == pytest.approx(30 + 60 + 1)   # two refills of 20 needed
    assert bucket.wait_for(90) and slept == [pytest.approx(91)]
    assert bucket.tokens_left >= 90
    assert bucket.wait_for(10_000, max_wait=60) is False          # would take hours: skip the batch, do not hang


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class FakeKeepa:
    """Stands in for keepa.Keepa. Records calls; fails on demand."""

    def __init__(self, products, fail_on=None):
        self.products, self.fail_on, self.calls = products, fail_on or set(), []
        self.tokens_left, self.status = 1000, {"refillRate": 20, "refillIn": 1000}

    def update_status(self):
        pass

    def query(self, items, **kwargs):
        self.calls.append((list(items), kwargs))
        if self.fail_on & set(items):
            raise RuntimeError("REQUEST_REJECTED")
        found = [p for p in self.products if p["asin"] in items or set(p["upcList"]) & set(items)]
        return [FakeResponse({"products": found + [{"asin": "B000STUB00"}], "tokensLeft": 900, "refillRate": 20,
                              "refillIn": 500, "tokensConsumed": len(items)})]


def test_keepa_source_batches_by_100_and_survives_a_failed_batch():
    products = mock_data.build_all(NOW)
    asins = [p["asin"] for p in products] + [f"B0FAKE{i:04d}" for i in range(150)]
    api = FakeKeepa(products, fail_on={"B0FAKE0149"})
    source = KeepaSource("key", api=api, bucket=TokenBucket(sleep=lambda s: None))
    found = source.lookup(asins)
    assert [len(call[0]) for call in api.calls] == [100, 100, len(asins) - 200]
    assert len(found) == len(products)                             # stubs and unknown ASINs are dropped
    assert len(source.errors) == 1 and "failed" in source.errors[0]   # the bad batch was logged, not raised
    kwargs = api.calls[0][1]
    assert kwargs["stats"] == 90 and kwargs["wait"] is False and kwargs["offers"] is None and kwargs["raw"] is True


def test_keepa_source_looks_up_upcs_and_requests_offers_only_when_asked():
    products = mock_data.build_all(NOW)
    upc = products[4]["upcList"][0]
    api = FakeKeepa(products)
    source = KeepaSource("key", api=api, bucket=TokenBucket(sleep=lambda s: None))
    assert source.lookup([upc])[upc]["asin"] == products[4]["asin"]
    assert api.calls[-1][1]["product_code_is_asin"] is False and api.calls[-1][1]["offers"] is None
    source.lookup([products[4]["asin"]], with_offers=True)
    assert api.calls[-1][1]["offers"] == 20
    assert source.status()["tokens_left"] == 900
