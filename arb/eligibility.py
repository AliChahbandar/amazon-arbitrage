"""Can our Amazon seller account sell this listing? Amazon answers (SP-API Listings Restrictions); nothing is guessed.

When SP-API is connected, every deal that makes the money rules is checked on Amazon during each run (and a run
starts by itself after every upload). A deal passes only once Amazon says our account may list the ASIN in New
condition. A deal Amazon says we can't sell is left out of the app altogether (on request, 2026-12-23), and so is
any other deal for that ASIN. "Needs approval" deals stay, out of the passing list, with Amazon's reason and Apply
link; so does a deal Amazon could not be asked about, which is asked again on the next run. Answers are kept for a
day in `listing_checks`, so the hourly runs do not ask again for every deal.

When SP-API is not connected nothing here runs, and the dashboard says approval is not being checked.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import ListingCheck, utcnow
from .scoring import Flag
from .settings import get_env

log = logging.getLogger("arb.eligibility")

MAX_AGE = dt.timedelta(hours=24)
STOP_AFTER_FAILURES = 5        # in a row: the credentials or Amazon are down, so stop asking for this run

REASONS = {
    "apply": "Amazon needs approval before our account can sell this. Apply in Seller Central (Apply to sell); "
             "once approved it comes back after the next check.",
    "blocked": "Our Amazon account can't sell this, and Amazon isn't taking applications for it.",
    "unknown": "Amazon hasn't confirmed yet that our account can sell this. The next run asks again.",
}
LABELS = {"apply": "Needs approval", "blocked": "Can't sell", "unknown": "Not verified on Amazon"}


@dataclass
class Answer:
    verdict: str                      # sell | apply | blocked | unknown
    reasons: list[str] = field(default_factory=list)
    apply_url: str = ""
    checked_at: dt.datetime | None = None
    error: str = ""
    fresh: bool = False               # asked of Amazon in this run, so it is saved

    def as_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict, "reasons": self.reasons, "apply_url": self.apply_url, "error": self.error,
            "checked_at": self.checked_at.isoformat(timespec="minutes") if self.checked_at else None,
        }


def not_checked(error: str = "Not checked on Amazon yet.") -> Answer:
    return Answer("unknown", error=error)


def checking_on() -> bool:
    """SP-API credentials are in .env and switched on."""
    env = get_env()
    return bool(env.spapi_enabled and env.spapi_refresh_token and env.spapi_lwa_client_id and env.spapi_lwa_client_secret)


def get_checker():
    """The SP-API client when it is connected, else None. Tests replace this with a stand-in."""
    if not checking_on():
        return None
    from .sources.spapi import SpApiClient

    return SpApiClient(get_env())


def _row_answer(row: ListingCheck) -> Answer:
    return Answer(row.verdict, list(row.reasons or []), row.apply_url or "", row.checked_at)


def cached(session: Session, asins: Iterable[str]) -> dict[str, Answer]:
    """Stored answers of any age."""
    wanted = [a for a in dict.fromkeys(asins) if a]
    out: dict[str, Answer] = {}
    for start in range(0, len(wanted), 500):     # SQLite caps the number of bound values
        for row in session.scalars(select(ListingCheck).where(ListingCheck.asin.in_(wanted[start:start + 500]))):
            out[row.asin] = _row_answer(row)
    return out


def lookup(session: Session, asins: Iterable[str], checker, *, errors: list[str], now: dt.datetime | None = None) -> dict[str, Answer]:
    """An answer for every ASIN: stored ones under a day old, Amazon's for the rest.

    Only reads the database, so it can run before a pipeline's first write. When Amazon cannot be asked, an older
    stored answer is used if there is one; otherwise the answer is "unknown" and the deal is held back.
    """
    now = now or utcnow()
    wanted = [a for a in dict.fromkeys(asins) if a]
    have = cached(session, wanted)
    answers: dict[str, Answer] = {}
    failures, stopped = 0, ""
    for asin in wanted:
        old = have.get(asin)
        if old is not None and old.checked_at is not None and now - old.checked_at < MAX_AGE:
            answers[asin] = old
            continue
        if stopped:
            answers[asin] = old or not_checked(stopped)
            continue
        try:
            reply = checker.listing_restrictions(asin)
            answers[asin] = Answer(reply["verdict"], list(reply.get("reasons") or []), reply.get("apply_url") or "",
                                   now, fresh=True)
            failures = 0
        except Exception as exc:
            failures += 1
            errors.append(f"Amazon approval check for {asin} failed: {exc}")
            answers[asin] = old or not_checked(f"The Amazon check failed: {str(exc)[:200]}")
            if failures >= STOP_AFTER_FAILURES:
                stopped = f"Amazon checks stopped after {failures} failures in a row: {str(exc)[:200]}"
                errors.append(stopped + ". Check the SP-API keys in .env (docs/SPAPI_SETUP.md).")
    return answers


def save(session: Session, answers: dict[str, Answer]) -> int:
    """Store the answers Amazon gave in this run. Returns how many."""
    saved = 0
    for asin, answer in answers.items():
        if not answer.fresh:
            continue
        session.merge(ListingCheck(asin=asin, verdict=answer.verdict, reasons=answer.reasons,
                                   apply_url=answer.apply_url, checked_at=answer.checked_at or utcnow()))
        saved += 1
    return saved


def forget_all(session: Session) -> int:
    """Drop every stored answer, so the next run asks Amazon again (after an approval comes through)."""
    return session.execute(delete(ListingCheck)).rowcount or 0


def cant_sell(answer: Answer | None) -> bool:
    """Amazon said no and takes no applications: such a deal is not shown in the app at all."""
    return answer is not None and answer.verdict == "blocked"


def needs_check(result) -> bool:
    """Deals that would be shown as worth buying: passing, or passing when we prep them ourselves."""
    return result.status == "pass" or bool(result.self_prep_pass)


def gate(result, answer: Answer) -> bool:
    """Hold back a pipeline DealResult that Amazon has not confirmed we can sell. Returns True when held back."""
    if answer.verdict == "sell":
        return False
    verdict = answer.verdict if answer.verdict in REASONS else "blocked"
    detail = "; ".join(answer.reasons) or answer.error
    result.flags.insert(0, Flag(key="gated_for_us", label=LABELS[verdict], level="warn" if verdict == "unknown" else "danger",
                                detail=detail[:400]))
    result.reasons.insert(0, REASONS[verdict])
    if result.status == "pass":
        result.status = "skip"
    result.self_prep_pass = False
    return True
