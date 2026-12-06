"""Turn a pasted model link into (source, id)."""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

DOMAINS = {
    "printables.com": "printables",
    "cults3d.com": "cults3d",
    "sketchfab.com": "sketchfab",
}

_PRINTABLES_MODEL = re.compile(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?model/(\d+)(?:[-/]|$)", re.IGNORECASE)
_CULTS_MODEL = re.compile(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?3d-model/[^/]+/[^/]+", re.IGNORECASE)
_SKETCHFAB_MODEL = re.compile(r"/(?:3d-models|models)/[^/]*?([0-9a-f]{32})(?:[-/?#]|$)", re.IGNORECASE)


class LinkError(ValueError):
    pass


def clean(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def detect(text: str) -> tuple[str, str]:
    raw = (text or "").strip().strip("<>")
    if not raw:
        raise LinkError("empty link")
    if not raw.startswith(("http://", "https://")):
        if "://" in raw:
            raise LinkError(f"{raw!r} is not a web link")
        raw = "https://" + raw.lstrip("/")

    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    source = None
    for domain, name in DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            source = name
            break
    if not source:
        raise LinkError(
            "that link is not from Printables, Cults3D or Sketchfab - "
            "paste the page of a single model"
        )

    if source == "printables":
        match = _PRINTABLES_MODEL.search(parts.path)
        if not match:
            raise LinkError(
                "that Printables link is not a model page "
                "(expected printables.com/model/<number>-<name>)"
            )
        return source, match.group(1)

    if source == "cults3d":
        if not _CULTS_MODEL.search(parts.path):
            raise LinkError(
                "that Cults3D link is not a model page "
                "(expected cults3d.com/en/3d-model/<category>/<name>)"
            )
        return source, clean(raw)

    match = _SKETCHFAB_MODEL.search(parts.path)
    if not match:
        raise LinkError(
            "that Sketchfab link is not a model page "
            "(expected sketchfab.com/3d-models/<name>-<id>)"
        )
    return source, match.group(1).lower()
