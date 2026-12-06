"""Author lists: parse profile links and scan an author's models."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from . import config, db
from .session import load as load_session
from .sources import SOURCES, open_source

DOMAIN_SOURCES = {
    "printables.com": "printables",
    "cults3d.com": "cults3d",
    "sketchfab.com": "sketchfab",
}

_URL_RE = re.compile(r"https?://(?:(?:www|en)\.)?([a-z0-9.-]+)(/[^\s?#]*)?", re.IGNORECASE)
_EXPLICIT_RE = re.compile(r"^([a-z0-9_-]+):(.+)$", re.IGNORECASE)

_RESERVED = {
    "3d-models", "models", "search", "settings", "dashboard", "upload", "login",
    "signup", "users", "tags", "categories", "collections", "store", "features",
    "blog", "about", "api", "account", "plans", "download", "help", "privacy",
    "terms", "licenses", "support", "jobs", "press", "partners", "business",
    "schools", "community", "contests", "challenges", "design", "en", "fr", "de",
    "es", "it", "ja", "ko", "pt", "ru", "zh", "nl", "pl", "tr",
}


def _handle_from_path(source: str, path: str) -> str | None:
    segments = [part for part in path.strip("/").split("/") if part]
    if source == "printables":
        for segment in segments:
            if segment.startswith("@"):
                return segment[1:]
        return None
    if source == "cults3d":
        if "users" in segments:
            index = segments.index("users")
            if index + 1 < len(segments):
                return segments[index + 1]
        return None
    if source == "sketchfab":
        if segments and segments[0].lower() not in _RESERVED:
            return segments[0]
        return None
    return None


@dataclass(frozen=True)
class AuthorRef:
    source: str
    handle: str
    raw: str

    @property
    def label(self) -> str:
        return f"{self.source}:@{self.handle.lstrip('@')}"


def parse_line(line: str) -> AuthorRef | None:
    text = line.strip()
    if not text or text.startswith("#"):
        return None

    url = _URL_RE.search(text)
    if url:
        domain = url.group(1).lower()
        if domain.startswith("www."):
            domain = domain[4:]
        source = DOMAIN_SOURCES.get(domain)
        if not source:
            raise ValueError(f"{text!r}: unsupported site {domain!r}")
        handle = _handle_from_path(source, url.group(2) or "")
        if not handle:
            raise ValueError(f"{text!r}: that is not a profile link")
        return AuthorRef(source=source, handle=handle, raw=text)

    explicit = _EXPLICIT_RE.match(text)
    if explicit and explicit.group(1).lower() in SOURCES:
        return AuthorRef(
            source=explicit.group(1).lower(),
            handle=explicit.group(2).strip().lstrip("@"),
            raw=text,
        )

    return AuthorRef(source="printables", handle=text.lstrip("@"), raw=text)


def parse_authors_file(path: str | Path | None = None) -> list[AuthorRef]:
    file_path = Path(path or config.AUTHORS_FILE)
    if not file_path.exists():
        raise SystemExit(
            f"No author list at {file_path}. Create it with one profile link per line."
        )
    refs: list[AuthorRef] = []
    seen: set[tuple[str, str]] = set()
    for number, line in enumerate(file_path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            ref = parse_line(line)
        except ValueError as exc:
            raise SystemExit(f"{file_path}:{number}: {exc}") from None
        if ref and (ref.source, ref.handle.lower()) not in seen:
            seen.add((ref.source, ref.handle.lower()))
            refs.append(ref)
    return refs


def load_filters(path: str | Path | None = None) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "licenses": [],
        "tags": [],
        "exclude_tags": [],
        "max_per_author": 200,
        "ordering": "newest",
    }
    file_path = Path(path or config.FILTERS_FILE)
    if not file_path.exists():
        return defaults
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{file_path}: invalid JSON ({exc})") from None
    defaults.update({k: v for k, v in data.items() if v is not None})
    return defaults


def is_paid(model: dict[str, Any]) -> bool:
    try:
        price = float(model.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    return price > 0 or bool(model.get("premium"))


def matches(
    model: dict[str, Any],
    *,
    licenses: Iterable[str] | None = None,
    tags: Iterable[str] | None = None,
    exclude_tags: Iterable[str] | None = None,
    tag_mode: str = "any",
    paid: str = "any",
) -> bool:
    if paid == "free" and is_paid(model):
        return False
    if paid == "paid" and not is_paid(model):
        return False
    wanted_licenses = {v.strip().lower() for v in (licenses or []) if v and v.strip()}
    if wanted_licenses and not model.get("license_enforced"):
        abbreviation = (model.get("license_abbr") or "").lower()
        if abbreviation not in wanted_licenses:
            return False

    model_tags = {str(t).lower() for t in (model.get("tags") or [])}

    wanted_tags = {v.strip().lower() for v in (tags or []) if v and v.strip()}
    if wanted_tags:
        if tag_mode == "all":
            if not wanted_tags <= model_tags:
                return False
        elif not (model_tags & wanted_tags):
            return False

    blocked = {v.strip().lower() for v in (exclude_tags or []) if v and v.strip()}
    if blocked and (model_tags & blocked):
        return False

    return True


def scan(
    refs: Iterable[AuthorRef],
    *,
    licenses: Iterable[str] | None = None,
    tags: Iterable[str] | None = None,
    exclude_tags: Iterable[str] | None = None,
    max_per_author: int = 200,
    ordering: str = "newest",
    db_path: str | Path | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    refs = list(refs)
    conn = db.connect(db_path)
    sess = load_session()
    if not sess.authenticated:
        log("No saved session - scanning anonymously (club/premium models may be missing).")
    else:
        log(f"Using session: {', '.join(sorted(k for k in sess.cookies if k.startswith('auth.'))) }")

    by_source: dict[str, list[AuthorRef]] = {}
    for ref in refs:
        by_source.setdefault(ref.source, []).append(ref)

    summary: dict[str, Any] = {"authors": 0, "fetched": 0, "matched": 0, "errors": []}

    for source_name, group in by_source.items():
        source = open_source(source_name, sess)
        known = db.known_ids(conn, source_name)
        try:
            for index, ref in enumerate(group, 1):
                try:
                    user = source.resolve_user(ref.handle)
                except (SystemExit, Exception) as exc:
                    message = f"{ref.label}: {exc}"
                    log(f"  ! {message}")
                    summary["errors"].append(message)
                    continue

                log(f"[{index}/{len(group)}] {ref.label} -> {user.get('publicUsername')} (id {user.get('id')})")
                try:
                    models = source.author_models(
                        user["id"],
                        ordering=ordering,
                        page_size=50,
                        max_results=max_per_author,
                        known_ids=known,
                        stop_when_known=True,
                    )
                except Exception as exc:
                    message = f"{ref.label}: fetch failed: {exc}"
                    log(f"  ! {message}")
                    summary["errors"].append(message)
                    continue

                summary["authors"] += 1
                summary["fetched"] += len(models)
                if hasattr(source, "enrich"):
                    try:
                        source.enrich(
                            [m for m in models if not m.get("license_abbr")], log=log
                        )
                    except Exception as exc:
                        log(f"  ! could not read licences: {exc}")
                kept = [
                    m
                    for m in models
                    if matches(m, licenses=licenses, tags=tags, exclude_tags=exclude_tags)
                ]
                db.upsert_models(conn, kept)
                summary["matched"] += len(kept)
                log(f"    {len(models)} models, {len(kept)} kept")
        finally:
            close = getattr(source, "close", None)
            if callable(close):
                close()

    return summary
