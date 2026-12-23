"""Sending outreach email. NOTHING in this module runs on its own: `send_email` is called only from the
dashboard's Send button handler, for one draft at a time, by a logged-in user.

Guardrails before a message leaves:
  * SMTP must be configured in `.env`
  * business name, postal address, contact name and reply-to email must be set (CAN-SPAM)
  * the supplier must not be marked do-not-contact, and the address must look valid
  * hourly and daily limits and a minimum gap between sends
  * the compliance footer (business name, address, opt-out line) is re-applied to the body
"""
from __future__ import annotations

import datetime as dt
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Config
from ..db import get_business, log_activity
from ..models import OutreachEmail, Supplier, SupplierNote, utcnow
from ..settings import Env
from .templates import missing_business_fields, with_footer

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SendBlocked(Exception):
    """Raised with a plain reason when a send is not allowed."""


def rate_limit_problem(session: Session, cfg: Config, now: dt.datetime | None = None) -> str | None:
    limits = cfg.costs.outreach
    now = now or utcnow()
    sent = OutreachEmail.status == "sent"
    last = session.scalar(select(func.max(OutreachEmail.sent_at)).where(sent))
    if last and (now - last).total_seconds() < limits.min_seconds_between_sends:
        wait = int(limits.min_seconds_between_sends - (now - last).total_seconds()) + 1
        return f"Please wait {wait} seconds between sends."
    hour = session.scalar(select(func.count(OutreachEmail.id)).where(sent, OutreachEmail.sent_at >= now - dt.timedelta(hours=1)))
    if hour >= limits.max_emails_per_hour:
        return f"Hourly limit reached ({limits.max_emails_per_hour} emails). Try again later."
    day = session.scalar(select(func.count(OutreachEmail.id)).where(sent, OutreachEmail.sent_at >= now - dt.timedelta(days=1)))
    if day >= limits.max_emails_per_day:
        return f"Daily limit reached ({limits.max_emails_per_day} emails). Try again tomorrow."
    return None


def send_problems(session: Session, email: OutreachEmail, supplier: Supplier, env: Env, cfg: Config) -> list[str]:
    """Every reason this draft cannot be sent right now. Empty list = OK to send."""
    problems: list[str] = []
    if not env.smtp_configured:
        problems.append("SMTP is not configured. Add SMTP_HOST and SMTP_FROM_EMAIL to .env (see README).")
    missing = missing_business_fields(get_business(session))
    if missing:
        problems.append("Set these under Settings first: " + ", ".join(missing) + ".")
    if supplier.do_not_contact:
        problems.append("This supplier is marked do-not-contact.")
    if not EMAIL_RE.match((email.to_email or "").strip()):
        problems.append("The recipient address is missing or invalid.")
    if not (email.subject or "").strip() or not (email.body or "").strip():
        problems.append("Subject and message must not be empty.")
    if email.status in ("sent", "marked_sent"):
        problems.append("This email was already sent.")
    limit = rate_limit_problem(session, cfg)
    if limit:
        problems.append(limit)
    return problems


def build_message(email: OutreachEmail, business: dict[str, str], env: Env) -> EmailMessage:
    message = EmailMessage()
    from_name = env.smtp_from_name or business.get("business_name") or ""
    message["From"] = formataddr((from_name, env.smtp_from_email))
    message["To"] = email.to_email.strip()
    message["Subject"] = " ".join(email.subject.split())
    reply_to = (business.get("email") or env.smtp_from_email).strip()
    message["Reply-To"] = reply_to
    message["List-Unsubscribe"] = f"<mailto:{reply_to}?subject=unsubscribe>"
    message["Message-ID"] = make_msgid(domain=env.smtp_from_email.split("@")[-1] or None)
    message.set_content(with_footer(email.body, business))
    return message


def _default_transport(env: Env) -> Callable[[EmailMessage], None]:
    def deliver(message: EmailMessage) -> None:
        context = ssl.create_default_context()
        if env.smtp_use_ssl or env.smtp_port == 465:
            with smtplib.SMTP_SSL(env.smtp_host, env.smtp_port, timeout=30, context=context) as server:
                if env.smtp_username:
                    server.login(env.smtp_username, env.smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(env.smtp_host, env.smtp_port, timeout=30) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                if env.smtp_username:
                    server.login(env.smtp_username, env.smtp_password)
                server.send_message(message)

    return deliver


def _after_contact(session: Session, supplier: Supplier, email: OutreachEmail, username: str, cfg: Config, how: str) -> None:
    now = utcnow()
    email.sent_by = username
    email.sent_at = now
    supplier.last_contacted_at = now
    supplier.last_contacted_by = username
    if supplier.status == "not_contacted":
        supplier.status = "emailed"
    supplier.follow_up_date = now.date() + dt.timedelta(days=cfg.costs.outreach.follow_up_after_days)
    session.add(SupplierNote(supplier_id=supplier.id, username=username, kind="email", body=f"{how}: \"{email.subject}\" to {email.to_email}"))
    log_activity(session, username, "email_" + email.status, "supplier", supplier.id, email.subject)


def send_email(
    session: Session, email_id: int, username: str, env: Env, cfg: Config, *,
    transport: Callable[[EmailMessage], None] | None = None,
) -> OutreachEmail:
    """Send ONE draft. Called only when a person clicks Send. Raises SendBlocked with the reasons if not allowed."""
    email = session.get(OutreachEmail, email_id)
    if email is None:
        raise SendBlocked("Draft not found.")
    supplier = session.get(Supplier, email.supplier_id)
    problems = send_problems(session, email, supplier, env, cfg)
    if problems:
        raise SendBlocked(" ".join(problems))
    business = get_business(session)
    message = build_message(email, business, env)
    try:
        (transport or _default_transport(env))(message)
    except Exception as exc:
        email.status = "failed"
        email.error = str(exc)[:1000]
        log_activity(session, username, "email_failed", "supplier", supplier.id, str(exc)[:300])
        raise SendBlocked(f"The mail server refused the message: {exc}") from exc
    email.body = with_footer(email.body, business)
    email.status = "sent"
    email.error = ""
    _after_contact(session, supplier, email, username, cfg, "Sent email")
    return email


def mark_sent_manually(session: Session, email_id: int, username: str, cfg: Config) -> OutreachEmail:
    """Record that a person sent this draft themselves (copied into their own mail client)."""
    email = session.get(OutreachEmail, email_id)
    if email is None:
        raise SendBlocked("Draft not found.")
    supplier = session.get(Supplier, email.supplier_id)
    email.status = "marked_sent"
    _after_contact(session, supplier, email, username, cfg, "Sent by hand")
    return email


def follow_ups_due(session: Session, today: dt.date | None = None) -> list[Supplier]:
    today = today or dt.date.today()
    query = (
        select(Supplier)
        .where(Supplier.follow_up_date.is_not(None), Supplier.follow_up_date <= today)
        .where(Supplier.status.in_(["emailed", "replied", "application_sent"]), Supplier.do_not_contact.is_(False))
        .order_by(Supplier.follow_up_date)
    )
    return list(session.scalars(query).all())


def sent_counts(session: Session, cfg: Config) -> dict[str, Any]:
    now = utcnow()
    sent = OutreachEmail.status == "sent"
    return {
        "last_hour": session.scalar(select(func.count(OutreachEmail.id)).where(sent, OutreachEmail.sent_at >= now - dt.timedelta(hours=1))),
        "last_day": session.scalar(select(func.count(OutreachEmail.id)).where(sent, OutreachEmail.sent_at >= now - dt.timedelta(days=1))),
        "max_hour": cfg.costs.outreach.max_emails_per_hour,
        "max_day": cfg.costs.outreach.max_emails_per_day,
    }
