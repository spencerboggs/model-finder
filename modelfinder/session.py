"""Session storage: read and write the browser cookies that authenticate requests."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config

AUTH_COOKIES = ("auth.access_token", "sessionid")
CSRF_COOKIE = "csrftoken"


def has_auth_cookies(cookies: dict[str, str]) -> bool:
    return any(cookies.get(name) for name in AUTH_COOKIES)


def token_expiry(cookies: dict[str, str]) -> datetime | None:
    raw = cookies.get("auth.access_token_exp")
    if not raw:
        return None
    try:
        return datetime.fromtimestamp(float(raw), timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def describe_expiry(cookies: dict[str, str]) -> str:
    expires = token_expiry(cookies)
    if expires is None:
        return "unknown"
    remaining = expires - datetime.now(timezone.utc)
    if remaining.total_seconds() <= 0:
        return f"EXPIRED {expires.isoformat(timespec='minutes')} - run `login` to refresh"
    hours = remaining.total_seconds() / 3600
    if hours < 1:
        return f"in {int(remaining.total_seconds() // 60)} minutes"
    if hours < 48:
        return f"in {hours:.1f} hours"
    return f"in {hours / 24:.0f} days"


@dataclass
class Session:
    cookies: dict[str, str]
    saved_at: str | None = None
    path: Path | None = None
    verified: bool = False

    @property
    def authenticated(self) -> bool:
        return has_auth_cookies(self.cookies)


def _extract(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}

    if isinstance(data.get("cookie_header"), str):
        return _parse_cookie_header(data["cookie_header"])

    cookies = data.get("cookies", data)
    if isinstance(cookies, dict):
        return {str(k): str(v) for k, v in cookies.items() if v is not None}

    if isinstance(cookies, list):
        return {
            str(c["name"]): str(c["value"])
            for c in cookies
            if isinstance(c, dict) and c.get("name") and c.get("value") is not None
        }
    return {}


def _parse_cookie_header(header: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in header.split(";"):
        name, _, value = part.strip().partition("=")
        if name:
            out[name] = value
    return out


def save(
    cookies: dict[str, str],
    path: Path | None = None,
    *,
    source: str | None = None,
    verified: bool | None = None,
) -> Path:
    path = Path(path or (config.session_path(source) if source else config.SESSION_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cookies": cookies,
    }
    if verified is not None:
        payload["verified"] = bool(verified)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load(path: Path | None = None, *, source: str | None = None) -> Session:
    path = Path(path or (config.session_path(source) if source else config.SESSION_PATH))
    if not path.exists():
        return Session(cookies={}, path=path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read session file {path}: {exc}") from exc
    return Session(
        cookies=_extract(data),
        saved_at=data.get("saved_at"),
        path=path,
        verified=bool(data.get("verified")),
    )


def parse_cookie_text(text: str) -> dict[str, str]:
    text = (text or "").strip()
    match = re.search(r"(?i)\bcookie:\s*([^'\"]+)", text)
    if match:
        text = match.group(1)
    return _parse_cookie_header(text)


def from_cookie_file(path: str | Path) -> dict[str, str]:
    text = Path(path).read_text(encoding="utf-8").strip()
    cookies = parse_cookie_text(text)
    if not has_auth_cookies(cookies):
        raise SystemExit(
            f"No login cookie ('auth.access_token') found in {path} - "
            "paste the full Cookie header from a logged-in request."
        )
    return cookies
