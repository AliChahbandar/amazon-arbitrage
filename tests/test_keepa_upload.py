"""Keepa exports uploaded by hand: stored, matched to supplier items, and used by the deal finder."""
import datetime as dt

from sqlalchemy import select

from arb import pipeline
from arb.models import Deal, KeepaUpload, Supplier, SupplierItem
from arb.settings import Env
from arb.sources import base as sources_base
from arb.sources.keepa_upload import (
    KeepaUploadSource, delete_keepa_upload, has_keepa_uploads, import_keepa_export, keepa_codes_for_supplier,
)
from tests.test_keepa_export import MASK, NO_BUYBOX, write_export

TODAY = dt.date(2026, 12, 23)
NOW = dt.datetime(2026, 12, 23, 15, 0)


def upload(db_session, cfg, tmp_path, rows, name="keepa.csv", when=NOW):
    path = write_export(tmp_path / name, rows)
    record = import_keepa_export(db_session, path, cfg, filename=name, username="ali", captured_at=when)
    db_session.flush()
    return record


def test_import_then_find_by_upc_ean_or_asin(db_session, cfg, tmp_path):
    record = upload(db_session, cfg, tmp_path, [MASK, NO_BUYBOX])
    assert (record.rows_total, record.products) == (2, 2)
    found = KeepaUploadSource(db_session).lookup(
        ["737798456725", "8809505547711", "B00055TYRO", "028901051709", "00737798456725", "999999999999"]
    )
    assert found["737798456725"].asin == "B07WHF67QY"
    assert found["8809505547711"].asin == "B07WHF67QY"
    assert found["B00055TYRO"].asin == "B00055TYRO"
    assert found["028901051709"].asin == "B00055TYRO"
    assert found["00737798456725"].asin == "B07WHF67QY"      # same UPC written as a 14-digit GTIN
    assert "999999999999" not in found


def test_a_newer_upload_replaces_older_numbers(db_session, cfg, tmp_path):
    first = upload(db_session, cfg, tmp_path, [MASK, NO_BUYBOX], "one.csv", NOW - dt.timedelta(days=3))
    upload(db_session, cfg, tmp_path, [{**MASK, "Buy Box 🚚: 90 days avg.": "$ 15.50"}], "two.csv")
    assert KeepaUploadSource(db_session).lookup(["B07WHF67QY"])["B07WHF67QY"].price_avg90 == 15.50
    delete_keepa_upload(db_session, first.id)
    db_session.flush()
    found = KeepaUploadSource(db_session).lookup(["B07WHF67QY", "B00055TYRO"])
    assert "B07WHF67QY" in found                 # owned by the newer upload, so it stays
    assert "B00055TYRO" not in found             # only the deleted upload had it
    assert len(db_session.scalars(select(KeepaUpload)).all()) == 1


def test_a_code_on_two_listings_goes_to_the_better_seller(db_session, cfg, tmp_path):
    slow = {**MASK, "ASIN": "B000000001", "Bought in past month": "50"}
    fast = {**MASK, "ASIN": "B000000002", "Bought in past month": "300"}
    upload(db_session, cfg, tmp_path, [slow, fast])
    assert KeepaUploadSource(db_session).lookup(["737798456725"])["737798456725"].asin == "B000000002"


def real_supplier_with_mask(db_session):
    supplier = Supplier(slug="qogita", name="Qogita", price_includes_shipping=True)
    db_session.add(supplier)
    db_session.flush()
    db_session.add(SupplierItem(supplier_id=supplier.id, code="8809505547711", title="JM Solution Pink Snail Mask",
                                brand="JM Solution", each_cost=4.13))
    db_session.flush()
    return supplier


def test_the_deal_finder_runs_on_uploaded_data(db_session, cfg, tmp_path):
    supplier = real_supplier_with_mask(db_session)
    upload(db_session, cfg, tmp_path, [MASK])
    run = pipeline.run_pipeline(db_session, cfg, KeepaUploadSource(db_session), today=TODAY, username="test")
    deal = db_session.scalars(select(Deal).where(Deal.supplier_id == supplier.id)).one()
    assert run.source == "keepa_upload" and run.not_found == 0
    assert deal.asin == "B07WHF67QY" and deal.is_sample is False
    assert deal.monthly_sold == 200
    assert deal.econ["base"]["freight_to_prep"] == 0            # Qogita's price includes shipping
    assert any(f["key"] == "hazmat_unchecked" for f in deal.flags)
    assert not any(f["key"] == "keepa_old" for f in deal.flags)


def test_uploaded_data_older_than_a_week_is_flagged(db_session, cfg, tmp_path):
    supplier = real_supplier_with_mask(db_session)
    upload(db_session, cfg, tmp_path, [MASK], when=NOW - dt.timedelta(days=10))
    pipeline.run_pipeline(db_session, cfg, KeepaUploadSource(db_session), today=TODAY, username="test")
    deal = db_session.scalars(select(Deal).where(Deal.supplier_id == supplier.id)).one()
    old = next(f for f in deal.flags if f["key"] == "keepa_old")
    assert old["level"] == "warn" and "10 days" in old["label"]


def test_codes_for_keepa_are_the_suppliers_valid_codes_once_each(db_session, cfg):
    supplier = real_supplier_with_mask(db_session)
    for code in ("8809505547711", "028901051709", "not-a-code", "B00055TYRO"):
        db_session.add(SupplierItem(supplier_id=supplier.id, code=code, each_cost=1.0))
    db_session.flush()
    assert keepa_codes_for_supplier(db_session, supplier.id) == ["8809505547711", "028901051709", "B00055TYRO"]


def test_codes_for_keepa_can_skip_codes_with_fresh_data(db_session, cfg, tmp_path):
    supplier = real_supplier_with_mask(db_session)
    db_session.add(SupplierItem(supplier_id=supplier.id, code="028901051709", each_cost=1.0))
    db_session.add(SupplierItem(supplier_id=supplier.id, code="012345678905", each_cost=1.0))
    upload(db_session, cfg, tmp_path, [MASK], "fresh.csv", NOW)
    upload(db_session, cfg, tmp_path, [NO_BUYBOX], "old.csv", NOW - dt.timedelta(days=9))
    codes = keepa_codes_for_supplier(db_session, supplier.id, skip_fresh_days=7, now=NOW)
    assert codes == ["028901051709", "012345678905"]       # the mask was checked today; the slicer 9 days ago


def test_market_mode_prefers_the_api_then_uploads_and_never_invents_data(db_session, cfg, tmp_path, monkeypatch):
    def env(**kw):
        monkeypatch.setattr(sources_base, "get_env", lambda: Env(**kw))

    env(force_mock=False, keepa_api_key="")
    assert sources_base.market_mode(db_session) == "none"          # no data: no deals, no sample data
    upload(db_session, cfg, tmp_path, [MASK])
    assert has_keepa_uploads(db_session)
    assert sources_base.market_mode(db_session) == "upload"
    env(force_mock=False, keepa_api_key="abc")
    assert sources_base.market_mode(db_session) == "api"
    env(force_mock=True, keepa_api_key="abc")
    assert sources_base.market_mode(db_session) == "sample"
