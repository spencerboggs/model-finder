"""Local web app: a JSON API over the SQLite library plus the static UI."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import authors as authors_mod
from . import commands, config, db, library, thumbs
from .graphql import AuthRequired
from .session import Session, parse_cookie_text, token_expiry
from .session import load as load_session
from .session import save as save_session
from .sources import SPECS, is_authenticated, media_hosts, open_source
from .sources.sketchfab import parse_token

STATIC_FILES = {
    "": "index.html",
    "index.html": "index.html",
    "app.js": "app.js",
    "styles.css": "styles.css",
    "favicon.svg": "favicon.svg",
}

MAX_BODY = 256 * 1024
_SOURCE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_MEDIA_HOSTS = media_hosts()


def _allowed_image_url(url: str) -> bool:
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(
        host == allowed or host.endswith("." + allowed) for allowed in _MEDIA_HOSTS
    )


def _open_default_browser(url: str) -> bool:
    if hasattr(os, "startfile"):
        os.startfile(url)
        return True
    return bool(webbrowser.open(url))


_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_ACTIVE: dict[str, str | None] = {"id": None}

_LOGIN: dict[str, dict[str, Any]] = {}
_LOGIN_LOCK = threading.Lock()


def _login_log_path(source: str) -> Path:
    return Path(config.DATA_DIR) / f"login-{source}.log"


def start_login(source: str) -> dict[str, Any]:
    log_path = _login_log_path(source)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handle = log_path.open("wb")
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--source", source, "login"]
    else:
        command = [sys.executable, "-m", "modelfinder", "--source", source, "login"]
    try:
        process = subprocess.Popen(
            command,
            cwd=str(config.PROJECT_ROOT),
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    finally:
        handle.close()
    started = time.time()
    with _LOGIN_LOCK:
        _LOGIN[source] = {"process": process, "started": started}
    return {"startedAt": started, "pid": process.pid, "log": str(log_path)}

SNAPSHOT_INTERVAL = int(os.environ.get("MODELFINDER_SNAPSHOT_INTERVAL") or 900)


def start_backup_loop(stop: threading.Event) -> threading.Thread:

    def loop() -> None:
        while not stop.wait(SNAPSHOT_INTERVAL):
            try:
                path = db.snapshot_if_changed("periodic")
                if path:
                    print(f"Database snapshot: {path}")
            except Exception as exc:
                print(f"Periodic snapshot failed: {exc}")

    thread = threading.Thread(target=loop, name="modelfinder-backup", daemon=True)
    thread.start()
    return thread


def start_job(command: str) -> dict[str, Any] | None:
    with _JOBS_LOCK:
        if _ACTIVE["id"]:
            return None
        job_id = uuid.uuid4().hex[:12]
        job = {
            "id": job_id,
            "command": command,
            "state": "running",
            "log": [],
            "result": None,
            "error": None,
            "startedAt": time.time(),
            "finishedAt": None,
        }
        _JOBS[job_id] = job
        _ACTIVE["id"] = job_id

    threading.Thread(target=_run_job, args=(job,), daemon=True).start()
    return job


def _run_job(job: dict[str, Any]) -> None:
    def log(line: str) -> None:
        with _JOBS_LOCK:
            job["log"].append(str(line))

    log(f"$ {job['command']}")
    try:
        result = commands.run_command(job["command"], log=log)
        with _JOBS_LOCK:
            job["result"] = result
            job["state"] = "done"
    except BaseException as exc:
        log(f"error: {exc}")
        with _JOBS_LOCK:
            job["error"] = str(exc)
            job["state"] = "error"
    finally:
        with _JOBS_LOCK:
            job["finishedAt"] = time.time()
            _ACTIVE["id"] = None
        try:
            saved = db.snapshot_if_changed("after-fetch")
            if saved:
                log(f"Snapshot: {saved.name}")
        except Exception as exc:
            log(f"snapshot failed: {exc}")


def _snapshot(job: dict[str, Any]) -> dict[str, Any]:
    return {**job, "log": list(job["log"])}


def get_job(job_id: str) -> dict[str, Any] | None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        return {**_snapshot(job), "busy": _ACTIVE["id"] is not None}


def active_job() -> dict[str, Any]:
    with _JOBS_LOCK:
        running = _ACTIVE["id"]
        if running and running in _JOBS:
            return {"busy": True, "job": _snapshot(_JOBS[running])}
        if _JOBS:
            latest = max(_JOBS.values(), key=lambda job: job["startedAt"])
            return {"busy": False, "job": _snapshot(latest)}
    return {"busy": False, "job": None}


class Handler(BaseHTTPRequestHandler):
    server_version = "ModelFinder"
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload: Any, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: int, message: str):
        self._json({"error": message}, status=status)

    def _read_json(self) -> dict[str, Any] | None:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        path = urlparse(self.path).path

        if path.startswith("/api/thumb/"):
            return self._thumb(path)
        if path == "/api/image":
            return self._image()
        if path.startswith("/api/images/"):
            return self._model_images(path)
        if path == "/api/library":
            return self._library()
        if path == "/api/sources":
            return self._sources()
        if path == "/api/health":
            return self._json({"ok": True})
        if path == "/api/authors":
            return self._authors_text()
        if path == "/api/login/status":
            return self._login_status()
        if path == "/api/job/active":
            return self._json(active_job())
        if path.startswith("/api/job/"):
            job = get_job(path.rsplit("/", 1)[-1])
            return self._json(job) if job else self._error(404, "unknown job")
        if path == "/api/export/download":
            return self._download_library()
        if path == "/api/undo":
            return self._undo_state()
        if path in ("/api/meta",):
            conn = db.connect()
            try:
                return self._json(library.meta(conn))
            finally:
                conn.close()

        name = STATIC_FILES.get(path.lstrip("/"))
        if name:
            return self._static(name)
        return self._error(404, "not found")

    def do_POST(self) -> None:
        path = urlparse(self.path).path

        if path == "/api/command":
            payload = self._read_json() or {}
            command = str(payload.get("command") or "").strip()
            if not command:
                return self._error(400, "missing command")
            job = start_job(command)
            if not job:
                return self._error(409, "another fetch is already running")
            return self._json({"job": job}, status=202)

        if path == "/api/login":
            return self._login()

        if path == "/api/authors":
            return self._authors_save()

        if path == "/api/thumbnail":
            return self._thumbnail_choice()

        if path == "/api/review":
            return self._review()

        if path == "/api/open":
            return self._open_model()

        if path == "/api/delete":
            return self._delete_one()

        if path == "/api/delete-many":
            return self._delete_many()

        if path == "/api/clear":
            return self._delete_all()

        if path == "/api/undo":
            return self._undo()

        if path == "/api/export":
            conn = db.connect()
            try:
                target, count = library.write_json(conn)
            finally:
                conn.close()
            return self._json({"path": str(target), "count": count})

        return self._error(404, "not found")

    def _sources(self):
        conn = db.connect()
        try:
            counts = {
                row["source"]: row["n"]
                for row in conn.execute(
                    "SELECT source, COUNT(*) AS n FROM models GROUP BY source"
                )
            }
        finally:
            conn.close()

        payload = []
        now = datetime.now(timezone.utc)
        for name, spec in SPECS.items():
            sess = load_session(source=name)
            expires = token_expiry(sess.cookies)
            expired = expires is not None and expires <= now
            payload.append(
                {
                    "name": name,
                    "label": spec.label,
                    "count": counts.get(name, 0),
                    "authenticated": is_authenticated(name, sess) and not expired,
                    "expired": expired,
                    "expiresAt": expires.isoformat(timespec="minutes") if expires else None,
                    "loginUrl": spec.login_url,
                    "sessionFile": str(config.session_path(name)),
                    "capturedAt": sess.saved_at,
                }
            )
        self._json({"sources": payload, "count": sum(counts.values())})

    def _login(self):
        payload = self._read_json() or {}
        name = str(payload.get("source") or "")
        if name not in SPECS:
            return self._error(400, "unknown site")

        text = str(payload.get("cookies") or "").strip()
        if not text:
            try:
                started = start_login(name)
            except OSError as exc:
                return self._error(500, f"could not start the login window: {exc}")
            return self._json(
                {"ok": True, "started": True, "loginUrl": SPECS[name].login_url, **started}
            )

        if name == "sketchfab":
            token = parse_token(text)
            if not token:
                return self._error(
                    400,
                    "that is not a Sketchfab API token - copy it from "
                    "sketchfab.com/settings/password",
                )
            cookies = {"token": token}
        else:
            cookies = parse_cookie_text(text)
            if not cookies:
                return self._error(400, "no cookies found in what was pasted")
        if SPECS[name].auth_needs_verified:
            return self._error(
                400,
                f"{SPECS[name].label} only accepts a login made in its Chrome window - "
                'use "Open Chrome to sign in".',
            )

        user = None
        verified = None
        if name in ("printables", "sketchfab"):
            probe = open_source(name, Session(cookies=cookies))
            try:
                user = probe.whoami()
            except Exception as exc:
                return self._error(502, f"could not verify the credentials: {exc}")
            finally:
                probe.close()
            verified = bool(user)
            if not verified:
                return self._error(
                    400,
                    "Sketchfab did not accept that API token - copy it again from "
                    "sketchfab.com/settings/password"
                    if name == "sketchfab"
                    else "the site did not accept those cookies - copy them again "
                    "from a request made while logged in",
                )

        path = save_session(cookies, source=name, verified=verified)
        self._json(
            {
                "ok": True,
                "verified": verified,
                "user": user,
                "authenticated": is_authenticated(name, Session(cookies=cookies)),
                "path": str(path),
            }
        )

    def _login_status(self):
        query = parse_qs(urlparse(self.path).query)
        name = (query.get("source") or [""])[0]
        if name not in SPECS:
            return self._error(400, "unknown site")
        with _LOGIN_LOCK:
            entry = dict(_LOGIN.get(name) or {})
        process = entry.get("process")
        running = process is not None and process.poll() is None
        exit_code = process.poll() if process is not None else None

        sess = load_session(source=name)
        expires = token_expiry(sess.cookies)
        expired = expires is not None and expires <= datetime.now(timezone.utc)

        log_path = _login_log_path(name)
        tail = ""
        if log_path.exists():
            try:
                lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                lines = []
            tail = "\n".join(line for line in lines if line.strip())[-600:]

        self._json(
            {
                "source": name,
                "running": running,
                "exitCode": exit_code,
                "startedAt": entry.get("started"),
                "savedAt": sess.saved_at,
                "expired": expired,
                "authenticated": is_authenticated(name, sess) and not expired,
                "log": tail,
            }
        )

    def _library(self):
        conn = db.connect()
        try:
            payload = {"meta": library.meta(conn), "items": library.items(conn)}
        finally:
            conn.close()
        self._json(payload)

    def _download_library(self):
        conn = db.connect()
        try:
            target, _ = library.write_json(conn)
        finally:
            conn.close()
        data = Path(target).read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="library.json"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _review(self):
        payload = self._read_json()
        if payload is None:
            return self._error(400, "invalid JSON body")
        source = str(payload.get("source") or "")
        model_id = str(payload.get("id") or "")
        if not _SOURCE_RE.match(source) or not _ID_RE.match(model_id):
            return self._error(400, "invalid source or id")
        try:
            rating = int(payload.get("rating") or 0)
        except (TypeError, ValueError):
            return self._error(400, "rating must be an integer 0-5")
        if rating < 0 or rating > 5:
            return self._error(400, "rating must be 0-5")
        notes = str(payload.get("notes") or "")[:2000]

        conn = db.connect()
        try:
            exists = conn.execute(
                "SELECT 1 FROM models WHERE source = ? AND id = ?", (source, model_id)
            ).fetchone()
            if not exists:
                return self._error(404, "unknown model")
            review = db.set_review(conn, source, model_id, rating, notes)
        finally:
            conn.close()

        self._json({"ok": True, "review": review})

    def _open_model(self):
        payload = self._read_json()
        if payload is None:
            return self._error(400, "invalid JSON body")
        source = str(payload.get("source") or "")
        model_id = str(payload.get("id") or "")
        if not _SOURCE_RE.match(source) or not _ID_RE.match(model_id):
            return self._error(400, "invalid source or id")

        conn = db.connect()
        try:
            row = conn.execute(
                "SELECT url FROM models WHERE source = ? AND id = ?",
                (source, model_id),
            ).fetchone()
        finally:
            conn.close()
        url = str(row["url"] or "") if row else ""
        if not url:
            return self._error(404, "unknown model")
        if urlparse(url).scheme not in ("http", "https"):
            return self._error(400, "the model URL is not a web page")

        try:
            opened = _open_default_browser(url)
        except OSError as exc:
            return self._error(500, f"could not open the default browser: {exc}")
        if not opened:
            return self._error(503, "no default browser answered")
        self._json({"ok": True, "url": url})

    def _delete_one(self):
        payload = self._read_json()
        if payload is None:
            return self._error(400, "invalid JSON body")
        source = str(payload.get("source") or "")
        model_id = str(payload.get("id") or "")
        if not _SOURCE_RE.match(source) or not _ID_RE.match(model_id):
            return self._error(400, "invalid source or id")

        db.snapshot_if_changed("before-delete")
        conn = db.connect()
        try:
            removed_models = db.rows(conn, "models", [(source, model_id)])
            removed_reviews = db.rows(conn, "reviews", [(source, model_id)])
            deleted = db.delete_model(conn, source, model_id)
            if deleted:
                thumbs.forget(source, model_id)
                library.write_json(conn)
                db.remember_undo("delete", removed_models, removed_reviews, 1)
        finally:
            conn.close()
        if deleted:
            db.audit("delete", f"{source}:{model_id}")

        if not deleted:
            return self._error(404, "unknown model")
        self._json({"ok": True, "deleted": True})

    def _delete_many(self):
        payload = self._read_json()
        if payload is None:
            return self._error(400, "invalid JSON body")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            return self._error(400, "missing items")

        pairs: list[tuple[str, str]] = []
        for entry in items[:1000]:
            if not isinstance(entry, dict):
                continue
            source = str(entry.get("source") or "")
            model_id = str(entry.get("id") or "")
            if _SOURCE_RE.match(source) and _ID_RE.match(model_id):
                pairs.append((source, model_id))
        if not pairs:
            return self._error(400, "no valid models in items")

        db.snapshot("before-bulk-delete")
        conn = db.connect()
        try:
            removed = 0
            removed_models: list[dict[str, Any]] = []
            removed_reviews: list[dict[str, Any]] = []
            for source, model_id in pairs:
                found = db.rows(conn, "models", [(source, model_id)])
                if not found:
                    continue
                if db.delete_model(conn, source, model_id):
                    removed_models.extend(found)
                    removed_reviews.extend(db.rows(conn, "reviews", [(source, model_id)]))
                    thumbs.forget(source, model_id)
                    removed += 1
            library.write_json(conn)
            if removed:
                db.remember_undo("bulk-delete", removed_models, removed_reviews, removed)
        finally:
            conn.close()
        db.audit("bulk-delete", f"requested={len(pairs)} removed={removed}")

        self._json({"ok": True, "deleted": removed})

    def _delete_all(self):
        payload = self._read_json()
        if payload is None or str(payload.get("confirm") or "") != "DELETE":
            return self._error(400, 'confirmation required: send {"confirm": "DELETE"}')

        backup = db.snapshot("before-clear")
        conn = db.connect()
        try:
            all_models = db.rows(conn, "models")
            all_reviews = db.rows(conn, "reviews")
            removed = db.delete_all_models(conn)
            library.write_json(conn)
            if removed:
                db.remember_undo("clear-all", all_models, all_reviews, removed)
        finally:
            conn.close()
        db.audit("clear-all", f"removed={removed} backup={backup.name if backup else 'none'}")

        thumbs_removed = thumbs.clear_cache()
        self._json({"ok": True, "deleted": removed, "thumbnailsRemoved": thumbs_removed})

    def _undo_state(self):
        payload = db.pending_undo()
        if not payload:
            return self._json({"available": False})
        self._json(
            {
                "available": True,
                "kind": payload.get("kind"),
                "removed": payload.get("removed"),
                "at": payload.get("at"),
            }
        )

    def _undo(self):
        payload = db.pending_undo()
        if not payload:
            return self._error(400, "nothing to undo")

        conn = db.connect()
        try:
            restored = db.restore_undo(conn, payload)
            library.write_json(conn)
        finally:
            conn.close()
        db.forget_undo()
        db.audit("undo", f"kind={payload.get('kind')} restored={restored}")
        self._json({"ok": True, "restored": restored})

    def _authors_text(self):
        target = Path(config.AUTHORS_FILE)
        text = target.read_text(encoding="utf-8") if target.exists() else ""
        self._json({"text": text, "path": str(target), "exists": target.exists()})

    def _authors_save(self):
        payload = self._read_json()
        if payload is None:
            return self._error(400, "invalid JSON body")
        text = payload.get("text")
        if not isinstance(text, str):
            return self._error(400, "missing text")

        problems: list[str] = []
        entries = 0
        for number, line in enumerate(text.splitlines(), 1):
            try:
                if authors_mod.parse_line(line):
                    entries += 1
            except ValueError as exc:
                problems.append(f"line {number}: {exc}")
        if problems:
            return self._error(400, "could not read authors.txt - " + "; ".join(problems[:5]))

        target = Path(config.AUTHORS_FILE)
        target.parent.mkdir(parents=True, exist_ok=True)
        body = text if text.endswith("\n") else text + "\n"
        temporary = target.with_suffix(".txt.tmp")
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(target)
        self._json({"ok": True, "entries": entries, "path": str(target)})

    def _serve_image_file(self, cached: Path):
        if not cached.exists():
            return self._error(404, "image unavailable")
        try:
            data = cached.read_bytes()
        except OSError:
            return self._error(404, "image unavailable")
        self._send(
            HTTPStatus.OK,
            data,
            thumbs.content_type_of(cached),
            cache="public, max-age=31536000, immutable",
        )

    def _image(self):
        query = parse_qs(urlparse(self.path).query)
        source = (query.get("source") or [""])[0]
        model_id = (query.get("model") or [""])[0]
        url = (query.get("url") or [""])[0]
        if not _SOURCE_RE.match(source) or not _ID_RE.match(model_id):
            return self._error(400, "bad image request")
        if not _allowed_image_url(url):
            return self._error(400, "image url not allowed")

        cache_id = thumbs.candidate_id(model_id, url)
        if not thumbs.is_cached(source, cache_id):
            thumbs.ensure(source, cache_id, url)
        self._serve_image_file(thumbs.path_for(source, cache_id))

    def _model_images(self, path: str):
        parts = path.strip("/").split("/")
        if len(parts) != 4:
            return self._error(400, "bad image path")
        _, _, source_name, model_id = parts
        if not _SOURCE_RE.match(source_name) or not _ID_RE.match(model_id):
            return self._error(400, "bad image path")

        conn = db.connect()
        try:
            row = conn.execute(
                "SELECT image_url, thumb_url FROM models WHERE source = ? AND id = ?",
                (source_name, model_id),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return self._error(404, "unknown model")
        current = row["thumb_url"] or row["image_url"]

        images = thumbs.read_gallery(source_name, model_id)
        from_cache = images is not None
        if images is None:
            try:
                images = self._live_gallery(source_name, model_id)
            except Exception as exc:
                return self._error(502, f"could not read the gallery: {exc}")
            images = [url for url in images if _allowed_image_url(url)]
            thumbs.cache_gallery(source_name, model_id, images)
            thumbs.write_gallery(source_name, model_id, images)

        if current and current not in images:
            images.insert(0, current)
        self._json({"images": images, "current": current, "cached": from_cache})

    def _live_gallery(self, source_name: str, model_id: str) -> list[str]:
        session = load_session(source=source_name)
        source = open_source(source_name, session)
        try:
            try:
                return list(source.images(model_id) or [])
            except AuthRequired:
                if not session.authenticated:
                    raise
                close = getattr(source, "close", None)
                if callable(close):
                    close()
                source = open_source(source_name, Session(cookies={}))
                return list(source.images(model_id) or [])
        finally:
            close = getattr(source, "close", None)
            if callable(close):
                close()

    def _thumbnail_choice(self):
        payload = self._read_json()
        if payload is None:
            return self._error(400, "invalid JSON body")
        source = str(payload.get("source") or "")
        model_id = str(payload.get("id") or "")
        url = str(payload.get("url") or "")
        if not _SOURCE_RE.match(source) or not _ID_RE.match(model_id):
            return self._error(400, "invalid source or id")
        if not _allowed_image_url(url):
            return self._error(400, "image url not allowed")

        conn = db.connect()
        try:
            row = conn.execute(
                "SELECT image_url FROM models WHERE source = ? AND id = ?", (source, model_id)
            ).fetchone()
            if not row:
                return self._error(404, "unknown model")
            chosen = None if url == row["image_url"] else url
            thumbs.forget(source, model_id)
            if thumbs.ensure(source, model_id, url) is None:
                return self._error(502, "could not fetch that image")
            db.set_thumb_url(conn, source, model_id, chosen)
            library.write_json(conn)
        finally:
            conn.close()

        self._json({"ok": True, "thumbnail": library.thumbnail_url(source, model_id, url)})

    def _thumb(self, path: str):
        parts = path.split("/")
        if len(parts) != 5:
            return self._error(400, "bad thumbnail path")
        source, model_id = parts[3], parts[4]
        if not _SOURCE_RE.match(source) or not _ID_RE.match(model_id):
            return self._error(400, "bad thumbnail path")

        cached = thumbs.path_for(source, model_id)
        if not thumbs.is_cached(source, model_id):
            conn = db.connect()
            try:
                row = conn.execute(
                    "SELECT image_url, thumb_url FROM models WHERE source = ? AND id = ?",
                    (source, model_id),
                ).fetchone()
            finally:
                conn.close()
            image_url = (row["thumb_url"] or row["image_url"]) if row else None
            if not image_url:
                return self._error(404, "no thumbnail")
            thumbs.ensure(source, model_id, image_url)

        self._serve_image_file(cached)

    def _static(self, name: str):
        path = config.WEB_DIR / name
        if not path.exists():
            return self._error(404, "not found")
        content_type, _ = __import__("mimetypes").guess_type(name) or ("text/plain", None)
        if name.endswith(".js"):
            content_type = "text/javascript; charset=utf-8"
        elif name.endswith(".css"):
            content_type = "text/css; charset=utf-8"
        elif name.endswith(".html"):
            content_type = "text/html; charset=utf-8"
        elif name.endswith(".svg"):
            content_type = "image/svg+xml"
        self._send(HTTPStatus.OK, path.read_bytes(), content_type, cache="no-cache")


def _flush_on_exit() -> None:
    database = Path(config.DB_PATH)
    changed_at = database.stat().st_mtime if database.exists() else None
    try:
        conn = db.connect()
        try:
            conn.execute("PRAGMA optimize")
            path, count = library.write_json(conn)
        finally:
            conn.close()
        print(f"Saved {count} models to {path}")
    except Exception as exc:
        print(f"Could not write the export on exit: {exc}")
        return
    backup = db.snapshot_if_changed("shutdown", modified_after=changed_at)
    if backup:
        print(f"Database snapshot: {backup}")


def _repair_thumbnail_cache() -> None:
    try:
        conn = db.connect()
        try:
            result = thumbs.repair_choices(conn)
        finally:
            conn.close()
    except Exception as exc:
        print(f"Could not check the thumbnail cache: {exc}")
        return
    if result["replaced"] or result["dropped"]:
        print(
            f"Thumbnails repaired: {result['replaced']} restored to the chosen image, "
            f"{result['dropped']} will be fetched again"
        )


def serve(
    host: str = config.SERVER_HOST,
    port: int = config.SERVER_PORT,
    *,
    open_browser: bool = False,
) -> None:
    import signal

    backup = db.snapshot("startup")
    if backup:
        print(f"Database snapshot: {backup}")
    _repair_thumbnail_cache()

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    url = f"http://{host}:{port}/"
    print(f"Model Finder running at {url}")
    print("Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    def _interrupt(_signum, _frame):
        raise KeyboardInterrupt

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        handler = getattr(signal, name, None)
        if handler is None:
            continue
        try:
            signal.signal(handler, _interrupt)
        except (ValueError, OSError):
            pass

    stop = threading.Event()
    start_backup_loop(stop)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        stop.set()
        httpd.server_close()
        _flush_on_exit()
