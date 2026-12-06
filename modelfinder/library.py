"""The library view: shape stored models into the JSON the frontend consumes."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config, db


def _tags(value: Any) -> list[str]:
    if not value:
        return []
    text = str(value).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(t) for t in parsed if str(t).strip()]
        except json.JSONDecodeError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


def _review(row) -> dict[str, Any] | None:
    rating = row["my_rating"] if "my_rating" in row.keys() else None
    notes = row["my_notes"] if "my_notes" in row.keys() else None
    if not rating and not notes:
        return None
    return {
        "rating": int(rating or 0),
        "notes": notes or "",
        "updatedAt": row["my_updated_at"] if "my_updated_at" in row.keys() else None,
    }


def thumbnail_url(source: str, model_id: str, image_url: str | None) -> str:
    key = f"{source}/{model_id}:{image_url or ''}".encode("utf-8")
    return f"/api/thumb/{source}/{model_id}?v={hashlib.sha1(key).hexdigest()[:8]}"


def item(row) -> dict[str, Any]:
    source = row["source"]
    model_id = row["id"]
    image_url = row["image_url"]
    if "thumb_url" in row.keys() and row["thumb_url"]:
        image_url = row["thumb_url"]
    return {
        "source": source,
        "id": model_id,
        "title": row["name"],
        "url": row["url"],
        "thumbnail": thumbnail_url(source, model_id, image_url) if image_url else None,
        "thumbnailRemote": image_url,
        "license": {
            "abbr": row["license_abbr"],
            "name": row["license_name"],
        },
        "published": row["date_published"],
        "author": {
            "handle": row["author_handle"],
            "name": row["author_name"],
        },
        "category": row["category_path"],
        "tags": _tags(row["tags"]),
        "stats": {
            "downloads": row["downloads"],
            "likes": row["likes"],
            "makes": row["makes"],
            "rating": row["rating_avg"],
            "ratingCount": row["rating_count"],
        },
        "premium": bool(row["premium"]),
        "price": row["price"],
        "addedAt": row["first_seen"],
        "review": _review(row),
    }


def items(conn) -> list[dict[str, Any]]:
    return [item(row) for row in db.library_rows(conn)]


def meta(conn) -> dict[str, Any]:
    sources = conn.execute(
        "SELECT source, COUNT(*) AS n FROM models GROUP BY source ORDER BY n DESC"
    ).fetchall()
    licenses = conn.execute(
        "SELECT COALESCE(license_abbr, '?') AS abbr, COUNT(*) AS n "
        "FROM models GROUP BY abbr ORDER BY n DESC"
    ).fetchall()
    reviews = conn.execute(
        "SELECT COUNT(*) AS n, AVG(rating) AS avg FROM reviews WHERE rating > 0"
    ).fetchone()
    return {
        "sources": [{"name": r["source"], "count": r["n"]} for r in sources],
        "licenses": [{"abbr": r["abbr"], "count": r["n"]} for r in licenses],
        "count": sum(r["n"] for r in sources),
        "reviewed": reviews["n"] or 0,
        "averageRating": round(reviews["avg"], 2) if reviews["avg"] else None,
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def write_json(conn, path: str | Path | None = None) -> tuple[Path, int]:
    target = Path(path or config.LIBRARY_JSON)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "meta": meta(conn),
        "items": items(conn),
    }
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return target, len(payload["items"])
