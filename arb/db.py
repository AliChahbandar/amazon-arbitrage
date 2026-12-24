"""Database engine, sessions and first-run seeding."""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from typing import Any, Iterator

import yaml
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from .auth import hash_password
from .models import Activity, Base, Setting, Supplier, User
from .paths import config_dir
from .settings import get_env

log = logging.getLogger("arb.db")

_engines: dict[str, Any] = {}


def get_engine(url: str | None = None):
    url = url or get_env().db_url
    if url not in _engines:
        kwargs: dict[str, Any] = {}
        if url.startswith("sqlite"):
            # wait up to 30 s for a lock instead of failing: the dashboard and an automatic run share the file
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        engine = create_engine(url, **kwargs)
        if url.startswith("sqlite") and ":memory:" not in url and url != "sqlite://":
            event.listen(engine, "connect", _sqlite_wal)
        _engines[url] = engine
    return _engines[url]


def _sqlite_wal(dbapi_connection, _record) -> None:
    """Write-ahead logging: pages keep loading while a run writes its results."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def get_sessionmaker(url: str | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(url), expire_on_commit=False)


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    session = get_sessionmaker(url)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:110] or "supplier"


def log_activity(session: Session, username: str, action: str, entity: str = "", entity_id: int | None = None, detail: str = "") -> None:
    session.add(Activity(username=username, action=action, entity=entity, entity_id=entity_id, detail=detail[:2000]))


# ------------------------------------------------------------------ settings
BUSINESS_DEFAULTS: dict[str, str] = {
    "business_name": "",
    "contact_name": "",
    "contact_title": "Owner",
    "address": "",
    "phone": "",
    "email": "",
    "website": "",
    "ein": "",
    "resale_certificate": "",
    "entity_type": "Sole proprietorship",
    "amazon_store_name": "",
    "about": "We are a small e-commerce retailer selling brand-name consumer products through Amazon's FBA program.",
}


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(Setting, key)
    return row.value if row is not None else default


def set_setting(session: Session, key: str, value: Any, username: str = "") -> None:
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value, updated_by=username))
    else:
        row.value = value
        row.updated_by = username


def get_business(session: Session) -> dict[str, str]:
    stored = get_setting(session, "business", {}) or {}
    return {**BUSINESS_DEFAULTS, **stored}


# ------------------------------------------------------------------ seeding
def seed_users(session: Session) -> list[str]:
    """Create the two accounts from `.env` on first run. Existing accounts are never overwritten."""
    env = get_env()
    created = []
    for name, password in ((env.user1_name, env.user1_password), (env.user2_name, env.user2_password)):
        if not name or not password:
            continue
        username = name.strip().lower()
        if session.scalar(select(User).where(User.username == username)) is None:
            session.add(User(username=username, display_name=name.strip(), password_hash=hash_password(password)))
            created.append(username)
    return created


def seed_business(session: Session) -> None:
    if session.get(Setting, "business") is not None:
        return
    env = get_env()
    profile = dict(BUSINESS_DEFAULTS)
    profile.update(
        business_name=env.business_name, address=env.business_address, phone=env.business_phone,
        email=env.business_email or env.smtp_from_email, contact_name=env.user1_name,
    )
    session.add(Setting(key="business", value=profile, updated_by="system"))


def _yes_no(value: Any) -> str:
    """YAML reads a bare yes/no as a boolean; turn it back into the word."""
    if value is True:
        return "yes"
    if value is False:
        return "no"
    return str(value or "unknown")


def seed_suppliers(session: Session) -> int:
    """Load `config/suppliers_seed.yaml`. Adds new suppliers; never touches CRM fields of existing ones."""
    path = config_dir() / "suppliers_seed.yaml"
    if not path.exists():
        return 0
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    added = 0
    for entry in data.get("suppliers", []):
        slug = entry.get("slug") or slugify(entry["name"])
        if session.scalar(select(Supplier).where(Supplier.slug == slug)) is not None:
            continue
        session.add(
            Supplier(
                slug=slug,
                name=entry["name"],
                kind=entry.get("kind", "distributor"),
                categories=",".join(entry.get("categories", [])),
                website=entry.get("website") or "",
                account_url=entry.get("account_url") or "",
                contact_url=entry.get("contact_url") or "",
                email=entry.get("email") or "",
                phone=entry.get("phone") or "",
                location=entry.get("location") or "",
                moq_note=entry.get("moq") or "",
                requirements=entry.get("requirements") or "",
                amazon_policy=_yes_no(entry.get("amazon_policy", "unknown")),
                sole_prop_ok=_yes_no(entry.get("sole_prop_ok", "unknown")),
                brands=", ".join(entry.get("brands", [])),
                notes=entry.get("notes") or "",
                verified=entry.get("verified") or "",
                is_seed=True,
                do_not_contact=bool(entry.get("do_not_contact", False)),
            )
        )
        added += 1
    return added


def get_or_create_supplier(session: Session, name: str, *, is_sample: bool = False, kind: str = "distributor", categories: str = "") -> Supplier:
    slug = slugify(name)
    supplier = session.scalar(select(Supplier).where(Supplier.slug == slug))
    if supplier is None:
        supplier = Supplier(slug=slug, name=name, is_sample=is_sample, kind=kind, categories=categories)
        session.add(supplier)
        session.flush()
    return supplier


# Columns added after the first release: (table, column, SQL type). Added in place so existing data is kept.
ADDED_COLUMNS = [
    ("outreach_emails", "deal_id", "INTEGER"),
    ("outreach_emails", "deal_title", "VARCHAR(400) DEFAULT ''"),
    ("runs", "new_pass", "INTEGER DEFAULT 0"),
    ("runs", "not_sellable", "INTEGER DEFAULT 0"),
    ("deals", "passing_since", "DATETIME"),
    ("deals", "self_prep_profit", "FLOAT DEFAULT 0"),
    ("deals", "self_prep_roi_pct", "FLOAT DEFAULT 0"),
    ("deals", "self_prep_pass", "BOOLEAN DEFAULT 0"),
    ("suppliers", "price_includes_shipping", "BOOLEAN DEFAULT 0"),
    ("suppliers", "product_url", "VARCHAR(300) DEFAULT ''"),
]


def ensure_columns(engine) -> list[str]:
    """Add any column the code expects but an older database file does not have yet."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    added = []
    for table, column, sql_type in ADDED_COLUMNS:
        if table not in inspector.get_table_names():
            continue
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
            added.append(f"{table}.{column}")
    return added


def init_db(url: str | None = None) -> dict[str, Any]:
    """Create tables and seed users, business profile and the supplier database. Safe to call every start."""
    engine = get_engine(url)
    Base.metadata.create_all(engine)
    ensure_columns(engine)
    with session_scope(url) as session:
        users = seed_users(session)
        seed_business(session)
        suppliers = seed_suppliers(session)
    if users:
        log.info("Created accounts: %s", ", ".join(users))
    return {"users_created": users, "suppliers_added": suppliers}
