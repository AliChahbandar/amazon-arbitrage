"""Login, sessions, CSRF and a smoke test of every page."""
import re

import pytest

from arb.auth import LoginThrottle, hash_password, verify_password


def test_password_hashing():
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$") and "correct horse" not in stored
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong", stored) and not verify_password("", stored)
    assert hash_password("correct horse battery") != stored          # fresh salt every time
    assert not verify_password("x", "not-a-hash") and not verify_password("x", "bcrypt$1$2$3$4$5")
    with pytest.raises(ValueError):
        hash_password("")


def test_login_throttle():
    throttle = LoginThrottle(max_failures=3, window_seconds=60, lock_seconds=60)
    for _ in range(2):
        throttle.record_failure("ali|1.2.3.4")
    assert throttle.seconds_locked("ali|1.2.3.4") == 0
    throttle.record_failure("ali|1.2.3.4")
    assert throttle.seconds_locked("ali|1.2.3.4") > 0 and throttle.seconds_locked("partner|1.2.3.4") == 0
    throttle.record_success("ali|1.2.3.4")
    assert throttle.seconds_locked("ali|1.2.3.4") == 0


@pytest.fixture(scope="module")
def client(session_dirs):
    from fastapi.testclient import TestClient

    from arb.web.app import app, throttle

    throttle._failures.clear()
    throttle._locked_until.clear()
    with TestClient(app) as c:
        yield c


def token(client, path="/login"):
    return re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text).group(1)


@pytest.fixture(scope="module")
def signed_in(client):
    response = client.post("/login", data={"username": "ali", "password": "correct-horse-1", "csrf_token": token(client)},
                           follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"
    return client


PAGES = ["/", "/?status=all&sort=roi&dir=asc&category=toys", "/?spend=1000", "/check", "/planner", "/planner?amount=3000",
         "/categories", "/prep-centers", "/suppliers", "/suppliers?brand=tide&sole=1", "/settings", "/getting-started", "/activity"]


def test_every_page_is_behind_login(session_dirs):
    from fastapi.testclient import TestClient

    from arb.web.app import app

    with TestClient(app) as anonymous:
        for path in PAGES + ["/suppliers/1", "/deals/1/detail", "/emails/1", "/brands?brand=tide"]:
            response = anonymous.get(path, follow_redirects=False)
            assert response.status_code == 303 and response.headers["location"] == "/login", path
        assert anonymous.post("/run", follow_redirects=False).status_code == 303
        assert anonymous.get("/healthz").text == "ok"
        assert anonymous.get("/docs", follow_redirects=False).status_code == 303          # no open API docs


def test_wrong_password_is_rejected(client):
    response = client.post("/login", data={"username": "ali", "password": "nope", "csrf_token": token(client)})
    assert response.status_code == 401 and "do not match" in response.text
    response = client.post("/login", data={"username": "nobody", "password": "nope", "csrf_token": token(client)})
    assert response.status_code == 401 and "do not match" in response.text               # same message: no user enumeration


def test_both_accounts_exist_with_hashed_passwords(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import User

    with session_scope() as session:
        users = {u.username: u for u in session.scalars(select(User)).all()}
    assert set(users) == {"ali", "partner"}
    assert all(u.password_hash.startswith("scrypt$") and "correct-horse" not in u.password_hash for u in users.values())


@pytest.mark.parametrize("path", PAGES)
def test_pages_render(signed_in, path):
    response = signed_in.get(path)
    assert response.status_code == 200, path
    assert "Sample data." in response.text                         # mock mode is always labelled
    assert response.headers["x-frame-options"] == "DENY" and "default-src 'self'" in response.headers["content-security-policy"]


def test_deals_page_leads_with_margin(signed_in):
    html = signed_in.get("/").text
    head = html[html.index("<thead>"):html.index("</thead>")]
    order = [head.index(label) for label in ("Net profit / unit", "Net margin", "ROI", "If it goes badly", "Where the sale price goes")]
    assert order == sorted(order)
    assert "Run the deal finder" in html and 'class="bar' in html


def test_deal_breakdown_and_review_records_the_user(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Activity, Deal

    with session_scope() as session:
        deal_id = session.scalars(select(Deal).where(Deal.status == "pass")).first().id
    detail = signed_in.get(f"/deals/{deal_id}/detail").text
    for label in ("Referral fee", "FBA fulfillment fee", "Fuel and logistics surcharge", "Inbound placement fee",
                  "Prep center fees", "Returns reserve", "Seller plan allocation", "Pessimistic", "If FBM", "Prep center comparison"):
        assert label in detail
    csrf = token(signed_in, "/")
    response = signed_in.post(f"/deals/{deal_id}/review", data={"decision": "approved", "note": "5 cases", "csrf_token": csrf})
    assert response.status_code == 200 and "Approved by <strong>ali</strong>" in response.text
    with session_scope() as session:
        deal = session.get(Deal, deal_id)
        assert (deal.review_status, deal.reviewed_by, deal.review_note) == ("approved", "ali", "5 cases")
        assert session.scalars(select(Activity).where(Activity.action == "deal_approved", Activity.username == "ali")).first()


def test_supplier_outreach_from_a_deal(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal, OutreachEmail, Supplier

    with session_scope() as session:
        deal = session.scalars(select(Deal).where(Deal.brand == "Zyliss", Deal.supplier_name != "Watchlist")).one()
        deal_id, supplier_id, title, code = deal.id, deal.supplier_id, deal.title, deal.code
        watchlist_id = session.scalars(select(Deal).where(Deal.supplier_name == "Watchlist")).first().id
        gated_id = session.scalars(select(Deal).where(Deal.brand == "Gillette")).first().id

    row = signed_in.get("/?status=all&q=Zyliss").text
    assert "Contact supplier" in row and "Not contacted" in row
    detail = signed_in.get(f"/deals/{deal_id}/detail").text
    for text in ("Supplier outreach", "Ask about this item", "Ask to open an account", "Ask for a new price list", "Nothing is sent until you click Send"):
        assert text in detail
    assert "nobody on file to write to" in signed_in.get(f"/deals/{watchlist_id}/detail").text
    gated = signed_in.get(f"/deals/{gated_id}/detail").text
    assert "Getting approved for Gillette" in gated and "Imperial Distributors" in gated and "Draft request" in gated

    csrf = token(signed_in, "/")
    created = signed_in.post(f"/deals/{deal_id}/emails", data={"template_key": "item_inquiry", "csrf_token": csrf}, follow_redirects=False)
    assert created.status_code == 303 and created.headers["location"].startswith("/emails/")
    draft = signed_in.get(created.headers["location"]).text
    assert "It has not been sent" in draft and "About the deal" in draft and code in draft
    with session_scope() as session:
        email = session.scalars(select(OutreachEmail).where(OutreachEmail.deal_id == deal_id)).one()
        assert (email.status, email.supplier_id, email.sent_at, email.created_by) == ("draft", supplier_id, None, "ali")
        assert title in email.subject and "opening order of about" in email.body
        assert session.get(Supplier, supplier_id).status == "not_contacted"          # drafting is not contacting
    assert "Price and availability check" in signed_in.get(f"/deals/{deal_id}/detail").text   # the draft is listed on the deal

    noted = signed_in.post(f"/deals/{deal_id}/supplier-note", data={"body": "Quoted 5.60 by phone", "csrf_token": csrf})
    assert noted.status_code == 200 and "Quoted 5.60 by phone" in noted.text
    with session_scope() as session:
        note = session.get(Supplier, supplier_id).notes_log[0]
        assert note.username == "ali" and note.body.startswith("About Zyliss")
    refused = signed_in.post(f"/deals/{watchlist_id}/emails", data={"template_key": "item_inquiry", "csrf_token": csrf}, follow_redirects=False)
    assert refused.headers["location"] == "/"


def test_posts_need_a_csrf_token(signed_in):
    assert signed_in.post("/run", data={}, follow_redirects=False).status_code == 403
    assert signed_in.post("/run", data={"csrf_token": "forged"}, follow_redirects=False).status_code == 403
    assert signed_in.post("/logout", data={}, follow_redirects=False).status_code == 403


def test_quick_check(signed_in):
    csrf = token(signed_in, "/check")
    ok = signed_in.post("/check", data={"code": "B0SMPL0014", "cost": "6.40", "csrf_token": csrf}, headers={"hx-request": "true"})
    assert ok.status_code == 200 and "Net profit per unit" in ok.text and "Schick" in ok.text and "Passes" in ok.text
    missing = signed_in.post("/check", data={"code": "B0NOTREAL1", "cost": "5", "csrf_token": csrf}, headers={"hx-request": "true"})
    assert "was not found" in missing.text
    bad = signed_in.post("/check", data={"code": "B0SMPL0014", "cost": "abc", "csrf_token": csrf}, headers={"hx-request": "true"})
    assert "number above zero" in bad.text


def test_supplier_crm_flow_and_draft_is_not_sent(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import OutreachEmail, Supplier

    csrf = token(signed_in, "/suppliers")
    created = signed_in.post("/suppliers", data={"name": "Test Wholesale Co", "email": "sales@test.example", "categories": ["toys"],
                                                 "csrf_token": csrf}, follow_redirects=False)
    supplier_url = created.headers["location"]
    assert signed_in.get(supplier_url).status_code == 200
    signed_in.post(f"{supplier_url}/notes", data={"body": "Left a voicemail", "csrf_token": csrf})
    draft = signed_in.post(f"{supplier_url}/emails", data={"template_key": "first_inquiry", "csrf_token": csrf}, follow_redirects=False)
    email_url = draft.headers["location"]
    page = signed_in.get(email_url).text
    assert "It has not been sent" in page and "Cannot send from here yet" in page       # no SMTP, no business address
    blocked = signed_in.post(f"{email_url}/send", data={"csrf_token": csrf})
    assert "Not sent." in blocked.text
    with session_scope() as session:
        supplier = session.scalars(select(Supplier).where(Supplier.name == "Test Wholesale Co")).one()
        email = session.scalars(select(OutreachEmail).where(OutreachEmail.supplier_id == supplier.id)).one()
        assert email.status == "draft" and email.sent_at is None and supplier.status == "not_contacted"
        assert [n.username for n in supplier.notes_log] == ["ali"]


def test_keepa_barcodes_download_and_export_upload(signed_in, tmp_path):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Supplier, SupplierItem
    from arb.paths import keepa_export_files
    from tests.test_keepa_export import SINGLE, write_export

    with session_scope() as session:
        supplier = session.scalars(select(Supplier).join(SupplierItem).limit(1)).first()
        codes = session.scalars(select(SupplierItem.code).where(SupplierItem.supplier_id == supplier.id).order_by(SupplierItem.id)).all()
        supplier_url = f"/suppliers/{supplier.id}"
    page = signed_in.get(supplier_url).text
    assert "Amazon data from Keepa" in page and f"{supplier_url}/keepa-barcodes/1.txt" in page
    part = signed_in.get(f"{supplier_url}/keepa-barcodes/1.txt")
    assert part.status_code == 200 and part.text.split() == list(dict.fromkeys(codes))[:5000]
    assert "attachment" in part.headers["content-disposition"]
    assert signed_in.get(f"{supplier_url}/keepa-barcodes/99.txt").status_code == 404

    csrf = token(signed_in, supplier_url)
    before = set(keepa_export_files())
    try:
        good = write_export(tmp_path / "KeepaExport-web.xlsx", [SINGLE])
        with open(good, "rb") as fh:
            done = signed_in.post("/keepa/upload", data={"csrf_token": csrf, "back": f"{supplier_url}#keepa"},
                                  files={"file": ("KeepaExport-web.xlsx", fh)})
        assert "Keepa export saved: 1 Amazon listings" in done.text and "KeepaExport-web.xlsx" in done.text
        bad = write_export(tmp_path / "notkeepa.xlsx", [SINGLE], header=["Locale", "ASIN"])
        with open(bad, "rb") as fh:
            refused = signed_in.post("/keepa/upload", data={"csrf_token": csrf}, files={"file": ("notkeepa.xlsx", fh)})
        assert "not a Keepa Product Viewer export" in refused.text
        assert len(set(keepa_export_files()) - before) == 1          # the refused file was not kept
    finally:
        for path in set(keepa_export_files()) - before:
            path.unlink()


def test_settings_validation_rejects_bad_weights(signed_in, session_dirs):
    before = (session_dirs["config"] / "rules.yaml").read_text()
    csrf = token(signed_in, "/settings")
    form = {"thresholds.min_net_profit": "2", "thresholds.min_roi_pct": "30", "thresholds.min_margin_pct": "15",
            "skip_rules.max_amazon_instock_pct_90d": "30", "skip_rules.max_fba_offers": "15", "skip_rules.max_price_drop_pct_90d": "15",
            "skip_rules.min_monthly_sales": "1", "buy_quantity.weeks_of_stock_min": "6", "buy_quantity.weeks_of_stock_max": "8", "spend_filter.max_min_order_cost": "3000",
            "planner.max_weeks_of_stock": "26", "planner.concentration_warning_pct": "50", "weight_margin": "90", "weight_roi": "30",
            "weight_velocity": "15", "weight_competition": "12.5", "weight_stability": "12.5", "csrf_token": csrf}
    response = signed_in.post("/settings/rules", data=form)
    assert "must add to 100" in response.text
    assert (session_dirs["config"] / "rules.yaml").read_text() == before               # nothing was written


def test_logout(signed_in):
    csrf = token(signed_in, "/")
    assert signed_in.post("/logout", data={"csrf_token": csrf}, follow_redirects=False).headers["location"] == "/login"
    assert signed_in.get("/", follow_redirects=False).status_code == 303


def test_rejected_deals_leave_the_list_and_watching_has_a_tab(signed_in):
    from markupsafe import escape

    from arb.db import session_scope
    from arb.models import Deal
    from sqlalchemy import select

    with session_scope() as s:
        every = s.scalars(select(Deal)).all()
        prefixes = [d.title[:30] for d in every]
        passing = [d for d in every if d.status == "pass" and prefixes.count(d.title[:30]) == 1]
        assert len(passing) >= 2
        keep, drop = passing[0], passing[1]
        keep.review_status, drop.review_status = "watching", "rejected"
        keep_title, drop_title = str(escape(keep.title[:30])), str(escape(drop.title[:30]))
    page = signed_in.get("/?status=pass&spend=off").text
    assert keep_title in page and drop_title not in page and ">Watching<" in page
    assert drop_title in signed_in.get("/?status=pass&spend=off&review=rejected").text
    assert drop_title in signed_in.get("/?status=pass&spend=off&review=any").text
    watching = signed_in.get("/?status=pass&spend=off&review=watching").text
    assert keep_title in watching and drop_title not in watching
