"""Source registry: one module per site."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .. import config
from ..session import Session
from .cults3d import Cults3dSource
from .printables import PrintablesSource
from .sketchfab import SketchfabSource


class Source(Protocol):
    name: str
    label: str

    def whoami(self): ...
    def search(self, query: str, **kwargs): ...
    def detail(self, model_id: str): ...


@dataclass(frozen=True)
class SourceSpec:

    name: str
    label: str
    origin: str
    login_url: str
    media_hosts: tuple[str, ...]
    cookie_domain: str
    auth_cookies: tuple[str, ...]
    auth_needs_verified: bool = False


SPECS: dict[str, SourceSpec] = {
    "printables": SourceSpec(
        name="printables",
        label="Printables",
        origin=config.WEB_ORIGIN,
        login_url=config.WEB_ORIGIN,
        media_hosts=("media.printables.com",),
        cookie_domain="printables.com",
        auth_cookies=("auth.access_token", "sessionid"),
    ),
    "cults3d": SourceSpec(
        name="cults3d",
        label="Cults3D",
        origin=config.CULTS_ORIGIN,
        login_url=config.CULTS_LOGIN_URL,
        media_hosts=config.CULTS_MEDIA_HOSTS,
        cookie_domain="cults3d.com",
        auth_cookies=("_session_id",),
        auth_needs_verified=True,
    ),
    "sketchfab": SourceSpec(
        name="sketchfab",
        label="Sketchfab",
        origin=config.SKETCHFAB_ORIGIN,
        login_url=config.SKETCHFAB_TOKEN_URL,
        media_hosts=config.SKETCHFAB_MEDIA_HOSTS,
        cookie_domain="sketchfab.com",
        auth_cookies=("token",),
    ),
}

SOURCES: dict[str, type] = {
    PrintablesSource.name: PrintablesSource,
    Cults3dSource.name: Cults3dSource,
    SketchfabSource.name: SketchfabSource,
}


def spec_of(name: str) -> SourceSpec:
    try:
        return SPECS[name]
    except KeyError:
        raise SystemExit(f"Unknown source {name!r}. Available: {', '.join(SPECS)}") from None


def label_of(name: str) -> str:
    spec = SPECS.get(name)
    return spec.label if spec else name


def media_hosts() -> tuple[str, ...]:
    return tuple(host for spec in SPECS.values() for host in spec.media_hosts)


def is_authenticated(name: str, sess: Session) -> bool:
    spec = SPECS.get(name)
    if not spec:
        return sess.authenticated
    if not any(sess.cookies.get(cookie) for cookie in spec.auth_cookies):
        return False
    return sess.verified if spec.auth_needs_verified else True


def open_source(name: str, sess: Session):
    try:
        factory = SOURCES[name]
    except KeyError:
        raise SystemExit(f"Unknown source {name!r}. Available: {', '.join(SOURCES)}") from None
    return factory(sess.cookies)
