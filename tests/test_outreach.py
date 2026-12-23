"""Email templates and the click-to-send guardrails."""
import datetime as dt

import pytest

from arb.db import set_setting
from arb.models import OutreachEmail, Supplier, utcnow
from arb.outreach import mailer
from arb.outreach import templates as T
from arb.settings import Env

BUSINESS = {
    "business_name": "Chahbandar Trading", "contact_name": "Ali Chahbandar", "contact_title": "Owner",
    "address": "100 Example Street, Suite 4\nSpringfield, IL 62701", "phone": "555-0100", "email": "orders@example.com",
    "website": "", "ein": "", "resale_certificate": "", "entity_type": "Sole proprietorship",
}
SMTP = Env(smtp_host="smtp.example.com", smtp_from_email="orders@example.com", smtp_from_name="Chahbandar Trading")


def supplier(**overrides):
    values = dict(slug="acme", name="Acme Distribution", categories="toys,pet", email="newaccounts@acme.example")
    values.update(overrides)
    return Supplier(**values)


@pytest.mark.parametrize("key", list(T.TEMPLATES))
def test_every_template_renders_with_business_details(cfg, key):
    subject, body = T.draft(key, BUSINESS, supplier(), cfg, brand="Hasbro")
    assert subject and "\n" not in subject and "Chahbandar Trading" in subject
    assert "{{" not in body and "}}" not in body and "[YOUR NAME]" not in body and "[BUSINESS NAME]" not in body
    assert "Acme Distribution" in body and "Ali Chahbandar" in body
    # CAN-SPAM footer: real business name, postal address, opt-out line
    footer = body.rstrip().split("\n--\n")[-1]
    assert "Chahbandar Trading" in footer and "100 Example Street, Suite 4 Springfield, IL 62701" in footer
    assert T.OPT_OUT_LINE in footer


def test_first_inquiry_asks_for_application_price_list_and_moq(cfg):
    subject, body = T.draft("first_inquiry", BUSINESS, supplier(), cfg)
    assert subject == "New wholesale account inquiry from Chahbandar Trading"
    for phrase in ("account application", "price list", "minimum order", "toys & games and pet supplies", "Amazon"):
        assert phrase in body
    assert "the owner of Chahbandar Trading" in body


def test_brand_request_names_the_brand(cfg):
    subject, body = T.draft("brand_authorization", BUSINESS, supplier(), cfg, brand="Hasbro")
    assert subject.startswith("Hasbro:") and body.count("Hasbro") >= 4 and "authorized distributor" in body


def test_follow_up_mentions_the_last_contact_date(cfg):
    s = supplier(last_contacted_at=dt.datetime(2026, 11, 19, 9, 0))
    _, body = T.draft("follow_up", BUSINESS, s, cfg)
    assert "I wrote on November 19" in body


def test_never_claims_documents_we_do_not_have(cfg):
    _, without = T.draft("first_inquiry", BUSINESS, supplier(), cfg)
    assert "sole proprietorship" in without and "can provide an EIN" not in without
    assert "let me know which documents you require" in without
    _, with_docs = T.draft("first_inquiry", {**BUSINESS, "ein": "12-3456789", "resale_certificate": "IL-555"}, supplier(), cfg)
    assert "can provide an EIN and a state resale certificate" in with_docs


def test_placeholders_show_when_settings_are_empty(cfg):
    subject, body = T.draft("first_inquiry", {}, supplier(categories=""), cfg)
    assert "[BUSINESS NAME]" in subject and "[YOUR NAME]" in body and "[POSTAL ADDRESS NOT SET]" in body
    assert "consumer products" in body
    assert set(T.missing_business_fields({})) == {"business name", "postal address", "contact name", "reply-to email"}
    assert T.missing_business_fields(BUSINESS) == []


def test_footer_cannot_be_edited_away_or_doubled():
    stripped = "Hello,\n\nShort note.\n\nAli"
    once = T.with_footer(stripped, BUSINESS)
    assert once.count(T.OPT_OUT_LINE) == 1 and "Chahbandar Trading" in once
    assert T.with_footer(once, BUSINESS) == once                     # idempotent
    moved = T.with_footer(once, {**BUSINESS, "address": "9 New Road, Austin, TX 78701"})
    assert moved.count(T.OPT_OUT_LINE) == 1 and "9 New Road" in moved and "100 Example Street" not in moved


def test_unknown_template_is_rejected(cfg):
    with pytest.raises(T.TemplateError):
        T.draft("free_money", BUSINESS, supplier(), cfg)


def test_brand_lookup(session_dirs):
    tide = T.find_brand("tide")
    assert [b["brand"] for b in tide] == ["Procter & Gamble"] and tide[0]["distributors"]
    hasbro = T.find_brand("Hasbro")[0]
    assert {"name": "EE Distribution (Entertainment Earth)", "confidence": "site"} in hasbro["distributors"]
    assert T.find_brand("zzz-no-such-brand") == []


# ------------------------------------------------------------------ sending
@pytest.fixture()
def draft(db_session, cfg):
    set_setting(db_session, "business", BUSINESS, "ali")
    s = supplier()
    db_session.add(s)
    db_session.flush()
    subject, body = T.draft("first_inquiry", BUSINESS, s, cfg)
    email = OutreachEmail(supplier_id=s.id, template_key="first_inquiry", to_email=s.email, subject=subject, body=body, created_by="ali")
    db_session.add(email)
    db_session.flush()
    return email, s


def test_send_delivers_one_message_and_records_who_sent_it(db_session, cfg, draft):
    email, s = draft
    outbox = []
    mailer.send_email(db_session, email.id, "partner", SMTP, cfg, transport=outbox.append)
    assert len(outbox) == 1
    message = outbox[0]
    assert message["To"] == "newaccounts@acme.example" and "orders@example.com" in message["From"]
    assert message["Reply-To"] == "orders@example.com" and "unsubscribe" in message["List-Unsubscribe"]
    text = message.get_content()
    assert "Chahbandar Trading" in text and "Springfield, IL 62701" in text and T.OPT_OUT_LINE in text
    assert (email.status, email.sent_by) == ("sent", "partner") and email.sent_at is not None
    assert (s.status, s.last_contacted_by) == ("emailed", "partner")
    assert s.follow_up_date == utcnow().date() + dt.timedelta(days=cfg.costs.outreach.follow_up_after_days)
    assert s.notes_log[0].kind == "email" and s.notes_log[0].username == "partner"


def test_footer_is_restored_if_someone_deleted_it(db_session, cfg, draft):
    email, _ = draft
    email.body = "Hi, please send your price list.\n\nAli"
    outbox = []
    mailer.send_email(db_session, email.id, "ali", SMTP, cfg, transport=outbox.append)
    assert T.OPT_OUT_LINE in outbox[0].get_content() and "100 Example Street" in outbox[0].get_content()


def blocked(db_session, cfg, email, env=SMTP):
    outbox = []
    with pytest.raises(mailer.SendBlocked) as error:
        mailer.send_email(db_session, email.id, "ali", env, cfg, transport=outbox.append)
    assert outbox == []                                             # nothing left the building
    return str(error.value)


def test_blocked_without_smtp(db_session, cfg, draft):
    assert "SMTP is not configured" in blocked(db_session, cfg, draft[0], env=Env())
    assert draft[0].status == "draft"


def test_blocked_without_business_name_and_address(db_session, cfg, draft):
    set_setting(db_session, "business", {**BUSINESS, "address": "", "business_name": ""}, "ali")
    db_session.flush()
    message = blocked(db_session, cfg, draft[0])
    assert "business name" in message and "postal address" in message


def test_blocked_for_do_not_contact_and_bad_address(db_session, cfg, draft):
    email, s = draft
    s.do_not_contact = True
    assert "do-not-contact" in blocked(db_session, cfg, email)
    s.do_not_contact = False
    email.to_email = "not-an-address"
    assert "invalid" in blocked(db_session, cfg, email)


def test_an_email_cannot_be_sent_twice(db_session, cfg, draft):
    email, _ = draft
    mailer.send_email(db_session, email.id, "ali", SMTP, cfg, transport=lambda m: None)
    assert "already sent" in blocked(db_session, cfg, email)


def test_an_email_recorded_as_sent_by_hand_cannot_be_sent_again(db_session, cfg, draft):
    email, _ = draft
    mailer.mark_sent_manually(db_session, email.id, "ali", cfg)
    assert "already sent" in blocked(db_session, cfg, email)


def test_templates_are_read_as_utf8(cfg, session_dirs, tmp_path, monkeypatch):
    """Notepad saves UTF-8. Read with the Windows default instead, "We’re" would go out as "Weâ€™re"."""
    import shutil

    config = tmp_path / "config"
    shutil.copytree(session_dirs["config"], config)
    template = config / "email_templates" / "follow_up.txt"
    text = template.read_text(encoding="utf-8")
    template.write_text(text.replace("\n", "\nWe’re still interested.\n", 1), encoding="utf-8")
    monkeypatch.setenv("ARB_CONFIG_DIR", str(config))
    _, body = T.draft("follow_up", BUSINESS, supplier(), cfg)
    assert "We’re still interested." in body


def test_rate_limits(db_session, cfg, draft):
    email, s = draft
    now = utcnow()
    assert mailer.rate_limit_problem(db_session, cfg, now) is None
    db_session.add(OutreachEmail(supplier_id=s.id, status="sent", sent_at=now - dt.timedelta(seconds=5), subject="x", body="x"))
    db_session.flush()
    assert "wait" in mailer.rate_limit_problem(db_session, cfg, now)
    assert "wait" in blocked(db_session, cfg, email)
    for minutes in range(1, cfg.costs.outreach.max_emails_per_hour):
        db_session.add(OutreachEmail(supplier_id=s.id, status="sent", sent_at=now - dt.timedelta(minutes=minutes + 1), subject="x", body="x"))
    db_session.flush()
    assert "Hourly limit" in mailer.rate_limit_problem(db_session, cfg, now + dt.timedelta(seconds=30))


def test_mail_server_failure_is_reported_and_not_marked_sent(db_session, cfg, draft):
    email, s = draft

    def refuse(message):
        raise ConnectionRefusedError("connection refused")

    with pytest.raises(mailer.SendBlocked, match="refused"):
        mailer.send_email(db_session, email.id, "ali", SMTP, cfg, transport=refuse)
    assert email.status == "failed" and "refused" in email.error and s.status == "not_contacted"


def test_follow_up_reminders(db_session, cfg, draft):
    email, s = draft
    mailer.mark_sent_manually(db_session, email.id, "ali", cfg)
    assert email.status == "marked_sent" and s.status == "emailed"
    today = utcnow().date()
    assert mailer.follow_ups_due(db_session, today) == []
    assert mailer.follow_ups_due(db_session, today + dt.timedelta(days=cfg.costs.outreach.follow_up_after_days)) == [s]
    s.status = "approved"
    assert mailer.follow_ups_due(db_session, today + dt.timedelta(days=30)) == []     # nothing to chase once approved


# ------------------------------------------------------------------ outreach from a deal
def test_item_inquiry_names_the_item(cfg):
    subject, body = T.draft("item_inquiry", BUSINESS, supplier(), cfg, item_title="Zyliss Lock N' Lift Can Opener",
                            item_code="085000000389", quantity=582)
    assert subject == "Price and availability check: Zyliss Lock N' Lift Can Opener"
    assert "Item: Zyliss Lock N' Lift Can Opener" in body and "UPC: 085000000389" in body
    assert "opening order of about 582 units" in body and "in stock" in body and "MAP" in body
    assert T.OPT_OUT_LINE in body and "[ITEM]" not in body
    _, no_quantity = T.draft("item_inquiry", BUSINESS, supplier(), cfg, item_title="Thing", item_code="1")
    assert "opening order" not in no_quantity


def test_brand_match_is_exact(session_dirs):
    assert T.match_brand("Gillette")["brand"] == "Procter & Gamble"
    assert T.match_brand("hasbro")["brand"] == "Hasbro"
    assert T.match_brand("all")["brand"] == "Henkel"
    assert T.match_brand("Zyliss") is None and T.match_brand("") is None
    assert T.match_brand("Gill") is None          # a fragment is not a brand
