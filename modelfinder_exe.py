"""Entry point of the Windows executable (built by PyInstaller)."""

from __future__ import annotations

import os
import sys


def _attach_console() -> bool:
    if os.name != "nt" or sys.stdout is not None:
        return False
    try:
        import ctypes

        if not ctypes.windll.kernel32.AttachConsole(-1):
            return False
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
    except (OSError, AttributeError, ValueError):
        return False
    return True


def _log_to_file() -> None:

    def reopen(fd: int) -> object | None:
        try:
            os.fstat(fd)
            return open(fd, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False)
        except (OSError, ValueError):
            return None

    out = reopen(1)
    err = reopen(2)
    if out or err:
        sys.stdout = out or err
        sys.stderr = err or out
        return

    path = os.path.join(os.path.dirname(sys.executable), "model-finder.log")
    try:
        handle = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return
    sys.stdout = sys.stderr = handle


def main() -> int:
    frozen = bool(getattr(sys, "frozen", False))
    if frozen and not _attach_console():
        _log_to_file()
    if frozen and len(sys.argv) == 1:
        sys.argv.append("app")

    from modelfinder.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
