"""The dashboard: FastAPI + Jinja templates + HTMX. Every page is behind login.

Nothing here buys, lists, ships or emails on its own. The only outbound action is the Send button on an
email draft, handled by `email_send` below.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from ..auth import LoginThrottle, hash_password, new_token, verify_password
from ..config import ConfigError, load_config, save_costs, save_rules
from ..db import (
    BUSINESS_DEFAULTS, get_business, get_sessionmaker, get_setting, init_db, log_activity, session_scope,
    set_setting, slugify,
)
from ..fees import audit_fees
from ..models import (
    STATUS_LABELS, SUPPLIER_STATUSES, Activity, Deal, KeepaUpload, OutreachEmail, PriceList, Run, Supplier,
    SupplierItem, SupplierNote, User, utcnow,
)
from ..outreach import mailer
from ..outreach import templates as email_templates
from .. import eligibility
from ..pipeline import clear_sample_data, ensure_sample_data, quick_check, rescore_deals, run_pipeline, run_slot
from ..scheduler import scheduler
from ..sources.keepa_source import estimate_tokens
from ..planner import candidate_from_deal, plan_order
from ..prep import compare_prep_centers
from ..reports import category_comparison
from ..scoring import WEEKS_PER_MONTH, exceeds_spend_filter
from ..settings import get_env
from ..sources.base import NoMarketData, get_market_source, market_mode
from ..sources.distributor import guess_mapping, import_price_list, list_mappings, load_mapping, read_table
from ..keepa_export import KeepaExportError
from ..sources.keepa_upload import (
    delete_keepa_upload, import_keepa_export, keepa_codes_for_supplier, keepa_upload_summary,
)
from ..paths import uploads_dir

log = logging.getLogger("arb.web")
HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))
throttle = LoginThrottle()
PUBLIC_PATHS = {"/login", "/healthz"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_KEEPA_UPLOAD_BYTES = 50 * 1024 * 1024   # Keepa exports carry many columns


# ------------------------------------------------------------------ template helpers
def fmt_money(value: Any, digits: int = 2) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    text = f"${abs(number):,.{digits}f}"
    return f"−{text}" if number < 0 else text


def fmt_pct(value: Any, digits: int = 0) -> str:
    try:
        return f"{float(value):.{digits}f}%".replace("-", "−")
    except (TypeError, ValueError):
        return ""


def fmt_num(value: Any, digits: int = 0) -> str:
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return ""


def fmt_date(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, dt.datetime):
        value = local_time(value)
        return f"{value:%b} {value.day}, {value:%Y} {value:%H:%M}"
    return f"{value:%b} {value.day}, {value:%Y}"


def local_time(value: dt.datetime) -> dt.datetime:
    """Stored times are UTC without a zone; show them in this computer's time zone."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone().replace(tzinfo=None)


def fmt_when(value: Any) -> str:
    """'14:05' today, 'tomorrow 09:00', or a full date further out."""
    if not value:
        return ""
    local = local_time(value)
    days = (local.date() - dt.datetime.now().date()).days
    if days == 0:
        return f"{local:%H:%M}"
    if days == 1:
        return f"tomorrow {local:%H:%M}"
    return fmt_date(value)


templates.env.filters.update(money=fmt_money, pct=fmt_pct, num=fmt_num, nicedate=fmt_date, when=fmt_when)

ANATOMY_GROUPS = [
    ("cost", "Product cost", ["unit_cost", "sales_tax"]),
    ("logistics", "Freight, prep and inbound", ["freight_to_prep", "prep_fees", "ship_to_amazon", "inbound_placement"]),
    ("amazon", "Amazon fees and storage", ["referral_fee", "fba_fee", "fuel_surcharge", "storage"]),
    ("reserve", "Reserves and plan", ["returns_reserve", "defect_buffer", "seller_plan"]),
]

BREAKDOWN_LINES = [
    ("unit_cost", "Unit cost (pack-size adjusted)"),
    ("sales_tax", "Sales tax on purchase"),
    ("freight_to_prep", "Freight, supplier to prep center"),
    ("prep_fees", "Prep center fees"),
    ("ship_to_amazon", "Shipping, prep center to Amazon"),
    ("inbound_placement", "Inbound placement fee"),
    ("referral_fee", "Referral fee"),
    ("fba_fee", "FBA fulfillment fee"),
    ("fuel_surcharge", "Fuel and logistics surcharge"),
    ("storage", "Storage"),
    ("fbm_shipping", "FBM shipping and packaging"),
    ("fbm_handling", "FBM handling"),
    ("returns_reserve", "Returns reserve"),
    ("defect_buffer", "Defect and damage buffer"),
    ("seller_plan", "Seller plan allocation"),
]


def anatomy(base: dict[str, Any]) -> dict[str, Any]:
    """Where each dollar of the sale price goes: the bar shown on every deal."""
    price = float(base.get("sale_price") or 0)
    groups = [{"key": key, "label": label, "value": round(sum(float(base.get(f) or 0) for f in fields), 2)}
              for key, label, fields in ANATOMY_GROUPS]
    profit = float(base.get("net_profit") or 0)
    scale = max(price, sum(g["value"] for g in groups)) or 1
    for g in groups:
        g["pct"] = round(g["value"] / scale * 100, 2)
    return {"groups": groups, "profit": profit, "profit_pct": round(max(profit, 0) / scale * 100, 2),
            "loss": profit < 0, "price": price}


SCENARIOS = [("base", "90-day average"), ("today", "Today"), ("pessimistic", "Pessimistic"), ("fbm", "If FBM"),
             ("self_prep", "If we prep it")]


def scenario_columns(econ: dict[str, Any]) -> list[tuple[str, str]]:
    """The breakdown columns this deal has. Deals stored before self-prep existed have no self-prep column."""
    return [(key, label) for key, label in SCENARIOS if econ.get(key)]


def scenario_keys(econ: dict[str, Any]) -> list[str]:
    return [key for key, _ in scenario_columns(econ)]


def breakdown_rows(econ: dict[str, Any]) -> list[dict[str, Any]]:
    scenarios = [econ.get(k) or {} for k, _ in scenario_columns(econ)]
    rows = []
    for key, label in BREAKDOWN_LINES:
        values = [float(s.get(key) or 0) for s in scenarios]
        if any(values) or key == "unit_cost":
            rows.append({"label": label, "values": values})
    return rows




def static_url(name: str) -> str:
    """Static file URL with its modification time, so browsers pick up changes after an update."""
    try:
        version = int((HERE / "static" / name).stat().st_mtime)
    except OSError:
        version = 0
    return f"/static/{name}?v={version}"


def product_link(supplier: Any, code: str) -> str:
    """The supplier's page for one product, from the supplier's link pattern ({code} = the barcode); '' if none."""
    pattern = (getattr(supplier, "product_url", "") or "").strip()
    if not pattern or not code or getattr(supplier, "is_sample", False):
        return ""
    return pattern.replace("{code}", quote(str(code).strip(), safe=""))


templates.env.globals.update(anatomy=anatomy, breakdown_rows=breakdown_rows, scenario_columns=scenario_columns,
                             scenario_keys=scenario_keys, product_link=product_link,
                             STATUS_LABELS=STATUS_LABELS, static_url=static_url)


# ------------------------------------------------------------------ app + middleware
@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if market_mode() == "sample":
        try:
            with run_slot() as acquired, session_scope() as session:
                loaded = ensure_sample_data(session)
                has_deals = session.scalar(select(func.count(Deal.id)))
                if acquired and (loaded or not has_deals):
                    run_pipeline(session, load_config(), username="startup")
        except Exception:  # the dashboard must still start if sample loading fails
            log.exception("Could not load sample data")
    else:
        # real use: invented suppliers, prices and deals from an earlier sample run never stay on screen
        try:
            with session_scope() as session:
                removed = clear_sample_data(session)
            if removed:
                log.info("Removed %s sample suppliers and their deals", removed)
        except Exception:
            log.exception("Could not remove sample data")
    scheduler.start()
    try:
        yield
    finally:
        scheduler.stop()


app = FastAPI(title="Arbitrage desk", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")


@app.middleware("http")
async def guard(request: Request, call_next):
    """Login wall and security headers."""
    path = request.url.path
    if not (path in PUBLIC_PATHS or path.startswith("/static/")) and not request.session.get("user"):
        if request.headers.get("hx-request"):
            return Response(status_code=401, headers={"HX-Redirect": "/login"})
        return RedirectResponse("/login", status_code=303)
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; base-uri 'self'",
    )
    if not path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


_env = get_env()
if not _env.session_secret:
    log.warning("SESSION_SECRET is not set; using a temporary one (logins reset on restart). `./run serve` creates one.")
app.add_middleware(
    SessionMiddleware, secret_key=_env.session_secret or secrets.token_urlsafe(48), session_cookie="arb_session",
    max_age=14 * 24 * 3600, same_site="lax", https_only=_env.https_only,
)


def db() -> Session:
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# scope="function": commit before the response is sent. With the default ("request") FastAPI commits after the
# response, so the browser can follow a redirect before the change is saved and land on "no longer exists".
DB = Depends(db, scope="function")


def current_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(status_code=401)
    return user


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = new_token()
        request.session["csrf"] = token
    return token


async def csrf_protect(request: Request) -> None:
    expected = request.session.get("csrf")
    sent = request.headers.get("x-csrf-token")
    if not sent:
        form = await request.form()
        sent = form.get("csrf_token")
    if not expected or not sent or not secrets.compare_digest(str(sent), expected):
        raise HTTPException(status_code=403, detail="Your session expired. Reload the page and try again.")


POST = {"dependencies": [Depends(csrf_protect)]}


def flash(request: Request, message: str, kind: str = "ok") -> None:
    # Assign a new list: the session only notices changes made through item assignment.
    request.session["flash"] = [*request.session.get("flash", []), {"message": message, "kind": kind}]


def take_flashes(request: Request) -> list[dict[str, str]]:
    flashes = list(request.session.get("flash", []))
    if flashes:
        request.session["flash"] = []
    return flashes


def page(request: Request, name: str, session: Session, **context: Any) -> HTMLResponse:
    cfg = load_config()
    mode = market_mode(session)
    context.update(
        request=request, user=request.session.get("user"), csrf=csrf_token(request),
        flashes=take_flashes(request), mock_mode=mode == "sample", market_mode=mode, no_market_data=mode == "none",
        amazon_check_on=eligibility.checking_on(),
        amazon_check_off=mode not in ("sample", "none") and not eligibility.checking_on(),
        cfg=cfg, path=request.url.path,
        follow_up_count=len(mailer.follow_ups_due(session)) if request.session.get("user") else 0,
        today=dt.date.today(),
    )
    return templates.TemplateResponse(request, name, context)


def recalculate(session: Session, user: str, cfg=None) -> bool:
    """Re-price the stored deals after a settings change, from the market data saved with them (no Keepa calls).
    Returns False when a run is already in progress; that run, or the next one, picks the change up."""
    with run_slot() as acquired:
        if not acquired:
            return False
        rescore_deals(session, cfg or load_config(reload=True))
        session.commit()
        return True


BUSY_NOTE = "A run is in progress right now, so the deals will reflect this from the next run."
NEW_DEAL_HOURS = 24


def new_deal_cutoff() -> dt.datetime:
    return utcnow() - dt.timedelta(hours=NEW_DEAL_HOURS)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    if exc.status_code == 401:
        return RedirectResponse("/login", status_code=303)
    message = exc.detail if isinstance(exc.detail, str) else "Something went wrong."
    if request.headers.get("hx-request"):
        return HTMLResponse(f'<div class="notice notice-bad">{message}</div>', status_code=exc.status_code)
    return templates.TemplateResponse(
        request, "error.html", {"request": request, "status": exc.status_code, "message": message,
                                "user": request.session.get("user")}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Anything unplanned: log the detail, show a plain page. Never leak a stack trace to the browser."""
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    message = "The page hit an unexpected problem. The details are in the server log. Go back and try again."
    if request.headers.get("hx-request"):
        return HTMLResponse(f'<div class="notice notice-bad">{message}</div>', status_code=500)
    return templates.TemplateResponse(request, "error.html", {"request": request, "status": 500, "message": message}, status_code=500)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return PlainTextResponse("ok")


# ------------------------------------------------------------------ login
@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    if request.session.get("user"):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "csrf": csrf_token(request), "error": None})


@app.post("/login", response_class=HTMLResponse, **POST)
def login(request: Request, username: str = Form(""), password: str = Form(""), session: Session = DB):
    username = username.strip().lower()
    key = f"{username}|{request.client.host if request.client else ''}"
    error = None
    locked = throttle.seconds_locked(key)
    if locked:
        error = f"Too many attempts. Try again in {locked // 60 + 1} minutes."
    else:
        user = session.scalar(select(User).where(User.username == username))
        # verify against a dummy hash when the user does not exist, so timing does not reveal usernames
        stored = user.password_hash if user else "scrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA==$" + "A" * 43 + "="
        if verify_password(password, stored) and user:
            throttle.record_success(key)
            request.session.clear()
            request.session["user"] = user.username
            request.session["csrf"] = new_token()
            user.last_login = utcnow()
            log_activity(session, user.username, "login")
            return RedirectResponse("/", status_code=303)
        throttle.record_failure(key)
        error = "That name and password do not match."
    return templates.TemplateResponse(
        request, "login.html", {"request": request, "csrf": csrf_token(request), "error": error}, status_code=401)


@app.post("/logout", **POST)
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ------------------------------------------------------------------ deals
SORTS = {
    "net_profit": lambda d: d.net_profit, "margin": lambda d: d.margin_pct, "roi": lambda d: d.roi_pct,
    "pess": lambda d: d.pess_profit, "score": lambda d: d.score, "velocity": lambda d: d.my_monthly_share,
    "price": lambda d: d.sale_price, "spend": lambda d: d.min_order_cost, "title": lambda d: d.title.lower(),
    "bought": lambda d: d.monthly_sold or 0, "self_prep_roi": lambda d: d.self_prep_roi_pct or 0.0,
}
DEFAULT_SORT = "roi"   # the team looks for the best return first


def _min_bought(raw: Any) -> int | None:
    try:
        value = int(float(str(raw).replace(",", "").strip()))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def is_self_prep_winner(deal: Deal) -> bool:
    """Fails with a prep center but the money works when we prep it ourselves."""
    return deal.status != "pass" and bool(deal.self_prep_pass)


def filtered_deals(session: Session, cfg, params) -> tuple[list[Deal], dict[str, Any]]:
    status = params.get("status", "pass")
    category = params.get("category", "")
    supplier = params.get("supplier", "")
    query = (params.get("q") or "").strip().lower()
    sort = params.get("sort", DEFAULT_SORT) if params.get("sort", DEFAULT_SORT) in SORTS else DEFAULT_SORT
    direction = params.get("dir", "asc" if sort == "title" else "desc")
    spend_raw = (params.get("spend_custom") or params.get("spend") or "").strip()
    review = params.get("review", "")
    only_new = params.get("new") == "1"
    min_bought = _min_bought(params.get("min_bought"))
    cutoff = new_deal_cutoff()

    deals = list(session.scalars(select(Deal)).all())
    counts = {s: sum(1 for d in deals if d.status == s) for s in ("pass", "fail", "skip")}
    counts["all"] = len(deals)
    counts["self_prep"] = sum(1 for d in deals if is_self_prep_winner(d))
    counts["watching"] = sum(1 for d in deals if d.status == "pass" and d.review_status == "watching")

    limit: float | None = None
    if spend_raw and spend_raw != "off":
        try:
            limit = float(spend_raw.replace(",", "").replace("$", ""))
        except ValueError:
            limit = None
    elif not spend_raw and cfg.rules.spend_filter.enabled:
        limit = cfg.rules.spend_filter.max_min_order_cost

    out = []
    hidden_by_spend = 0
    for d in deals:
        if status == "self_prep":
            if not is_self_prep_winner(d):
                continue
        elif status != "all" and d.status != status:
            continue
        if min_bought and (d.monthly_sold or 0) < min_bought:
            continue
        if category and d.category_key != category:
            continue
        if supplier and str(d.supplier_id) != supplier:
            continue
        if review and review != "any" and d.review_status != review:
            continue
        if not review and d.review_status == "rejected":
            continue            # rejected deals drop off the list; the Review filter brings them back
        if only_new and not (d.passing_since and d.passing_since >= cutoff):
            continue
        if query and query not in f"{d.title} {d.brand} {d.asin} {d.code} {d.supplier_name}".lower():
            continue
        if limit is not None and exceeds_spend_filter(d.min_order_cost, cfg.rules, limit):
            hidden_by_spend += 1
            continue
        out.append(d)
    out.sort(key=SORTS[sort], reverse=direction != "asc")
    state = {
        "status": status, "category": category, "supplier": supplier, "q": params.get("q", ""), "sort": sort,
        "dir": direction, "spend": spend_raw, "spend_limit": limit, "review": review, "counts": counts,
        "new": "1" if only_new else "", "cutoff": cutoff, "min_bought": min_bought or "",
        "hidden_by_spend": hidden_by_spend,
    }
    return out, state


@app.get("/", response_class=HTMLResponse)
def deals_page(request: Request, session: Session = DB):
    cfg = load_config()
    deals, state = filtered_deals(session, cfg, request.query_params)
    shown = deals[:300]
    suppliers = session.execute(select(Deal.supplier_id, Deal.supplier_name).distinct().order_by(Deal.supplier_name)).all()
    last_run = session.scalar(select(Run).order_by(Run.id.desc()).limit(1))
    passing = [d for d in session.scalars(select(Deal).where(Deal.status == "pass")).all()]
    summary = {
        "best": max(passing, key=lambda d: d.net_profit, default=None),
        "avg_margin": sum(d.margin_pct for d in passing) / len(passing) if passing else 0,
        "avg_roi": sum(d.roi_pct for d in passing) / len(passing) if passing else 0,
        "monthly_profit": sum(d.net_profit * d.my_monthly_share for d in passing),
    }
    summary["new"] = sum(1 for d in passing if d.passing_since and d.passing_since >= state["cutoff"])
    supplier_by_id = {s.id: s for s in session.scalars(select(Supplier)).all()}
    return page(request, "deals.html", session, deals=shown, total=len(deals), state=state, suppliers=suppliers,
                last_run=last_run, summary=summary, supplier_by_id=supplier_by_id, auto=scheduler.status(session, cfg))


def _deal(session: Session, deal_id: int) -> Deal:
    deal = session.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(404, "That deal no longer exists. Reload the page.")
    return deal


def deal_detail_response(request: Request, session: Session, deal: Deal, **extra: Any) -> HTMLResponse:
    """The expandable deal panel: cost breakdown plus the outreach record for the deal's supplier."""
    supplier = session.get(Supplier, deal.supplier_id)
    gated = next((f for f in deal.flags or [] if f.get("key") == "gated_brand"), None)
    brand_entry = email_templates.match_brand(deal.brand) if gated else None
    distributors = []
    if brand_entry:
        by_name = {s.name: s for s in session.scalars(select(Supplier)).all()}
        distributors = [{**d, "supplier": by_name.get(d["name"])} for d in brand_entry.get("distributors", [])]
    emails = session.scalars(
        select(OutreachEmail).where(OutreachEmail.deal_id == deal.id).order_by(OutreachEmail.created_at.desc()).limit(6)
    ).all()
    context = {
        "request": request, "d": deal, "cfg": load_config(), "csrf": csrf_token(request), "weeks_per_month": WEEKS_PER_MONTH,
        "supplier": supplier, "can_contact": bool(supplier and supplier.kind != "watchlist"), "deal_emails": emails,
        "notes": supplier.notes_log[:3] if supplier else [], "brand_entry": brand_entry, "distributors": distributors,
        "today": dt.date.today(), **extra,
    }
    return templates.TemplateResponse(request, "_deal_detail.html", context)


@app.get("/deals/{deal_id}/detail", response_class=HTMLResponse)
def deal_detail(request: Request, deal_id: int, session: Session = DB):
    return deal_detail_response(request, session, _deal(session, deal_id))


@app.post("/deals/{deal_id}/emails", **POST)
def deal_email_create(request: Request, deal_id: int, template_key: str = Form(...), session: Session = DB,
                      user: str = Depends(current_user)):
    """Draft (never send) an email to this deal's supplier, filled in with the item."""
    deal = _deal(session, deal_id)
    supplier = session.get(Supplier, deal.supplier_id)
    if supplier is None or supplier.kind == "watchlist":
        flash(request, "This cost came from the watchlist, so there is no supplier to write to.", "warn")
        return RedirectResponse("/", status_code=303)
    try:
        subject, body = email_templates.draft(
            template_key, get_business(session), supplier, load_config(), brand=deal.brand,
            item_title=deal.title, item_code=deal.code, quantity=deal.qty_suggested,
        )
    except email_templates.TemplateError as exc:
        flash(request, str(exc), "bad")
        return RedirectResponse("/", status_code=303)
    email = OutreachEmail(supplier_id=supplier.id, deal_id=deal.id, deal_title=deal.title, template_key=template_key,
                          to_email=supplier.email, subject=subject, body=body, created_by=user)
    session.add(email)
    session.flush()
    return RedirectResponse(f"/emails/{email.id}", status_code=303)


@app.post("/deals/{deal_id}/supplier-note", response_class=HTMLResponse, **POST)
def deal_supplier_note(request: Request, deal_id: int, body: str = Form(""), session: Session = DB,
                       user: str = Depends(current_user)):
    deal = _deal(session, deal_id)
    supplier = session.get(Supplier, deal.supplier_id)
    if supplier is not None and body.strip():
        session.add(SupplierNote(supplier_id=supplier.id, username=user, kind="note",
                                 body=f"About {deal.title[:80]}: {body.strip()[:3900]}"))
        log_activity(session, user, "note", "supplier", supplier.id, f"{supplier.name}: {body.strip()[:200]}")
        session.flush()
        session.refresh(supplier)
    return deal_detail_response(request, session, deal, note_saved=bool(body.strip()))


@app.post("/deals/{deal_id}/review", response_class=HTMLResponse, **POST)
def deal_review(request: Request, deal_id: int, decision: str = Form(...), note: str = Form(""),
                session: Session = DB, user: str = Depends(current_user)):
    deal = _deal(session, deal_id)
    if decision not in {"approved", "rejected", "watching", "new"}:
        raise HTTPException(400, "Unknown decision.")
    deal.review_status = decision
    deal.review_note = note.strip()[:2000]
    deal.reviewed_by = user
    deal.reviewed_at = utcnow()
    log_activity(session, user, f"deal_{decision}", "deal", deal.id, f"{deal.title[:120]} {('- ' + note.strip()) if note.strip() else ''}")
    session.flush()
    return deal_detail_response(request, session, deal, saved=True)


@app.post("/run", **POST)
def run_now(request: Request, session: Session = DB, user: str = Depends(current_user)):
    cfg = load_config()
    with run_slot() as acquired:
        if not acquired:
            flash(request, "A run is already in progress (it may be the automatic one). The deals update when it finishes.", "warn")
            return RedirectResponse("/", status_code=303)
        return _run_now(request, session, user, cfg)


def _run_now(request: Request, session: Session, user: str, cfg) -> RedirectResponse:
    try:
        if market_mode(session) == "sample":
            ensure_sample_data(session)
        result = run_pipeline(session, cfg, username=user)
        log_activity(session, user, "run", "run", result.id, f"{result.deals_pass} of {result.deals_total} deals pass")
        session.commit()
        kind = "warn" if result.errors else "ok"
        flash(request, f"Run finished: {result.deals_total} deals analysed, {result.deals_pass} pass ({result.new_pass} new), "
                       f"{result.not_found} codes not found, {len(result.errors)} problems."
                       + (f" {result.not_sellable} left out because Amazon says we can't sell them." if result.not_sellable else ""), kind)
    except NoMarketData as exc:
        flash(request, f"Nothing was run. {exc}", "warn")
    except Exception as exc:
        log.exception("Run failed")
        flash(request, f"The run stopped early: {exc}", "bad")
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------ quick check
def deal_view(result) -> SimpleNamespace:
    """A quick-check result shaped like a stored Deal row, so both use the same breakdown template."""
    base = result.econ.base
    return SimpleNamespace(
        id=0, title=result.market.title, brand=result.market.brand, asin=result.market.asin,
        category_key=result.market.category_key, supplier_name="", status=result.status, reasons=result.reasons,
        flags=[f.model_dump() for f in result.flags], score=result.score, score_parts=result.score_parts,
        net_profit=base.net_profit, margin_pct=base.margin_pct, roi_pct=base.roi_pct,
        pess_profit=result.econ.pessimistic.net_profit, unit_cost=result.unit_cost, landed_cost=base.landed_cost,
        my_monthly_share=result.plan.my_monthly_share, qty_low=result.plan.qty_low, qty_high=result.plan.qty_high,
        qty_suggested=result.plan.qty_suggested, min_order_units=result.plan.min_order_units,
        min_order_cost=result.min_order_cost, case_pack_amazon_units=result.plan.order_increment,
        months_to_sell=result.plan.months_to_sell, econ=result.econ.model_dump(mode="json"),
        market=result.market.model_dump(mode="json"), pack=result.pack.model_dump(mode="json"),
        is_sample=result.item.is_sample,
    )


@app.get("/check", response_class=HTMLResponse)
def check_page(request: Request, session: Session = DB):
    examples = [(d.code, d.unit_cost, d.title) for d in session.scalars(select(Deal).order_by(Deal.score.desc()).limit(3)).all()]
    return page(request, "check.html", session, result=None, form={}, examples=examples)


@app.post("/check", response_class=HTMLResponse, **POST)
def check_run(request: Request, code: str = Form(""), cost: str = Form(""), case_pack: str = Form("1"),
              moq: str = Form("1"), session: Session = DB):
    form = {"code": code.strip(), "cost": cost.strip(), "case_pack": case_pack.strip(), "moq": moq.strip()}
    error, result = None, None
    try:
        cost_value = float(cost.replace("$", "").replace(",", ""))
        if cost_value <= 0:
            raise ValueError
    except ValueError:
        error = "Enter your cost for one unit as a number above zero, for example 4.25."
        cost_value = 0.0
    if not error and not code.strip():
        error = "Paste a UPC, EAN or ASIN."
    if not error:
        try:
            found = quick_check(code, cost_value, load_config(), get_market_source(session),
                                case_pack=max(int(float(case_pack or 1)), 1), moq_units=max(int(float(moq or 1)), 1))
            if found is None:
                error = f"{code.strip()} was not found. Check the digits, or try the ASIN instead of the UPC."
            else:
                result = deal_view(found)
        except NoMarketData as exc:
            error = str(exc)
        except Exception as exc:
            log.exception("Quick check failed")
            error = f"The lookup failed: {exc}"
    context = {"request": request, "result": result, "error": error, "form": form, "cfg": load_config(),
               "csrf": csrf_token(request), "weeks_per_month": WEEKS_PER_MONTH}
    if request.headers.get("hx-request"):
        return templates.TemplateResponse(request, "_check_result.html", context)
    return page(request, "check.html", session, examples=[], **{k: v for k, v in context.items() if k not in ("request", "cfg", "csrf")})


# ------------------------------------------------------------------ categories
@app.get("/categories", response_class=HTMLResponse)
def categories_page(request: Request, session: Session = DB):
    cfg = load_config()
    rows = category_comparison(session, cfg)
    return page(request, "categories.html", session, rows=rows, max_potential=max((r.monthly_profit_potential for r in rows), default=0) or 1)


# ------------------------------------------------------------------ prep centers
@app.get("/prep-centers", response_class=HTMLResponse)
def prep_page(request: Request, session: Session = DB):
    cfg = load_config()
    rows = compare_prep_centers(cfg)
    with_bag = {r.center_key: r for r in compare_prep_centers(cfg, needs_polybag=True)}
    usable = [r for r in rows if r.priced and r.eligible]
    default = next((r for r in rows if r.center_key == cfg.costs.default_prep_center), None)
    passing = session.scalars(select(Deal).where(Deal.status == "pass")).all()
    gain_total = sum(float((d.econ or {}).get("cheapest_prep_gain") or 0) * d.my_monthly_share for d in passing)
    return page(request, "prep.html", session, rows=rows, with_bag=with_bag, cheapest=usable[0] if usable else None,
                default=default, gain_total=gain_total)


@app.post("/prep-centers/default", **POST)
def prep_default(request: Request, center: str = Form(...), session: Session = DB, user: str = Depends(current_user)):
    try:
        save_costs({"default_prep_center": center})
        cfg = load_config(reload=True)
        log_activity(session, user, "default_prep_center", "settings", None, center)
        done = recalculate(session, user, cfg)
        flash(request, f"Default prep center is now {cfg.prep_centers[center]['name']}. " + ("Deals were recalculated." if done else BUSY_NOTE))
    except ConfigError as exc:
        flash(request, f"Could not change the default: {exc}", "bad")
    return RedirectResponse("/prep-centers", status_code=303)


@app.post("/prep-centers/assumptions", **POST)
def prep_assumptions(request: Request, assumed_monthly_units: str = Form(...), customer_type: str = Form("wholesale"),
                     session: Session = DB, user: str = Depends(current_user)):
    try:
        save_costs({"prep.assumed_monthly_units": int(float(assumed_monthly_units)), "prep.customer_type": customer_type})
        done = recalculate(session, user)
        log_activity(session, user, "prep_assumptions", "settings", None, f"{assumed_monthly_units} units, {customer_type}")
        flash(request, "Prep assumptions saved. " + ("Deals were recalculated." if done else BUSY_NOTE))
    except (ConfigError, ValueError) as exc:
        flash(request, f"Not saved: {exc}", "bad")
    return RedirectResponse("/prep-centers", status_code=303)


# ------------------------------------------------------------------ order planner
PLAN_POOLS = {"checked": "Deals we checked (Watching or Approved)", "pass": "All passing deals, checked or not"}
CHECKED = ("watching", "approved")


@app.get("/planner", response_class=HTMLResponse)
def planner_page(request: Request, session: Session = DB):
    """What to buy: type what you are willing to spend and get the deals to buy, with links to each product."""
    cfg = load_config()
    params = request.query_params
    amount_raw = (params.get("amount") or "").strip() or str(request.session.get("budget") or "")
    checked_count = session.scalar(select(func.count(Deal.id)).where(Deal.status == "pass", Deal.review_status.in_(CHECKED)))
    include = params.get("include") or request.session.get("plan_from") or ""
    include = "checked" if include in CHECKED else include       # older links named one review status
    if include not in PLAN_POOLS:
        include = "checked" if checked_count else "pass"
    default_weeks = cfg.rules.planner.max_weeks_of_stock
    try:
        weeks = float(params.get("weeks") or default_weeks)
    except ValueError:
        weeks = default_weeks
    weeks = weeks if 1 <= weeks <= 104 else default_weeks
    min_bought_raw = params.get("min_bought")
    if min_bought_raw is None:
        min_bought_raw = request.session.get("plan_min_bought", cfg.rules.planner.min_bought_per_month)
    min_bought = _min_bought(min_bought_raw) or 0
    default_share = cfg.rules.planner.max_share_per_item_pct
    try:
        max_share = float(params.get("share") or default_share)
    except ValueError:
        max_share = default_share
    max_share = max_share if 1 <= max_share <= 100 else default_share
    plan, error, deals_by_id, suppliers, too_slow = None, None, {}, {}, 0
    if amount_raw:
        try:
            amount = float(amount_raw.replace("$", "").replace(",", ""))
            if amount <= 0:
                raise ValueError
        except ValueError:
            error = "Enter an amount above zero, for example 2000."
        else:
            query = select(Deal).where(Deal.status == "pass", Deal.review_status != "rejected")
            if include == "checked":
                query = query.where(Deal.review_status.in_(CHECKED))
            pool = session.scalars(query).all()
            deals = [d for d in pool if (d.monthly_sold or 0) >= min_bought]
            too_slow = len(pool) - len(deals)
            plan = plan_order([candidate_from_deal(d) for d in deals], amount, cfg, max_weeks=weeks, max_share_pct=max_share)
            deals_by_id = {d.id: d for d in deals}
            ids = {deals_by_id[line.deal_id].supplier_id for line in plan.lines}
            suppliers = {s.id: s for s in session.scalars(select(Supplier).where(Supplier.id.in_(ids)))} if ids else {}
            plan.lines.sort(key=lambda line: (-(deals_by_id[line.deal_id].monthly_sold or 0), -line.spend))
            request.session["budget"], request.session["plan_from"] = f"{amount:g}", include
            request.session["plan_min_bought"] = min_bought
    return page(request, "planner.html", session, plan=plan, error=error, amount=amount_raw, weeks=weeks,
                min_bought=min_bought, too_slow=too_slow, max_share=max_share,
                include=include, pools=PLAN_POOLS, checked_count=checked_count, deals_by_id=deals_by_id,
                suppliers=suppliers, weeks_per_month=WEEKS_PER_MONTH)


# ------------------------------------------------------------------ suppliers + outreach CRM
@app.get("/suppliers", response_class=HTMLResponse)
def suppliers_page(request: Request, session: Session = DB):
    params = request.query_params
    category, status, sole, q = params.get("category", ""), params.get("status", ""), params.get("sole", ""), (params.get("q") or "").lower()
    suppliers = [s for s in session.scalars(select(Supplier).order_by(Supplier.name)).all() if s.kind != "watchlist"]
    counts = {key: sum(1 for s in suppliers if s.status == key) for key in SUPPLIER_STATUSES}
    rows = []
    for s in suppliers:
        if category and category not in s.category_list:
            continue
        if status and s.status != status:
            continue
        if sole == "1" and s.sole_prop_ok not in ("yes", "likely"):
            continue
        if q and q not in f"{s.name} {s.brands} {s.notes} {s.location}".lower():
            continue
        rows.append(s)
    # Most useful first: says yes to Amazon sellers, workable for sole proprietors, verified on their own site.
    rows.sort(key=lambda s: (
        s.is_sample, s.do_not_contact, {"yes": 0, "restricted": 1, "unknown": 2, "no": 3}.get(s.amazon_policy, 2),
        {"yes": 0, "likely": 1, "unknown": 2, "no": 3}.get(s.sole_prop_ok, 2), s.verified.startswith("unverified"), s.name.lower(),
    ))
    brand_q = params.get("brand", "")
    lookup = email_templates.load_brand_lookup()
    by_name = {s.name: s for s in suppliers}
    return page(request, "suppliers.html", session, suppliers=rows, counts=counts, total=len(suppliers),
                state={"category": category, "status": status, "sole": sole, "q": params.get("q", ""), "brand": brand_q},
                follow_ups=mailer.follow_ups_due(session), statuses=SUPPLIER_STATUSES,
                brands=email_templates.find_brand(brand_q) if brand_q else [], brand_meta=lookup.get("meta", {}),
                all_brands=[b["brand"] for b in lookup.get("brands", [])], by_name=by_name,
                sent=mailer.sent_counts(session, load_config()))


@app.post("/suppliers", **POST)
def supplier_create(request: Request, name: str = Form(...), website: str = Form(""), categories: list[str] = Form([]),
                    email: str = Form(""), notes: str = Form(""), session: Session = DB, user: str = Depends(current_user)):
    name = name.strip()
    if not name:
        flash(request, "Give the supplier a name.", "bad")
        return RedirectResponse("/suppliers", status_code=303)
    slug = slugify(name)
    if session.scalar(select(Supplier).where(Supplier.slug == slug)) is not None:
        flash(request, f"{name} is already in the list.", "warn")
        return RedirectResponse("/suppliers", status_code=303)
    cfg = load_config()
    supplier = Supplier(slug=slug, name=name, website=website.strip(), email=email.strip(), notes=notes.strip(),
                        categories=",".join(c for c in categories if c in cfg.categories), verified=f"Added by {user}")
    session.add(supplier)
    session.flush()
    log_activity(session, user, "supplier_added", "supplier", supplier.id, name)
    return RedirectResponse(f"/suppliers/{supplier.id}", status_code=303)


def _supplier(session: Session, supplier_id: int) -> Supplier:
    supplier = session.get(Supplier, supplier_id)
    if supplier is None:
        raise HTTPException(404, "That supplier is not in the list.")
    return supplier


@app.get("/suppliers/{supplier_id}", response_class=HTMLResponse)
def supplier_page(request: Request, supplier_id: int, session: Session = DB):
    supplier = _supplier(session, supplier_id)
    items = session.scalar(select(func.count(SupplierItem.id)).where(SupplierItem.supplier_id == supplier.id))
    deals = session.scalars(select(Deal).where(Deal.supplier_id == supplier.id).order_by(Deal.net_profit.desc()).limit(8)).all()
    deal_counts = {
        "pass": session.scalar(select(func.count(Deal.id)).where(Deal.supplier_id == supplier.id, Deal.status == "pass")),
        "total": session.scalar(select(func.count(Deal.id)).where(Deal.supplier_id == supplier.id)),
    }
    cfg = load_config()
    codes = keepa_codes_for_supplier(session, supplier.id)
    keepa = {"codes": len(codes), "parts": len(code_parts(codes, cfg.rules.keepa_upload.codes_per_file)),
             "per_file": cfg.rules.keepa_upload.codes_per_file, "fresh_days": cfg.rules.keepa_upload.max_age_days}
    return page(request, "supplier_detail.html", session, s=supplier, statuses=SUPPLIER_STATUSES, item_count=items, keepa=keepa,
                deals=deals, deal_counts=deal_counts, mappings=list_mappings(), email_templates=email_templates.TEMPLATES,
                business_missing=email_templates.missing_business_fields(get_business(session)),
                smtp_ready=get_env().smtp_configured)


@app.post("/suppliers/{supplier_id}/update", **POST)
def supplier_update(request: Request, supplier_id: int, status: str = Form(...), follow_up_date: str = Form(""),
                    email: str = Form(""), phone: str = Form(""), website: str = Form(""), moq_note: str = Form(""),
                    amazon_policy: str = Form("unknown"), sole_prop_ok: str = Form("unknown"), notes: str = Form(""),
                    do_not_contact: str = Form(""), price_includes_shipping: str = Form(""),
                    product_url: Optional[str] = Form(None), session: Session = DB,
                    user: str = Depends(current_user)):
    supplier = _supplier(session, supplier_id)
    if status not in SUPPLIER_STATUSES:
        raise HTTPException(400, "Unknown status.")
    if status != supplier.status:
        session.add(SupplierNote(supplier_id=supplier.id, username=user, kind="status",
                                 body=f"Status: {supplier.status_label} to {STATUS_LABELS[status]}"))
        log_activity(session, user, "supplier_status", "supplier", supplier.id, f"{supplier.name}: {STATUS_LABELS[status]}")
        supplier.status = status
    try:
        supplier.follow_up_date = dt.date.fromisoformat(follow_up_date) if follow_up_date else None
    except ValueError:
        flash(request, "The follow-up date was not understood and was left unchanged.", "warn")
    blocked = do_not_contact == "1"
    if blocked != supplier.do_not_contact:
        session.add(SupplierNote(supplier_id=supplier.id, username=user, kind="status",
                                 body="Marked do-not-contact" if blocked else "Do-not-contact removed"))
        supplier.do_not_contact = blocked
    supplier.email, supplier.phone, supplier.website = email.strip(), phone.strip(), website.strip()
    supplier.moq_note, supplier.notes = moq_note.strip(), notes.strip()
    if product_url is not None:
        url = product_url.strip()
        supplier.product_url = url if url.startswith(("https://", "http://")) or not url else supplier.product_url
    supplier.amazon_policy = amazon_policy if amazon_policy in {"yes", "no", "restricted", "unknown"} else "unknown"
    supplier.sole_prop_ok = sole_prop_ok if sole_prop_ok in {"yes", "likely", "no", "unknown"} else "unknown"
    delivered = price_includes_shipping == "1"
    if delivered != bool(supplier.price_includes_shipping):
        supplier.price_includes_shipping = delivered
        session.add(SupplierNote(supplier_id=supplier.id, username=user, kind="status",
                                 body="Prices include shipping to us" if delivered else "Prices do not include shipping"))
        session.flush()
        flash(request, "Supplier saved. Deals were recalculated." if recalculate(session, user) else f"Supplier saved. {BUSY_NOTE}")
        return RedirectResponse(f"/suppliers/{supplier.id}", status_code=303)
    flash(request, "Supplier saved.")
    return RedirectResponse(f"/suppliers/{supplier.id}", status_code=303)


@app.post("/suppliers/{supplier_id}/notes", **POST)
def supplier_note(request: Request, supplier_id: int, body: str = Form(""), session: Session = DB,
                  user: str = Depends(current_user)):
    supplier = _supplier(session, supplier_id)
    if body.strip():
        session.add(SupplierNote(supplier_id=supplier.id, username=user, kind="note", body=body.strip()[:4000]))
        log_activity(session, user, "note", "supplier", supplier.id, f"{supplier.name}: {body.strip()[:200]}")
    return RedirectResponse(f"/suppliers/{supplier.id}#log", status_code=303)


@app.post("/suppliers/{supplier_id}/pricelist", **POST)
async def supplier_pricelist(request: Request, supplier_id: int, file: UploadFile = File(...), mapping: str = Form(""),
                             session: Session = DB, user: str = Depends(current_user)):
    supplier = _supplier(session, supplier_id)
    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename or "pricelist").name)[-120:]
    if Path(filename).suffix.lower() not in {".csv", ".xlsx", ".xlsm", ".tsv", ".txt"}:
        flash(request, "Upload a .csv or .xlsx price list.", "bad")
        return RedirectResponse(f"/suppliers/{supplier.id}#pricelists", status_code=303)
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        flash(request, "That file is over 15 MB. Split it and upload the parts.", "bad")
        return RedirectResponse(f"/suppliers/{supplier.id}#pricelists", status_code=303)
    folder = uploads_dir() / supplier.slug
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{dt.datetime.now():%Y%m%d-%H%M%S}_{filename}"
    path.write_bytes(data)
    try:
        if mapping:
            column_mapping = load_mapping(mapping)
        else:
            column_mapping = guess_mapping(list(read_table(path).columns), supplier=supplier.name)
        record, result = import_price_list(session, supplier, path, column_mapping, username=user, mapping_name=mapping or "guessed")
        log_activity(session, user, "pricelist_import", "supplier", supplier.id, f"{supplier.name}: {record.rows_imported} items from {filename}")
        if supplier.status in ("not_contacted", "emailed", "replied", "application_sent"):
            session.add(SupplierNote(supplier_id=supplier.id, username=user, kind="status", body="Price list received"))
        session.commit()   # before the background run starts, so it sees the new items
        flash(request, f"Imported {record.rows_imported} of {record.rows_total} rows; {record.rows_skipped} skipped. "
                       f"{after_upload_note(scheduler.run_soon())}", "warn" if record.rows_skipped else "ok")
    except Exception as exc:
        path.unlink(missing_ok=True)
        flash(request, f"The price list could not be imported: {exc}", "bad")
    return RedirectResponse(f"/suppliers/{supplier.id}#pricelists", status_code=303)


def after_upload_note(started: bool) -> str:
    if not started:
        return "Run the deal finder to see the results."
    check = (" and checks each deal on Amazon, leaving out anything our account can't sell"
             if eligibility.checking_on() else "")
    return f"The deal finder is running now{check}. Refresh Deals in a few minutes."


def code_parts(codes: list[str], size: int) -> list[list[str]]:
    """Split a code list into files Keepa's Product Viewer takes in one paste."""
    size = max(int(size), 1)
    return [codes[start:start + size] for start in range(0, len(codes), size)]


@app.get("/suppliers/{supplier_id}/keepa-codes.txt")
def supplier_keepa_codes(supplier_id: int, part: int = 1, fresh: str = "", session: Session = DB):
    """The supplier's UPC / EAN / ASIN codes, one per line, to paste into Keepa's Product Viewer."""
    supplier = _supplier(session, supplier_id)
    cfg = load_config()
    days = cfg.rules.keepa_upload.max_age_days if fresh == "1" else None
    parts = code_parts(keepa_codes_for_supplier(session, supplier.id, skip_fresh_days=days), cfg.rules.keepa_upload.codes_per_file)
    if parts and not 1 <= part <= len(parts):
        raise HTTPException(404, f"There are only {len(parts)} parts.")
    chosen = parts[part - 1] if parts else []
    suffix = f"-part{part}" if len(parts) > 1 else ""
    return PlainTextResponse("\n".join(chosen) + ("\n" if chosen else ""), headers={
        "Content-Disposition": f'attachment; filename="{supplier.slug}-keepa-codes{suffix}.txt"',
    })


@app.post("/settings/keepa", **POST)
async def keepa_upload(request: Request, file: UploadFile = File(...), session: Session = DB, user: str = Depends(current_user)):
    filename = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename or "keepa").name)[-120:]
    if Path(filename).suffix.lower() not in {".csv", ".xlsx", ".xlsm", ".tsv", ".txt"}:
        flash(request, "Upload the .csv or .xlsx file Keepa's Product Viewer exports.", "bad")
        return RedirectResponse("/settings#keepa", status_code=303)
    data = await file.read(MAX_KEEPA_UPLOAD_BYTES + 1)
    if len(data) > MAX_KEEPA_UPLOAD_BYTES:
        flash(request, "That file is over 50 MB. Export fewer products at a time and upload each file.", "bad")
        return RedirectResponse("/settings#keepa", status_code=303)
    folder = uploads_dir() / "keepa"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{dt.datetime.now():%Y%m%d-%H%M%S}_{filename}"
    path.write_bytes(data)
    try:
        record = await run_in_threadpool(
            import_keepa_export, session, path, load_config(), filename=filename, username=user, stored_path=str(path),
        )
        log_activity(session, user, "keepa_upload", "keepa_upload", record.id, f"{record.products} products from {filename}")
        session.commit()
        note = f" {record.skipped} rows had no ASIN or price and were skipped." if record.skipped else ""
        flash(request, f"Loaded {record.products} products from {filename}.{note} {after_upload_note(scheduler.run_soon())}",
              "warn" if record.skipped else "ok")
    except KeepaExportError as exc:
        session.rollback()
        path.unlink(missing_ok=True)
        flash(request, str(exc), "bad")
    except Exception as exc:
        session.rollback()
        path.unlink(missing_ok=True)
        log.exception("Keepa upload failed")
        flash(request, f"The Keepa file could not be read: {exc}", "bad")
    return RedirectResponse("/settings#keepa", status_code=303)


@app.post("/settings/keepa/{upload_id}/delete", **POST)
def keepa_upload_delete(request: Request, upload_id: int, session: Session = DB, user: str = Depends(current_user)):
    record = session.get(KeepaUpload, upload_id)
    if record is None:
        raise HTTPException(404, "That upload no longer exists. Reload the page.")
    filename = record.filename
    delete_keepa_upload(session, upload_id)
    log_activity(session, user, "keepa_upload_deleted", "keepa_upload", upload_id, filename)
    session.commit()
    flash(request, f"Removed {filename} and the Keepa data only it held.")
    return RedirectResponse("/settings#keepa", status_code=303)


@app.get("/brands", response_class=HTMLResponse)
def brand_lookup(request: Request, brand: str = "", session: Session = DB):
    suppliers = {s.name: s for s in session.scalars(select(Supplier)).all()}
    return templates.TemplateResponse(request, "_brands.html", {
        "request": request, "brands": email_templates.find_brand(brand) if brand.strip() else [], "query": brand,
        "by_name": suppliers, "brand_meta": email_templates.load_brand_lookup().get("meta", {}),
    })


# ------------------------------------------------------------------ email drafts (send only on click)
@app.post("/suppliers/{supplier_id}/emails", **POST)
def email_create(request: Request, supplier_id: int, template_key: str = Form(...), brand: str = Form(""),
                 session: Session = DB, user: str = Depends(current_user)):
    supplier = _supplier(session, supplier_id)
    try:
        subject, body = email_templates.draft(template_key, get_business(session), supplier, load_config(), brand=brand)
    except email_templates.TemplateError as exc:
        flash(request, str(exc), "bad")
        return RedirectResponse(f"/suppliers/{supplier.id}", status_code=303)
    email = OutreachEmail(supplier_id=supplier.id, template_key=template_key, to_email=supplier.email, subject=subject,
                          body=body, created_by=user)
    session.add(email)
    session.flush()
    return RedirectResponse(f"/emails/{email.id}", status_code=303)


def _email(session: Session, email_id: int) -> OutreachEmail:
    email = session.get(OutreachEmail, email_id)
    if email is None:
        raise HTTPException(404, "That draft no longer exists.")
    return email


@app.get("/emails/{email_id}", response_class=HTMLResponse)
def email_page(request: Request, email_id: int, session: Session = DB):
    email = _email(session, email_id)
    supplier = _supplier(session, email.supplier_id)
    cfg = load_config()
    return page(request, "email.html", session, e=email, s=supplier,
                problems=mailer.send_problems(session, email, supplier, get_env(), cfg) if email.status in ("draft", "failed") else [],
                sent=mailer.sent_counts(session, cfg), footer=email_templates.footer(get_business(session)),
                template_label=email_templates.ALL_TEMPLATES.get(email.template_key, email.template_key))


@app.post("/emails/{email_id}/save", **POST)
def email_save(request: Request, email_id: int, to_email: str = Form(""), subject: str = Form(""), body: str = Form(""),
               session: Session = DB, user: str = Depends(current_user)):
    email = _email(session, email_id)
    if email.status in ("sent", "marked_sent"):
        flash(request, "This email was already sent and can no longer be edited.", "warn")
    else:
        email.to_email, email.subject = to_email.strip(), " ".join(subject.split())
        email.body = email_templates.with_footer(body.replace("\r\n", "\n"), get_business(session))
        email.status = "draft"
        flash(request, "Draft saved.")
    return RedirectResponse(f"/emails/{email.id}", status_code=303)


@app.post("/emails/{email_id}/send", **POST)
def email_send(request: Request, email_id: int, session: Session = DB, user: str = Depends(current_user)):
    """The only place an email leaves the system: a logged-in person clicked Send on this one draft."""
    email = _email(session, email_id)
    try:
        mailer.send_email(session, email.id, user, get_env(), load_config())
        flash(request, f"Sent to {email.to_email}. A follow-up reminder is set.")
    except mailer.SendBlocked as exc:
        session.commit()
        flash(request, f"Not sent. {exc}", "bad")
    return RedirectResponse(f"/emails/{email.id}", status_code=303)


@app.post("/emails/{email_id}/mark-sent", **POST)
def email_mark_sent(request: Request, email_id: int, session: Session = DB, user: str = Depends(current_user)):
    email = _email(session, email_id)
    if email.status in ("sent", "marked_sent"):
        flash(request, "Already recorded as sent.", "warn")
    else:
        mailer.mark_sent_manually(session, email.id, user, load_config())
        flash(request, "Recorded as sent by hand. A follow-up reminder is set.")
    return RedirectResponse(f"/emails/{email.id}", status_code=303)


@app.post("/emails/{email_id}/delete", **POST)
def email_delete(request: Request, email_id: int, session: Session = DB, user: str = Depends(current_user)):
    email = _email(session, email_id)
    supplier_id = email.supplier_id
    if email.status in ("sent", "marked_sent"):
        flash(request, "Sent emails are kept as a record.", "warn")
        return RedirectResponse(f"/emails/{email.id}", status_code=303)
    session.delete(email)
    flash(request, "Draft deleted.")
    return RedirectResponse(f"/suppliers/{supplier_id}", status_code=303)


# ------------------------------------------------------------------ settings
RULE_FIELDS: list[tuple[str, str, str, str]] = [
    ("thresholds.min_net_profit", "Minimum net profit per unit ($)", "float", "A deal must clear this after every cost. 0 = only the percentages count."),
    ("thresholds.min_roi_pct", "Minimum ROI (%)", "float", "Net profit divided by landed cost."),
    ("thresholds.min_margin_pct", "Minimum net margin (%)", "float", "Net profit divided by sale price."),
    ("thresholds.require_pessimistic_profit", "Must still profit in the pessimistic case", "bool", "90-day low price, twice the time to sell, seasonal markdown."),
    ("thresholds.fast_seller_monthly_sold", "Fast sellers: bought per month at least", "int", "All sellers together, from Keepa. These products only need the lower ROI and margin below. 0 turns this off."),
    ("thresholds.fast_seller_min_roi_pct", "Fast sellers: minimum ROI (%)", "float", "Never stricter than the normal minimum."),
    ("thresholds.fast_seller_min_margin_pct", "Fast sellers: minimum net margin (%)", "float", ""),
    ("skip_rules.max_amazon_instock_pct_90d", "Skip if Amazon was in stock more than (% of 90 days)", "float", ""),
    ("skip_rules.max_fba_offers", "Skip if more FBA offers than", "int", ""),
    ("skip_rules.max_price_drop_pct_90d", "Skip if price dropped more than (% vs 90-day average)", "float", ""),
    ("skip_rules.min_monthly_sales", "Skip if fewer known sales a month than", "int", "1 skips listings with no sign of a sale in 30 days"),
    ("buy_quantity.weeks_of_stock_min", "Weeks of stock, low end", "float", ""),
    ("buy_quantity.weeks_of_stock_max", "Weeks of stock, high end", "float", ""),
    ("spend_filter.enabled", "Spend filter on by default", "bool", "Hides deals whose minimum order costs more than the amount below."),
    ("spend_filter.max_min_order_cost", "Spend filter amount ($)", "float", ""),
    ("planner.max_weeks_of_stock", "Order planner: most weeks of stock in one item", "float", ""),
    ("planner.concentration_warning_pct", "Order planner: warn when one item takes more than (% of spend)", "float", ""),
    ("keepa_upload.max_age_days", "Warn when uploaded Keepa data is older than (days)", "int", "Prices move. Export the codes from Keepa again before ordering."),
]
COST_FIELDS: list[tuple[str, str, str, str]] = [
    ("sales_tax.has_resale_certificate", "We have a resale certificate", "bool", "When off, the prep center's state sales tax is added to every purchase."),
    ("freight.supplier_to_prep_per_lb", "Freight, supplier to prep center ($ per lb)", "float", ""),
    ("freight.prep_to_amazon_per_lb", "Shipping, prep center to Amazon ($ per lb)", "float", ""),
    ("lead_time.supplier_to_prep_days", "Days: supplier to prep center", "int", ""),
    ("lead_time.prep_turnaround_days", "Days: prep turnaround", "int", ""),
    ("lead_time.prep_to_amazon_days", "Days: prep center to Amazon", "int", ""),
    ("lead_time.amazon_checkin_days", "Days: Amazon check-in", "int", ""),
    ("reserves.returns_reserve_pct_default", "Returns reserve (% of sale price)", "float", "Toys use 4% from the category settings."),
    ("reserves.defect_buffer_pct", "Defect and damage buffer (% of unit cost)", "float", ""),
    ("seller_plan.expected_monthly_units", "Units per month the $39.99 plan fee is spread over", "int", ""),
    ("scenario.pessimistic_time_multiplier", "Pessimistic case: time to sell multiplied by", "float", ""),
    ("self_prep.supplies_per_unit", "Self-prep: supplies per unit ($)", "float", "Labels, bags, boxes and tape when we prep it ourselves."),
    ("self_prep.labor_per_unit", "Self-prep: our time per unit ($)", "float", "0 leaves our own time out of the self-prep numbers."),
    ("self_prep.sales_tax_pct", "Self-prep: our sales tax (%)", "float", "Only used while we have no resale certificate. Riverview, FL is 7.5%."),
    ("outreach.max_emails_per_hour", "Email limit per hour", "int", ""),
    ("outreach.max_emails_per_day", "Email limit per day", "int", ""),
    ("outreach.follow_up_after_days", "Remind me to follow up after (days)", "int", ""),
]


def _value(obj: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        obj = getattr(obj, part)
    return obj


def _parse_fields(form, fields: list[tuple[str, str, str, str]]) -> tuple[dict[str, Any], list[str]]:
    updates, errors = {}, []
    for dotted, label, kind, _ in fields:
        raw = form.get(dotted)
        if kind == "bool":
            updates[dotted] = raw == "1"
            continue
        if raw is None or str(raw).strip() == "":
            errors.append(f"{label}: enter a value.")
            continue
        try:
            number = float(str(raw).replace(",", "").replace("$", "").replace("%", ""))
            updates[dotted] = int(number) if kind == "int" else number
        except ValueError:
            errors.append(f"{label}: '{raw}' is not a number.")
    return updates, errors


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, session: Session = DB):
    cfg = load_config()
    env = get_env()
    return page(request, "settings.html", session, business=get_business(session), business_fields=list(BUSINESS_DEFAULTS),
                rule_fields=[(d, l, k, h, _value(cfg.rules, d)) for d, l, k, h in RULE_FIELDS],
                cost_fields=[(d, l, k, h, _value(cfg.costs, d)) for d, l, k, h in COST_FIELDS],
                weights=cfg.rules.scoring.weights, fee_audit=audit_fees(cfg.fees), env=env, keepa=keepa_upload_summary(session),
                users=session.scalars(select(User).order_by(User.username)).all(),
                auto=scheduler.status(session, cfg), keepa_load=keepa_load(session, cfg))


KEEPA_SMALLEST_PLAN_PER_DAY = 20 * 60 * 24   # the smallest Keepa plan refills about 20 tokens a minute


def keepa_load(session: Session, cfg) -> dict[str, Any]:
    """Rough Keepa token use of the automatic runs, to show beside the interval setting."""
    query = select(func.count(func.distinct(SupplierItem.code))).join(Supplier, SupplierItem.supplier_id == Supplier.id)
    if market_mode(session) != "sample":
        query = query.where(Supplier.is_sample.is_(False))
    codes = session.scalar(query) or 0
    per_run = estimate_tokens(codes, buybox=True, offers=None)
    runs_per_day = 24 * 60 / cfg.rules.schedule.every_minutes
    per_day = int(per_run * runs_per_day)
    return {"codes": codes, "per_run": per_run, "per_day": per_day, "runs_per_day": runs_per_day,
            "smallest_plan_per_day": KEEPA_SMALLEST_PLAN_PER_DAY,
            "over": per_day > KEEPA_SMALLEST_PLAN_PER_DAY}


@app.post("/settings/amazon-check/reset", **POST)
def amazon_check_reset(request: Request, session: Session = DB, user: str = Depends(current_user)):
    """Forget Amazon's stored answers (after a brand approval comes through), so the next run asks again."""
    count = eligibility.forget_all(session)
    log_activity(session, user, "amazon_check_reset", "settings", None, f"{count} stored Amazon approval answers cleared")
    session.commit()
    started = scheduler.run_soon()
    flash(request, f"Cleared {count} stored Amazon answers. "
                   + ("The deal finder is running now and asks Amazon again about every deal."
                      if started else "The next run asks Amazon again about every deal."), "ok")
    return RedirectResponse("/settings", status_code=303)


@app.post("/settings/schedule", **POST)
async def settings_schedule(request: Request, session: Session = DB, user: str = Depends(current_user)):
    form = await request.form()
    enabled = form.get("enabled") == "1"
    try:
        minutes = int(float(str(form.get("every_minutes", "")).strip()))
    except ValueError:
        flash(request, "Minutes between runs: enter a whole number.", "bad")
        return RedirectResponse("/settings#schedule", status_code=303)
    try:
        save_rules({"schedule.enabled": enabled, "schedule.every_minutes": minutes})
    except ConfigError as exc:
        flash(request, f"Not saved: {exc.args[0] if exc.args else exc}. Use 15 to 1440 minutes.", "bad")
        return RedirectResponse("/settings#schedule", status_code=303)
    log_activity(session, user, "settings_schedule", "settings", None, f"{'on' if enabled else 'off'}, every {minutes} minutes")
    if enabled:
        flash(request, f"Automatic runs are on, every {minutes} minutes while the dashboard is running.")
    else:
        flash(request, "Automatic runs are off. Press \"Run the deal finder\" on the Deals page to run by hand.")
    return RedirectResponse("/settings#schedule", status_code=303)


@app.post("/settings/business", **POST)
async def settings_business(request: Request, session: Session = DB, user: str = Depends(current_user)):
    form = await request.form()
    profile = {key: str(form.get(key, "")).strip()[:600] for key in BUSINESS_DEFAULTS}
    set_setting(session, "business", profile, user)
    log_activity(session, user, "settings_business", "settings")
    flash(request, "Business details saved. New email drafts will use them.")
    return RedirectResponse("/settings#business", status_code=303)


@app.post("/settings/rules", **POST)
async def settings_rules(request: Request, session: Session = DB, user: str = Depends(current_user)):
    form = await request.form()
    updates, errors = _parse_fields(form, RULE_FIELDS)
    weights = {}
    for key in ("margin", "roi", "velocity", "competition", "stability"):
        try:
            weights[f"scoring.weights.{key}"] = float(form.get(f"weight_{key}", ""))
        except ValueError:
            errors.append(f"Score weight for {key}: enter a number.")
    if not errors:
        try:
            save_rules({**updates, **weights})
            done = await run_in_threadpool(recalculate, session, user)   # keep the page responsive for the other user
            log_activity(session, user, "settings_rules", "settings")
            flash(request, "Rules saved. " + ("Deals were recalculated." if done else BUSY_NOTE))
        except ConfigError as exc:
            errors.append(str(exc))
    for error in errors:
        flash(request, error, "bad")
    return RedirectResponse("/settings#rules", status_code=303)


@app.post("/settings/costs", **POST)
async def settings_costs(request: Request, session: Session = DB, user: str = Depends(current_user)):
    form = await request.form()
    updates, errors = _parse_fields(form, COST_FIELDS)
    if not errors:
        try:
            save_costs(updates)
            done = await run_in_threadpool(recalculate, session, user)   # keep the page responsive for the other user
            log_activity(session, user, "settings_costs", "settings")
            flash(request, "Costs saved. " + ("Deals were recalculated." if done else BUSY_NOTE))
        except ConfigError as exc:
            errors.append(str(exc))
    for error in errors:
        flash(request, error, "bad")
    return RedirectResponse("/settings#costs", status_code=303)


@app.post("/settings/password", **POST)
def settings_password(request: Request, current: str = Form(""), new: str = Form(""), confirm: str = Form(""),
                      session: Session = DB, user: str = Depends(current_user)):
    account = session.scalar(select(User).where(User.username == user))
    if account is None or not verify_password(current, account.password_hash):
        flash(request, "Your current password is not right.", "bad")
    elif len(new) < 10:
        flash(request, "Use at least 10 characters for the new password.", "bad")
    elif new != confirm:
        flash(request, "The two new passwords do not match.", "bad")
    else:
        account.password_hash = hash_password(new)
        log_activity(session, user, "password_changed", "user", account.id)
        flash(request, "Password changed.")
    return RedirectResponse("/settings#account", status_code=303)


# ------------------------------------------------------------------ getting started + activity
CHECKLIST = [
    ("dba", "Pick our business name: our own names, or a brand name registered as a DBA with the county or state"),
    ("gmail", "Create the shared business Gmail and give the other partner delegate access"),
    ("accountant", "Talk to an accountant: two owners with no entity are a general partnership, each personally liable"),
    ("ein", "Get a free EIN from the IRS (online, same day)"),
    ("resale", "Get a state resale certificate (seller's permit) from our state's tax agency"),
    ("license", "Get the Hillsborough County local business tax receipt, plus the City of Tampa one if we are inside city limits"),
    ("bank", "Open a separate business bank account"),
    ("address", "Get a mailing address for email footers (a PO box or virtual mailbox is fine) and fill in Settings > Business details"),
    ("seller_account", "Open an Amazon seller account (Professional plan, $39.99 a month)"),
    ("keepa", "Subscribe to Keepa Pro (€29 a month) and upload a Product Viewer export on Settings"),
    ("smtp", "Turn on 2-step verification on the Gmail, create an App Password and paste it into .env as SMTP_PASSWORD"),
    ("passwords", "Change both dashboard passwords under Settings and delete the USER1/USER2_PASSWORD lines from .env"),
    ("fees", "Check the fee tables against Seller Central, including the 2027 fee card (about 20 minutes)"),
    ("prep", "Choose a prep center, get real freight quotes, and record its address as our ship-to"),
    ("first_supplier", "Get approved by a first wholesaler and import its price list"),
    ("first_order", "Place a first small order that passes every filter, after checking the top deals on Amazon by hand"),
    ("spapi", "Connect SP-API once the seller account is live: official fees, gating checks and our own price tracker"),
    ("llc", "Decide on an LLC once orders are regular (see below)"),
    ("insurance", "Get general liability insurance when Amazon asks for it (after $10,000 of sales in a month)"),
]


@app.get("/getting-started", response_class=HTMLResponse)
def getting_started(request: Request, session: Session = DB):
    done = get_setting(session, "checklist", {}) or {}
    cfg = load_config()
    sole_ok = session.scalars(select(Supplier).where(Supplier.sole_prop_ok.in_(["yes", "likely"]), Supplier.is_sample.is_(False)).order_by(Supplier.name)).all()
    return page(request, "getting_started.html", session, checklist=CHECKLIST, done=done, sole_ok=sole_ok,
                toy_rules=cfg.categories.get("toys", {}).get("holiday_rules", {}), business=get_business(session))


@app.post("/getting-started/toggle", **POST)
def checklist_toggle(request: Request, item: str = Form(...), session: Session = DB, user: str = Depends(current_user)):
    if item not in {key for key, _ in CHECKLIST}:
        raise HTTPException(400, "Unknown checklist item.")
    done = dict(get_setting(session, "checklist", {}) or {})
    if item in done:
        done.pop(item)
    else:
        done[item] = {"by": user, "at": dt.date.today().isoformat()}
    set_setting(session, "checklist", done, user)
    log_activity(session, user, "checklist", "settings", None, item)
    return RedirectResponse("/getting-started", status_code=303)


@app.get("/activity", response_class=HTMLResponse)
def activity_page(request: Request, session: Session = DB):
    rows = session.scalars(select(Activity).order_by(Activity.created_at.desc()).limit(200)).all()
    runs = session.scalars(select(Run).order_by(Run.id.desc()).limit(10)).all()
    return page(request, "activity.html", session, rows=rows, runs=runs)
