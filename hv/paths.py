from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
WEB_DIR = ROOT / "web"
ENGINES_DIR = ROOT / "engines"
LINGUA_DIR = ENGINES_DIR / "lingua_haru"
ARCHIVEBOX_DIR = DATA_DIR / "archivebox"
WORK_DIR = DATA_DIR / "work"
LINGUA_WORK_DIR = WORK_DIR / "lingua"
TASKS_FILE = DATA_DIR / "tasks.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
SITES_FILE = DATA_DIR / "sites.json"
CATEGORIES_FILE = DATA_DIR / "categories.json"
HOTSOURCES_FILE = DATA_DIR / "hot_sources.json"
SCHEDULES_FILE = DATA_DIR / "schedules.json"

VENV_SCRIPTS = Path(sys.executable).resolve().parent


def ensure_dirs() -> None:
    for d in (DATA_DIR, OUTPUT_DIR, WORK_DIR, LINGUA_WORK_DIR, ARCHIVEBOX_DIR, LINGUA_WORK_DIR / "history"):
        d.mkdir(parents=True, exist_ok=True)