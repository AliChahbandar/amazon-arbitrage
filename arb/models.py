"""SQLite tables (SQLAlchemy 2.0)."""
from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    last_login: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)
    updated_by: Mapped[str] = mapped_column(String(80), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


SUPPLIER_STATUSES = ["not_contacted", "emailed", "replied", "application_sent", "approved", "rejected"]
STATUS_LABELS = {
    "not_contacted": "Not contacted",
    "emailed": "Emailed",
    "replied": "Replied",
    "application_sent": "Application sent",
    "approved": "Approved",
    "rejected": "Rejected",
}


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40), default="distributor")  # distributor | marketplace | retailer | brand
    categories: Mapped[str] = mapped_column(String(200), default="")      # comma-separated category keys
    website: Mapped[str] = mapped_column(String(300), default="")
    account_url: Mapped[str] = mapped_column(String(400), default="")
    contact_url: Mapped[str] = mapped_column(String(400), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    location: Mapped[str] = mapped_column(String(120), default="")
    moq_note: Mapped[str] = mapped_column(String(300), default="")
    requirements: Mapped[str] = mapped_column(Text, default="")
    amazon_policy: Mapped[str] = mapped_column(String(20), default="unknown")   # yes | no | restricted | unknown
    sole_prop_ok: Mapped[str] = mapped_column(String(20), default="unknown")    # yes | no | unknown
    brands: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    verified: Mapped[str] = mapped_column(String(200), default="")              # what was checked, and when
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    is_seed: Mapped[bool] = mapped_column(Boolean, default=False)
    price_includes_shipping: Mapped[bool] = mapped_column(Boolean, default=False)   # e.g. Qogita: delivered price
    product_url: Mapped[str] = mapped_column(String(300), default="")   # link to one product; {code} = its barcode

    status: Mapped[str] = mapped_column(String(30), default="not_contacted", index=True)
    follow_up_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    last_contacted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_contacted_by: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    notes_log: Mapped[list["SupplierNote"]] = relationship(back_populates="supplier", cascade="all, delete-orphan", order_by="SupplierNote.created_at.desc()")
    price_lists: Mapped[list["PriceList"]] = relationship(back_populates="supplier", cascade="all, delete-orphan", order_by="PriceList.uploaded_at.desc()")
    emails: Mapped[list["OutreachEmail"]] = relationship(back_populates="supplier", cascade="all, delete-orphan", order_by="OutreachEmail.created_at.desc()")

    @property
    def category_list(self) -> list[str]:
        return [c for c in (self.categories or "").split(",") if c]

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)


class SupplierNote(Base):
    __tablename__ = "supplier_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    username: Mapped[str] = mapped_column(String(80), default="")
    kind: Mapped[str] = mapped_column(String(30), default="note")   # note | status | email | pricelist
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    supplier: Mapped[Supplier] = relationship(back_populates="notes_log")


class PriceList(Base):
    __tablename__ = "price_lists"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(String(500), default="")
    mapping_name: Mapped[str] = mapped_column(String(120), default="")
    uploaded_by: Mapped[str] = mapped_column(String(80), default="")
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    rows_imported: Mapped[int] = mapped_column(Integer, default=0)
    rows_skipped: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[Any] = mapped_column(JSON, default=list)
    supplier: Mapped[Supplier] = relationship(back_populates="price_lists")


class SupplierItem(Base):
    """One line of a supplier price list or the watchlist: a code and what it costs us."""

    __tablename__ = "supplier_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    price_list_id: Mapped[int | None] = mapped_column(ForeignKey("price_lists.id"), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="pricelist")   # pricelist | watchlist
    code: Mapped[str] = mapped_column(String(20), index=True)              # UPC / EAN / ASIN
    title: Mapped[str] = mapped_column(String(400), default="")
    brand: Mapped[str] = mapped_column(String(120), default="")
    case_pack: Mapped[int] = mapped_column(Integer, default=1)
    case_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    each_cost: Mapped[float] = mapped_column(Float)                        # cost of one supplier unit
    pack_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)   # retail units inside one supplier unit
    moq_units: Mapped[int] = mapped_column(Integer, default=1)
    notes: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    supplier: Mapped[Supplier] = relationship()


class KeepaUpload(Base):
    """One Keepa Pro export uploaded by hand (Product Viewer > export)."""

    __tablename__ = "keepa_uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(300))
    stored_path: Mapped[str] = mapped_column(String(500), default="")
    uploaded_by: Mapped[str] = mapped_column(String(80), default="")
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, index=True)
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    products: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    missing: Mapped[Any] = mapped_column(JSON, default=list)   # fields the export had no column for


class KeepaSnapshot(Base):
    """The newest uploaded Keepa data for one Amazon listing."""

    __tablename__ = "keepa_snapshots"
    asin: Mapped[str] = mapped_column(String(12), primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("keepa_uploads.id"), index=True)
    captured_at: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    monthly_sold: Mapped[int] = mapped_column(Integer, default=0)
    market: Mapped[Any] = mapped_column(JSON)   # MarketData


class KeepaCode(Base):
    """UPC / EAN / ASIN -> listing, for the uploaded Keepa data. `match` is the code without leading zeros."""

    __tablename__ = "keepa_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    match: Mapped[str] = mapped_column(String(20), index=True)
    asin: Mapped[str] = mapped_column(ForeignKey("keepa_snapshots.asin"), index=True)


class ListingCheck(Base):
    """Amazon's own answer to "may our seller account list this ASIN in New condition?" (SP-API Listings
    Restrictions). Kept for a day so the hourly runs do not ask again for every deal."""

    __tablename__ = "listing_checks"
    asin: Mapped[str] = mapped_column(String(12), primary_key=True)
    verdict: Mapped[str] = mapped_column(String(12), default="")          # sell | apply | blocked
    reasons: Mapped[Any] = mapped_column(JSON, default=list)              # Amazon's own wording
    apply_url: Mapped[str] = mapped_column(String(500), default="")       # Seller Central "Apply to sell" link
    checked_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    source: Mapped[str] = mapped_column(String(40), default="")
    triggered_by: Mapped[str] = mapped_column(String(80), default="")
    items_total: Mapped[int] = mapped_column(Integer, default=0)
    deals_total: Mapped[int] = mapped_column(Integer, default=0)
    deals_pass: Mapped[int] = mapped_column(Integer, default=0)
    not_found: Mapped[int] = mapped_column(Integer, default=0)
    new_pass: Mapped[int] = mapped_column(Integer, default=0)   # deals that started passing in this run
    not_sellable: Mapped[int] = mapped_column(Integer, default=0)   # left out: Amazon says our account can't sell them
    errors: Mapped[Any] = mapped_column(JSON, default=list)


class Deal(Base):
    __tablename__ = "deals"
    __table_args__ = (UniqueConstraint("supplier_id", "code", name="uq_deal_supplier_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    supplier_name: Mapped[str] = mapped_column(String(200), default="")
    code: Mapped[str] = mapped_column(String(20), index=True)
    asin: Mapped[str] = mapped_column(String(12), default="", index=True)
    title: Mapped[str] = mapped_column(String(400), default="")
    brand: Mapped[str] = mapped_column(String(120), default="")
    category_key: Mapped[str] = mapped_column(String(40), default="other", index=True)

    status: Mapped[str] = mapped_column(String(10), default="fail", index=True)   # pass | fail | skip
    passing_since: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # when it last started passing
    reasons: Mapped[Any] = mapped_column(JSON, default=list)   # why it failed or was skipped
    flags: Mapped[Any] = mapped_column(JSON, default=list)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    score_parts: Mapped[Any] = mapped_column(JSON, default=dict)

    net_profit: Mapped[float] = mapped_column(Float, default=0.0)
    margin_pct: Mapped[float] = mapped_column(Float, default=0.0)
    roi_pct: Mapped[float] = mapped_column(Float, default=0.0)
    pess_profit: Mapped[float] = mapped_column(Float, default=0.0)
    today_profit: Mapped[float] = mapped_column(Float, default=0.0)
    fbm_profit: Mapped[float] = mapped_column(Float, default=0.0)
    self_prep_profit: Mapped[float] = mapped_column(Float, default=0.0)    # we prep ourselves, 90-day average price
    self_prep_roi_pct: Mapped[float] = mapped_column(Float, default=0.0)
    self_prep_pass: Mapped[bool] = mapped_column(Boolean, default=False)   # the money works only if we prep it
    sale_price: Mapped[float] = mapped_column(Float, default=0.0)      # 90-day average Buy Box
    price_today: Mapped[float] = mapped_column(Float, default=0.0)
    unit_cost: Mapped[float] = mapped_column(Float, default=0.0)       # per Amazon unit, pack adjusted
    landed_cost: Mapped[float] = mapped_column(Float, default=0.0)

    monthly_sold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    my_monthly_share: Mapped[float] = mapped_column(Float, default=0.0)
    fba_offers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amazon_instock_pct: Mapped[float] = mapped_column(Float, default=0.0)
    qty_low: Mapped[int] = mapped_column(Integer, default=0)
    qty_high: Mapped[int] = mapped_column(Integer, default=0)
    qty_suggested: Mapped[int] = mapped_column(Integer, default=0)
    case_pack_amazon_units: Mapped[int] = mapped_column(Integer, default=1)   # Amazon units in one supplier case
    min_order_units: Mapped[int] = mapped_column(Integer, default=1)
    min_order_cost: Mapped[float] = mapped_column(Float, default=0.0)
    months_to_sell: Mapped[float] = mapped_column(Float, default=0.0)

    econ: Mapped[Any] = mapped_column(JSON, default=dict)      # DealEconomics
    market: Mapped[Any] = mapped_column(JSON, default=dict)    # MarketData
    pack: Mapped[Any] = mapped_column(JSON, default=dict)      # PackResolution
    is_sample: Mapped[bool] = mapped_column(Boolean, default=False)

    review_status: Mapped[str] = mapped_column(String(20), default="new", index=True)  # new | approved | rejected | watching
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_by: Mapped[str] = mapped_column(String(80), default="")
    reviewed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class OutreachEmail(Base):
    __tablename__ = "outreach_emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    deal_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)   # set when drafted from a deal
    deal_title: Mapped[str] = mapped_column(String(400), default="")
    template_key: Mapped[str] = mapped_column(String(60), default="")
    to_email: Mapped[str] = mapped_column(String(200), default="")
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)   # draft | sent | failed | marked_sent
    created_by: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    sent_by: Mapped[str] = mapped_column(String(80), default="")
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    supplier: Mapped[Supplier] = relationship(back_populates="emails")


class Activity(Base):
    """Who did what: notes, contacts, approvals, settings changes."""

    __tablename__ = "activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), default="", index=True)
    action: Mapped[str] = mapped_column(String(60), default="")
    entity: Mapped[str] = mapped_column(String(40), default="")
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, index=True)
