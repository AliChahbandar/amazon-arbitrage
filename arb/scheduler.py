"""Automatic deal-finder runs, every `schedule.every_minutes` (60 by default) from `config/rules.yaml`.

The scheduler runs inside the dashboard process (`./run serve`) or on its own (`./run watch`). Each run:

1. imports any price list saved in the drop folder (`pricelists/` by default) that is new or changed and has
   a mapping of the same name in `config/mappings/`,
2. runs the deal finder on every supplier item,
3. refreshes the reports in `data/reports/`.

It only reads data and writes results. It never buys, lists, ships or emails anything.

The clock starts from the last finished run of any kind, so pressing "Run the deal finder" by hand pushes
the next automatic run back by a full interval. Only one run happens at a time (`pipeline.run_slot`); if a
run is still going when the next one is due (a large Keepa run waiting for tokens), the next one waits.
Set ARB_SCHEDULER=off in the environment to stop it from starting at all.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from .config import Config, load_config
from .db import get_or_create_supplier, get_setting, session_scope, set_setting
from .models import Run, utcnow
from .paths import ROOT, mappings_dir
from .pipeline import ensure_sample_data, run_pipeline, run_slot
from .sources.base import NO_KEY_MESSAGE, market_mode

log = logging.getLogger("arb.scheduler")

AUTOMATIC = "schedule"            # Run.triggered_by for automatic runs
CHECK_EVERY_SECONDS = 30          # how often the loop looks at the clock
FIRST_CHECK_SECONDS = 20          # let the dashboard finish starting first
FOLDER_STATE_KEY = "pricelist_folder_seen"
PRICE_LIST_SUFFIXES = {".csv", ".xlsx", ".xls"}


def scheduler_disabled_by_env() -> bool:
    return os.environ.get("ARB_SCHEDULER", "").strip().lower() in {"off", "0", "false", "no"}


def drop_folder(cfg: Config) -> Path:
    folder = Path(cfg.rules.schedule.pricelists_folder).expanduser()
    return folder if folder.is_absolute() else ROOT / folder


def last_finished_run(session) -> dt.datetime | None:
    return session.scalar(select(func.max(Run.finished_at)))


def next_due(session, cfg: Config, last_attempt: dt.datetime | None = None) -> dt.datetime | None:
    """When the next automatic run is due (UTC, naive), or None when automatic runs are off."""
    if not cfg.rules.schedule.enabled:
        return None
    anchors = [t for t in (last_finished_run(session), last_attempt) if t is not None]
    if not anchors:
        return utcnow()
    return max(anchors) + dt.timedelta(minutes=cfg.rules.schedule.every_minutes)


def import_dropped_price_lists(session, cfg: Config, username: str = AUTOMATIC) -> list[str]:
    """Import price lists in the drop folder that are new or changed since they were last imported.

    `pricelists/acme.xlsx` is read with `config/mappings/acme.yaml` and filed under the supplier named in
    that mapping. A file without a mapping is reported and left alone. Returns one line per file looked at.
    """
    from .sources.distributor import import_price_list, load_mapping

    folder = drop_folder(cfg)
    if not folder.is_dir():
        return []
    seen: dict[str, str] = dict(get_setting(session, FOLDER_STATE_KEY, {}) or {})
    notes: list[str] = []
    for path in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in PRICE_LIST_SUFFIXES):
        stat = path.stat()
        fingerprint = f"{int(stat.st_mtime)}:{stat.st_size}"
        if seen.get(path.name) == fingerprint:
            continue
        mapping_file = mappings_dir() / f"{path.stem}.yaml"
        if not mapping_file.exists():
            notes.append(f"{path.name}: skipped, no mapping at config/mappings/{path.stem}.yaml")
            continue
        try:
            mapping = load_mapping(path.stem)
            if not mapping.supplier:
                notes.append(f"{path.name}: skipped, the mapping has no supplier name")
                continue
            supplier = get_or_create_supplier(session, mapping.supplier)
            record, _ = import_price_list(session, supplier, path, mapping, username=username, mapping_name=path.stem)
            notes.append(f"{path.name}: imported {record.rows_imported} of {record.rows_total} rows for {supplier.name}")
            seen[path.name] = fingerprint
        except Exception as exc:  # one bad file never stops the run
            log.warning("Could not import %s: %s", path, exc)
            notes.append(f"{path.name}: import failed: {exc}")
    set_setting(session, FOLDER_STATE_KEY, seen, username)
    return notes


class Scheduler:
    """Runs the deal finder on a timer in a background thread."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_attempt: dt.datetime | None = None
        self.last_error: str = ""
        self.last_notes: list[str] = []
        self.running = False

    # -------------------------------------------------------------- lifecycle
    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if scheduler_disabled_by_env() or self.alive:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="arb-scheduler", daemon=True)
        self._thread.start()
        log.info("Automatic runs: scheduler started")
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def run_forever(self) -> None:
        """Foreground loop for `./run watch`. Checks straight away, then every 30 seconds."""
        self._loop(first_wait=0)

    def _loop(self, first_wait: float = FIRST_CHECK_SECONDS) -> None:
        if self._stop.wait(first_wait):
            return
        while True:
            try:
                self.tick()
            except Exception:  # the loop must outlive any one failure
                log.exception("Automatic run check failed")
            if self._stop.wait(CHECK_EVERY_SECONDS):
                return

    # -------------------------------------------------------------- work
    def due(self, cfg: Config | None = None, now: dt.datetime | None = None) -> bool:
        cfg = cfg or load_config()
        with session_scope() as session:
            when = next_due(session, cfg, self.last_attempt)
        return when is not None and (now or utcnow()) >= when

    def tick(self, now: dt.datetime | None = None) -> bool:
        """Run once if a run is due. Returns True when a run was made."""
        cfg = load_config()
        if not self.due(cfg, now):
            return False
        return self.run_once(cfg)

    def run_once(self, cfg: Config | None = None) -> bool:
        cfg = cfg or load_config()
        with run_slot() as acquired:
            self.last_attempt = utcnow()
            if not acquired:
                log.info("Automatic run skipped: another run is in progress")
                return False
            self.running = True
            try:
                with session_scope() as session:
                    notes = import_dropped_price_lists(session, cfg)
                    mode = market_mode(session)
                    if mode == "sample":
                        ensure_sample_data(session)
                    if mode == "none":     # nothing to price deals with: wait for a Keepa upload, invent nothing
                        self.last_notes = notes
                        self.last_error = NO_KEY_MESSAGE
                        log.info("Automatic run skipped: no Keepa data")
                        return True
                    run = run_pipeline(session, cfg, username=AUTOMATIC)
                    if notes:
                        run.errors = [*run.errors, *(n for n in notes if "imported" not in n)][:300]
                    if cfg.rules.schedule.write_reports:
                        from .reports import write_reports

                        try:
                            write_reports(session, cfg)
                        except Exception as exc:
                            log.warning("Reports not written: %s", exc)
                self.last_notes = notes
                self.last_error = ""
                log.info("Automatic run %s: %s deals, %s pass, %s new", run.id, run.deals_total, run.deals_pass, run.new_pass)
            except Exception as exc:
                log.exception("Automatic run failed")
                self.last_error = str(exc)[:500]
            finally:
                self.running = False
        return True

    def run_soon(self) -> bool:
        """Start a run in the background straight away, e.g. after an upload, so new items are priced and checked
        on Amazon without anyone pressing Run. False when runs are off by env (tests) or one is already going."""
        if scheduler_disabled_by_env() or self.running:
            return False
        threading.Thread(target=self._run_soon, name="arb-run-after-upload", daemon=True).start()
        return True

    def _run_soon(self) -> None:
        try:
            self.run_once()
        except Exception:  # pragma: no cover - run_once already logs its own failures
            log.exception("Run after upload failed")

    def status(self, session, cfg: Config) -> dict[str, Any]:
        """What the dashboard shows about automatic runs."""
        schedule = cfg.rules.schedule
        due_at = next_due(session, cfg, self.last_attempt) if self.alive else None
        last_auto = session.scalar(select(Run).where(Run.triggered_by == AUTOMATIC).order_by(Run.id.desc()).limit(1))
        return {
            "enabled": schedule.enabled,
            "every_minutes": schedule.every_minutes,
            "active": self.alive,
            "disabled_by_env": scheduler_disabled_by_env(),
            "running": self.running,
            "next_due": due_at,
            "due_now": due_at is not None and due_at <= utcnow(),
            "last_auto": last_auto,
            "last_error": self.last_error,
            "last_notes": self.last_notes,
            "folder": drop_folder(cfg),
        }


scheduler = Scheduler()
