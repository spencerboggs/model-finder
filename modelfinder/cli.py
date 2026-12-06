"""Command line interface."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from . import config, db, library, thumbs
from .graphql import AuthRequired, BlockedByCloudflare, GraphQLError, SourceError
from .session import (
    Session,
    describe_expiry,
    from_cookie_file,
    has_auth_cookies,
    load as load_session,
    parse_cookie_text,
    save as save_session,
)
from .sources import SOURCES, is_authenticated, open_source, spec_of

SOURCE_CHOICES = tuple(SOURCES)


def _print_table(rows: Sequence[Any], columns: Sequence[tuple[str, str]], widths: dict[str, int] | None = None):
    widths = widths or {}
    cells = []
    for row in rows:
        line = []
        for key, _header in columns:
            value = row[key] if not isinstance(row, dict) else row.get(key)
            text = "" if value is None else str(value)
            limit = widths.get(key)
            if limit and len(text) > limit:
                text = text[: max(0, limit - 1)] + "\u2026"
            line.append(text)
        cells.append(line)

    header = [h for _, h in columns]
    sizes = [max(len(header[i]), *(len(line[i]) for line in cells)) if cells else len(header[i]) for i in range(len(header))]
    print("  ".join(header[i].ljust(sizes[i]) for i in range(len(header))))
    print("  ".join("-" * sizes[i] for i in range(len(header))))
    for line in cells:
        print("  ".join(line[i].ljust(sizes[i]) for i in range(len(header))))


def _emit_json(payload: Any) -> None:
    json.dump(payload, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")


def _session(source: str | None = None) -> Session:
    return load_session(source=source)


def _session_note(sess: Session) -> None:
    if sess.authenticated:
        when = f" (captured {sess.saved_at})" if sess.saved_at else ""
        print(f"Using saved session with cookies: {', '.join(sorted(sess.cookies))}{when}")
    else:
        print(
            "No saved session - running anonymously. Public models are visible, but\n"
            "club/premium-only results may be hidden. Run `login` to authenticate.",
            file=sys.stderr,
        )


def cmd_login(args: argparse.Namespace) -> int:
    spec = spec_of(args.source)
    profile = Path(args.profile) if args.profile else config.browser_profile(args.source)

    if args.source == "sketchfab":
        from .sources.sketchfab import parse_token

        text = ""
        if args.paste:
            print(
                "Paste the Sketchfab API token (sketchfab.com/settings/password):\n",
                flush=True,
            )
            text = sys.stdin.read()
        elif args.cookie_file:
            text = Path(args.cookie_file).read_text(encoding="utf-8")
        token = parse_token(text) if text else None
        if not token:
            print(
                "Sketchfab is authenticated with a personal API token, not browser\n"
                "cookies. Open https://sketchfab.com/settings/password, copy the token\n"
                "from the API section, then run:\n"
                "  python -m modelfinder --source sketchfab login --paste\n"
                "(Public models can be searched without a token.)",
                file=sys.stderr,
            )
            return 1
        cookies = {"token": token}
        print(f"Using an API token ({len(token)} characters).")
    elif args.paste:
        print(
            "Paste the Cookie: header (or a whole 'Copy as cURL' command), then press\n"
            "Ctrl+Z and Enter on Windows (Ctrl+D elsewhere) to finish:\n",
            flush=True,
        )
        cookies = parse_cookie_text(sys.stdin.read())
        if not is_authenticated(args.source, Session(cookies=cookies)):
            names = " or ".join(spec.auth_cookies)
            print(
                f"No login cookie ({names}) found in what you pasted. Copy the Cookie\n"
                f"header from a request to {spec.login_url} made while logged in.",
                file=sys.stderr,
            )
            return 1
        print(f"Imported {len(cookies)} cookies from stdin.")
    elif args.cookie_file:
        text = Path(args.cookie_file).read_text(encoding="utf-8")
        cookies = parse_cookie_text(text)
        if not is_authenticated(args.source, Session(cookies=cookies)):
            names = " or ".join(spec.auth_cookies)
            print(
                f"No login cookie ({names}) found in {args.cookie_file} - paste the full\n"
                "Cookie header from a logged-in request.",
                file=sys.stderr,
            )
            return 1
        print(f"Imported {len(cookies)} cookies from {args.cookie_file}.")
    elif args.from_profile:
        from .browser import read_profile_cookies

        cookies = read_profile_cookies(profile, cookie_domain=spec.cookie_domain)
        if not is_authenticated(args.source, Session(cookies=cookies)):
            hint = (
                "Run `login` again and sign in in the Chrome window it opens, or use\n"
                "the key button on that site's tab in the web app."
                if spec.auth_needs_verified
                else "Run `login` again, or use `login --paste`."
            )
            print(
                f"That browser profile has no {spec.label} login cookie - the login did\n"
                f"not complete there. {hint}",
                file=sys.stderr,
            )
            return 1
        print(f"Recovered {len(cookies)} cookies from the saved browser profile.")
    else:
        from .browser import capture_session

        def _verify(jar: dict[str, str]) -> bool:
            probe = open_source(args.source, Session(cookies=jar))
            try:
                return probe.whoami() is not None
            finally:
                probe.close()

        ready = None
        verify = _verify
        if args.source == "cults3d":
            from .sources.cults3d import _READ_LOGIN

            def ready(_jar, page) -> bool:
                try:
                    return bool(page.evaluate(_READ_LOGIN).get("loggedIn"))
                except Exception:
                    return False

            verify = None

        cookies = capture_session(
            timeout=args.timeout,
            profile_dir=profile,
            verify=verify,
            ready=ready,
            origin=spec.login_url,
            cookie_domain=spec.cookie_domain,
            site_label=spec.login_url,
        )

    if args.source == "cults3d":
        if args.paste or args.cookie_file or args.from_profile:
            source = open_source(args.source, Session(cookies=cookies))
            try:
                user = source.whoami()
            except (SourceError, SystemExit) as exc:
                print(f"Could not check the browser profile: {exc}", file=sys.stderr)
                return 1
            finally:
                source.close()
            if not user:
                print(
                    "The Cults3D Chrome profile is not logged in, so those cookies would\n"
                    "not help. Run `login --source cults3d` (without --paste or\n"
                    "--from-profile) and sign in in the window it opens.",
                    file=sys.stderr,
                )
                return 1

        path = save_session(cookies, source=args.source, verified=True)
        print(f"Saved to {path}")
        print("NOTE: this file authenticates as you - keep it out of git.")
        print("Logged in to Cults3D (the Chrome profile keeps the session).")
        return 0

    source = open_source(args.source, Session(cookies=cookies))
    try:
        user = source.whoami()
    except (SourceError, SystemExit) as exc:
        print(f"Verification failed: {exc}", file=sys.stderr)
        return 1
    finally:
        source.close()

    if not user:
        print(
            "The API still sees no logged-in user for these cookies, so nothing was saved.\n"
            "Make sure the window finished logging in (not the Cloudflare check page) and\n"
            "that the profile is the one written by this tool.",
            file=sys.stderr,
        )
        return 1

    path = save_session(cookies, source=args.source)
    print(f"Verified and saved to {path}")
    print("NOTE: this file authenticates as you - keep it out of git.")
    print(f"Logged in as @{user.get('handle')} ({user.get('publicUsername')}, id {user.get('id')}).")
    return 0


def cmd_whoami(args: argparse.Namespace) -> int:
    sess = load_session(source=args.source)
    source = open_source(args.source, sess)
    try:
        user = source.whoami()
    finally:
        source.close()

    payload = {
        "authenticated": bool(user),
        "session_file": str(sess.path),
        "user": user,
    }
    if args.json:
        _emit_json(payload)
    else:
        if user:
            print(f"Authenticated as @{user.get('handle')} ({user.get('publicUsername')}, id {user.get('id')})")
            print(f"Access token valid {describe_expiry(sess.cookies)}")
        else:
            print(f"Anonymous - no logged-in {spec_of(args.source).label} user is visible.")
    return 0


def cmd_licenses(args: argparse.Namespace) -> int:
    sess = _session(args.source)
    source = open_source(args.source, sess)
    try:
        licenses = source.licenses(refresh=True)
    finally:
        source.close()

    conn = db.connect(args.db)
    db.save_licenses(conn, args.source, licenses)

    if args.json:
        _emit_json(licenses)
        return 0
    _print_table(
        licenses,
        [("id", "ID"), ("abbreviation", "ABBR"), ("name", "NAME")],
        {"name": 70},
    )
    print(f"\n{len(licenses)} licenses stored. Filter with e.g. --license CC0,CC-BY")
    return 0


def cmd_categories(args: argparse.Namespace) -> int:
    sess = _session(args.source)
    source = open_source(args.source, sess)
    try:
        categories = source.categories()
    finally:
        source.close()

    conn = db.connect(args.db)
    db.save_categories(conn, args.source, categories)

    if args.grep:
        needle = args.grep.lower()
        categories = [
            c for c in categories
            if needle in (c.get("name") or "").lower()
            or any(needle in (p.get("name") or "").lower() for p in c.get("path") or [])
        ]

    if args.json:
        _emit_json(categories)
        return 0

    rows = [
        {
            "id": c.get("id"),
            "path": " / ".join(p.get("name", "") for p in c.get("path") or []),
        }
        for c in categories
    ]
    _print_table(rows, [("id", "ID"), ("path", "PATH")], {"path": 80})
    print(f"\n{len(rows)} categories. Filter with e.g. --category 48")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    sess = _session(args.source)
    if not sess.authenticated and not args.quiet:
        _session_note(sess)

    source = open_source(args.source, sess)
    run_id = None
    conn = db.connect(args.db)
    try:
        license_ids = source.resolve_license_ids(args.license or [])
        category_id = source.resolve_category_id(args.category)
        restricted = bool(args.restricted) and bool(
            getattr(source, "supports_restricted", False)
        )

        params = {
            "ordering": args.order,
            "licenses": license_ids,
            "category": category_id,
            "paid": args.paid,
            "restricted": restricted,
            "days": args.days,
            "has_makes": args.makes,
            "page_size": args.page_size,
            "max_results": args.max_results,
        }
        run_id = db.start_run(conn, args.source, args.query, params)

        models, total = source.search(
            args.query,
            ordering=args.order,
            license_ids=license_ids,
            category_id=category_id,
            paid=args.paid,
            published_within_days=args.days,
            has_makes=True if args.makes else None,
            page_size=args.page_size,
            max_results=args.max_results,
            **({"restricted": True} if restricted else {}),
        )

        enrich = getattr(source, "enrich", None)
        if callable(enrich) and models and not args.no_save:
            print(f"Reading the full record of {len(models)} model(s)…", flush=True)
            enrich(models)

        if args.max_price is not None:
            models = [m for m in models if (m.get("price") or 0) <= args.max_price]

        if not args.no_save:
            db.upsert_models(conn, models)
        db.finish_run(conn, run_id, total, len(models))
    finally:
        source.close()

    if args.json:
        _emit_json({"total_count": total, "saved": 0 if args.no_save else len(models), "models": models})
        return 0

    preview = models[: args.show]
    rows = [
        {
            "id": m["id"],
            "name": m["name"],
            "license": m["license_abbr"],
            "price": m["price"] if m["price"] else ("club" if m["premium"] else "free"),
            "dl": m["downloads"],
            "likes": m["likes"],
            "published": (m["date_published"] or "")[:10],
        }
        for m in preview
    ]
    if rows:
        _print_table(
            rows,
            [
                ("id", "ID"), ("name", "NAME"), ("license", "LICENSE"), ("price", "PRICE"),
                ("dl", "DL"), ("likes", "LIKES"), ("published", "PUBLISHED"),
            ],
            {"name": 46},
        )
    print(
        f"\n{total if total is not None else '?'} matches reported; "
        f"fetched {len(models)}; "
        + ("not saved (--no-save)" if args.no_save else "saved to database")
        + f" -> {config.DB_PATH}"
    )
    if total is not None and total > len(models):
        print(f"(API caps deep pagination near {config.API_RESULT_CAP}; raise --max-results to go deeper.)")
    return 0


def cmd_detail(args: argparse.Namespace) -> int:
    sess = _session(args.source)
    _session_note(sess)
    source = open_source(args.source, sess)
    try:
        model = source.detail(args.model_id)
    finally:
        source.close()

    conn = db.connect(args.db)
    db.upsert_models(conn, [model])

    if args.json:
        _emit_json(model)
        return 0

    print(f"{model['name']}  (id {model['id']})")
    print(model["url"])
    for key in (
        "author_name", "author_handle", "license_abbr", "license_name", "premium", "price",
        "rating_avg", "rating_count", "likes", "downloads", "makes", "comments", "views",
        "date_published", "category_path", "print_duration", "weight", "files_count",
        "materials", "printer", "tags", "summary",
    ):
        value = model.get(key)
        if value not in (None, "", []):
            print(f"  {key:>14}: {value}")
    print("  saved to database.")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    conn = db.connect(args.db)
    rows = db.query_models(
        conn,
        source=args.source or None,
        license_abbr=args.license,
        search=args.grep,
        limit=args.limit,
    )
    models = [dict(r) for r in rows]
    if args.json:
        _emit_json(models)
        return 0
    if not models:
        print("No models stored yet. Run a `search` first.")
        return 0
    _print_table(
        [
            {
                "id": m["id"],
                "name": m["name"],
                "license": m["license_abbr"],
                "dl": m["downloads"],
                "likes": m["likes"],
                "published": (m["date_published"] or "")[:10],
                "url": m["url"],
            }
            for m in models
        ],
        [
            ("id", "ID"), ("name", "NAME"), ("license", "LICENSE"),
            ("dl", "DL"), ("likes", "LIKES"), ("published", "PUBLISHED"),
        ],
        {"name": 46},
    )
    print(f"\n{len(models)} models (showing up to {args.limit}).")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    conn = db.connect(args.db)

    if args.format == "json":
        target, count = library.write_json(conn, args.out)
        print(f"Exported {count} models to {target}")
        return 0

    rows = [dict(r) for r in db.query_models(conn, license_abbr=args.license, limit=args.limit)]
    if not rows:
        print("Nothing to export.", file=sys.stderr)
        return 1

    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    args.out = str(target)

    if args.format == "csv":
        with open(args.out, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
    else:
        with open(args.out, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, default=str) + "\n")
    print(f"Exported {len(rows)} models to {args.out}")
    return 0


def cmd_authors(args: argparse.Namespace) -> int:
    from . import authors as authors_mod

    filters = authors_mod.load_filters()
    licenses = args.license or list(filters.get("licenses") or [])
    tags = args.tag or list(filters.get("tags") or [])
    exclude_tags = args.exclude_tag or list(filters.get("exclude_tags") or [])
    max_per_author = args.max_per_author or int(filters.get("max_per_author") or 200)
    ordering = args.order or str(filters.get("ordering") or "newest")

    refs = authors_mod.parse_authors_file(args.file)
    if not refs:
        print("authors.txt has no entries.", file=sys.stderr)
        return 1

    summary = authors_mod.scan(
        refs,
        licenses=licenses,
        tags=tags,
        exclude_tags=exclude_tags,
        max_per_author=max_per_author,
        ordering=ordering,
        db_path=args.db,
    )

    conn = db.connect(args.db)
    if args.thumbnails:
        print(f"Caching up to {args.thumbnails} thumbnails…")
        summary["thumbnails"] = thumbs.warm(conn, limit=args.thumbnails)
    target, count = library.write_json(conn)

    print()
    print(f"Authors scanned : {summary['authors']}/{len(refs)}")
    print(f"Models seen     : {summary['fetched']}")
    print(f"Kept (filtered) : {summary['matched']}")
    print(f"Library         : {count} models -> {target}")
    if summary.get("thumbnails"):
        thumb_stats = summary["thumbnails"]
        print(f"Thumbnails      : {thumb_stats['cached']} cached, {thumb_stats['failed']} failed")
    if summary["errors"]:
        print(f"Errors          : {len(summary['errors'])}", file=sys.stderr)
        for message in summary["errors"][:5]:
            print(f"  - {message}", file=sys.stderr)
    return 0


def cmd_catalog(args: argparse.Namespace) -> int:
    from . import commands as commands_mod

    try:
        result = commands_mod.catalog(args.links, log=print, db_path=args.db)
    except commands_mod.CommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print()
    print(
        f"{result['kept']} model(s) added; library now {result['libraryCount']} -> "
        f"{result['library']}"
    )
    for message in result["problems"]:
        print(f"  ! {message}", file=sys.stderr)
    return 0 if not result["problems"] else 1


def cmd_thumbnails(args: argparse.Namespace) -> int:
    conn = db.connect(args.db)
    if args.optimize:
        print("Optimising cached thumbnails…")
        result = thumbs.optimise_cached(log=print)
        print(f"Re-encoded {result['optimised']} of {result['files']} files.")
    if args.limit:
        print(f"Caching up to {args.limit} missing thumbnails…")
        warmed = thumbs.warm(conn, limit=args.limit, log=print)
        print(f"Cached {warmed['cached']}, failed {warmed['failed']}.")
    return 0


def _backup_count(path: Path) -> int:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM models").fetchone()[0])
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


def cmd_backup(args: argparse.Namespace) -> int:
    target = db.snapshot("manual")
    if not target:
        print("Nothing to back up yet.", file=sys.stderr)
        return 1
    print(f"Backup written: {target}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    folder = db.backup_dir()
    backups = sorted(folder.glob("models-*.db")) if folder.exists() else []
    if not backups:
        print(
            "No backups yet. One is written automatically on startup and before any "
            "delete-all or bulk delete.",
            file=sys.stderr,
        )
        return 1

    if args.list or not args.file:
        print(f"Backups in {folder}")
        for path in backups:
            stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
            print(f"  {path.name:52} {_backup_count(path):5} models  {stamp}")
        if not args.file:
            print("\nRestore one with: python -m modelfinder restore <name-or-part>")
        return 0

    matches = [p for p in backups if p.name == args.file] or [
        p for p in backups if args.file in p.name
    ]
    if not matches:
        print(f"No backup matching {args.file!r}", file=sys.stderr)
        return 1
    chosen = matches[-1]

    safety = db.snapshot("before-restore")
    source = sqlite3.connect(chosen)
    target = sqlite3.connect(Path(config.DB_PATH))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    db.audit("restore", f"from={chosen.name} safety={safety.name if safety else 'none'}")

    conn = db.connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
    finally:
        conn.close()
    print(f"Restored {chosen.name}")
    print(f"Models now: {count}")
    if safety:
        print(f"Previous database saved as {safety}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    serve(args.host, args.port, open_browser=args.open)
    return 0


def cmd_app(args: argparse.Namespace) -> int:
    from .desktop import run_desktop

    run_desktop(args.host, args.port)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    conn = db.connect(args.db)
    data = db.stats(conn)
    if args.json:
        _emit_json(data)
        return 0
    print(f"Database: {config.DB_PATH}")
    print(f"Models stored : {data['models']}")
    print(f"Search runs   : {data['search_runs']}")
    if data["by_source"]:
        print("\nBy source:")
        for row in data["by_source"]:
            print(f"  {row['source']:<14} {row['n']}")
    if data["by_license"]:
        print("\nBy license:")
        for row in data["by_license"]:
            print(f"  {row['license']:<20} {row['n']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    database = Path(config.DB_PATH)
    if not database.exists():
        print(f"No database at {database}", file=sys.stderr)
        return 1

    conn = db.connect()
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        models = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
        rated = conn.execute("SELECT COUNT(*) FROM reviews WHERE rating > 0").fetchone()[0]
        judged = db.verdict_count(conn)
    finally:
        conn.close()

    export = Path(config.LIBRARY_JSON)
    exported = None
    if export.exists():
        try:
            exported = len(json.loads(export.read_text(encoding="utf-8")).get("items") or [])
        except (OSError, ValueError):
            exported = -1

    folder = db.backup_dir()
    backups = sorted(folder.glob("models-*.db")) if folder.exists() else []
    thumbs_dir = Path(config.DATA_DIR) / "thumbnails"
    images = (
        sum(
            1
            for p in thumbs_dir.rglob("*")
            if p.is_file() and not p.name.endswith(".gallery.json")
        )
        if thumbs_dir.exists()
        else 0
    )

    in_step = exported == models
    healthy = integrity == "ok" and in_step
    print(
        f"database    {database}  {models} models, {rated} rated, "
        f"{judged} filter verdicts cached"
    )
    print(f"integrity   {integrity}")
    print(
        f"export      {export}  "
        f"{exported if exported is not None else 'missing'} items"
        + ("" if in_step else "   (out of date - any command rewrites it)")
    )
    print(
        f"backups     {len(backups)} snapshot{'' if len(backups) == 1 else 's'}"
        + (f", newest {backups[-1].name}" if backups else "   (none yet - run `backup`)")
    )
    print(f"thumbnails  {images} cached images in {thumbs_dir}")
    print("Everything is on disk." if healthy else "Fix the lines marked above before relying on this copy.")
    return 0 if healthy else 1


def cmd_browse(args: argparse.Namespace) -> int:
    from . import authors as authors_mod

    source_name = args.site or args.source
    sess = load_session(source=source_name)
    if not is_authenticated(source_name, sess):
        print(
            f"No saved {spec_of(source_name).label} session - run "
            f"`login --source {source_name}` first.",
            file=sys.stderr,
        )

    source = open_source(source_name, sess)
    licenses = [part for value in args.license or [] for part in value.split(",") if part.strip()]
    tags = [part for value in args.tag or [] for part in value.split(",") if part.strip()]
    exclude = [part for value in args.exclude_tag or [] for part in value.split(",") if part.strip()]

    try:
        browse = getattr(source, "browse", None)
        if not callable(browse):
            print(f"{source_name} cannot browse a listing URL.", file=sys.stderr)
            return 1
        print(f"Reading {args.url} in Chrome ({source.label})…", flush=True)
        models, seen = browse(
            args.url, max_results=args.max_results, page_limit=args.pages, log=print
        )
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            close()

    kept = [
        model
        for model in models
        if authors_mod.matches(
            model,
            licenses=licenses,
            tags=tags,
            exclude_tags=exclude,
            tag_mode=args.tag_mode,
            paid=args.paid,
        )
    ][: args.max_results]

    conn = db.connect(args.db)
    try:
        db.upsert_models(conn, kept)
        warmed = thumbs.warm(conn, limit=max(0, args.thumbnails), log=print)
        target, count = library.write_json(conn)
    finally:
        conn.close()

    print(f"\n{seen} models on the listing, {len(models)} read, {len(kept)} kept.")
    print(f"Thumbnails: {warmed['cached']} cached, {warmed['failed']} failed")
    print(f"Library: {count} models -> {target}")
    return 0


def cmd_galleries(args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        rows = conn.execute("SELECT source, id FROM models ORDER BY downloads DESC").fetchall()
    finally:
        conn.close()

    pending = [row for row in rows if not thumbs.has_gallery(row["source"], row["id"])]
    if args.limit:
        pending = pending[: args.limit]
    print(
        f"{len(pending)} of {len(rows)} models still need their gallery cached"
        + (f" (limit {args.limit})" if args.limit else "")
    )
    if not pending:
        print("Every gallery is already cached.")
        return 0

    sessions = {name: load_session(source=name) for name in {row["source"] for row in pending}}
    for name, sess in sessions.items():
        if is_authenticated(name, sess):
            print(f"{spec_of(name).label}: using the saved session")
        else:
            print(f"{spec_of(name).label}: no saved session, trying anonymously")
    sources: dict[str, Any] = {}
    anonymous: set[str] = set()
    done = failed = images = 0

    def source_for(name: str):
        if name not in sources:
            sources[name] = open_source(name, sessions.get(name) or Session(cookies={}))
        return sources[name]

    def go_anonymous(name: str) -> None:
        old = sources.pop(name, None)
        close = getattr(old, "close", None)
        if callable(close):
            close()
        anonymous.add(name)
        sources[name] = open_source(name, Session(cookies={}))
        print(f"  {name}: session expired, continuing anonymously", file=sys.stderr)

    def fetch_images(name: str, model_id: str) -> list[str]:
        try:
            return [url for url in source_for(name).images(model_id) if isinstance(url, str)]
        except AuthRequired:
            if name in anonymous or not is_authenticated(name, sessions.get(name) or Session(cookies={})):
                raise
            go_anonymous(name)
            return [url for url in source_for(name).images(model_id) if isinstance(url, str)]

    try:
        for index, row in enumerate(pending, 1):
            name = row["source"]
            try:
                urls = fetch_images(name, row["id"])
            except Exception as exc:
                failed += 1
                print(f"  {name}:{row['id']} failed: {exc}", file=sys.stderr)
                continue
            images += thumbs.cache_gallery(name, row["id"], urls)["cached"]
            thumbs.write_gallery(name, row["id"], urls)
            done += 1
            if index % 10 == 0 or index == len(pending):
                print(f"  {index}/{len(pending)} models, {images} images cached")
    finally:
        for source in sources.values():
            close = getattr(source, "close", None)
            if callable(close):
                close()

    print(f"Cached {done} galleries ({images} images); {failed} failed.")
    return 0 if failed == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="modelfinder",
        description="Search 3D-model sites through their own APIs and store the results in SQLite.",
    )
    parser.add_argument("--db", help=f"SQLite database path (default: {config.DB_PATH})")
    parser.add_argument(
        "--source", default="printables", choices=SOURCE_CHOICES, help="Which site to use."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="Log in through Chrome and save the session cookies.")
    login.add_argument("--timeout", type=int, default=900, help="Seconds to wait for login.")
    login.add_argument("--profile", help="Alternative Chrome profile directory for the login.")
    login.add_argument(
        "--from-profile",
        action="store_true",
        help="Do not open a window: recover cookies from the profile saved by an earlier login.",
    )
    login.add_argument(
        "--paste",
        action="store_true",
        help="Do not open a browser: read a Cookie header / cURL command from stdin.",
    )
    login.add_argument(
        "--cookie-file",
        help="Skip the browser: import a 'Cookie:' header copied from Chrome DevTools.",
    )
    login.set_defaults(func=cmd_login)

    whoami = sub.add_parser("whoami", help="Check whether the saved session is logged in.")
    whoami.add_argument("--json", action="store_true")
    whoami.set_defaults(func=cmd_whoami)

    licenses = sub.add_parser("licenses", help="List license IDs used by --license.")
    licenses.add_argument("--json", action="store_true")
    licenses.set_defaults(func=cmd_licenses)

    categories = sub.add_parser("categories", help="List category IDs used by --category.")
    categories.add_argument("--grep", help="Only show categories matching this text.")
    categories.add_argument("--json", action="store_true")
    categories.set_defaults(func=cmd_categories)

    search = sub.add_parser("search", help="Search models and store the results.")
    search.add_argument("query", nargs="?", default="", help="Search text (empty = browse all).")
    search.add_argument(
        "-l", "--license", action="append",
        help="License abbreviation or ID; repeatable or comma separated (e.g. CC0,CC-BY).",
    )
    search.add_argument("--category", help="Category ID or exact category name.")
    search.add_argument("--paid", default="all", choices=("all", "free", "paid"))
    search.add_argument(
        "--restricted",
        action="store_true",
        help="Include age-restricted models (Sketchfab only; hidden from search by default).",
    )
    search.add_argument(
        "--order",
        default="best_match",
        choices=(
            "best_match", "popular", "latest", "rating", "makes_count",
            "views", "likes", "newest", "oldest", "relevance",
        ),
        help="How the site should order results (Sketchfab: likes, views, latest).",
    )
    search.add_argument("--days", type=int, help="Only models published within N days.")
    search.add_argument("--makes", action="store_true", help="Only models that have user prints.")
    search.add_argument("--max-price", type=float, help="Client-side cap on model price.")
    search.add_argument("--page-size", type=int, default=50, help="Results per API request (max 100).")
    search.add_argument("--max-results", type=int, default=100, help="Stop after this many results.")
    search.add_argument("--show", type=int, default=15, help="Rows to print in the preview.")
    search.add_argument("--no-save", action="store_true", help="Print results without storing them.")
    search.add_argument("--quiet", action="store_true", help="Do not warn about an anonymous session.")
    search.add_argument("--json", action="store_true")
    search.set_defaults(func=cmd_search)

    detail = sub.add_parser("detail", help="Fetch one model's full metadata and store it.")
    detail.add_argument("model_id")
    detail.add_argument("--json", action="store_true")
    detail.set_defaults(func=cmd_detail)

    catalog = sub.add_parser(
        "add",
        aliases=["catalog"],
        help="Add models by pasting their page links (Printables, Cults3D, Sketchfab).",
    )
    catalog.add_argument(
        "links", nargs="+", help="One or more model page URLs, e.g. https://sketchfab.com/3d-models/name-id"
    )
    catalog.set_defaults(func=cmd_catalog)

    models = sub.add_parser("models", help="List models already stored.")
    models.add_argument("--license", help="Filter by license abbreviation.")
    models.add_argument("--grep", help="Filter by name, author or summary.")
    models.add_argument("--limit", type=int, default=50)
    models.add_argument("--json", action="store_true")
    models.set_defaults(func=cmd_models)

    export = sub.add_parser("export", help="Export stored models to JSONL or CSV.")
    export.add_argument("--out", required=True)
    export.add_argument("--format", default="jsonl", choices=("jsonl", "csv", "json"))
    export.add_argument("--license", help="Filter by license abbreviation.")
    export.add_argument("--limit", type=int, default=100000)
    export.set_defaults(func=cmd_export)

    authors = sub.add_parser(
        "authors", help="Scan every profile link in authors.txt and store matching models."
    )
    authors.add_argument("--file", help=f"Author list (default: {config.AUTHORS_FILE}).")
    authors.add_argument("-l", "--license", action="append", help="Allowed license abbreviations.")
    authors.add_argument("-t", "--tag", action="append", help="Keep models having any of these tags.")
    authors.add_argument("--exclude-tag", action="append", help="Drop models with any of these tags.")
    authors.add_argument("--max-per-author", type=int, help="Cap models fetched per author.")
    authors.add_argument("--order", choices=("newest", "oldest", "popular", "likes", "makes", "rating"))
    authors.add_argument("--thumbnails", type=int, default=120, help="Cache at most N thumbnails (0 = skip).")
    authors.set_defaults(func=cmd_authors)

    browse = sub.add_parser(
        "browse",
        help="Read a listing/category URL in a browser (Cults3D).",
    )
    browse.add_argument("url", help="The listing, category or search URL to start from.")
    browse.add_argument("--site", help="Site to browse (default: the global --source).")
    browse.add_argument("--max", dest="max_results", type=int, default=60)
    browse.add_argument("--pages", type=int, default=10, help="Listing pages to try to read.")
    browse.add_argument("-t", "--tag", action="append", help="Keep models with any of these tags.")
    browse.add_argument("--tag-mode", default="any", choices=("any", "all"))
    browse.add_argument("--exclude-tag", action="append")
    browse.add_argument("-l", "--license", action="append", help="Allowed licence abbreviations.")
    browse.add_argument(
        "--paid", default="any", choices=("any", "free", "paid"), help="Only free or only paid models."
    )
    browse.add_argument("--thumbnails", type=int, default=60, help="Cache at most N thumbnails.")
    browse.set_defaults(func=cmd_browse)

    galleries = sub.add_parser(
        "galleries",
        help="Cache every gallery image of stored models so they open without the site.",
    )
    galleries.add_argument(
        "--limit", type=int, default=0, help="Only the N most downloaded models (0 = all)."
    )
    galleries.set_defaults(func=cmd_galleries)

    thumbnails = sub.add_parser("thumbnails", help="Cache and compress thumbnails locally.")
    thumbnails.add_argument("--limit", type=int, default=0, help="Cache up to N missing images (0 = none).")
    thumbnails.add_argument("--optimize", action="store_true", help="Re-encode oversized cached images.")
    thumbnails.set_defaults(func=cmd_thumbnails)

    serve = sub.add_parser("serve", help="Run the local web UI.")
    serve.add_argument("--host", default=config.SERVER_HOST)
    serve.add_argument("--port", type=int, default=config.SERVER_PORT)
    serve.add_argument("--open", action="store_true", help="Open the browser on start.")
    serve.set_defaults(func=cmd_serve)

    app = sub.add_parser(
        "app", help="Open the app in its own window (no browser tabs or address bar)."
    )
    app.add_argument("--host", default=config.SERVER_HOST)
    app.add_argument("--port", type=int, default=config.SERVER_PORT)
    app.set_defaults(func=cmd_app)

    stats = sub.add_parser("stats", help="Summarise the database.")
    stats.add_argument("--json", action="store_true")
    stats.set_defaults(func=cmd_stats)

    verify = sub.add_parser(
        "verify", help="Check the database, export, backups and thumbnails are safely on disk."
    )
    verify.set_defaults(func=cmd_verify)

    backup = sub.add_parser("backup", help="Write a snapshot of the database to data/backups/.")
    backup.set_defaults(func=cmd_backup)

    restore = sub.add_parser(
        "restore", help="List database snapshots, or restore one into place."
    )
    restore.add_argument("file", nargs="?", help="Snapshot file name or a unique part of it.")
    restore.add_argument("--list", action="store_true", help="Only list the snapshots.")
    restore.set_defaults(func=cmd_restore)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "license", None) and isinstance(args.license, list):
        args.license = [part for value in args.license for part in value.split(",") if part.strip()]
    try:
        return int(args.func(args))
    except AuthRequired as exc:
        print(f"Login required: {exc}\nRun `python -m modelfinder login`.", file=sys.stderr)
        return 2
    except BlockedByCloudflare as exc:
        print(f"Blocked: {exc}", file=sys.stderr)
        return 3
    except GraphQLError as exc:
        print(f"The site rejected the query: {exc}", file=sys.stderr)
        return 4
    except SourceError as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
