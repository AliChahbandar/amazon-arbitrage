"""Outreach email templates, filled with the business details from Settings.

Every email ends with a footer that carries the real business name, postal address and an opt-out line
(CAN-SPAM). The footer is added by code, so a template edit cannot drop it.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import yaml
from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment

from ..config import Config
from ..paths import config_dir

TEMPLATES: dict[str, str] = {
    "first_inquiry": "First inquiry (account application, price list, MOQ)",
    "follow_up": "Follow-up",
    "brand_authorization": "Brand authorization request",
    "price_list_request": "Price list request",
}

# Templates offered on a deal: the item check plus the general ones.
DEAL_TEMPLATES: dict[str, str] = {"item_inquiry": "Price and stock check for this item"}
ALL_TEMPLATES: dict[str, str] = {**TEMPLATES, **DEAL_TEMPLATES}

OPT_OUT_LINE = "If you would rather not hear from us again, reply with \"unsubscribe\" and we will not contact you again."
FOOTER_MARK = "--"


class TemplateError(ValueError):
    pass


def _env() -> SandboxedEnvironment:
    return SandboxedEnvironment(undefined=StrictUndefined, autoescape=False, keep_trailing_newline=False)


def template_path(key: str) -> Path:
    if key not in ALL_TEMPLATES:
        raise TemplateError(f"Unknown template: {key}")
    return config_dir() / "email_templates" / f"{key}.txt"


def missing_business_fields(business: dict[str, str]) -> list[str]:
    """Fields that must be set before any email may be sent."""
    required = {"business_name": "business name", "address": "postal address", "contact_name": "contact name", "email": "reply-to email"}
    return [label for field, label in required.items() if not (business.get(field) or "").strip()]


def footer(business: dict[str, str]) -> str:
    name = (business.get("business_name") or "").strip() or "[BUSINESS NAME NOT SET]"
    address = " ".join((business.get("address") or "").split()) or "[POSTAL ADDRESS NOT SET]"
    return f"{FOOTER_MARK}\n{name}\n{address}\n{OPT_OUT_LINE}"


def _credentials(business: dict[str, str]) -> str:
    """One honest paragraph about our paperwork. Never claims a document we do not have."""
    entity = (business.get("entity_type") or "").strip()
    have = []
    if (business.get("ein") or "").strip():
        have.append("an EIN")
    if (business.get("resale_certificate") or "").strip():
        have.append("a state resale certificate")
    opening = f"We are a {entity.lower()}" if entity else "We are a registered business"
    if have:
        return f"{opening} and can provide {' and '.join(have)} with the application."
    return f"{opening}. Please let me know which documents you require (EIN, resale certificate, business license) and I will send them with the application."


def build_context(
    business: dict[str, str],
    supplier: Any,
    cfg: Config | None = None,
    *,
    brand: str = "",
    last_contact: dt.date | None = None,
    item_title: str = "",
    item_code: str = "",
    quantity: int = 0,
) -> dict[str, str]:
    name = (business.get("business_name") or "").strip() or "[BUSINESS NAME]"
    contact = (business.get("contact_name") or "").strip() or "[YOUR NAME]"
    title = (business.get("contact_title") or "").strip()
    labels = []
    for key in getattr(supplier, "category_list", []) or []:
        label = cfg.categories.get(key, {}).get("label") if cfg else None
        labels.append((label or key.replace("_", " ")).lower())
    categories_text = ", ".join(labels[:-1]) + (" and " if len(labels) > 1 else "") + labels[-1] if labels else "consumer products"
    lines = [contact]
    if title:
        lines.append(f"{title}, {name}")
    else:
        lines.append(name)
    for field in ("phone", "email", "website"):
        value = (business.get(field) or "").strip()
        if value:
            lines.append(value)
    last = last_contact or getattr(supplier, "last_contacted_at", None)
    if isinstance(last, dt.datetime):
        last = last.date()
    return {
        "greeting": "Hello,",
        "supplier_name": getattr(supplier, "name", "") or "your company",
        "business_name": name,
        "contact_name": contact,
        "contact_title_phrase": f"the {title.lower()} of" if title else "with",
        "categories_text": categories_text,
        "credentials_paragraph": _credentials(business),
        "brand": brand.strip() or "[BRAND]",
        "last_contact_date": f"{last:%B} {last.day}" if last else "earlier this month",
        "signature": "Best regards,\n" + "\n".join(lines),
        "item_title": item_title.strip() or "[ITEM]",
        "item_code": item_code.strip() or "[UPC]",
        "quantity_phrase": f" (we are considering an opening order of about {quantity:,} units)" if quantity > 0 else "",
    }


def render(key: str, context: dict[str, str]) -> tuple[str, str]:
    """Return (subject, body-without-footer). The first line of a template file is 'Subject: ...'."""
    path = template_path(key)
    if not path.exists():
        raise TemplateError(f"Template file missing: {path}")
    try:
        text = _env().from_string(path.read_text(encoding="utf-8")).render(**context)
    except Exception as exc:
        raise TemplateError(f"Template {key} could not be rendered: {exc}") from exc
    first, _, rest = text.partition("\n")
    if not first.lower().startswith("subject:"):
        raise TemplateError(f"Template {key} must start with a 'Subject:' line")
    subject = " ".join(first[len("subject:"):].split())
    return subject, rest.strip() + "\n"


def with_footer(body: str, business: dict[str, str]) -> str:
    """Body plus the compliance footer. Any footer already present is replaced with the current one."""
    marker = f"\n{FOOTER_MARK}\n"
    core = body.rstrip()
    index = core.rfind(marker)
    if index != -1 and OPT_OUT_LINE in core[index:]:
        core = core[:index].rstrip()
    return f"{core}\n\n{footer(business)}\n"


def draft(key: str, business: dict[str, str], supplier: Any, cfg: Config | None = None, **kwargs: Any) -> tuple[str, str]:
    """Subject and full body (with footer) for a supplier."""
    subject, body = render(key, build_context(business, supplier, cfg, **kwargs))
    return subject, with_footer(body, business)


def load_brand_lookup() -> dict[str, Any]:
    path = config_dir() / "brand_distributors.yaml"
    if not path.exists():
        return {"meta": {}, "brands": []}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {"meta": {}, "brands": []}


def match_brand(name: str) -> dict[str, Any] | None:
    """The gated-brand entry whose name or alias IS this brand (exact, case-insensitive)."""
    wanted = name.strip().lower()
    if not wanted:
        return None
    for entry in load_brand_lookup().get("brands", []):
        if wanted == entry["brand"].lower() or wanted in {str(a).lower() for a in entry.get("aliases", [])}:
            return entry
    return None


def find_brand(query: str) -> list[dict[str, Any]]:
    """Brands whose name or aliases match the query (case-insensitive substring)."""
    q = query.strip().lower()
    brands = load_brand_lookup().get("brands", [])
    if not q:
        return brands
    return [b for b in brands if q in b["brand"].lower() or any(q in str(a).lower() for a in b.get("aliases", []))]
