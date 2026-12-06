"""Build the Windows executable and put it in the Start Menu."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "ModelFinder"
DIST = ROOT / "dist" / NAME
INSTALL = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / NAME
START_MENU = (
    Path(os.environ.get("APPDATA") or Path.home())
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
)
SHORTCUT = START_MENU / "Model Finder.lnk"

_SHORTCUT_SCRIPT = """\
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut('{shortcut}')
$link.TargetPath = '{target}'
$link.WorkingDirectory = '{folder}'
$link.IconLocation = '{target},0'
$link.Description = 'Model Finder - 3D model library'
$link.Save()
"""


def _pyinstaller_args() -> list[str]:
    web = ROOT / "modelfinder" / "web"
    return [
        str(ROOT / "modelfinder_exe.py"),
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        NAME,
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build" / "pyinstaller"),
        "--specpath",
        str(ROOT / "build"),
        "--collect-all",
        "playwright",
        "--collect-submodules",
        "modelfinder",
        "--add-data",
        f"{web}{os.pathsep}modelfinder/web",
        "--add-data",
        f"{ROOT / 'authors.txt'}{os.pathsep}.",
        "--add-data",
        f"{ROOT / 'filters.json'}{os.pathsep}.",
    ]


def build() -> None:
    try:
        import PyInstaller
    except ImportError:
        print("Installing PyInstaller…")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "pyinstaller"], check=True
        )
    from PyInstaller.__main__ import run

    run(_pyinstaller_args())


def install() -> Path:
    exe = INSTALL / f"{NAME}.exe"
    if not (DIST / f"{NAME}.exe").exists():
        raise SystemExit(f"No build at {DIST} - the build step did not produce it.")
    INSTALL.mkdir(parents=True, exist_ok=True)
    shutil.copytree(DIST, INSTALL, dirs_exist_ok=True)
    return exe


def create_shortcut(exe: Path) -> Path:
    if os.name != "nt":
        raise SystemExit("A Start Menu shortcut only makes sense on Windows.")
    START_MENU.mkdir(parents=True, exist_ok=True)
    script = ROOT / "build" / "shortcut.ps1"
    script.parent.mkdir(parents=True, exist_ok=True)
    quote = lambda value: str(value).replace("'", "''")
    script.write_text(
        _SHORTCUT_SCRIPT.format(
            shortcut=quote(SHORTCUT),
            target=quote(exe),
            folder=quote(INSTALL),
        ),
        encoding="utf-8",
    )
    subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ],
        check=True,
    )
    return SHORTCUT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build and install the Model Finder .exe.")
    parser.add_argument("--build-only", action="store_true", help="Only build dist/ModelFinder/.")
    parser.add_argument("--no-shortcut", action="store_true", help="Do not add the Start Menu entry.")
    args = parser.parse_args(argv)

    build()
    exe = DIST / f"{NAME}.exe"
    if args.build_only:
        print(f"Built {exe}")
        return 0

    exe = install()
    print(f"Installed to {exe}")
    if not args.no_shortcut:
        print(f"Start Menu: {create_shortcut(exe)}")

    database = INSTALL / "data" / "models.db"
    if not database.exists() and (ROOT / "data" / "models.db").exists():
        print()
        print("This copy starts with an empty library. To use the one already here:")
        print(f"  copy {ROOT / 'data'} and {ROOT / 'auth'} into {INSTALL}")
    print()
    print("Open 'Model Finder' from the Start Menu; close its window to stop it.")
    print(f"Output of a Start Menu launch goes to {INSTALL / 'model-finder.log'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
