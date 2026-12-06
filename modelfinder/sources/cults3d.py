"""Cults3D source: read listing and model pages through a real Chrome window."""

from __future__ import annotations

import re
import time
from typing import Any, Iterable
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from .. import config
from ..graphql import SourceError
from ..session import Session

__all__ = ["Cults3dSource", "LICENSES"]

LICENSES: tuple[dict[str, str], ...] = (
    {"id": "cults_cu", "abbreviation": "CULTS CU", "name": "Cults - Commercial Use"},
    {"id": "cults_cu_nd", "abbreviation": "CULTS CU-ND", "name": "Cults - Commercial Use, No Derivatives"},
    {"id": "cc_by", "abbreviation": "CC BY", "name": "Creative Commons Attribution"},
    {"id": "cc_by_sa", "abbreviation": "CC BY-SA", "name": "Creative Commons Attribution-ShareAlike"},
    {"id": "cc_by_nd", "abbreviation": "CC BY-ND", "name": "Creative Commons Attribution-NoDerivatives"},
    {"id": "cern_ohl", "abbreviation": "CERN OHL", "name": "CERN Open Hardware Licence"},
    {"id": "gnu_gpl", "abbreviation": "GNU GPL", "name": "GNU General Public License"},
    {"id": "gnu_lgpl", "abbreviation": "GNU LGPL", "name": "GNU Lesser General Public License"},
    {"id": "mit", "abbreviation": "MIT", "name": "MIT License"},
)

_LICENSE_ALIASES = {
    "cults pu": "CULTS PU",
    "cults cu": "CULTS CU",
    "cults cu-nd": "CULTS CU-ND",
    "cults cu nd": "CULTS CU-ND",
    "cults cu - nd": "CULTS CU-ND",
    "cc by": "CC BY",
    "cc-by": "CC BY",
    "cc by-sa": "CC BY-SA",
    "cc-by-sa": "CC BY-SA",
    "cc by-nd": "CC BY-ND",
    "cc-by-nd": "CC BY-ND",
    "cern ohl": "CERN OHL",
    "cern-ohl": "CERN OHL",
    "gnu gpl": "GNU GPL",
    "gnu-gpl": "GNU GPL",
    "gnu lgpl": "GNU LGPL",
    "gnu-lgpl": "GNU LGPL",
    "mit": "MIT",
}

_LISTING_LINKS = """
() => [...document.querySelectorAll("a[href*='/en/3d-model/']")]
  .map((a) => a.href.split("?")[0].replace(/#.*$/, ""))
  .filter((href) => href.includes("/en/3d-model/") && !href.includes("page-not-found"))
"""

_READ_MODEL = """
() => {
  const text = (el) => (el ? el.innerText.trim() : "");
  const rows = {};
  document.querySelectorAll("table tr").forEach((tr) => {
    const th = tr.querySelector("th");
    const td = tr.querySelector("td");
    if (th && td) rows[th.innerText.trim().toLowerCase()] = td.innerText.trim();
  });
  const licenseLink = document.querySelector("a[rel='license'], a[href*='/en/licenses']");
  const gallery = [];
  const add = (raw) => {
    if (!raw) return;
    const at = raw.indexOf("/https://");
    const url = (at > 0 ? raw.slice(at + 1) : raw).split("?")[0];
    if (url.includes("cults3d.com") && !gallery.includes(url)) gallery.push(url);
  };
  document.querySelectorAll("img").forEach((img) => {
    // Gallery images are lazy-loaded: the page keeps them in data-src.
    add(img.getAttribute("src"));
    add(img.getAttribute("data-src"));
  });
  document.querySelectorAll("a[href*='/illustration-file/']").forEach((a) => {
    add(a.getAttribute("href"));
  });
  const time = document.querySelector("time");
  const author = document.querySelector("a[href*='/en/users/']");
  return {
    title: text(document.querySelector("h1")),
    authorHref: author ? author.getAttribute("href") : "",
    published: time ? time.getAttribute("datetime") : null,
    rows: rows,
    tags: [...document.querySelectorAll("a[href*='/tags/']")]
      .map((a) => a.innerText.trim()).filter(Boolean),
    gallery: gallery,
    licenseHref: licenseLink ? licenseLink.getAttribute("href") : "",
    image: (document.querySelector("meta[property='og:image']") || {}).content || "",
    description: (document.querySelector("meta[name='description']") || {}).content || "",
    body: document.body.innerText.slice(0, 14000),
  };
}
"""

_READ_LOGIN = """
() => {
  const text = (el) => (el ? el.innerText.trim() : "");
  const links = [...document.querySelectorAll("a")];
  const out = links.some((a) => /sign out|log out|deconnexion/i.test(text(a)));
  const handleLink = links
    .map((a) => a.getAttribute("href") || "")
    .find((href) => /^\\/en\\/users\\/[^/]+\\/?$/.test(href));
  const signIn = links.some((a) => /^\\s*(sign in|log in)\\s*$/i.test(text(a)));
  return {
    loggedIn: out || (Boolean(handleLink) && !signIn),
    handle: handleLink ? decodeURIComponent(handleLink.split("/")[3]) : null,
  };
}
"""

_COUNT_RE = {
    "views": re.compile(r"([\d][\d.,]*\s*[kKmM]?)\s+views\b"),
    "likes": re.compile(r"([\d][\d.,]*\s*[kKmM]?)\s+likes\b"),
    "downloads": re.compile(r"([\d][\d.,]*\s*[kKmM]?)\s+downloads\b"),
    "comments": re.compile(r"([\d][\d.,]*\s*[kKmM]?)\s+comments\b"),
    "makes": re.compile(r"([\d][\d.,]*\s*[kKmM]?)\s+makes\b"),
}
_PRICE_RE = re.compile(r"DOWNLOAD\s*\n?\s*(?:US\$|CA\$|A\$|€|£|\$)\s*([\d.,]+)")


def _number(raw: Any) -> int | None:
    text = str(raw or "").strip().replace(" ", "").replace(",", "")
    if not text:
        return None
    factor = 1
    suffix = text[-1:].lower()
    if suffix in ("k", "m"):
        factor = 1000 if suffix == "k" else 1_000_000
        text = text[:-1]
    try:
        return int(round(float(text) * factor))
    except ValueError:
        return None


def _count(body: str, name: str) -> int | None:
    match = _COUNT_RE[name].search(body)
    return _number(match.group(1)) if match else None


def _license_abbr(raw: str) -> str | None:
    text = " ".join((raw or "").replace("\u00a0", " ").split())
    if not text:
        return None
    key = text.lower()
    return _LICENSE_ALIASES.get(key, text.upper())


def _clean_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


class Cults3dSource:
    name = "cults3d"
    label = "Cults3D"

    def __init__(self, cookies: dict[str, str] | None = None, *, profile=None):
        self.cookies = dict(cookies or {})
        self._profile = profile or config.browser_profile(self.name)
        self._playwright = None
        self._context = None
        self._page = None
        self._gallery: dict[str, list[str]] = {}

    @classmethod
    def from_session(cls, sess: Session) -> "Cults3dSource":
        return cls(sess.cookies)

    @property
    def authenticated(self) -> bool:
        return bool(self.cookies.get("_session_id"))

    def close(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        finally:
            self._context = None
            self._page = None
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                finally:
                    self._playwright = None

    def _launch(self):
        from playwright.sync_api import sync_playwright

        if not self._playwright:
            self._playwright = sync_playwright().start()
        options = dict(
            user_data_dir=str(self._profile),
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--no-default-browser-check"],
            ignore_default_args=["--enable-automation"],
            viewport={"width": 1400, "height": 1000},
        )
        try:
            return self._playwright.chromium.launch_persistent_context(channel="chrome", **options)
        except Exception:
            try:
                return self._playwright.chromium.launch_persistent_context(**options)
            except Exception as exc:
                raise SourceError(
                    "Could not open the Cults3D browser profile. Close any Chrome window "
                    f"left open by an earlier login and try again ({exc})"
                ) from exc

    def _page_for(self):
        if self._page is not None:
            return self._page
        self._context = self._launch()
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        if self.cookies:
            try:
                self._context.add_cookies(
                    [
                        {"name": name, "value": value, "domain": ".cults3d.com", "path": "/"}
                        for name, value in self.cookies.items()
                    ]
                )
            except Exception:
                pass
        return self._page

    def _settle(self, page) -> None:
        for _ in range(10):
            title = page.title()
            if "just a moment" not in title.lower():
                break
            page.wait_for_timeout(1000)
        else:
            raise SourceError(
                "Cloudflare is still checking this browser session. Run "
                "`login --source cults3d`, finish the check in the window, and keep it open."
            )
        if "oh dear" in page.title().lower():
            raise SourceError(f"cults3d: page not found ({page.url})")

    def _open(self, url: str):
        page = self._page_for()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        except Exception as exc:
            raise SourceError(f"cults3d could not load {url}: {exc}") from exc
        self._settle(page)
        page.wait_for_timeout(600)
        return page

    def whoami(self) -> dict[str, Any] | None:
        page = self._open(config.CULTS_LOGIN_URL)
        state = page.evaluate(_READ_LOGIN)
        if not state.get("loggedIn"):
            return None
        handle = state.get("handle") or "me"
        return {"id": handle, "handle": handle, "publicUsername": handle}

    def licenses(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        return [dict(entry) for entry in LICENSES]

    def resolve_license_ids(self, values: Iterable[str]) -> list[str]:
        known = {entry["abbreviation"].lower(): entry["abbreviation"] for entry in LICENSES}
        known.update({entry["id"].lower(): entry["abbreviation"] for entry in LICENSES})
        resolved: list[str] = []
        for value in values:
            key = " ".join(str(value).split()).lower()
            match = known.get(key)
            if not match:
                options = ", ".join(entry["abbreviation"] for entry in LICENSES)
                raise SourceError(f"Unknown Cults3D licence {value!r}. Known: {options}")
            resolved.append(match)
        return resolved

    def categories(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        raise SourceError("Cults3D has no category list - browse a category link instead.")

    def resolve_category_id(self, value: str | None) -> str | None:
        return value or None

    def search_url(self, query: str) -> str:
        return f"{config.CULTS_ORIGIN}/en/search?q={quote(query)}"

    def _listing_urls(self, url: str) -> list[str]:
        page = self._open(url)
        hrefs = page.evaluate(_LISTING_LINKS) or []
        return list(dict.fromkeys(_clean_url(href) for href in hrefs))

    @staticmethod
    def _page_url(url: str, number: int) -> str:
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "page"]
        query.append(("page", str(number)))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))

    def browse(
        self,
        url: str,
        *,
        max_results: int = 60,
        page_limit: int = 10,
        log=None,
    ) -> tuple[list[dict[str, Any]], int | None]:
        start = url or self.search_url("")
        urls: list[str] = []
        pages = 0
        next_url: str | None = start
        seen: set[str] = set()

        while next_url and pages < page_limit and len(urls) < max_results:
            if next_url in seen:
                break
            seen.add(next_url)
            found = self._listing_urls(next_url)
            pages += 1
            added = 0
            for found_url in found:
                if found_url not in urls:
                    urls.append(found_url)
                    added += 1
            if log:
                log(f"  listing page {pages}: {len(found)} models ({added} new)")
            if not added:
                break
            next_url = self._page_url(start, pages + 1)

        wanted = urls[:max_results]
        models: list[dict[str, Any]] = []
        for index, model_url in enumerate(wanted, 1):
            try:
                record = self.detail(model_url)
            except Exception as exc:
                if log:
                    log(f"  ! skipped {model_url}: {exc}")
                continue
            models.append(record)
            if log:
                log(
                    f"  [{index}/{len(wanted)}] {record['name']} "
                    f"({record.get('license_abbr') or 'license ?'})"
                )
            time.sleep(config.CULTS_PAGE_DELAY)
        return models, len(urls)

    def images(self, model_id: str) -> list[str]:
        key = str(model_id)
        if key not in self._gallery:
            self.detail(key)
        return list(self._gallery.get(key, []))

    def _model_url(self, model_id: str) -> str:
        text = str(model_id)
        if text.startswith("http"):
            return text
        from .. import db

        conn = db.connect()
        try:
            row = conn.execute(
                "SELECT url FROM models WHERE source = ? AND id = ?", (self.name, text)
            ).fetchone()
        finally:
            conn.close()
        if row and row["url"]:
            return row["url"]
        raise SourceError(f"No stored page for Cults3D model {text}; fetch it again first.")

    def detail(self, model_id: str) -> dict[str, Any]:
        url = self._model_url(model_id)
        page = self._open(url)
        data = page.evaluate(_READ_MODEL) or {}
        record = self._normalise(data, url)
        self._gallery[record["id"]] = list(record.pop("_gallery", []))
        if self.cookies:
            try:
                jar = {
                    c["name"]: c["value"]
                    for c in self._context.cookies()
                    if "cults3d" in c.get("domain", "")
                }
                if jar.get("_session_id"):
                    self.cookies = jar
            except Exception:
                pass
        return record

    def search(
        self,
        query: str = "",
        *,
        max_results: int = 100,
        **_: Any,
    ) -> tuple[list[dict[str, Any]], int | None]:
        models, total = self.browse(
            self.search_url(query), max_results=max_results, page_limit=1
        )
        return models, total

    def author_models(self, *args: Any, **kwargs: Any):
        raise SourceError("Cults3D author scans are not supported yet - browse a listing URL.")

    def resolve_user(self, ref: str) -> dict[str, Any]:
        raise SourceError("Cults3D author scans are not supported yet - browse a listing URL.")

    def _normalise(self, data: dict[str, Any], url: str) -> dict[str, Any]:
        rows: dict[str, str] = data.get("rows") or {}
        body: str = data.get("body") or ""
        title = (data.get("title") or "").strip()

        design_number = re.sub(r"\D", "", rows.get("design number", "") or "")
        slug = urlsplit(url).path.rstrip("/").split("/")[-1]
        model_id = design_number or slug

        author_href = data.get("authorHref") or ""
        handle = author_href.rstrip("/").split("/")[-1] if author_href else None

        license_raw = (rows.get("license") or "").split("\n")[0].strip()
        license_href = data.get("licenseHref") or ""
        license_id = license_href.split("#")[-1] if "#" in license_href else None

        published = data.get("published")
        if not published:
            published = rows.get("publication date")

        price_match = _PRICE_RE.search(body)
        price = float(price_match.group(1).replace(",", ".")) if price_match else None
        if price is not None and price <= 0:
            price = None

        gallery = [
            item
            for item in data.get("gallery") or []
            if re.search(r"\.(jpe?g|png|webp|gif)$", item, re.IGNORECASE)
        ]
        image = (data.get("image") or "").split("?")[0]
        if image and re.search(r"\.(jpe?g|png|webp|gif)$", image, re.IGNORECASE) and image not in gallery:
            gallery.insert(0, image)

        return {
            "source": self.name,
            "id": model_id,
            "url": _clean_url(url),
            "name": title,
            "slug": slug,
            "author_id": handle,
            "author_handle": handle,
            "author_name": handle,
            "license_id": license_id,
            "license_abbr": _license_abbr(license_raw),
            "license_name": license_raw or None,
            "premium": 1 if price else 0,
            "price": price,
            "rating_avg": None,
            "rating_count": None,
            "likes": _count(body, "likes"),
            "downloads": _count(body, "downloads"),
            "makes": _count(body, "makes"),
            "comments": _count(body, "comments"),
            "views": _count(body, "views"),
            "nsfw": 0,
            "date_published": published,
            "category_id": None,
            "category_path": None,
            "image_url": gallery[0] if gallery else None,
            "summary": (data.get("description") or "").strip() or None,
            "tags": [tag for tag in data.get("tags") or [] if tag],
            "materials": None,
            "printer": None,
            "print_duration": None,
            "weight": None,
            "files_count": None,
            "search_query": None,
            "raw": data,
            "_gallery": gallery,
        }
