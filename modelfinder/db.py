"""SQLite storage: discovered models, reference data and search runs."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS models (
    source          TEXT NOT NULL,
    id              TEXT NOT NULL,
    url             TEXT,
    name            TEXT,
    slug            TEXT,
    author_id       TEXT,
    author_handle   TEXT,
    author_name     TEXT,
    license_id      TEXT,
    license_abbr    TEXT,
    license_name    TEXT,
    premium         INTEGER,
    price           REAL,
    rating_avg      REAL,
    rating_count    INTEGER,
    likes           INTEGER,
    downloads       INTEGER,
    makes           INTEGER,
    comments        INTEGER,
    views           INTEGER,
    nsfw            INTEGER,
    date_published  TEXT,
    category_id     TEXT,
    category_path   TEXT,
    image_url       TEXT,
    thumb_url       TEXT,
    summary         TEXT,
    tags            TEXT,
    materials       TEXT,
    printer         TEXT,
    print_duration  TEXT,
    weight          TEXT,
    files_count     INTEGER,
    search_query    TEXT,
    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL,
    raw             TEXT,
    PRIMARY KEY (source, id)
);

CREATE INDEX IF NOT EXISTS idx_models_license   ON models (source, license_abbr);
CREATE INDEX IF NOT EXISTS idx_models_published ON models (source, date_published);
CREATE INDEX IF NOT EXISTS idx_models_downloads ON models (source, downloads);

CREATE TABLE IF NOT EXISTS licenses (
    source       TEXT NOT NULL,
    id           TEXT NOT NULL,
    abbreviation TEXT,
    name         TEXT,
    PRIMARY KEY (source, id)
);

CREATE TABLE IF NOT EXISTS categories (
    source TEXT NOT NULL,
    id     TEXT NOT NULL,
    name   TEXT,
    path   TEXT,
    PRIMARY KEY (source, id)
);

CREATE TABLE IF NOT EXISTS reviews (
    source     TEXT NOT NULL,
    id         TEXT NOT NULL,
    rating     INTEGER NOT NULL DEFAULT 0,
    notes      TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (source, id)
);

CREATE TABLE IF NOT EXISTS search_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    query       TEXT,
    params      TEXT,
    total_count INTEGER,
    fetched     INTEGER,
    started_at  TEXT,
    finished_at TEXT
);

-- One row per exact search (author + filters): how far it got and where to resume.
CREATE TABLE IF NOT EXISTS scan_state (
    source     TEXT NOT NULL,
    sig        TEXT NOT NULL,
    author     TEXT,
    params     TEXT,
    cursor     TEXT,
    exhausted  INTEGER NOT NULL DEFAULT 0,
    examined   INTEGER NOT NULL DEFAULT 0,
    matched    INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    PRIMARY KEY (source, sig)
);

-- Every model a set of filters has already judged, whatever listing it came
-- from. The key is the filters alone (tags, licences, price, text), so a search
-- in another category or author page reuses the verdict for the models it shares
-- instead of judging them again.
CREATE TABLE IF NOT EXISTS filter_verdicts (
    source    TEXT NOT NULL,
    sig       TEXT NOT NULL,
    model_id  TEXT NOT NULL,
    matched   INTEGER NOT NULL DEFAULT 0,
    judged_at TEXT NOT NULL,
    PRIMARY KEY (source, sig, model_id)
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    db_path = Path(path or config.DB_PATH)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous = FULL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(models)")}
    if "thumb_url" not in columns:
        conn.execute("ALTER TABLE models ADD COLUMN thumb_url TEXT")
        conn.commit()
    legacy = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'scan_seen'"
    ).fetchone()
    if legacy:
        conn.execute("DROP TABLE scan_seen")
        conn.commit()


def set_thumb_url(
    conn: sqlite3.Connection, source: str, model_id: str, url: str | None
) -> None:
    conn.execute(
        "UPDATE models SET thumb_url = ? WHERE source = ? AND id = ?", (url, source, model_id)
    )
    conn.commit()


def upsert_models(conn: sqlite3.Connection, models: Iterable[dict[str, Any]]) -> int:
    rows = list(models)
    if not rows:
        return 0
    stamp = now()
    columns = [
        "source", "id", "url", "name", "slug", "author_id", "author_handle", "author_name",
        "license_id", "license_abbr", "license_name", "premium", "price", "rating_avg",
        "rating_count", "likes", "downloads", "makes", "comments", "views", "nsfw",
        "date_published", "category_id", "category_path", "image_url", "summary", "tags",
        "materials", "printer", "print_duration", "weight", "files_count", "search_query",
        "raw",
    ]
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c not in ("source", "id"))
    sql = (
        f"INSERT INTO models ({', '.join(columns)}, first_seen, last_seen) "
        f"VALUES ({placeholders}, ?, ?) "
        f"ON CONFLICT (source, id) DO UPDATE SET {updates}, last_seen = excluded.last_seen"
    )
    stale = _changed_facts(conn, rows)
    for row in rows:
        values = []
        for column in columns:
            value = row.get(column)
            if column == "raw" and value is not None and not isinstance(value, str):
                value = json.dumps(value)
            if column == "tags" and isinstance(value, (list, tuple)):
                value = ", ".join(str(v) for v in value)
            if column == "materials" and isinstance(value, (list, tuple)):
                value = ", ".join(str(v) for v in value)
            values.append(value)
        conn.execute(sql, (*values, row.get("first_seen") or stamp, stamp))
    if stale:
        conn.executemany(
            "DELETE FROM filter_verdicts WHERE source = ? AND model_id = ?", stale
        )
    conn.commit()
    return len(rows)


def _paid_state(premium: Any, price: Any) -> tuple[bool, float]:
    try:
        value = float(price or 0)
    except (TypeError, ValueError):
        value = 0.0
    return bool(premium) or value > 0, value


def _changed_facts(
    conn: sqlite3.Connection, rows: list[dict[str, Any]]
) -> list[tuple[str, str]]:
    by_source: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_source.setdefault(str(row.get("source")), []).append(row)
    stale: list[tuple[str, str]] = []
    for source_name, group in by_source.items():
        by_id = {str(r.get("id")): r for r in group}
        ids = list(by_id)
        for start in range(0, len(ids), 400):
            chunk = ids[start : start + 400]
            marks = ", ".join("?" for _ in chunk)
            for old in conn.execute(
                f"SELECT id, premium, price, license_abbr FROM models"
                f" WHERE source = ? AND id IN ({marks})",
                (source_name, *chunk),
            ):
                new = by_id[str(old["id"])]
                if (
                    _paid_state(old["premium"], old["price"])
                    != _paid_state(new.get("premium"), new.get("price"))
                    or (old["license_abbr"] or "").strip().lower()
                    != (new.get("license_abbr") or "").strip().lower()
                ):
                    stale.append((source_name, str(old["id"])))
    return stale


def save_licenses(conn: sqlite3.Connection, source: str, licenses: Iterable[dict[str, Any]]) -> int:
    rows = [(source, str(l["id"]), l.get("abbreviation"), l.get("name")) for l in licenses]
    conn.executemany(
        "INSERT INTO licenses (source, id, abbreviation, name) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (source, id) DO UPDATE SET abbreviation = excluded.abbreviation, name = excluded.name",
        rows,
    )
    conn.commit()
    return len(rows)


def save_categories(conn: sqlite3.Connection, source: str, categories: Iterable[dict[str, Any]]) -> int:
    rows = [
        (source, str(c["id"]), c.get("name"), " / ".join(p.get("name", "") for p in c.get("path") or []))
        for c in categories
    ]
    conn.executemany(
        "INSERT INTO categories (source, id, name, path) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (source, id) DO UPDATE SET name = excluded.name, path = excluded.path",
        rows,
    )
    conn.commit()
    return len(rows)


def get_licenses(conn: sqlite3.Connection, source: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM licenses WHERE source = ? ORDER BY abbreviation", (source,)
    ).fetchall()


def get_categories(conn: sqlite3.Connection, source: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM categories WHERE source = ? ORDER BY path", (source,)
    ).fetchall()


def start_run(conn: sqlite3.Connection, source: str, query: str, params: dict[str, Any]) -> int:
    cursor = conn.execute(
        "INSERT INTO search_runs (source, query, params, started_at) VALUES (?, ?, ?, ?)",
        (source, query, json.dumps(params), now()),
    )
    conn.commit()
    return int(cursor.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, total: int | None, fetched: int) -> None:
    conn.execute(
        "UPDATE search_runs SET total_count = ?, fetched = ?, finished_at = ? WHERE id = ?",
        (total, fetched, now(), run_id),
    )
    conn.commit()


def query_models(
    conn: sqlite3.Connection,
    *,
    source: str | None = None,
    license_abbr: str | None = None,
    search: str | None = None,
    limit: int = 50,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    args: list[Any] = []
    if source:
        clauses.append("source = ?")
        args.append(source)
    if license_abbr:
        clauses.append("license_abbr = ?")
        args.append(license_abbr)
    if search:
        clauses.append("(name LIKE ? OR author_handle LIKE ? OR summary LIKE ?)")
        args.extend([f"%{search}%"] * 3)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    args.append(limit)
    return conn.execute(
        f"SELECT * FROM models {where} ORDER BY downloads DESC, id DESC LIMIT ?", args
    ).fetchall()


def set_review(
    conn: sqlite3.Connection, source: str, model_id: str, rating: int, notes: str | None
) -> dict[str, Any] | None:
    rating = max(0, min(5, int(rating)))
    notes = (notes or "").strip()
    if rating == 0 and not notes:
        conn.execute("DELETE FROM reviews WHERE source = ? AND id = ?", (source, model_id))
        conn.commit()
        return None
    stamp = now()
    conn.execute(
        "INSERT INTO reviews (source, id, rating, notes, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (source, id) DO UPDATE SET rating = excluded.rating, "
        "notes = excluded.notes, updated_at = excluded.updated_at",
        (source, model_id, rating, notes, stamp),
    )
    conn.commit()
    return {"rating": rating, "notes": notes, "updated_at": stamp}


def backup_dir() -> Path:
    return Path(config.DATA_DIR) / "backups"


def snapshot(reason: str = "manual", keep: int = 24) -> Path | None:
    source = Path(config.DB_PATH)
    if not source.exists():
        return None

    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"models-{stamp}-{reason}.db"

    src = sqlite3.connect(source)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    for old in sorted(folder.glob("models-*.db"))[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def snapshot_if_changed(
    reason: str = "shutdown", keep: int = 24, *, modified_after: float | None = None
) -> Path | None:
    source = Path(config.DB_PATH)
    if not source.exists():
        return None
    stamp = modified_after if modified_after is not None else source.stat().st_mtime
    folder = backup_dir()
    if folder.exists():
        newest = max(folder.glob("models-*.db"), key=lambda p: p.stat().st_mtime, default=None)
        if newest is not None and newest.stat().st_mtime > stamp:
            return None
    return snapshot(reason, keep=keep)


def audit(action: str, detail: str = "") -> None:
    path = Path(config.DATA_DIR) / "audit.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{now()} {action} {detail}\n")


def scan_state(conn: sqlite3.Connection, source: str, sig: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT author, params, cursor, exhausted, examined, matched, updated_at"
        " FROM scan_state WHERE source = ? AND sig = ?",
        (source, sig),
    ).fetchone()
    return dict(row) if row else {}


def scan_save_state(
    conn: sqlite3.Connection,
    source: str,
    sig: str,
    *,
    author: str = "",
    params: str = "",
    cursor: str | None = None,
    exhausted: bool = False,
    examined: int = 0,
    matched: int = 0,
) -> None:
    previous = scan_state(conn, source, sig)
    conn.execute(
        "INSERT OR REPLACE INTO scan_state"
        " (source, sig, author, params, cursor, exhausted, examined, matched, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source,
            sig,
            author,
            params,
            cursor,
            1 if exhausted else 0,
            int(previous.get("examined") or 0) + examined,
            int(previous.get("matched") or 0) + matched,
            now(),
        ),
    )
    conn.commit()


def verdicts(conn: sqlite3.Connection, source: str, sig: str) -> dict[str, bool]:
    return {
        str(row[0]): bool(row[1])
        for row in conn.execute(
            "SELECT model_id, matched FROM filter_verdicts WHERE source = ? AND sig = ?",
            (source, sig),
        )
    }


def verdict_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM filter_verdicts").fetchone()[0])


def record_verdicts(
    conn: sqlite3.Connection,
    source: str,
    sig: str,
    *,
    matched_ids: Iterable[str] = (),
    rejected_ids: Iterable[str] = (),
) -> None:
    stamp = now()
    rows = [(source, sig, str(i), 1, stamp) for i in matched_ids]
    rows += [(source, sig, str(i), 0, stamp) for i in rejected_ids]
    if rows:
        conn.executemany(
            "INSERT OR REPLACE INTO filter_verdicts"
            " (source, sig, model_id, matched, judged_at) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()


def forget_verdicts(conn: sqlite3.Connection, source: str, sig: str) -> None:
    conn.execute(
        "DELETE FROM filter_verdicts WHERE source = ? AND sig = ?", (source, sig)
    )
    conn.commit()


def scan_forget(conn: sqlite3.Connection, source: str, sig: str) -> None:
    conn.execute("DELETE FROM scan_state WHERE source = ? AND sig = ?", (source, sig))
    conn.commit()


def known_ids(conn: sqlite3.Connection, source: str) -> set[str]:
    return {str(row[0]) for row in conn.execute("SELECT id FROM models WHERE source = ?", (source,))}


def delete_model(conn: sqlite3.Connection, source: str, model_id: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM models WHERE source = ? AND id = ?", (source, model_id)
    )
    conn.execute("DELETE FROM reviews WHERE source = ? AND id = ?", (source, model_id))
    conn.commit()
    return cursor.rowcount > 0


def delete_all_models(conn: sqlite3.Connection) -> int:
    removed = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
    conn.execute("DELETE FROM models")
    conn.execute("DELETE FROM filter_verdicts")
    conn.execute("DELETE FROM scan_state")
    conn.execute("DELETE FROM reviews")
    conn.commit()
    return int(removed)


def undo_path() -> Path:
    return Path(config.DATA_DIR) / "undo.json"


def rows(
    conn: sqlite3.Connection, table: str, pairs: list[tuple[str, str]] | None = None
) -> list[dict[str, Any]]:
    if pairs == []:
        return []
    if pairs is None:
        return [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]
    marks = ", ".join("(?, ?)" for _ in pairs)
    values = [value for pair in pairs for value in pair]
    return [
        dict(row)
        for row in conn.execute(
            f"SELECT * FROM {table} WHERE (source, id) IN ({marks})", values
        )
    ]


def remember_undo(
    kind: str,
    models: Iterable[dict[str, Any]],
    reviews: Iterable[dict[str, Any]],
    removed: int,
) -> None:
    payload = {
        "kind": kind,
        "removed": int(removed),
        "at": now(),
        "models": list(models),
        "reviews": list(reviews),
    }
    path = undo_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def pending_undo() -> dict[str, Any] | None:
    path = undo_path()
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not payload.get("models"):
        return None
    return payload


def forget_undo() -> None:
    try:
        undo_path().unlink()
    except OSError:
        pass


def restore_undo(conn: sqlite3.Connection, payload: dict[str, Any]) -> int:
    before = int(conn.execute("SELECT COUNT(*) FROM models").fetchone()[0])
    for table in ("models", "reviews"):
        recorded = payload.get(table) or []
        if not recorded:
            continue
        columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
        marks = ", ".join("?" for _ in columns)
        sql = f"INSERT OR IGNORE INTO {table} ({', '.join(columns)}) VALUES ({marks})"
        conn.executemany(
            sql, ([row.get(column) for column in columns] for row in recorded)
        )
    conn.commit()
    after = int(conn.execute("SELECT COUNT(*) FROM models").fetchone()[0])
    return after - before


def library_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT m.*, r.rating AS my_rating, r.notes AS my_notes, "
        "r.updated_at AS my_updated_at "
        "FROM models m LEFT JOIN reviews r ON r.source = m.source AND r.id = m.id "
        "ORDER BY m.date_published DESC, m.id DESC"
    ).fetchall()


def get_review(conn: sqlite3.Connection, source: str, model_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM reviews WHERE source = ? AND id = ?", (source, model_id)
    ).fetchone()


def stats(conn: sqlite3.Connection) -> dict[str, Any]:
    total = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
    by_license = conn.execute(
        "SELECT COALESCE(license_abbr, '?') AS license, COUNT(*) AS n "
        "FROM models GROUP BY license ORDER BY n DESC"
    ).fetchall()
    by_source = conn.execute(
        "SELECT source, COUNT(*) AS n FROM models GROUP BY source ORDER BY n DESC"
    ).fetchall()
    runs = conn.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0]
    reviewed = conn.execute("SELECT COUNT(*) FROM reviews WHERE rating > 0").fetchone()[0]
    return {
        "models": total,
        "search_runs": runs,
        "reviewed": reviewed,
        "by_source": [dict(r) for r in by_source],
        "by_license": [dict(r) for r in by_license],
    }
