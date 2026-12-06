"""A small GraphQL-over-HTTP client that behaves like the logged-in web app."""

from __future__ import annotations

import random
import time
from typing import Any

import httpx

from . import config
from .session import has_auth_cookies


class SourceError(RuntimeError):
    pass


class AuthRequired(SourceError):
    pass


class BlockedByCloudflare(SourceError):
    pass


class GraphQLError(SourceError):

    def __init__(self, messages: list[str]):
        self.messages = messages
        super().__init__("; ".join(messages) or "GraphQL error")


class GraphQLClient:

    def __init__(
        self,
        cookies: dict[str, str] | None = None,
        *,
        timeout: float = 30.0,
        retries: int = 3,
        min_interval: float = config.REQUEST_MIN_INTERVAL,
    ):
        self.cookies = dict(cookies or {})
        self.retries = max(1, retries)
        self.min_interval = max(0.0, min_interval)
        self._last_request = 0.0
        self._client = httpx.Client(
            base_url=config.GRAPHQL_URL,
            timeout=timeout,
            follow_redirects=True,
            cookies=self.cookies,
            headers=self._headers(),
        )

    def _headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": config.USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/json",
            "Origin": config.WEB_ORIGIN,
            "Referer": config.WEB_ORIGIN + "/",
        }
        csrf = self.cookies.get("csrftoken")
        if csrf:
            headers["X-CSRFToken"] = csrf
        return headers

    @property
    def authenticated(self) -> bool:
        return has_auth_cookies(self.cookies)

    def execute(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        operation_name: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"query": query, "variables": variables or {}}
        if operation_name:
            payload["operationName"] = operation_name

        last_error: Exception | None = None
        for attempt in range(self.retries):
            self._pace()
            try:
                response = self._client.post("", json=payload)
            except httpx.HTTPError as exc:
                last_error = exc
            else:
                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = SourceError(f"HTTP {response.status_code}")
                elif response.status_code == 401 or "user_is_not_authenticated" in response.text[:400]:
                    raise AuthRequired(
                        response.text.strip()[:200] or "This request needs a logged-in session."
                    )
                elif response.status_code == 403 and "cloudflare" in response.text[:2000].lower():
                    raise BlockedByCloudflare(
                        "Cloudflare blocked the request. Send a realistic browser "
                        "User-Agent and reuse cookies from a session you created in the browser."
                    )
                elif response.status_code >= 400 and "application/json" not in response.headers.get(
                    "content-type", ""
                ):
                    raise SourceError(f"HTTP {response.status_code}: {response.text[:300]}")
                else:
                    return self._parse(response)

            if attempt < self.retries - 1:
                time.sleep(min(8.0, 1.5 * (2**attempt)) + random.random())

        raise SourceError(f"Request failed after {self.retries} attempts: {last_error}")

    def _pace(self) -> None:
        if self.min_interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request
        wait = self.min_interval - elapsed
        if wait > 0:
            time.sleep(wait + random.uniform(0, config.REQUEST_JITTER))
        self._last_request = time.monotonic()

    def _parse(self, response: httpx.Response) -> dict[str, Any]:
        try:
            body = response.json()
        except ValueError as exc:
            raise SourceError(
                f"Expected JSON, got HTTP {response.status_code}: {response.text[:300]}"
            ) from exc

        if isinstance(body.get("errors"), list) and body["errors"]:
            messages = []
            for error in body["errors"]:
                message = str(error.get("message", error))
                messages.append(message)
            joined = " ".join(messages).lower()
            if "token_is_expired" in joined or "token has expired" in joined:
                raise AuthRequired(
                    "Your Printables session expired - run `login` again to refresh it."
                )
            if (
                "user_is_not_authenticated" in joined
                or "authentication" in joined
                or "not logged" in joined
                or "login" in joined
            ):
                raise AuthRequired("; ".join(messages))
            raise GraphQLError(messages)

        data = body.get("data")
        if not isinstance(data, dict):
            raise SourceError(f"Unexpected response shape: {str(body)[:300]}")
        if response.status_code >= 400:
            raise SourceError(f"HTTP {response.status_code}: {str(body)[:300]}")
        return data

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> GraphQLClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
