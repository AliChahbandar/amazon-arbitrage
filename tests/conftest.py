"""Shared fixtures. Tests never touch the real config, database or .env."""
from __future__ import annotations

import datetime as dt
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Must be set before any `arb` module reads the environment.
os.environ["ARB_FORCE_MOCK"] = "true"
os.environ["ARB_SCHEDULER"] = "off"   # tests drive the scheduler by hand
os.environ.setdefault("SESSION_SECRET", "test-secret-not-for-production")
os.environ["USER1_NAME"] = "ali"
os.environ["USER1_PASSWORD"] = "correct-horse-1"
os.environ["USER2_NAME"] = "partner"
os.environ["USER2_PASSWORD"] = "correct-horse-2"
for key in ("KEEPA_API_KEY", "SMTP_HOST", "SMTP_FROM_EMAIL", "SPAPI_ENABLED", "DATABASE_URL"):
    os.environ[key] = ""


@pytest.fixture(scope="session")
def session_dirs(tmp_path_factory):
    """A private copy of config/ and an empty data dir for the whole test session."""
    base = tmp_path_factory.mktemp("arb")
    config = base / "config"
    shutil.copytree(ROOT / "config", config)
    # Fees, costs and rules are pinned to the snapshot in tests/fixtures/config, so the hand-checked
    # numbers below stay valid when the live config is edited from the dashboard.
    for snapshot in (ROOT / "tests" / "fixtures" / "config").glob("*.yaml"):
        shutil.copy2(snapshot, config / snapshot.name)
    data = base / "data"
    data.mkdir()
    os.environ["ARB_CONFIG_DIR"] = str(config)
    os.environ["ARB_DATA_DIR"] = str(data)
    from arb.config import clear_config_cache
    from arb.settings import reset_env_cache

    clear_config_cache()
    reset_env_cache()
    return {"config": config, "data": data}


@pytest.fixture()
def cfg(session_dirs):
    from arb.config import load_config

    return load_config(session_dirs["config"], reload=True)


@pytest.fixture()
def today():
    """A fixed day inside the 2026 holiday peak, so results do not drift with the calendar."""
    return dt.date(2026, 11, 26)


@pytest.fixture()
def db_session(session_dirs, tmp_path):
    """A fresh SQLite database per test."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from arb.models import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
