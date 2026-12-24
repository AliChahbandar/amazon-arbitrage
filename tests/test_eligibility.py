"""A deal is only shown as worth buying once Amazon confirms our account can sell it (SP-API Listings Restrictions).
One Amazon says we can't sell is not shown at all; one that needs approval stays, held back, with the Apply link.

Amazon is stood in for by a fake checker; the shapes below are the ones getListingsRestrictions returns.
"""
import datetime as dt

import pytest
from sqlalchemy import select

from arb import eligibility, pipeline
from arb.models import Deal, ListingCheck, utcnow
from arb.scheduler import Scheduler
from arb.sources.mock import MockSource
from arb.sources.spapi import parse_restrictions

TODAY = dt.date(2026, 11, 26)
APPLY_LINK = "https://sellercentral.amazon.com/hz/approvalrequest/restrictions/approve?asin=B000TEST01&itemcondition=new"


def approval_required(url=APPLY_LINK):
    return {"restrictions": [{"marketplaceId": "ATVPDKIKX0DER", "conditionType": "new_new", "reasons": [{
        "message": "You need approval to list in this brand.", "reasonCode": "APPROVAL_REQUIRED",
        "links": [{"resource": url, "verb": "GET", "title": "Request Approval via Seller Central.", "type": "text/html"}],
    }]}]}


NOT_ELIGIBLE = {"restrictions": [{"marketplaceId": "ATVPDKIKX0DER", "conditionType": "new_new", "reasons": [{
    "message": "You are not approved to list this brand and we are currently not accepting applications.",
    "reasonCode": "NOT_ELIGIBLE"}]}]}


def test_amazons_answer_is_read_three_ways():
    assert parse_restrictions({"restrictions": []}) == {"verdict": "sell", "restricted": False, "reasons": [], "apply_url": ""}
    apply = parse_restrictions(approval_required())
    assert apply["verdict"] == "apply" and apply["apply_url"] == APPLY_LINK
    assert apply["reasons"] == ["You need approval to list in this brand."]
    assert parse_restrictions(NOT_ELIGIBLE)["verdict"] == "blocked"
    mixed = {"restrictions": [*approval_required()["restrictions"], *NOT_ELIGIBLE["restrictions"]]}
    assert parse_restrictions(mixed)["verdict"] == "blocked"            # any hard no wins
    assert parse_restrictions({"restrictions": [{"reasons": [{"reasonCode": "SOMETHING_NEW"}]}]})["verdict"] == "blocked"


class FakeAmazon:
    """Answers like getListingsRestrictions: `blocked` and `apply` ASINs are restricted, the rest are sellable."""

    def __init__(self, blocked=(), apply=(), fail=False):
        self.blocked, self.apply, self.fail = set(blocked), set(apply), fail
        self.asked: list[str] = []

    def listing_restrictions(self, asin):
        self.asked.append(asin)
        if self.fail:
            raise RuntimeError("invalid_grant")
        if asin in self.blocked:
            return parse_restrictions(NOT_ELIGIBLE)
        if asin in self.apply:
            return parse_restrictions(approval_required())
        return parse_restrictions({"restrictions": []})


def passing_asins(db_session, cfg):
    """The ASINs that pass the money rules with no Amazon check (SP-API off, as in every other test)."""
    pipeline.ensure_sample_data(db_session)
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    deals = db_session.scalars(select(Deal)).all()
    asins = list(dict.fromkeys(d.asin for d in deals if d.status == "pass" or d.self_prep_pass))
    assert len(asins) >= 3
    return asins


@pytest.fixture()
def amazon(monkeypatch):
    holder = {}

    def connect(fake):
        holder["fake"] = fake
        monkeypatch.setattr(eligibility, "get_checker", lambda: fake)
        return fake
    return connect


def test_only_deals_amazon_says_we_can_sell_pass(db_session, cfg, amazon):
    asins = passing_asins(db_session, cfg)
    fake = amazon(FakeAmazon(blocked=[asins[0]], apply=[asins[1]]))
    run = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()

    deals = db_session.scalars(select(Deal)).all()
    assert sorted(fake.asked) == sorted(asins)                           # every deal worth buying, each ASIN once
    assert not [d for d in deals if d.asin == asins[0]]                 # Amazon says no: not in the app at all
    assert run.not_sellable >= 1
    applied = [d for d in deals if d.asin == asins[1]]
    assert applied                                                        # needs approval: still shown, held back
    for deal in applied:
        assert deal.status != "pass" and "Apply to sell" in deal.reasons[0]
        assert deal.econ["restriction"]["apply_url"] == APPLY_LINK
    sellable = [d for d in deals if d.status == "pass"]
    assert sellable and all(d.econ["restriction"]["verdict"] == "sell" for d in sellable)
    assert run.deals_pass == len(sellable)

    stored = {row.asin: row.verdict for row in db_session.scalars(select(ListingCheck))}
    assert stored[asins[0]] == "blocked" and stored[asins[1]] == "apply" and stored[asins[2]] == "sell"


def test_answers_are_kept_a_day_then_asked_again(db_session, cfg, amazon):
    asins = passing_asins(db_session, cfg)
    fake = amazon(FakeAmazon(blocked=[asins[0]]))
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    asked = len(fake.asked)
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")   # an hour later
    db_session.flush()
    assert len(fake.asked) == asked                                       # nothing asked twice within a day
    assert not db_session.scalars(select(Deal).where(Deal.asin == asins[0])).all()

    row = db_session.get(ListingCheck, asins[0])
    row.checked_at = utcnow() - eligibility.MAX_AGE - dt.timedelta(minutes=1)
    db_session.flush()
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    assert fake.asked.count(asins[0]) == 2

    assert eligibility.forget_all(db_session) >= len(asins)               # "Check every deal again now"
    assert db_session.scalars(select(ListingCheck)).first() is None


def test_a_failed_check_holds_deals_back_and_stops_asking(db_session, cfg, amazon):
    passing_asins(db_session, cfg)
    fake = amazon(FakeAmazon(fail=True))
    run = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    assert len(fake.asked) == eligibility.STOP_AFTER_FAILURES            # broken keys: stop, don't hammer Amazon
    assert run.deals_pass == 0                                            # nothing unverified is shown as passing
    assert any("stopped after" in e for e in run.errors)
    held = [d for d in db_session.scalars(select(Deal)) if d.flags and d.flags[0]["key"] == "gated_for_us"]
    assert held and all(d.flags[0]["label"] == "Not verified on Amazon" for d in held)
    assert db_session.scalars(select(ListingCheck)).first() is None       # failures are never stored as answers


def test_an_older_answer_is_used_when_amazon_cannot_be_asked(db_session, cfg, amazon):
    asins = passing_asins(db_session, cfg)
    amazon(FakeAmazon())
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    for row in db_session.scalars(select(ListingCheck)):
        row.checked_at = utcnow() - dt.timedelta(days=3)
    db_session.flush()
    amazon(FakeAmazon(fail=True))
    run = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    assert run.deals_pass > 0 and {d.asin for d in db_session.scalars(select(Deal).where(Deal.status == "pass"))} <= set(asins)


def test_a_settings_change_does_not_bring_back_a_deal_we_cannot_sell(db_session, cfg, amazon):
    asins = passing_asins(db_session, cfg)
    fake = amazon(FakeAmazon(apply=[asins[0]]))
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    asked = len(fake.asked)
    db_session.get(ListingCheck, asins[1]).verdict = "blocked"            # a stored "no" from Amazon
    db_session.flush()
    pipeline.rescore_deals(db_session, cfg, today=TODAY)
    db_session.flush()
    assert len(fake.asked) == asked                                       # a settings save never calls Amazon
    held = db_session.scalars(select(Deal).where(Deal.asin == asins[0])).all()
    assert held and all(d.status != "pass" and d.econ["restriction"]["verdict"] == "apply" for d in held)
    assert not db_session.scalars(select(Deal).where(Deal.asin == asins[1])).all()
    assert all(d.econ["restriction"]["verdict"] == "sell" for d in db_session.scalars(select(Deal).where(Deal.status == "pass")))


def test_a_deal_amazon_already_refused_is_left_out_even_when_it_loses_money(db_session, cfg, amazon):
    asins = passing_asins(db_session, cfg)
    losing = next(d.asin for d in db_session.scalars(select(Deal))
                  if d.asin and d.asin not in asins and d.status != "pass" and not d.self_prep_pass)
    db_session.add(ListingCheck(asin=losing, verdict="blocked", checked_at=utcnow() - dt.timedelta(days=5)))
    db_session.flush()
    fake = amazon(FakeAmazon())
    pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY, username="test")
    db_session.flush()
    assert losing not in fake.asked                                       # only deals worth buying are asked about
    assert not db_session.scalars(select(Deal).where(Deal.asin == losing)).all()


def test_without_sp_api_nothing_is_checked(db_session, cfg):
    assert eligibility.get_checker() is None                              # SPAPI_ENABLED is blank in tests
    passing_asins(db_session, cfg)
    assert all("restriction" not in (d.econ or {}) for d in db_session.scalars(select(Deal)))


def test_an_upload_starts_a_run_unless_runs_are_off(monkeypatch):
    sched = Scheduler()
    assert sched.run_soon() is False                                      # ARB_SCHEDULER=off in tests
    started = []
    monkeypatch.setattr("arb.scheduler.scheduler_disabled_by_env", lambda: False)
    monkeypatch.setattr(sched, "run_once", lambda cfg=None: started.append(True) or True)
    assert sched.run_soon() is True
    for _ in range(50):
        if started:
            break
        import time
        time.sleep(0.02)
    assert started == [True]
