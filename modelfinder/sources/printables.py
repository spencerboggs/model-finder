"""Printables.com source: GraphQL documents and response normalisation."""

from __future__ import annotations

from typing import Any, Iterable

from .. import config
from ..graphql import AuthRequired, GraphQLClient
from ..session import Session

__all__ = ["PrintablesSource", "ORDERINGS", "PRICE_FILTERS"]

ORDERINGS = ("best_match", "popular", "latest", "rating", "makes_count")
PRICE_FILTERS = {"all": None, "free": "free", "paid": "paid"}

_MODEL_FIELDS = """
  id
  name
  slug
  datePublished
  ratingAvg
  ratingCount
  likesCount
  downloadCount
  makesCount
  commentCount
  displayCount
  premium
  price
  nsfw
  user { id handle publicUsername }
  image { filePath }
  license { id name abbreviation }
  category { id name path { id name } }
  tags { name }
"""

SEARCH = f"""
query SearchModels(
  $query: String!, $limit: Int, $offset: Int, $ordering: SearchChoicesEnum,
  $categoryId: ID, $paid: PaidEnum, $licenses: [ID],
  $publishedDateLimitDays: Int, $hasMake: Boolean
) {{
  result: searchPrints2(
    query: $query, printType: print, limit: $limit, offset: $offset, ordering: $ordering,
    categoryId: $categoryId, paid: $paid, licenses: $licenses,
    publishedDateLimitDays: $publishedDateLimitDays, hasMake: $hasMake
  ) {{
    totalCount
    items {{ {_MODEL_FIELDS} }}
  }}
}}
"""

MODEL = f"""
query ModelDetail($id: ID!) {{
  model: print(id: $id) {{
    {_MODEL_FIELDS}
    summary
    description
    authorship
    firstPublish
    mmu
    printDuration
    weight
    filesCount
    tags {{ name }}
    materials {{ name }}
    printer {{ name }}
    images {{ filePath }}
  }}
}}
"""

LICENSES = """
query ListLicenses {
  licenses { id name abbreviation }
}
"""

CATEGORIES = """
query ListCategories {
  categories { id name path { id name } }
}
"""

ME = """
query Me {
  me { id handle publicUsername }
}
"""

IMAGES = """
query ModelImages($id: ID!) {
  model: print(id: $id) {
    id
    images { filePath }
  }
}
"""

AUTHOR_MODELS = f"""
query AuthorModels($userId: ID!, $limit: Int, $cursor: String, $ordering: String) {{
  result: userModels(userId: $userId, limit: $limit, cursor: $cursor, ordering: $ordering) {{
    cursor
    items {{ {_MODEL_FIELDS} }}
  }}
}}
"""

class AuthorWalk(list):

    def __init__(
        self,
        items: Iterable[dict[str, Any]] = (),
        *,
        cursor: str | None = None,
        exhausted: bool = True,
        pages: int = 0,
    ) -> None:
        super().__init__(items)
        self.cursor = cursor
        self.exhausted = exhausted
        self.pages = pages


AUTHOR_ORDERINGS = {
    "newest": "-date_published",
    "oldest": "date_published",
    "popular": "-download_count",
    "likes": "-likes_count",
    "makes": "-makes_count",
    "rating": "-rating_avg",
}


def _media_url(file_path: str | None) -> str | None:
    if not file_path:
        return None
    if file_path.startswith(("http://", "https://")):
        return file_path
    return config.MEDIA_BASE + file_path.lstrip("/")


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class PrintablesSource:
    name = "printables"
    label = "Printables.com"

    def __init__(self, cookies: dict[str, str] | None = None):
        self.client = GraphQLClient(cookies)
        self._license_cache: list[dict[str, Any]] | None = None

    @classmethod
    def from_session(cls, sess: Session) -> "PrintablesSource":
        return cls(sess.cookies)

    @property
    def authenticated(self) -> bool:
        return self.client.authenticated

    def close(self) -> None:
        self.client.close()

    def whoami(self) -> dict[str, Any] | None:
        try:
            data = self.client.execute(ME, operation_name="Me")
        except AuthRequired:
            return None
        return data.get("me")

    def licenses(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        if self._license_cache is None or refresh:
            data = self.client.execute(LICENSES, operation_name="ListLicenses")
            self._license_cache = data.get("licenses") or []
        return self._license_cache

    def categories(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        data = self.client.execute(CATEGORIES, operation_name="ListCategories")
        return data.get("categories") or []

    def resolve_license_ids(self, values: Iterable[str]) -> list[str]:
        wanted = [v.strip() for v in values if v and v.strip()]
        if not wanted:
            return []
        known = self.licenses()
        by_abbr = {(l.get("abbreviation") or "").lower(): str(l["id"]) for l in known}
        by_id = {str(l["id"]): str(l["id"]) for l in known}
        by_name = {(l.get("name") or "").lower(): str(l["id"]) for l in known}
        resolved: list[str] = []
        for value in wanted:
            key = value.lower()
            match = by_id.get(value) or by_abbr.get(key) or by_name.get(key)
            if not match:
                options = ", ".join(sorted(l.get("abbreviation") or str(l["id"]) for l in known))
                raise SystemExit(f"Unknown license {value!r}. Known licenses: {options}")
            resolved.append(match)
        return resolved

    def resolve_category_id(self, value: str | None) -> str | None:
        if not value:
            return None
        if value.isdigit():
            return value
        key = value.lower()
        for category in self.categories():
            names = [category.get("name") or ""]
            names += [p.get("name") or "" for p in category.get("path") or []]
            if any(key == n.lower() for n in names):
                return str(category["id"])
        raise SystemExit(f"Unknown category {value!r}. Run `python -m modelfinder categories --grep <text>`.")

    def resolve_user(self, ref: str) -> dict[str, Any]:
        ref = (ref or "").strip()
        if not ref:
            raise SystemExit("Empty author reference.")
        ident = ref if (ref.startswith("@") or ref.isdigit()) else f"@{ref}"
        data = self.client.execute(
            'query Author($id: ID!) { user(id: $id) { id handle publicUsername } }',
            {"id": ident},
            operation_name="Author",
        )
        user = data.get("user")
        if not user:
            raise SystemExit(f"Author {ref!r} not found.")
        return user

    def author_models(
        self,
        user_id: str,
        *,
        ordering: str = "newest",
        page_size: int = 50,
        max_results: int = 500,
        on_page=None,
        known_ids: set[str] | None = None,
        stop_when_known: bool = False,
        start_cursor: str | None = None,
        should_stop=None,
        license_ids: list[str] | None = None,
    ) -> AuthorWalk:
        order = AUTHOR_ORDERINGS.get(ordering, ordering)
        page_size = max(1, min(page_size, config.API_PAGE_SIZE_MAX))
        collected: list[dict[str, Any]] = []
        cursor = start_cursor
        next_cursor: str | None = start_cursor
        pages = 0
        exhausted = False

        while len(collected) < max_results:
            data = self.client.execute(
                AUTHOR_MODELS,
                {
                    "userId": str(user_id),
                    "limit": max(1, min(page_size, max_results - len(collected))),
                    "cursor": cursor,
                    "ordering": order,
                },
                operation_name="AuthorModels",
            )
            result = data.get("result") or {}
            page = result.get("items") or []
            pages += 1
            next_cursor = result.get("cursor") or None
            if not page:
                exhausted = True
                break
            batch = [self._normalise(item) for item in page]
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
        page_size: int = 50,
        max_results: int = 100,
    ) -> tuple[list[dict[str, Any]], int | None]:
        if ordering not in ORDERINGS:
            raise SystemExit(f"Unknown ordering {ordering!r}. Choose from: {', '.join(ORDERINGS)}")
        if paid not in PRICE_FILTERS:
            raise SystemExit(f"Unknown price filter {paid!r}. Choose from: {', '.join(PRICE_FILTERS)}")

        page_size = max(1, min(page_size, config.API_PAGE_SIZE_MAX))
        collected: list[dict[str, Any]] = []
        total: int | None = None
        offset = 0

        while len(collected) < max_results and offset < config.API_RESULT_CAP:
            limit = min(page_size, max_results - len(collected))
            data = self.client.execute(
                SEARCH,
                {
                    "query": query,
                    "limit": limit,
                    "offset": offset,
                    "ordering": ordering,
                    "categoryId": category_id,
                    "paid": PRICE_FILTERS[paid],
                    "licenses": license_ids or None,
                    "publishedDateLimitDays": published_within_days,
                    "hasMake": has_makes,
                },
                operation_name="SearchModels",
            )
            result = data.get("result") or {}
            total = _to_int(result.get("totalCount"))
            page = result.get("items") or []
            if not page:
                break
            for item in page:
                item["search_query"] = query
            collected.extend(self._normalise(item) for item in page)
            offset += len(page)
            if total is not None and offset >= total:
                break

        return collected[:max_results], total

    def images(self, model_id: str) -> list[str]:
        data = self.client.execute(IMAGES, {"id": str(model_id)}, operation_name="ModelImages")
        model = data.get("model") or {}
        urls: list[str] = []
        for image in model.get("images") or []:
            url = _media_url(image.get("filePath"))
            if url and url not in urls:
                urls.append(url)
        return urls

    def detail(self, model_id: str) -> dict[str, Any]:
        data = self.client.execute(MODEL, {"id": str(model_id)}, operation_name="ModelDetail")
        model = data.get("model")
        if not model:
            raise SystemExit(f"Model {model_id} not found.")
        return self._normalise(model, detailed=True)

    def _normalise(self, item: dict[str, Any], *, detailed: bool = False) -> dict[str, Any]:
        model_id = str(item.get("id"))
        slug = item.get("slug") or ""
        user = item.get("user") or {}
        license_ = item.get("license") or {}
        category = item.get("category") or {}
        image = item.get("image") or {}
        image_path = image.get("filePath")
        if not image_path and item.get("images"):
            image_path = (item["images"][0] or {}).get("filePath")

        record: dict[str, Any] = {
            "source": self.name,
            "id": model_id,
            "url": config.MODEL_URL.format(model_id=model_id, slug=slug),
            "name": item.get("name"),
            "slug": slug,
            "author_id": user.get("id"),
            "author_handle": user.get("handle"),
            "author_name": user.get("publicUsername"),
            "license_id": license_.get("id"),
            "license_abbr": license_.get("abbreviation"),
            "license_name": license_.get("name"),
            "premium": 1 if item.get("premium") else 0,
            "price": _to_float(item.get("price")),
            "rating_avg": _to_float(item.get("ratingAvg")),
            "rating_count": _to_int(item.get("ratingCount")),
            "likes": _to_int(item.get("likesCount")),
            "downloads": _to_int(item.get("downloadCount")),
            "makes": _to_int(item.get("makesCount")),
            "comments": _to_int(item.get("commentCount")),
            "views": _to_int(item.get("displayCount")),
            "nsfw": 1 if item.get("nsfw") else 0,
            "date_published": item.get("datePublished"),
            "category_id": category.get("id"),
            "category_path": " / ".join(p.get("name", "") for p in category.get("path") or []),
            "image_url": _media_url(image_path),
            "search_query": item.get("search_query"),
            "tags": [t.get("name") for t in item.get("tags") or []],
            "raw": item,
        }

        if detailed:
            record.update(
                {
                    "summary": item.get("summary"),
                    "materials": [m.get("name") for m in item.get("materials") or []],
                    "printer": (item.get("printer") or {}).get("name"),
                    "print_duration": item.get("printDuration"),
                    "weight": item.get("weight"),
                    "files_count": _to_int(item.get("filesCount")),
                }
            )
        return record
