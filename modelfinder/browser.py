"""Obtain an authenticated session by driving a real Chrome window."""

from __future__ import annotations

import time
from pathlib import Path

from . import config
from .session import has_auth_cookies

LOGIN_HINT = """
=====================================================================
 A Chrome window is opening on printables.com.

 1. Log in with your Printables account in that window.
 2. If Cloudflare shows a "Verify you are human" check, complete it.
 3. Stay logged in - the script is polling for the login cookies.
 4. Keep this terminal open until it reports success.

=====================================================================
"""

CHALLENGE_MARKERS = ("attention required", "just a moment", "cf-challenge", "verify you are human")


def _cookies_for(context, domain: str) -> dict[str, str]:
    jar: dict[str, str] = {}
    for cookie in context.cookies():
        host = (cookie.get("domain") or "").lstrip(".").lower()
        if domain in host and cookie.get("value") is not None:
            jar[cookie["name"]] = cookie["value"]
    return jar


def _printable_cookies(context) -> dict[str, str]:
    return _cookies_for(context, "printables.com")


def _is_challenge(page) -> bool:
    try:
        text = f"{page.title()} {page.content()[:3000]}".lower()
    except Exception:
        return False
    return any(marker in text for marker in CHALLENGE_MARKERS)


class ChromeLaunchError(RuntimeError):
    pass


def _launch(playwright, profile_dir: Path, *, headless: bool):
    options = dict(
        user_data_dir=str(profile_dir),
        headless=headless,
        args=["--disable-blink-features=AutomationControlled", "--no-default-browser-check"],
        ignore_default_args=["--enable-automation"],
        viewport={"width": 1280, "height": 900},
    )
    profile_dir.mkdir(parents=True, exist_ok=True)
    try:
        return playwright.chromium.launch_persistent_context(channel="chrome", **options)
    except Exception as chrome_error:
        try:
            return playwright.chromium.launch_persistent_context(**options)
        except Exception as bundled_error:
            raise ChromeLaunchError(f"{chrome_error}") from bundled_error


def _launch_failure(exc: Exception, profile: Path) -> SystemExit:
    text = str(exc)
    lock_markers = (
        "exitcode=21",
        "singletonlock",
        "already in use",
        "is in use",
        "processsingleton",
        "target page, context or browser has been closed",
    )
    if any(marker in text.lower() for marker in lock_markers):
        return SystemExit(
            f"Chrome could not open the profile at {profile}.\n"
            "That usually means a Chrome window from an earlier `login` run is still open\n"
            "and holding the profile lock. Close that window, then run:\n"
            "  python -m modelfinder login --from-profile\n"
            "(Re-running plain `login` also works once the window is closed.)"
        )
    return SystemExit(f"Could not start Chrome: {exc}")


def read_profile_cookies(
    profile_dir: Path | None = None, *, cookie_domain: str = "printables.com"
) -> dict[str, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit("Playwright is not installed: pip install playwright") from None

    profile = Path(profile_dir or (config.AUTH_DIR / "browser_profile"))
    if not profile.exists():
        raise SystemExit(
            f"No browser profile at {profile}.\n"
            "Run `login` first, or use `login --paste` with a Cookie header."
        )

    with sync_playwright() as playwright:
        try:
            context = _launch(playwright, profile, headless=True)
        except Exception as exc:
            raise _launch_failure(exc, profile) from exc
        try:
            return _cookies_for(context, cookie_domain)
        finally:
            context.close()


def capture_session(
    timeout: int = 900,
    *,
    headless: bool = False,
    profile_dir: Path | None = None,
    verify=None,
    origin: str | None = None,
    cookie_domain: str = "printables.com",
    site_label: str | None = None,
    ready=None,
) -> dict[str, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is not installed.\n"
            "  .venv/Scripts/python.exe -m pip install playwright\n"
            "Then rerun `login`, or use --cookie-file to import a Cookie header."
        ) from None

    origin = origin or config.WEB_ORIGIN
    site = site_label or origin
    print(
        LOGIN_HINT.replace("printables.com", site)
        if site != config.WEB_ORIGIN
        else LOGIN_HINT,
        flush=True,
    )
    profile = Path(profile_dir or (config.AUTH_DIR / "browser_profile"))

    with sync_playwright() as playwright:
        try:
            context = _launch(playwright, profile, headless=headless)
        except Exception as exc:
            raise _launch_failure(exc, profile) from exc

        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(origin, wait_until="domcontentloaded", timeout=60_000)

            if _is_challenge(page):
                print(
                    "Cloudflare is showing a verification page - complete it in the window.\n"
                    "The script will keep waiting.\n",
                    flush=True,
                )

            deadline = time.time() + max(30, timeout)
            last_note = time.time()
            stale_noted = False
            try:
                while time.time() < deadline:
                    page.wait_for_timeout(1000)
                    jar = _cookies_for(context, cookie_domain)
                    logged_in = ready(jar, page) if ready is not None else has_auth_cookies(jar)
                    if logged_in:
                        if verify is not None:
                            try:
                                usable = verify(jar)
                            except Exception as exc:
                                usable = False
                                print(f"  verification error: {exc}", flush=True)
                            if not usable:
                                if not stale_noted:
                                    print(
                                        "Login cookies found, but the API rejects them - most\n"
                                        "likely an expired access token. Waiting for the site to\n"
                                        "refresh it (it does this automatically on page load).",
                                        flush=True,
                                    )
                                    stale_noted = True
                                continue
                        else:
                            page.wait_for_timeout(1500)
                            jar = _cookies_for(context, cookie_domain)
                        names = ", ".join(sorted(jar))
                        print(f"Session captured ({len(jar)} cookies: {names}).", flush=True)
                        return jar
                    if time.time() - last_note > 20:
                        print("  ... still waiting for you to log in", flush=True)
                        last_note = time.time()
            except KeyboardInterrupt:
                jar = _cookies_for(context, cookie_domain)
                if ready(jar, page) if ready is not None else has_auth_cookies(jar):
                    print("\nInterrupted, but a session was captured - keeping it.", flush=True)
                    return jar
                raise

            raise SystemExit(
                f"Timed out after {timeout}s without a usable login session. "
                "Make sure the login completed in the Chrome window (not the "
                "Cloudflare check page), then rerun `login` - the browser profile "
                "is kept, so you stay logged in there."
            )
        finally:
            context.close()
