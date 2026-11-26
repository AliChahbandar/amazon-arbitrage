"""Decoding of raw Keepa product data.

Keepa stores time as MINUTES SINCE 2011-01-01 00:00 UTC and prices as INTEGER CENTS. A price of -1
means "no offer / out of stock" at that moment, -2 means "no data". History arrays are flat:
[time, value, time, value, ...]; a few (those that carry shipping) are [time, price, shipping, ...].
"""
from __future__ import annotations

import datetime as dt
from typing import Sequence

KEEPA_EPOCH = dt.datetime(2011, 1, 1, tzinfo=dt.timezone.utc)
KEEPA_UNIX_OFFSET_MINUTES = 21_564_000  # minutes between 1970-01-01 and 2011-01-01

# Indexes into product["csv"] and into every stats array (current, avg90, ...).
CSV_AMAZON = 0
CSV_NEW = 1
CSV_USED = 2
CSV_SALES_RANK = 3
CSV_LIST_PRICE = 4
CSV_NEW_FBM_SHIPPING = 7
CSV_NEW_FBA = 10
CSV_COUNT_NEW = 11
CSV_RATING = 16
CSV_COUNT_REVIEWS = 17
CSV_BUY_BOX_SHIPPING = 18

# History types stored as (time, price, shipping) triples.
TRIPLE_TYPES = {CSV_NEW_FBM_SHIPPING, CSV_BUY_BOX_SHIPPING, 19, 20, 21, 22}

History = list[tuple[dt.datetime, float | None]]


def keepa_minutes_to_datetime(minutes: int) -> dt.datetime:
    return KEEPA_EPOCH + dt.timedelta(minutes=int(minutes))


def datetime_to_keepa_minutes(when: dt.datetime) -> int:
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return int((when - KEEPA_EPOCH).total_seconds() // 60)


def cents_to_dollars(value: int | float | None) -> float | None:
    """Keepa price to dollars. Negative values mean no offer / no data."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number < 0:
        return None
    return round(number / 100.0, 2)


def decode_history(raw: Sequence[int] | None, *, triple: bool = False, is_price: bool = True) -> History:
    """Flat Keepa array to [(datetime, value)]. Prices become dollars (shipping included for triples)."""
    if not raw:
        return []
    step = 3 if triple else 2
    out: History = []
    for i in range(0, len(raw) - step + 1, step):
        value = raw[i + 1]
        if value is None or value < 0:
            decoded: float | None = None
        elif is_price:
            shipping = raw[i + 2] if triple and raw[i + 2] and raw[i + 2] > 0 else 0
            decoded = round((value + shipping) / 100.0, 2)
        else:
            decoded = float(value)
        out.append((keepa_minutes_to_datetime(raw[i]), decoded))
    return out


def _segments(history: History, start: dt.datetime, end: dt.datetime):
    """Yield (value, seconds) for each stretch of the step function between start and end."""
    if not history:
        return
    for idx, (when, value) in enumerate(history):
        seg_start = max(when, start)
        seg_end = history[idx + 1][0] if idx + 1 < len(history) else end
        seg_end = min(seg_end, end)
        if seg_end > seg_start:
            yield value, (seg_end - seg_start).total_seconds()


def weighted_average(history: History, days: int, now: dt.datetime) -> float | None:
    """Time-weighted mean over the last `days`, ignoring out-of-stock stretches."""
    start = now - dt.timedelta(days=days)
    total, weight = 0.0, 0.0
    for value, seconds in _segments(history, start, now):
        if value is not None:
            total += value * seconds
            weight += seconds
    return round(total / weight, 2) if weight > 0 else None


def window_min(history: History, days: int, now: dt.datetime) -> float | None:
    start = now - dt.timedelta(days=days)
    values = [value for value, _ in _segments(history, start, now) if value is not None]
    return min(values) if values else None


def window_max(history: History, days: int, now: dt.datetime) -> float | None:
    start = now - dt.timedelta(days=days)
    values = [value for value, _ in _segments(history, start, now) if value is not None]
    return max(values) if values else None


def in_stock_pct(history: History, days: int, now: dt.datetime) -> float:
    """Share of the window (0-100) in which this offer type had a price. Time before the first data point
    counts as out of stock."""
    start = now - dt.timedelta(days=days)
    window = (now - start).total_seconds()
    stocked = sum(seconds for value, seconds in _segments(history, start, now) if value is not None)
    return round(100.0 * stocked / window, 1) if window > 0 else 0.0


def latest_value(history: History) -> float | None:
    return history[-1][1] if history else None


def stat_price(stats: dict | None, key: str, index: int) -> float | None:
    """Read a cents value from a stats array such as stats['avg90'][18]."""
    if not stats:
        return None
    arr = stats.get(key)
    if not arr or index >= len(arr):
        return None
    value = arr[index]
    if isinstance(value, (list, tuple)):  # min / max entries are [time, value]
        value = value[1] if len(value) > 1 else None
    return cents_to_dollars(value)


def stat_number(stats: dict | None, key: str, index: int) -> float | None:
    if not stats:
        return None
    arr = stats.get(key)
    if not arr or index >= len(arr):
        return None
    value = arr[index]
    if isinstance(value, (list, tuple)):
        value = value[1] if len(value) > 1 else None
    if value is None or value < 0:
        return None
    return float(value)
