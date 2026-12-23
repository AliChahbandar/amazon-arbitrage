"""Without Keepa data (no key, no upload) the app shows no deals; it never falls back to invented sample data."""
import re

import pytest
from sqlalchemy import func, select

from arb.models import Deal, PriceList, Run, Supplier, SupplierItem, SupplierNote


@pytest.fixture()
def no_key(session_dirs, tmp_path, monkeypatch):
    """Real-use settings: no Keepa key, sample data not forced, and a private database."""
    from arb.settings import reset_env_cache

    monkeypatch.setenv("KEEPA_API_KEY", "")
    monkeypatch.setenv("ARB_FORCE_MOCK", "false")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'live.db'}")
    reset_env_cache()
    yield
    monkeypatch.undo()
    reset_env_cache()


def test_no_key_means_no_market_data(no_key):
    from arb.settings import get_env
    from arb.sources.base import NoMarketData, get_market_source, market_mode

    assert not get_env().mock_mode and market_mode() == "none"
    with pytest.raises(NoMarketData, match="KEEPA_API_KEY"):
        get_market_source()


def test_forced_sample_mode_still_works_for_tests():
    from arb.settings import get_env
    from arb.sources.base import get_market_source

    assert get_env().mock_mode and get_market_source().is_mock


def test_clear_sample_data_keeps_real_suppliers(db_session, cfg, today):
    from arb.db import get_or_create_supplier
    from arb.pipeline import clear_sample_data, ensure_sample_data, run_pipeline
    from arb.sources.mock import MockSource

    real = get_or_create_supplier(db_session, "Kole Imports")
    db_session.add(SupplierNote(supplier_id=real.id, username="ali", kind="call", body="Asked for the catalogue."))
    assert ensure_sample_data(db_session)
    run_pipeline(db_session, cfg, MockSource(), today=today)
    assert db_session.scalar(select(func.count(Deal.id))) > 0

    assert clear_sample_data(db_session) == 5          # four sample distributors and the sample watchlist
    db_session.flush()
    count = lambda model: db_session.scalar(select(func.count()).select_from(model))  # noqa: E731
    assert count(Deal) == 0 and count(SupplierItem) == 0 and count(PriceList) == 0 and count(Run) == 0
    assert db_session.scalars(select(Supplier.name)).all() == ["Kole Imports"]
    assert [n.body for n in db_session.scalars(select(SupplierNote)).all()] == ["Asked for the catalogue."]


def test_dashboard_without_a_key_removes_sample_data_and_says_why(no_key):
    from fastapi.testclient import TestClient

    from arb.db import init_db, session_scope
    from arb.pipeline import ensure_sample_data
    from arb.web.app import app, throttle

    init_db()
    with session_scope() as session:                     # leftovers from an older version that defaulted to samples
        ensure_sample_data(session)
        assert session.scalar(select(func.count(Supplier.id)).where(Supplier.is_sample.is_(True))) == 5

    throttle._failures.clear()
    throttle._locked_until.clear()
    with TestClient(app) as client:
        with session_scope() as session:
            assert session.scalar(select(func.count(Supplier.id)).where(Supplier.is_sample.is_(True))) == 0
            assert session.scalar(select(func.count(SupplierItem.id))) == 0

        def token(path):
            return re.search(r'name="csrf_token" value="([^"]+)"', client.get(path).text).group(1)

        client.post("/login", data={"username": "ali", "password": "correct-horse-1", "csrf_token": token("/login")})
        deals = client.get("/").text
        assert "No Amazon data yet" in deals and "(SAMPLE)" not in deals and "Sample data." not in deals

        ran = client.post("/run", data={"csrf_token": token("/")})
        assert "Nothing was run" in ran.text and "KEEPA_API_KEY" in ran.text
        with session_scope() as session:
            assert session.scalar(select(func.count(Run.id))) == 0

        check = client.post("/check", data={"code": "085000000311", "cost": "17.25", "csrf_token": token("/check")})
        assert "No Keepa data yet" in check.text

        settings = client.get("/settings").text
        assert "No Keepa key and no Keepa upload, so no prices or deals" in settings
