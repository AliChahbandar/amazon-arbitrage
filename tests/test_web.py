"""Login, sessions, CSRF and a smoke test of every page."""
import re
from types import SimpleNamespace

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


def test_changes_are_saved_before_the_redirect_is_sent(signed_in):
    """A browser follows a redirect at once, so a form's changes must be in the database before the response goes
    out. Otherwise "Draft email" lands on "That draft no longer exists"."""
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from arb.db import session_scope
    from arb.models import OutreachEmail, Supplier
    from arb.web.app import app

    def drafts() -> int:
        with session_scope() as session:
            return session.scalar(select(func.count(OutreachEmail.id)))

    seen: dict[str, int] = {}

    async def probe(scope, receive, send):
        async def watch(message):
            if message["type"] == "http.response.start" and scope.get("method") == "POST":
                seen["drafts_when_response_starts"] = drafts()
            await send(message)

        await app(scope, receive, watch)

    with session_scope() as session:
        supplier_id = session.scalars(select(Supplier).where(Supplier.kind != "watchlist")).first().id
    csrf = token(signed_in, "/suppliers")
    before = drafts()
    browser = TestClient(probe, cookies=signed_in.cookies)
    response = browser.post(f"/suppliers/{supplier_id}/emails", data={"template_key": "follow_up", "csrf_token": csrf},
                            follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/emails/")
    assert seen["drafts_when_response_starts"] == before + 1


def test_settings_validation_rejects_bad_weights(signed_in, session_dirs):
    before = (session_dirs["config"] / "rules.yaml").read_text()
    csrf = token(signed_in, "/settings")
    form = {"thresholds.min_net_profit": "2", "thresholds.min_roi_pct": "30", "thresholds.min_margin_pct": "15",
            "skip_rules.max_amazon_instock_pct_90d": "30", "skip_rules.max_fba_offers": "15", "skip_rules.max_price_drop_pct_90d": "15",
            "skip_rules.min_monthly_sales": "1",
            "buy_quantity.weeks_of_stock_min": "6", "buy_quantity.weeks_of_stock_max": "8", "spend_filter.max_min_order_cost": "3000",
            "planner.max_weeks_of_stock": "26", "planner.concentration_warning_pct": "50", "keepa_upload.max_age_days": "7",
            "thresholds.fast_seller_monthly_sold": "0", "thresholds.fast_seller_min_roi_pct": "20",
            "thresholds.fast_seller_min_margin_pct": "10",
            "weight_margin": "90", "weight_roi": "30",
            "weight_velocity": "15", "weight_competition": "12.5", "weight_stability": "12.5", "csrf_token": csrf}
    response = signed_in.post("/settings/rules", data=form)
    assert "must add to 100" in response.text
    assert (session_dirs["config"] / "rules.yaml").read_text() == before               # nothing was written


def test_automatic_runs_settings(signed_in, session_dirs):
    rules = session_dirs["config"] / "rules.yaml"
    before = rules.read_text()
    page = signed_in.get("/settings").text
    assert "Automatic runs" in page and 'name="every_minutes"' in page and "Keepa tokens" in page
    try:
        csrf = token(signed_in, "/settings")
        signed_in.post("/settings/schedule", data={"enabled": "1", "every_minutes": "30", "csrf_token": csrf})
        from arb.config import load_config

        schedule = load_config(reload=True).rules.schedule
        assert schedule.enabled and schedule.every_minutes == 30
        assert "# automatic runs" in rules.read_text()                      # comments survive the edit

        csrf = token(signed_in, "/settings")
        response = signed_in.post("/settings/schedule", data={"every_minutes": "5", "csrf_token": csrf})
        assert "15 to 1440" in response.text
        assert load_config(reload=True).rules.schedule.every_minutes == 30   # bad value not saved

        csrf = token(signed_in, "/settings")
        signed_in.post("/settings/schedule", data={"every_minutes": "60", "csrf_token": csrf})   # box unticked
        assert load_config(reload=True).rules.schedule.enabled is False
        assert "Automatic runs are off" in signed_in.get("/").text
    finally:
        rules.write_text(before)
        from arb.config import clear_config_cache

        clear_config_cache()


def test_a_settings_change_recalculates_without_new_lookups(signed_in, session_dirs, monkeypatch):
    """Saving a cost re-prices the stored deals from their saved market data. It must not look every item up again:
    with a Keepa key that spends tokens on every save and can keep the page waiting for minutes."""
    from sqlalchemy import select

    from arb import pipeline
    from arb.config import clear_config_cache, load_config
    from arb.db import session_scope
    from arb.models import Deal
    from arb.web.app import COST_FIELDS, _value

    def no_lookups():
        raise AssertionError("a settings change must not look items up again")

    def cost_form(**changes):
        costs_now = load_config(reload=True).costs
        form = {dotted: ("1" if _value(costs_now, dotted) else "") if kind == "bool" else str(_value(costs_now, dotted))
                for dotted, _, kind, _ in COST_FIELDS}
        return {**form, **changes, "csrf_token": token(signed_in, "/settings")}

    costs = session_dirs["config"] / "costs.yaml"
    before = costs.read_text()
    original = cost_form()
    with session_scope() as session:
        deal = session.scalars(select(Deal).where(Deal.status == "pass")).first()
        deal_id, freight = deal.id, deal.econ["base"]["freight_to_prep"]
    monkeypatch.setattr(pipeline, "get_market_source", no_lookups)
    try:
        response = signed_in.post("/settings/costs", data=cost_form(**{"freight.supplier_to_prep_per_lb": "5"}))
        assert "Deals were recalculated" in response.text
        with session_scope() as session:
            assert session.get(Deal, deal_id).econ["base"]["freight_to_prep"] > freight
    finally:
        monkeypatch.undo()
        signed_in.post("/settings/costs", data={**original, "csrf_token": token(signed_in, "/settings")})
        costs.write_text(before)
        clear_config_cache()


def test_new_deals_filter(signed_in):
    page = signed_in.get("/?new=1").text
    assert "started passing in the last 24 hours" in page
    assert signed_in.get("/?new=1&status=all").status_code == 200


def test_run_by_hand_waits_for_a_run_in_progress(signed_in):
    from arb.pipeline import run_slot

    csrf = token(signed_in, "/")
    with run_slot() as held:
        assert held
        response = signed_in.post("/run", data={"csrf_token": csrf})
    assert "already in progress" in response.text


def test_deals_table_shows_self_prep_roi_and_sales_and_sorts_by_roi(signed_in):
    html = signed_in.get("/").text
    head = html[html.index("<thead>"):html.index("</thead>")]
    for label in ("Self-prep ROI", "Bought / month"):
        assert label in head
    assert re.search(r'<th class="r" aria-sort="descending"><a [^>]*>ROI', head)        # best ROI first by default
    assert signed_in.get("/?status=all&sort=bought").status_code == 200
    assert signed_in.get("/?status=all&sort=self_prep_roi").status_code == 200
    assert "Self-prep winners" in html


def test_bought_per_month_filter_and_self_prep_tab(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal

    with session_scope() as session:
        deals = session.scalars(select(Deal)).all()
        busy = max(deals, key=lambda d: d.monthly_sold or 0)
        floor, busy_title = busy.monthly_sold, busy.title
        quiet_titles = [d.title for d in deals if (d.monthly_sold or 0) < floor]
        winner = next((d for d in deals if d.status == "fail"), None)
        winner.self_prep_pass, winner_title = True, winner.title
    page = signed_in.get(f"/?status=all&min_bought={floor}").text
    assert busy_title in page and not any(f">{t}<" in page for t in quiet_titles)
    tab = signed_in.get("/?status=self_prep").text
    assert winner_title in tab


def test_deal_detail_has_a_self_prep_column(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal

    with session_scope() as session:
        deal_id = session.scalars(select(Deal)).first().id
    detail = signed_in.get(f"/deals/{deal_id}/detail").text
    assert "If we prep it" in detail and "Bought last month" in detail


def test_keepa_export_upload_and_delete(signed_in, tmp_path):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import KeepaSnapshot, KeepaUpload
    from tests.test_keepa_export import MASK, NO_BUYBOX, write_export

    page = signed_in.get("/settings").text
    assert "Upload a Keepa export" in page
    path = write_export(tmp_path / "keepa.csv", [MASK, NO_BUYBOX])
    csrf = token(signed_in, "/settings")
    with open(path, "rb") as fh:
        response = signed_in.post("/settings/keepa", data={"csrf_token": csrf}, files={"file": ("keepa.csv", fh, "text/csv")})
    assert "Loaded 2 products from keepa.csv" in response.text
    assert "2 Amazon products" in response.text
    with session_scope() as session:
        upload_id = session.scalars(select(KeepaUpload)).one().id
        assert len(session.scalars(select(KeepaSnapshot)).all()) == 2
    removed = signed_in.post(f"/settings/keepa/{upload_id}/delete", data={"csrf_token": token(signed_in, "/settings")})
    assert "Removed keepa.csv" in removed.text
    with session_scope() as session:
        assert session.scalars(select(KeepaUpload)).first() is None


def test_a_file_that_is_not_a_keepa_export_is_refused(signed_in, tmp_path):
    path = tmp_path / "prices.csv"
    path.write_text("UPC,Cost\n012345678905,4.10\n", encoding="utf-8")
    with open(path, "rb") as fh:
        response = signed_in.post("/settings/keepa", data={"csrf_token": token(signed_in, "/settings")},
                                  files={"file": ("prices.csv", fh, "text/csv")})
    assert "does not look like a Keepa export" in response.text


def test_codes_for_keepa_download_and_shipping_checkbox(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Supplier, SupplierItem

    with session_scope() as session:
        supplier = Supplier(slug="keepa_codes_test", name="Keepa Codes Test")
        session.add(supplier)
        session.flush()
        for code in ("8809505547711", "028901051709", "8809505547711", "bad"):
            session.add(SupplierItem(supplier_id=supplier.id, code=code, each_cost=1.0))
        supplier_id = supplier.id
    page = signed_in.get(f"/suppliers/{supplier_id}").text
    assert "Codes for Keepa" in page and "Price includes shipping to us" in page
    download = signed_in.get(f"/suppliers/{supplier_id}/keepa-codes.txt")
    assert download.status_code == 200 and download.headers["content-type"].startswith("text/plain")
    assert "attachment" in download.headers["content-disposition"]
    assert download.text.split() == ["8809505547711", "028901051709"]

    form = {"status": "not_contacted", "price_includes_shipping": "1", "csrf_token": token(signed_in, f"/suppliers/{supplier_id}")}
    signed_in.post(f"/suppliers/{supplier_id}/update", data=form)
    with session_scope() as session:
        assert session.get(Supplier, supplier_id).price_includes_shipping is True


def test_fast_seller_bar_on_the_settings_page(signed_in, session_dirs):
    from arb.config import clear_config_cache, load_config
    from arb.web.app import RULE_FIELDS, _value

    rules = session_dirs["config"] / "rules.yaml"
    before = rules.read_text()
    page = signed_in.get("/settings").text
    assert "Fast sellers: bought per month at least" in page and "Fast sellers: minimum ROI (%)" in page
    current = load_config(reload=True).rules
    form = {dotted: ("1" if _value(current, dotted) else "") if kind == "bool" else str(_value(current, dotted))
            for dotted, _, kind, _ in RULE_FIELDS}
    form.update({f"weight_{k}": str(getattr(current.scoring.weights, k)) for k in ("margin", "roi", "velocity", "competition", "stability")})
    form.update({"thresholds.min_roi_pct": "25", "thresholds.min_margin_pct": "12", "thresholds.fast_seller_monthly_sold": "1,000",
                 "thresholds.fast_seller_min_roi_pct": "20", "thresholds.fast_seller_min_margin_pct": "10",
                 "csrf_token": token(signed_in, "/settings")})
    try:
        assert "Rules saved" in signed_in.post("/settings/rules", data=form).text
        t = load_config(reload=True).rules.thresholds
        assert (t.min_roi_pct, t.min_margin_pct, t.fast_seller_monthly_sold, t.fast_seller_min_roi_pct, t.fast_seller_min_margin_pct) \
            == (25, 12, 1000, 20, 10)
    finally:
        rules.write_text(before)
        clear_config_cache()


def test_codes_for_keepa_split_into_parts():
    from arb.web.app import code_parts

    codes = [f"{n:012d}" for n in range(250)]
    assert [len(p) for p in code_parts(codes, 100)] == [100, 100, 50]
    assert code_parts([], 100) == []


def test_logout(signed_in):
    csrf = token(signed_in, "/")
    assert signed_in.post("/logout", data={"csrf_token": csrf}, follow_redirects=False).headers["location"] == "/login"
    assert signed_in.get("/", follow_redirects=False).status_code == 303


def test_rejected_deals_leave_the_list_and_watching_has_a_tab(client):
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
    signed_in = client
    signed_in.post("/login", data={"username": "ali", "password": "correct-horse-1", "csrf_token": token(signed_in)})
    page = signed_in.get("/?status=pass&spend=off").text
    assert keep_title in page and drop_title not in page and ">Watching<" in page
    assert drop_title in signed_in.get("/?status=pass&spend=off&review=rejected").text
    assert drop_title in signed_in.get("/?status=pass&spend=off&review=any").text
    watching = signed_in.get("/?status=pass&spend=off&review=watching").text
    assert keep_title in watching and drop_title not in watching


def test_the_planner_can_plan_from_the_watching_list_only(client):
    from markupsafe import escape
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal

    with session_scope() as s:
        passing = s.scalars(select(Deal).where(Deal.status == "pass").order_by(Deal.id)).all()
        assert len(passing) >= 2
        before = {d.id: d.review_status for d in passing}
        for d in passing:
            d.review_status = "new"
        passing[0].review_status = "watching"
        watched_title = str(escape(passing[0].title))
    try:
        client.post("/login", data={"username": "ali", "password": "correct-horse-1", "csrf_token": token(client)})
        page = client.get("/planner?amount=100000&include=watching").text
        assert 'value="checked" selected' in page and "What to buy" in page
        assert page.count('<div class="deal-title">') == 1 and watched_title in page   # only the watched deal
    finally:
        with session_scope() as s:
            for deal_id, status in before.items():
                s.get(Deal, deal_id).review_status = status


def test_each_deal_links_to_the_product_on_the_supplier_site_and_amazon(client):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal, Supplier
    from arb.web.app import product_link

    with session_scope() as s:
        deal = s.scalars(select(Deal).where(Deal.status == "pass").order_by(Deal.id)).first()
        supplier = s.get(Supplier, deal.supplier_id)
        old = (supplier.product_url, supplier.is_sample, deal.review_status, deal.is_sample)
        supplier.product_url, supplier.is_sample = "https://shop.example/item/{code}/", False
        deal.review_status, deal.is_sample = "watching", False
        code, asin, deal_id, supplier_id = deal.code, deal.asin, deal.id, supplier.id
        before_others = {d.id: d.review_status for d in s.scalars(select(Deal).where(Deal.id != deal_id, Deal.review_status == "watching"))}
        for d in s.scalars(select(Deal).where(Deal.id != deal_id, Deal.review_status == "watching")):
            d.review_status = "new"
    try:
        client.post("/login", data={"username": "ali", "password": "correct-horse-1", "csrf_token": token(client)})
        link = f"https://shop.example/item/{code}/"
        assert link in client.get("/?status=all&spend=off").text
        plan = client.get("/planner?amount=100000&include=checked").text
        assert link in plan and f"https://www.amazon.com/dp/{asin}" in plan
        assert client.get("/planner").text.count(link) == 1          # the amount is remembered
        csrf = token(client, f"/suppliers/{supplier_id}")
        client.post(f"/suppliers/{supplier_id}/update", data={"status": "not_contacted", "csrf_token": csrf})
        with session_scope() as s:                                   # a form without the field keeps the link
            assert s.get(Supplier, supplier_id).product_url == "https://shop.example/item/{code}/"
        assert product_link(None, code) == "" and product_link(SimpleNamespace(product_url="", is_sample=False), code) == ""
    finally:
        with session_scope() as s:
            supplier, deal = s.get(Supplier, supplier_id), s.get(Deal, deal_id)
            supplier.product_url, supplier.is_sample, deal.review_status, deal.is_sample = old
            for i, status in before_others.items():
                s.get(Deal, i).review_status = status



def test_what_to_buy_leaves_out_items_that_sell_less_than_the_minimum(client):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal

    with session_scope() as s:
        passing = s.scalars(select(Deal).where(Deal.status == "pass").order_by(Deal.id)).all()
        before = {d.id: (d.review_status, d.monthly_sold) for d in passing}
        for d in passing:
            d.review_status = "new"
        passing[0].review_status, passing[0].monthly_sold = "watching", 150
    try:
        client.post("/login", data={"username": "ali", "password": "correct-horse-1", "csrf_token": token(client)})
        fast_enough = client.get("/planner?amount=100000&include=checked&min_bought=100").text
        assert fast_enough.count('<div class="deal-title">') == 1 and "Every item sells at least 100 a month" in fast_enough
        too_slow = client.get("/planner?amount=100000&include=checked&min_bought=500").text
        assert '<div class="deal-title">' not in too_slow and "1 deal left out" in too_slow
        assert 'value="500"' in client.get("/planner").text                  # the minimum is remembered
    finally:
        with session_scope() as s:
            for deal_id, (status, sold) in before.items():
                deal = s.get(Deal, deal_id)
                deal.review_status, deal.monthly_sold = status, sold


def test_amazon_approval_shows_on_the_deal_and_can_be_asked_again(signed_in):
    from sqlalchemy import select

    from arb.db import session_scope
    from arb.models import Deal, ListingCheck

    link = "https://sellercentral.amazon.com/hz/approvalrequest/restrictions/approve?asin=B000TEST01"
    with session_scope() as session:
        sellable, gated = session.scalars(select(Deal).where(Deal.status == "pass")).all()[:2]
        sellable.econ = {**sellable.econ, "restriction": {"verdict": "sell", "reasons": [], "apply_url": "", "error": "",
                                                          "checked_at": "2026-12-23T14:05"}}
        gated.econ = {**gated.econ, "restriction": {"verdict": "apply", "reasons": ["You need approval to list in this brand."],
                                                    "apply_url": link, "error": "", "checked_at": "2026-12-23T14:05"}}
        session.add(ListingCheck(asin="B000TEST01", verdict="apply"))
        sellable_id, gated_id = sellable.id, gated.id
    assert "Amazon says our account can list this new" in signed_in.get(f"/deals/{sellable_id}/detail").text
    detail = signed_in.get(f"/deals/{gated_id}/detail").text
    assert "Needs approval" in detail and f'href="{link}"' in detail and "You need approval to list in this brand." in detail
    assert "Can sell" in signed_in.get("/").text
    assert "Amazon approval isn't being checked" not in signed_in.get("/").text     # sample mode says so instead
    assert "Connect it so every deal is checked on Amazon" in signed_in.get("/settings").text

    response = signed_in.post("/settings/amazon-check/reset", data={"csrf_token": token(signed_in, "/settings")})
    assert "Cleared 1 stored Amazon answers" in response.text
    with session_scope() as session:
        assert session.scalars(select(ListingCheck)).first() is None
