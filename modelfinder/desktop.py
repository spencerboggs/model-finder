"""Standalone window: the local server plus a Chrome/Edge app window."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path

from . import config, db
from .server import Handler, _flush_on_exit, _repair_thumbnail_cache, start_backup_loop


def server_running(url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/health", timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _browser_command() -> list[str] | None:
    override = os.environ.get("MODELFINDER_BROWSER")
    if override and Path(override).exists():
        return [override]

    candidates: list[str] = []
    for name in ("chrome", "chrome.exe", "google-chrome", "chromium", "msedge", "msedge.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)

    for root in (
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LOCALAPPDATA"),
    ):
        if not root:
            continue
        candidates += [
            os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"),
        ]

    for path in candidates:
        if path and Path(path).exists():
            return [path]
    return None


def _open_window(url: str, profile_dir: Path) -> subprocess.Popen | None:
    command = _browser_command()
    if not command:
        print("No Chrome or Edge found - opening your default browser instead.")
        webbrowser.open(url)
        return None

    profile_dir.mkdir(parents=True, exist_ok=True)
    args = command + [
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--window-size=1440,960",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
    ]
    try:
        return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        print(f"Could not open the app window ({exc}); using your default browser.")
        webbrowser.open(url)
        return None


def _wait_for_interrupt() -> None:
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping.")


def run_desktop(host: str = config.SERVER_HOST, port: int = config.SERVER_PORT) -> None:
    backup = db.snapshot("startup")
    if backup:
        print(f"Database snapshot: {backup}")
    _repair_thumbnail_cache()

    url = f"http://{host}:{port}/"
    httpd: ThreadingHTTPServer | None = None
    if server_running(url):
        print(f"Using the Model Finder already running at {url}")
    else:
        httpd = ThreadingHTTPServer((host, port), Handler)
        httpd.daemon_threads = True
        threading.Thread(
            target=httpd.serve_forever, name="modelfinder-http", daemon=True
        ).start()
        print(f"Model Finder running at {url}")

    stop = threading.Event()
    start_backup_loop(stop)
    process = None
    try:
        process = _open_window(url, config.browser_profile("desktop"))
        if process is None:
            print("Close this window (or press Ctrl+C) to stop.")
            _wait_for_interrupt()
        else:
            print("Close the Model Finder window to stop (Ctrl+C here also works).")
            process.wait()
    finally:
        stop.set()
        if process is not None and process.poll() is None:
            process.terminate()
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        _flush_on_exit()
