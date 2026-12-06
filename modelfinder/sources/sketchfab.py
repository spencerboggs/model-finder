"""Sketchfab source: the public v3 JSON API."""

from __future__ import annotations

import random
import re
import time
from typing import Any, Iterable
from urllib.parse import urlsplit

import httpx

from .. import config
from ..graphql import AuthRequired, SourceError
from ..session import Session
from .printables import AuthorWalk

__all__ = [
    "SketchfabSource",
    "COMMERCIAL_CC",
    "LICENSES",
    "ORDERINGS",
    "parse_token",
]

COMMERCIAL_CC = ("cc0", "by", "by-sa", "by-nd")

LICENSES = (
    ("cc0", "CC0", "CC0 Public Domain"),
    ("by", "CC-BY", "Creative Commons Attribution"),
    ("by-sa", "CC-BY-SA", "Creative Commons Attribution-ShareAlike"),
    ("by-nd", "CC-BY-ND", "Creative Commons Attribution-NoDerivs"),
    ("by-nc", "CC-BY-NC", "Creative Commons Attribution-NonCommercial"),
    ("by-nc-sa", "CC-BY-NC-SA", "Creative Commons Attribution-NonCommercial-ShareAlike"),
    ("by-nc-nd", "CC-BY-NC-ND", "Creative Commons Attribution-NonCommercial-NoDerivs"),
    ("free-st", "Free Standard", "Sketchfab Free Standard"),
    ("st", "Standard", "Sketchfab Standard"),
    ("ed", "Editorial", "Sketchfab Editorial"),
)

_ABBR = {slug: abbr for slug, abbr, _name in LICENSES}
_NAME = {slug: name for slug, _abbr, name in LICENSES}

ORDERINGS = {
    "best_match": "relevance",
    "relevance": "relevance",
    "popular": "-likeCount",
    "likes": "-likeCount",
    "views": "-viewCount",
    "latest": "-publishedAt",
    "newest": "-publishedAt",
    "oldest": "publishedAt",
}

_UID_RE = re.compile(r"([0-9a-f]{32})", re.IGNORECASE)
_THUMB_WIDTHS = (1024, 640, 448, 200, 100, 50)


def parse_token(text: str) -> str | None:
    raw = (text or "").strip().strip("'\"")
    if not raw:
        return None
    match = re.search(r"(?i)\btoken\s*[=:]\s*([0-9a-zA-Z]{16,64})", raw)
    if match:
        return match.group(1)
    match = re.search(r"\b([0-9a-f]{32})\b", raw, re.IGNORECASE)
    if match:
        return match.group(1)
    word = raw.split()[0]
    return word if re.fullmatch(r"[0-9A-Za-z_-]{16,64}", word) else None


def _uid_of(value: str) -> str:
    match = _UID_RE.search(value or "")
    return match.group(1).lower() if match else ""


def _thumb_url(model: dict[str, Any]) -> str | None:
    images = ((model.get("thumbnails") or {}).get("images") or [])
    if not images:
        return None
    by_width = {int(image.get("width") or 0): image.get("url") for image in images}
    for width in _THUMB_WIDTHS:
        if by_width.get(width):
            return by_width[width]
    return images[0].get("url")


class SketchfabSource:
    name = "sketchfab"
    label = "Sketchfab"

    filters_author_licenses = True
    supports_restricted = True

    def __init__(self, cookies: dict[str, str] | None = None):
        self.cookies = dict(cookies or {})
        self._token = str(self.cookies.get("token") or "").strip()
        self._last_request = 0.0
        self._license_cache: list[dict[str, Any]] | None = None
        headers = {
            "User-Agent": config.USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if self._token:
            headers["Authorization"] = f"Token {self._token}"
        self._http = httpx.Client(
            base_url=config.SKETCHFAB_API,
            timeout=30.0,
            follow_redirects=True,
            headers=headers,
        )

    @classmethod
    def from_session(cls, sess: Session) -> "SketchfabSource":
        return cls(sess.cookies)

    @property
    def authenticated(self) -> bool:
        return bool(self._token)

    def close(self) -> None:
        self._http.close()

    def _pace(self) -> None:
        if config.REQUEST_MIN_INTERVAL <= 0:
            return
        elapsed = time.monotonic() - self._last_request
        wait = config.REQUEST_MIN_INTERVAL - elapsed
        if wait > 0:
            time.sleep(wait + random.uniform(0, config.REQUEST_JITTER))
        self._last_request = time.monotonic()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        last: Exception | None = None
        for attempt in range(3):
            self._pace()
            try:
                response = self._http.get(path, params=params)
            except httpx.HTTPError as exc:
                last = exc
            else:
                if response.status_code == 401:
                    raise AuthRequired(
                        "Sketchfab rejected the API token - paste a current one from "
                        "sketchfab.com/settings/password."
                    )
                if response.status_code == 404:
                    raise SourceError("Sketchfab has nothing at that link.")
                if response.status_code in (429, 500, 502, 503, 504):
                    last = SourceError(f"HTTP {response.status_code}")
                elif response.status_code >= 400:
                    raise SourceError(
                        f"Sketchfab refused the request (HTTP {response.status_code}): "
                        f"{response.text[:200]}"
                    )
                else:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise SourceError("Sketchfab answered with something other than JSON.") from exc

            if attempt < 2:
                time.sleep(1.5 * (2**attempt) + random.random())

        raise SourceError(f"Sketchfab request failed: {last}")

    def whoami(self) -> dict[str, Any] | None:
        if not self._token:
            return None
        try:
            me = self._get("/me")
        except AuthRequired:
            return None
        user = (me or {}).get("user") or me or {}
        return {
            "id": user.get("uid"),
            "handle": user.get("username"),
            "publicUsername": user.get("displayName") or user.get("username"),
        }

    def licenses(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        if self._license_cache is None or refresh:
            self._license_cache = [
                {"id": slug, "abbreviation": abbr, "name": name}
                for slug, abbr, name in LICENSES
            ]
        return self._license_cache

    def resolve_license_ids(self, values: Iterable[str]) -> list[str]:
        known: dict[str, str] = {}
        for slug, abbr, name in LICENSES:
            known[slug] = slug
            known[abbr.lower().replace("-", " ")] = slug
            known[name.lower()] = slug
            known[abbr.lower()] = slug
        resolved: list[str] = []
        for value in values:
            key = " ".join(str(value).split()).lower()
            if not key:
                continue
            if key in ("commercial", "commercial cc", "cc commercial"):
                options: list[str] = list(COMMERCIAL_CC)
            else:
                match = known.get(key) or known.get(key.replace("-", " "))
                if not match:
                    shown = ", ".join(COMMERCIAL_CC) + " (or 'commercial' for all four)"
                    raise SystemExit(
                        f"Unknown Sketchfab licence {value!r}. Commercial CC licences: {shown}"
                    )
                options = [match]
            for slug in options:
                if slug not in resolved:
                    resolved.append(slug)
        return resolved

    def categories(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        data = self._get("/categories")
        out: list[dict[str, Any]] = []
        for category in data.get("results") or []:
            name = category.get("name")
            out.append(
                {
                    "id": category.get("slug") or category.get("uid"),
                    "name": name,
                    "path": [{"id": category.get("uid"), "name": name}],
                }
            )
        return out

    def resolve_category_id(self, value: str | None) -> str | None:
        if not value:
            return None
        key = value.strip().lower()
        for category in self.categories():
            if key in (
                str(category.get("id") or "").lower(),
                str(category.get("name") or "").lower(),
            ):
                return str(category["id"])
        raise SystemExit(
            f"Unknown category {value!r}. Run `python -m modelfinder --source sketchfab categories --grep <text>`."
        )

    def resolve_user(self, ref: str, *, restricted: bool = False) -> dict[str, Any]:
        handle = (ref or "").strip().lstrip("@")
        if handle.startswith("http"):
            path = urlsplit(handle).path.strip("/")
            handle = path.split("/")[0] if path else handle
        if not handle:
            raise SystemExit("Empty author reference.")

        data = self._get(
            "/search",
            {
                "type": "models",
                "user": handle,
                "count": 1,
                "restricted": "true" if restricted else "false",
            },
        )
        results = data.get("results") or []
        if not results and not restricted:
            retry = self._get(
                "/search",
                {"type": "models", "user": handle, "count": 1, "restricted": "true"},
            )
            if retry.get("results"):
                raise SystemExit(
                    f"Every model {handle!r} has is age-restricted - tick \"Include "
                    "age-restricted models\" (--restricted) to fetch them."
                )
        if not results:
            raise SystemExit(
                f"No Sketchfab models found for {handle!r} - check the profile link."
            )
        user = results[0].get("user") or {}
        return {
            "id": user.get("username") or handle,
            "handle": user.get("username") or handle,
            "publicUsername": user.get("displayName") or handle,
        }

    def author_models(
        self,
        user_id: str,
        *,
        ordering: str = "newest",
        page_size: int = 24,
        max_results: int = 500,
        on_page=None,
        known_ids: set[str] | None = None,
        stop_when_known: bool = False,
        start_cursor: str | None = None,
        should_stop=None,
        license_ids: list[str] | None = None,
        restricted: bool = False,
    ) -> AuthorWalk:
        handle = str(user_id).lstrip("@")
        sort_by = ORDERINGS.get(ordering, ORDERINGS["newest"])
        page_size = max(1, min(page_size, config.SKETCHFAB_PAGE_SIZE_MAX))
        collected: list[dict[str, Any]] = []
        cursor = start_cursor
        next_cursor: str | None = start_cursor
        pages = 0
        exhausted = False

        while len(collected) < max_results:
            params: dict[str, Any] = {
                "type": "models",
                "user": handle,
                "count": min(page_size, max_results - len(collected)),
                "sort_by": sort_by,
            }
            if license_ids:
                params["license"] = list(license_ids)
            params["restricted"] = "true" if restricted else "false"
            if cursor:
                params["cursor"] = cursor
            data = self._get("/search", params)
            page = data.get("results") or []
            pages += 1
            next_cursor = (data.get("cursors") or {}).get("next") or None
            if not page:
                exhausted = True
                break
            batch = [
                self._normalise(item, license_enforced=bool(license_ids)) for item in page
            ]
            collected.extend(batch)
            if on_page:
                on_page(batch, next_cursor)
            if should_stop and should_stop([str(item.get("id")) for item in page], len(page)):
                break
            if (
                stop_when_known
                and known_ids
                and len(page) >= page_size
                and all(str(item.get("id")) in known_ids for item in page)
            ):
                break
            if not next_cursor or len(page) < page_size:
                exhausted = True
                break
            cursor = next_cursor

        return AuthorWalk(
            collected[:max_results], cursor=next_cursor, exhausted=exhausted, pages=pages
        )

    def search(
        self,
        query: str = "",
        *,
        ordering: str = "best_match",
        license_ids: list[str] | None = None,
        category_id: str | None = None,
        paid: str = "all",
        published_within_days: int | None = None,
        has_makes: bool | None = None,
        page_size: int = 24,
        max_results: int = 60,
        user: str | None = None,
        restricted: bool = False,
    ) -> tuple[list[dict[str, Any]], int | None]:
        if ordering not in ORDERINGS:
            raise SystemExit(
                f"Unknown ordering {ordering!r}. Choose from: {', '.join(ORDERINGS)}"
            )
        if paid == "paid":
            raise SystemExit(
                "Sketchfab's API has no price or store filter - search freely "
                "downloadable models with --paid free instead."
            )

        page_size = max(1, min(page_size, config.SKETCHFAB_PAGE_SIZE_MAX))
        collected: list[dict[str, Any]] = []
        cursor: str | None = None
        pages = 0

        while len(collected) < max_results:
            params: dict[str, Any] = {
                "type": "models",
                "count": min(page_size, max_results - len(collected)),
                "sort_by": ORDERINGS[ordering],
            }
            if query:
                params["q"] = query
            if user:
                params["user"] = str(user).lstrip("@")
            if license_ids:
                params["license"] = list(license_ids)
            if category_id:
                params["categories"] = category_id
            if paid == "free":
                params["downloadable"] = "true"
            params["restricted"] = "true" if restricted else "false"
            if cursor:
                params["cursor"] = cursor

            data = self._get("/search", params)
            page = data.get("results") or []
            pages += 1
            if not page:
                break
            for item in page:
                item["search_query"] = query
            collected.extend(
                self._normalise(item, license_enforced=bool(license_ids)) for item in page
            )
            cursor = (data.get("cursors") or {}).get("next") or None
            if not cursor or len(page) < params["count"]:
                break

        return collected[:max_results], None

    def detail(self, model_id: str) -> dict[str, Any]:
        uid = _uid_of(str(model_id)) or str(model_id).strip()
        data = self._get(f"/models/{uid}")
        if not data or not data.get("uid"):
            raise SourceError(f"Sketchfab model {model_id} was not found.")
        return self._normalise(data, detailed=True)

    def images(self, model_id: str) -> list[str]:
        uid = _uid_of(str(model_id)) or str(model_id).strip()
        data = self._get(f"/models/{uid}")
        url = _thumb_url(data)
        return [url] if url else []

    def enrich(
        self,
        models: list[dict[str, Any]],
        *,
        log=None,
        limit: int = 300,
    ) -> int:
        todo = [model for model in models if model.get("source") == self.name and not model.get("license_abbr")]
        if limit:
            todo = todo[:limit]
        done = 0
        for index, model in enumerate(todo, 1):
            try:
                full = self.detail(str(model.get("id")))
            except (SourceError, SystemExit):
                continue
            for key in (
                "url",
                "slug",
                "license_id",
                "license_abbr",
                "license_name",
                "price",
                "premium",
                "downloads",
                "likes",
                "views",
                "comments",
                "nsfw",
            ):
                if full.get(key) is not None:
                    model[key] = full[key]
            if full.get("tags"):
                model["tags"] = full["tags"]
            model["category_path"] = full.get("category_path")
            model["category_id"] = full.get("category_id")
            model.pop("license_enforced", None)
            done += 1
            if log and index % 10 == 0:
                log(f"  reading licences {index}/{len(todo)}")
        return done

    def _normalise(
        self,
        item: dict[str, Any],
        *,
        detailed: bool = False,
        license_enforced: bool = False,
    ) -> dict[str, Any]:
        uid = str(item.get("uid") or item.get("id") or "")
        user = item.get("user") or {}
        license_ = item.get("license") or {}
        slug = (license_.get("slug") or "").lower()
        categories = item.get("categories") or []
        price = item.get("price")
        try:
            price = float(price) if price not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        if price is not None and price <= 0:
            price = None

        viewer = item.get("viewerUrl") or ""
        url = viewer or f"{config.SKETCHFAB_ORIGIN}/3d-models/{uid}"
        slug_text = urlsplit(url).path.rstrip("/").split("/")[-1]
        if uid and slug_text.endswith(uid):
            slug_text = slug_text[: -len(uid)].rstrip("-")

        raw = {key: value for key, value in item.items() if key not in ("description", "archives")}

        record: dict[str, Any] = {
            "source": self.name,
            "id": uid,
            "url": url,
            "name": item.get("name"),
            "slug": slug_text or uid,
            "author_id": user.get("uid"),
            "author_handle": user.get("username"),
            "author_name": user.get("displayName") or user.get("username"),
            "license_id": slug or None,
            "license_abbr": _ABBR.get(slug) if slug else None,
            "license_name": (_NAME.get(slug) or license_.get("label")) if slug else None,
            "premium": 1 if price else 0,
            "price": price,
            "rating_avg": None,
            "rating_count": None,
            "likes": item.get("likeCount"),
            "downloads": item.get("downloadCount"),
            "makes": None,
            "comments": item.get("commentCount"),
            "views": item.get("viewCount"),
            "nsfw": 1 if item.get("isAgeRestricted") else 0,
            "date_published": item.get("publishedAt"),
            "category_id": categories[0].get("slug") if categories else None,
            "category_path": " / ".join(
                name for name in (c.get("name") for c in categories) if name
            ) or None,
            "image_url": _thumb_url(item),
            "summary": None,
            "tags": [
                tag.get("name") or tag.get("slug")
                for tag in item.get("tags") or []
                if tag.get("name") or tag.get("slug")
            ],
            "search_query": item.get("search_query"),
            "raw": raw,
        }
        if detailed:
            record["files_count"] = None
        if license_enforced:
            record["license_enforced"] = True
        return record
