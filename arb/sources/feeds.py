"""Online deal sources: permitted feeds only.

What is built: a generic adapter for a CSV / JSON product feed that a supplier or affiliate network gives
us a URL for (many wholesalers and networks such as Impact, CJ and Rakuten publish these to approved
accounts). The adapter checks robots.txt, identifies itself, rate-limits, retries politely and never
logs in, solves a CAPTCHA or works around bot protection. Feeds are OFF until a URL is added to
`config/feeds.yaml`. What was considered and skipped is listed in docs/SOURCES.md.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import time
from typing import Any
from urllib import robotparser
from urllib.parse import urlparse

import httpx
import yaml

from ..market import is_valid_code, normalize_code
from ..paths import config_dir
from .distributor import parse_money

log = logging.getLogger("arb.sources.feeds")

USER_AGENT = "arb-deal-finder/0.1 (private reseller research tool)"
_last_request: dict[str, float] = {}


def load_feeds() -> list[dict[str, Any]]:
    path = config_dir() / "feeds.yaml"
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [feed for feed in data.get("feeds", []) or [] if feed.get("enabled")]


def allowed_by_robots(url: str, client: httpx.Client) -> bool:
    """True when robots.txt allows our user agent to fetch the URL. Unreachable robots.txt means no."""
    parts = urlparse(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        response = client.get(robots_url, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError:
        return False
    if response.status_code == 404:
        return True
    if response.status_code >= 400:
        return False
    parser = robotparser.RobotFileParser()
    parser.parse(response.text.splitlines())
    return parser.can_fetch(USER_AGENT, url)


def _rate_limit(host: str, min_interval: float) -> None:
    wait = _last_request.get(host, 0.0) + min_interval - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_request[host] = time.monotonic()


def fetch_feed(feed: dict[str, Any], client: httpx.Client | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Download one feed and return ([{code, cost, title, brand}], [problems]). Never raises."""
    problems: list[str] = []
    owns_client = client is None
    client = client or httpx.Client(timeout=30.0, transport=httpx.HTTPTransport(retries=2), follow_redirects=True)
    try:
        url = feed["url"]
        if not allowed_by_robots(url, client):
            return [], [f"{feed.get('name', url)}: robots.txt does not allow this URL; skipped"]
        _rate_limit(urlparse(url).netloc, float(feed.get("min_seconds_between_requests", 5)))
        response = client.get(url, headers={"User-Agent": USER_AGENT})
        if response.status_code in (401, 403, 429):
            return [], [f"{feed.get('name', url)}: server refused the request ({response.status_code}); skipped"]
        response.raise_for_status()
        rows = _parse(response.text, feed.get("format", "csv"))
        columns = feed.get("columns", {})
        items = []
        for number, row in enumerate(rows, start=1):
            try:
                code = normalize_code(row.get(columns.get("code", "upc")))
                cost = parse_money(row.get(columns.get("cost", "price")))
                if not code or not is_valid_code(code) or cost is None:
                    raise ValueError("missing code or price")
                items.append({
                    "code": code, "cost": cost,
                    "title": str(row.get(columns.get("title", "title")) or "")[:400],
                    "brand": str(row.get(columns.get("brand", "brand")) or "")[:120],
                })
            except Exception as exc:
                problems.append(f"{feed.get('name', url)} row {number}: {exc}")
        return items, problems[:50]
    except Exception as exc:
        return [], [f"{feed.get('name', 'feed')}: {exc}"]
    finally:
        if owns_client:
            client.close()


def _parse(text: str, fmt: str) -> list[dict[str, Any]]:
    if fmt == "json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("products") or data.get("items") or data.get("data") or []
        return [row for row in data if isinstance(row, dict)]
    return list(csv.DictReader(io.StringIO(text)))
