"""Local thumbnail cache."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

from . import config

_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"RIFF", "image/webp", ".webp"),
    (b"GIF8", "image/gif", ".gif"),
)

THUMB_MAX_DIM = 720
THUMB_BUDGET_BYTES = 260 * 1024
THUMB_QUALITY = 82

_pace_lock = threading.Lock()
_last_fetch = 0.0


def path_for(source: str, model_id: str) -> Path:
    return config.THUMBS_DIR / f"{source}__{model_id}"


def is_cached(source: str, model_id: str) -> bool:
    path = path_for(source, model_id)
    return path.exists() and path.stat().st_size > 0


def sniff(data: bytes) -> tuple[str, str]:
    for signature, content_type, suffix in _SIGNATURES:
        if data.startswith(signature):
            return content_type, suffix
    return "application/octet-stream", ""


def optimise_file(path: Path) -> bool:
    try:
        from PIL import Image
    except ImportError:
        return False

    try:
        size = path.stat().st_size
        with Image.open(path) as image:
            if max(image.size) <= THUMB_MAX_DIM and size <= THUMB_BUDGET_BYTES:
                return False
            image.load()
            frame = image
            if frame.mode in ("RGBA", "LA") or (frame.mode == "P" and "transparency" in frame.info):
                frame = frame.convert("RGBA")
                backdrop = Image.new("RGB", frame.size, (20, 25, 32))
                backdrop.paste(frame, mask=frame.split()[-1])
                frame = backdrop
            elif frame.mode != "RGB":
                frame = frame.convert("RGB")

            if max(frame.size) > THUMB_MAX_DIM:
                frame.thumbnail((THUMB_MAX_DIM, THUMB_MAX_DIM), Image.LANCZOS)

            temp = path.with_suffix(".optimised")
            frame.save(temp, "JPEG", quality=THUMB_QUALITY, optimize=True, progressive=True)
        if temp.stat().st_size < size:
            os.replace(temp, path)
            return True
        temp.unlink(missing_ok=True)
        return False
    except Exception:
        return False


def candidate_id(model_id: str, url: str) -> str:
    return f"{model_id}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]}"


def gallery_path(source: str, model_id: str) -> Path:
    return config.THUMBS_DIR / f"{source}__{model_id}.gallery.json"


def has_gallery(source: str, model_id: str) -> bool:
    return gallery_path(source, model_id).exists()


def read_gallery(source: str, model_id: str) -> list[str] | None:
    path = gallery_path(source, model_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    urls = [url for url in data.get("images") or [] if isinstance(url, str) and url]
    return urls


def write_gallery(source: str, model_id: str, urls: list[str]) -> Path | None:
    path = gallery_path(source, model_id)
    try:
        config.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".partial")
        temp.write_text(json.dumps({"images": urls}, indent=2), encoding="utf-8")
        os.replace(temp, path)
        return path
    except OSError:
        return None


def cache_gallery(source: str, model_id: str, urls: list[str]) -> dict[str, int]:
    cached = 0
    for url in urls:
        if ensure(source, candidate_id(model_id, url), url) is not None:
            cached += 1
    return {"cached": cached, "total": len(urls)}


def forget(source: str, model_id: str) -> bool:
    path = path_for(source, model_id)
    removed = False
    for candidate in (
        path,
        path.with_suffix(".partial"),
        path.with_suffix(".optimised"),
        gallery_path(source, model_id),
    ):
        try:
            if candidate.exists():
                candidate.unlink()
                removed = True
        except OSError:
            pass
    return removed


def clear_cache() -> int:
    if not config.THUMBS_DIR.exists():
        return 0
    removed = 0
    for path in config.THUMBS_DIR.iterdir():
        if path.is_file():
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def optimise_cached(log=None) -> dict[str, Any]:
    if not config.THUMBS_DIR.exists():
        return {"optimised": 0, "files": 0}
    files = [p for p in config.THUMBS_DIR.iterdir() if p.is_file() and not p.name.endswith(".partial")]
    changed = 0
    for index, path in enumerate(files, 1):
        if optimise_file(path):
            changed += 1
        if log and index % 100 == 0:
            log(f"  optimised {index}/{len(files)}")
    return {"optimised": changed, "files": len(files)}


def content_type_of(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return "application/octet-stream"
    return sniff(head)[0]


def _wait_turn() -> None:
    global _last_fetch
    with _pace_lock:
        gap = config.THUMB_MIN_INTERVAL - (time.monotonic() - _last_fetch)
        if gap > 0:
            time.sleep(gap)
        _last_fetch = time.monotonic()


def ensure(
    source: str,
    model_id: str,
    url: str | None,
    *,
    timeout: float = 25.0,
) -> Path | None:
    if not url:
        return None
    path = path_for(source, model_id)
    if is_cached(source, model_id):
        return path

    _wait_turn()
    config.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".partial")
    try:
        with httpx.stream(
            "GET",
            url,
            headers={
                "User-Agent": config.USER_AGENT,
                "Referer": config.WEB_ORIGIN + "/",
                "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            },
            timeout=timeout,
            follow_redirects=True,
        ) as response:
            if response.status_code != 200:
                return None
            header_type = (response.headers.get("content-type") or "").split(";")[0].strip()
            written = 0
            head = b""
            with temp.open("wb") as handle:
                for chunk in response.iter_bytes(64 * 1024):
                    if not head:
                        head = chunk[:16]
                    written += len(chunk)
                    if written > config.THUMB_MAX_BYTES:
                        raise ValueError("thumbnail too large")
                    handle.write(chunk)
        if written == 0:
            temp.unlink(missing_ok=True)
            return None

        sniffed_type, _ = sniff(head)
        if not sniffed_type.startswith("image/") and not header_type.startswith("image/"):
            temp.unlink(missing_ok=True)
            return None

        os.replace(temp, path)
        optimise_file(path)
        return path
    except Exception:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def repair_choices(conn, *, log=None) -> dict[str, int]:
    rows = conn.execute(
        "SELECT source, id, thumb_url FROM models WHERE thumb_url IS NOT NULL"
    ).fetchall()
    replaced = 0
    dropped = 0
    for row in rows:
        source, model_id = row["source"], row["id"]
        path = path_for(source, model_id)
        if not path.exists():
            continue
        gallery_copy = path_for(source, candidate_id(model_id, row["thumb_url"]))
        try:
            if not gallery_copy.exists():
                path.unlink()
                dropped += 1
                continue
            if gallery_copy.stat().st_size == path.stat().st_size:
                if gallery_copy.read_bytes() == path.read_bytes():
                    continue
            temp = path.with_suffix(".repair")
            temp.write_bytes(gallery_copy.read_bytes())
            os.replace(temp, path)
            replaced += 1
        except OSError:
            continue
    if log and (replaced or dropped):
        log(f"  thumbnails: {replaced} stripped back to the chosen image, {dropped} dropped")
    return {"replaced": replaced, "dropped": dropped}


def warm(
    conn,
    *,
    limit: int = 0,
    log=None,
) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT source, id, COALESCE(thumb_url, image_url) AS image_url FROM models "
        "WHERE COALESCE(thumb_url, image_url) IS NOT NULL ORDER BY downloads DESC"
    ).fetchall()
    todo = [r for r in rows if not is_cached(r["source"], r["id"])]
    if limit:
        todo = todo[:limit]

    done = 0
    failed = 0

    def work(row) -> bool:
        return ensure(row["source"], row["id"], row["image_url"]) is not None

    if todo:
        with ThreadPoolExecutor(max_workers=config.THUMB_WORKERS) as pool:
            for ok in pool.map(work, todo):
                if ok:
                    done += 1
                else:
                    failed += 1
                if log and (done + failed) % 25 == 0:
                    log(f"  thumbnails: {done + failed}/{len(todo)}")

    return {"cached": done, "failed": failed, "pending": len(todo) - done - failed}
