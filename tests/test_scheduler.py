"""Automatic runs: the timer, the one-run-at-a-time lock, new-deal marking and the price-list drop folder."""
import datetime as dt
import os
import shutil
import threading
from types import SimpleNamespace

from sqlalchemy import select

from arb import pipeline
from arb.config import Schedule
from arb.models import Deal, PriceList, Run, Supplier, SupplierItem, utcnow
from arb.paths import sample_dir
from arb.scheduler import AUTOMATIC, Scheduler, import_dropped_price_lists, next_due
from arb.sources.mock import MockSource

TODAY = dt.date(2026, 11, 26)


def schedule_cfg(**kwargs):
    return SimpleNamespace(rules=SimpleNamespace(schedule=Schedule(**kwargs)))


def test_new_passing_deals_are_marked_once(db_session, cfg):
    pipeline.ensure_sample_data(db_session)
    first = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY)
    db_session.flush()
    assert first.deals_pass > 0 and first.new_pass == first.deals_pass
    passing = db_session.scalars(select(Deal).where(Deal.status == "pass")).all()
    stamps = {d.id: d.passing_since for d in passing}
    assert all(stamps.values())
    assert all(d.passing_since is None for d in db_session.scalars(select(Deal).where(Deal.status != "pass")))

    second = pipeline.run_pipeline(db_session, cfg, MockSource(), today=TODAY)
    db_session.flush()
    assert second.new_pass == 0                                   # nothing changed, nothing new
    assert {d.id: d.passing_since for d in db_session.scalars(select(Deal).where(Deal.status == "pass"))} == stamps

    strict = cfg.model_copy(update={"rules": cfg.rules.model_copy(update={
        "thresholds": cfg.rules.thresholds.model_copy(update={"min_net_profit": 1000})})})
    third = pipeline.run_pipeline(db_session, strict, MockSource(), today=TODAY)
    db_session.flush()
    assert third.deals_pass == 0 and third.new_pass == 0
    assert all(d.passing_since is None for d in db_session.scalars(select(Deal)))


def test_lookups_finish_before_the_database_is_written(db_session, cfg):
    """A slow Keepa run must not hold the database locked: no Run row exists while lookups are going on."""
    pipeline.ensure_sample_data(db_session)
    seen = []

    class WatchingSource(MockSource):
        def lookup(self, codes, *, with_offers=False):
            seen.append(db_session.new or db_session.dirty)
            return super().lookup(codes, with_offers=with_offers)

    pipeline.run_pipeline(db_session, cfg, WatchingSource(), today=TODAY)
    assert seen and not any(seen)


def test_only_one_run_at_a_time(session_dirs):
    with pipeline.run_slot() as first:
        assert first
        with pipeline.run_slot() as second:
            assert not second
        other = []
        thread = threading.Thread(target=lambda: other.append(pipeline.run_slot().__enter__()))
        thread.start()
        thread.join()
        assert other == [False]
    with pipeline.run_slot() as again:
        assert again


def test_next_due(db_session):
    on = schedule_cfg(every_minutes=60)
    before = utcnow()
    assert next_due(db_session, on) >= before                      # never run: due now
    finished = dt.datetime(2026, 11, 26, 12, 0)
    db_session.add(Run(source="mock", triggered_by="ali", finished_at=finished))
    db_session.flush()
    assert next_due(db_session, on) == finished + dt.timedelta(minutes=60)
    assert next_due(db_session, schedule_cfg(every_minutes=15)) == finished + dt.timedelta(minutes=15)
    # a failed attempt also pushes the next try back, so a broken run is not retried every 30 seconds
    attempt = finished + dt.timedelta(minutes=50)
    assert next_due(db_session, on, attempt) == attempt + dt.timedelta(minutes=60)
    assert next_due(db_session, schedule_cfg(enabled=False)) is None


def test_schedule_limits():
    import pytest
    from pydantic import ValidationError

    assert Schedule().every_minutes == 60 and Schedule().enabled
    for bad in (0, 5, 14, 1441):
        with pytest.raises(ValidationError):
            Schedule(every_minutes=bad)


def test_scheduler_runs_when_due_then_waits(session_dirs):
    from arb.db import init_db, session_scope

    init_db()
    s = Scheduler()
    assert s.run_once() is True
    assert s.last_error == ""
    with session_scope() as session:
        run = session.scalar(select(Run).order_by(Run.id.desc()).limit(1))
        assert run.triggered_by == AUTOMATIC and run.finished_at is not None and run.deals_total > 0
    assert list((session_dirs["data"] / "reports").glob("deals_*.csv"))           # dated, rewritten each run
    assert s.tick() is False                                        # just ran
    assert s.tick(now=utcnow() + dt.timedelta(minutes=61)) is True  # an hour later it runs again
    with pipeline.run_slot() as held:                               # a run by hand is going on
        assert held
        assert s.run_once() is False


def test_scheduler_does_not_start_when_switched_off(monkeypatch):
    monkeypatch.setenv("ARB_SCHEDULER", "off")
    s = Scheduler()
    assert s.start() is False and not s.alive


def test_scheduler_thread_starts_and_stops(monkeypatch):
    monkeypatch.setenv("ARB_SCHEDULER", "on")
    monkeypatch.setattr("arb.scheduler.FIRST_CHECK_SECONDS", 3600)
    s = Scheduler()
    assert s.start() is True and s.alive
    s.stop()
    assert not s.alive


def test_dropped_price_lists_are_imported_when_they_change(db_session, session_dirs, tmp_path):
    folder = tmp_path / "drop"
    folder.mkdir()
    cfg = schedule_cfg(pricelists_folder=str(folder))
    shutil.copy(sample_dir() / "northeast_hba_pricelist.csv", folder / "sample_northeast_hba.csv")
    (folder / "no_mapping_here.csv").write_text("upc,cost\n012345678905,1.00\n")
    (folder / "notes.txt").write_text("ignored")

    notes = import_dropped_price_lists(db_session, cfg)
    assert any("sample_northeast_hba.csv: imported" in n for n in notes)
    assert any("no_mapping_here.csv: skipped" in n for n in notes)
    assert not any("notes.txt" in n for n in notes)
    supplier = db_session.scalars(select(Supplier).where(Supplier.name == "Northeast HBA Wholesale (SAMPLE)")).one()
    assert db_session.scalars(select(SupplierItem).where(SupplierItem.supplier_id == supplier.id)).first() is not None
    assert db_session.scalars(select(PriceList)).one().uploaded_by == AUTOMATIC

    again = import_dropped_price_lists(db_session, cfg)               # unchanged: not imported twice
    assert not any("imported" in n for n in again)
    assert len(db_session.scalars(select(PriceList)).all()) == 1

    target = folder / "sample_northeast_hba.csv"
    target.write_text(target.read_text() + "\n")                      # changed: imported again
    stat = target.stat()
    os.utime(target, (stat.st_atime, stat.st_mtime + 5))
    assert any("imported" in n for n in import_dropped_price_lists(db_session, cfg))
    assert len(db_session.scalars(select(PriceList)).all()) == 2


def test_missing_drop_folder_is_fine(db_session, tmp_path):
    assert import_dropped_price_lists(db_session, schedule_cfg(pricelists_folder=str(tmp_path / "nope"))) == []
