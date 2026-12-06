"""Configuration: filesystem paths, endpoints and the browser identity we present."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
PROJECT_ROOT = Path(sys.executable).resolve().parent if FROZEN else BUNDLE_DIR

AUTH_DIR = PROJECT_ROOT / "auth"
DATA_DIR = PROJECT_ROOT / "data"

DB_PATH = Path(os.environ.get("MODELFINDER_DB") or (DATA_DIR / "models.db"))


def session_path(source: str) -> Path:
    return AUTH_DIR / f"{source}_session.json"


def browser_profile(source: str) -> Path:
    return AUTH_DIR / f"browser_profile_{source}"


SESSION_PATH = session_path("printables")

WEB_ORIGIN = "https://www.printables.com"
GRAPHQL_URL = "https://api.printables.com/graphql/"
MEDIA_BASE = "https://media.printables.com/"
MODEL_URL = WEB_ORIGIN + "/model/{model_id}-{slug}"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

API_PAGE_SIZE_MAX = 100
API_RESULT_CAP = 10_000

CULTS_ORIGIN = "https://cults3d.com"
CULTS_LOGIN_URL = CULTS_ORIGIN + "/en"
CULTS_MEDIA_HOSTS = ("images.cults3d.com", "fbi.cults3d.com")
CULTS_PAGE_DELAY = 1.2

SKETCHFAB_ORIGIN = "https://sketchfab.com"
SKETCHFAB_API = "https://api.sketchfab.com/v3"
SKETCHFAB_MEDIA_HOSTS = ("media.sketchfab.com",)
SKETCHFAB_TOKEN_URL = SKETCHFAB_ORIGIN + "/settings/password"
SKETCHFAB_PAGE_SIZE_MAX = 24

WEB_DIR = BUNDLE_DIR / "modelfinder" / "web"
THUMBS_DIR = DATA_DIR / "thumbnails"
LIBRARY_JSON = DATA_DIR / "library.json"
AUTHORS_FILE = PROJECT_ROOT / "authors.txt"
FILTERS_FILE = PROJECT_ROOT / "filters.json"


def _seed_default(name: str) -> None:
    target = PROJECT_ROOT / name
    source = BUNDLE_DIR / name
    if target.exists() or source == target or not source.exists():
        return
    try:
        shutil.copyfile(source, target)
    except OSError:
        pass


if FROZEN:
    for _default in ("authors.txt", "filters.json"):
        _seed_default(_default)

SERVER_HOST = "127.0.0.1"
SERVER_PORT = 8765

REQUEST_MIN_INTERVAL = 0.8
REQUEST_JITTER = 0.4
THUMB_MIN_INTERVAL = 0.35
THUMB_WORKERS = 3
THUMB_MAX_BYTES = 20 * 1024 * 1024
