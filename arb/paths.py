"""Filesystem locations. Everything can be redirected with environment variables (used by tests and Docker)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def config_dir() -> Path:
    return Path(os.environ.get("ARB_CONFIG_DIR", ROOT / "config"))


def data_dir() -> Path:
    path = Path(os.environ.get("ARB_DATA_DIR", ROOT / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def keepa_exports_dir() -> Path:
    """Where Keepa Product Viewer exports are kept. Every export here is market data for a run."""
    path = uploads_dir() / "keepa"
    path.mkdir(parents=True, exist_ok=True)
    return path


def keepa_export_files() -> list[Path]:
    """Keepa exports, oldest first (a newer export overrides an older one for the same listing)."""
    files = [p for p in keepa_exports_dir().glob("*.xlsx") if not p.name.startswith("~$")]
    return sorted(files, key=lambda p: (p.stat().st_mtime, p.name))


def uploads_dir() -> Path:
    path = data_dir() / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def reports_dir() -> Path:
    path = data_dir() / "reports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sample_dir() -> Path:
    return ROOT / "data" / "sample"


def mappings_dir() -> Path:
    return config_dir() / "mappings"
