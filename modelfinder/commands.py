"""Fetch operations shared by the CLI and the web UI command bar."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
from typing import Any, Callable

from datetime import datetime, timezone

from . import authors as authors_mod
from . import config, db, library, links, thumbs
from .session import Session, token_expiry
from .session import load as load_session
from .sources import SOURCES, label_of, open_source

MAX_RESULTS_CAP = 2000
MAX_SCAN_CAP = 20000

COMMAND_HELP = (
    'search "<text>" [--source printables] [--author @handle | --list] [--license CC0,CC-BY] [--tag planter] [--tag-mode any|all] [--order latest] [--max 120] [--scan 500] [--fresh]\n'
    'browse "<listing url>" [--source cults3d] [--tag ...] [--license ...] [--max 60]\n'
    'catalog "<model url>" ...\n'
    "authors [--license ...] [--tag ...] [--max-per-author 200]\n"
    "thumbnails [--limit 200]\n"
    "browse reads a category/search link on a site that needs a browser (Cults3D).\n"
    "catalog reads the model pages you paste and adds exactly those models.\n"
    "Models are judged by their text, tags, licences and price setting, and that\n"
    "verdict is shared: another category, author page or run with the same filters\n"
    "reuses it instead of judging the model again. --scan sets how many new models\n"
    "to examine this run (max 20000); --fresh forgets that memory."
)


class CommandError(ValueError):
    pass


class _Parser(argparse.ArgumentParser):

    def error(self, message: str):
        raise CommandError(message)

    def exit(self, status: int = 0, message: str | None = None):
        if status:
            raise CommandError(message or "invalid command")
        raise CommandError("help requested")


def _text_match(model: dict[str, Any], needles: list[str]) -> bool:
    haystack = " ".join(
        [
            str(model.get("name") or ""),
            str(model.get("category_path") or ""),
            str(model.get("author_handle") or ""),
            " ".join(model.get("tags") or []),
        ]
    ).lower()
    return all(needle in haystack for needle in needles)


def _session_for(source_name: str) -> Session:
    sess = load_session(source=source_name)
    expires = token_expiry(sess.cookies)
    if expires is not None and expires <= datetime.now(timezone.utc):
        return Session(cookies={
            name: value
            for name, value in sess.cookies.items()
            if not name.startswith("auth.")
        })
    return sess


def _csv(values: list[str] | None) -> list[str]:
    out: list[str] = []
    for value in values or []:
        out.extend(part.strip() for part in str(value).split(",") if part.strip())
    return out


def run_command(
    line: str,
    *,
    log: Callable[[str], None] = print,
    db_path: str | None = None,
) -> dict[str, Any]:
    try:
        tokens = shlex.split(line)
    except ValueError as exc:
        raise CommandError(f"could not parse command: {exc}") from None
    if not tokens:
        raise CommandError("empty command")

    name, argv = tokens[0].lower(), tokens[1:]
    if name in ("search", "s"):
        return _search(argv, log=log, db_path=db_path)
    if name in ("browse", "b"):
        return _browse(argv, log=log, db_path=db_path)
    if name in ("catalog", "add", "link"):
        return _catalog(argv, log=log, db_path=db_path)
    if name in ("authors", "scan"):
        return _authors(argv, log=log, db_path=db_path)
    if name in ("thumbnails", "thumbs"):
        return _thumbnails(argv, log=log, db_path=db_path)
    if name in ("help", "?"):
        return {"help": COMMAND_HELP}
    raise CommandError(f"unknown command {name!r}. Try: search, browse, catalog, authors, thumbnails, help")


def _search(argv: list[str], *, log, db_path) -> dict[str, Any]:
    parser = _Parser(add_help=False)
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("-l", "--license", action="append", default=[])
    parser.add_argument("-t", "--tag", action="append", default=[])
    parser.add_argument("--tag-mode", dest="tag_mode", default="any", choices=("any", "all"))
    parser.add_argument("--exclude-tag", action="append", default=[])
    parser.add_argument("--order", default="best_match")
    parser.add_argument("--category")
    parser.add_argument("--days", type=int)
    parser.add_argument("--paid", default="all")
    parser.add_argument(
        "--restricted",
        action="store_true",
        help="Include age-restricted models (Sketchfab hides them from search by default).",
    )
    parser.add_argument("--max", dest="max_results", type=int, default=120)
    parser.add_argument(
        "--scan",
        dest="scan",
        type=int,
        default=None,
        help="How many new models to examine this run (default: 3x --max, max 20000).",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Forget what these exact filters already judged and judge everything again.",
    )
    parser.add_argument("-a", "--author", default=None)
    parser.add_argument("--list", dest="from_list", action="store_true")
    parser.add_argument("--source", default="printables")
    args = parser.parse_args(argv)

    if args.source not in SOURCES:
        raise CommandError(f"unknown site {args.source!r}")
    if args.source not in ("printables", "sketchfab") and (args.author or args.from_list):
        raise CommandError(f"{args.source} author scans are not supported - browse a listing URL or paste a model link")

    licenses = _csv(args.license)
    tags = _csv(args.tag)
    tag_mode = args.tag_mode
    exclude_tags = _csv(args.exclude_tag)
    author = (args.author or "").strip()
    from_list = bool(args.from_list)
    if author and from_list:
        raise CommandError("use either --author or --list, not both")
    max_results = max(1, min(args.max_results, MAX_RESULTS_CAP))

    filtered = bool(tags or exclude_tags or licenses)
    if args.scan:
        scan_budget = args.scan
    elif filtered:
        scan_budget = max(max_results * 3, 60)
    else:
        scan_budget = max_results
    scan_budget = max(1, min(scan_budget, MAX_SCAN_CAP))

    if from_list:
        scope = "authors.txt"
    elif author:
        scope = f"author={author}"
    else:
        scope = f'query="{args.query}"'
    log(f"searching {args.source} {scope} (order={args.order}, max={max_results})")
    sess = _session_for(args.source)
    if not sess.authenticated:
        log("no usable saved session - anonymous results only")

    source = open_source(args.source, sess)
    restricted = bool(args.restricted) and bool(
        getattr(source, "supports_restricted", False)
    )
    summary: dict[str, Any] | None = None
    total: int | None = None
    try:
        license_ids = source.resolve_license_ids(licenses)
        if from_list:
            try:
                refs = authors_mod.parse_authors_file()
            except SystemExit as exc:
                raise CommandError(str(exc)) from None
            if not refs:
                raise CommandError("authors.txt has no entries")
            log(f"{len(refs)} author(s) from authors.txt")

            models = []
            conn = db.connect(db_path)
            try:
                for index, ref in enumerate(refs, 1):
                    log(f"[{index}/{len(refs)}] {ref.label}")
                    try:
                        scanned = _author_scan(
                            source,
                            ref.raw,
                            args.query,
                            order=args.order,
                            max_results=max_results,
                            scan_budget=scan_budget,
                            fresh=args.fresh,
                            licenses=licenses,
                            tags=tags,
                            exclude_tags=exclude_tags,
                            tag_mode=tag_mode,
                            paid=args.paid,
                            restricted=restricted,
                            conn=conn,
                            log=log,
                        )
                    except CommandError as exc:
                        log(f"  ! {exc}")
                        continue
                    log(f"  {len(scanned['models'])} kept")
                    models.extend(scanned["models"])
            finally:
                conn.close()
        elif author:
            conn = db.connect(db_path)
            try:
                summary = _author_scan(
                    source,
                    author,
                    args.query,
                    order=args.order,
                    max_results=max_results,
                    scan_budget=scan_budget,
                    fresh=args.fresh,
                    licenses=licenses,
                    tags=tags,
                    exclude_tags=exclude_tags,
                    tag_mode=tag_mode,
                    paid=args.paid,
                    restricted=restricted,
                    conn=conn,
                    log=log,
                )
            finally:
                conn.close()
            models = summary["models"]
        else:
            category_id = source.resolve_category_id(args.category)
            models, total = source.search(
                args.query,
                ordering=args.order,
                license_ids=license_ids,
                category_id=category_id,
                paid=args.paid,
                published_within_days=args.days,
                page_size=50,
                max_results=scan_budget,
                **({"restricted": True} if restricted else {}),
            )
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            close()

    examined: int | None = None
    reused: int | None = None
    if from_list:
        kept = models
        log(f"{len(kept)} kept across {len(refs)} author(s)")
    elif author and summary is not None:
        kept = models[:max_results]
        examined = int(summary["examined"])
        reused = int(summary["skipped"])
        log(
            f"{len(kept)} kept from {summary['author']}: examined "
            f"{examined} new model(s), skipped {reused} already judged"
        )
    else:
        conn = db.connect(db_path)
        try:
            sig = _filter_signature(
                args.source,
                args.query,
                licenses=licenses,
                tags=tags,
                exclude_tags=exclude_tags,
                tag_mode=tag_mode,
                paid=args.paid,
                restricted=restricted,
            )
            if args.fresh:
                db.forget_verdicts(conn, args.source, sig)
                log("--fresh: forgot what these filters already judged")
            judged = db.verdicts(conn, args.source, sig)
            examined = 0
            reused = 0
            matched_ids: list[str] = []
            rejected_ids: list[str] = []
            kept = []
            for model in models:
                model_id = str(model.get("id"))
                if model_id in judged:
                    reused += 1
                    if judged[model_id]:
                        kept.append(model)
                    continue
                examined += 1
                keep = authors_mod.matches(
                    model,
                    licenses=licenses,
                    tags=tags,
                    exclude_tags=exclude_tags,
                    tag_mode=tag_mode,
                    paid=args.paid,
                )
                if keep:
                    kept.append(model)
                    matched_ids.append(model_id)
                else:
                    rejected_ids.append(model_id)
            db.record_verdicts(
                conn,
                args.source,
                sig,
                matched_ids=matched_ids,
                rejected_ids=rejected_ids,
            )
        finally:
            conn.close()
        kept = kept[:max_results]
        log(
            f"{total if total is not None else '?'} matches reported, "
            f"{len(models)} fetched, {examined} newly judged, "
            f"{reused} already judged with these filters, {len(kept)} kept"
        )

    unique: list[dict[str, Any]] = []
    seen_ids: set[tuple[str, str]] = set()
    for model in kept:
        identity = (str(model.get("source")), str(model.get("id")))
        if identity in seen_ids:
            continue
        seen_ids.add(identity)
        unique.append(model)
    kept = unique

    source_class = SOURCES.get(args.source)
    if kept and hasattr(source_class, "enrich"):
        probe = open_source(args.source, sess)
        try:
            filled = probe.enrich(kept, log=log)
            if filled:
                log(f"read the full record of {filled} model(s) from {args.source}")
        finally:
            close = getattr(probe, "close", None)
            if callable(close):
                close()

    conn = db.connect(db_path)
    db.upsert_models(conn, kept)
    log("caching thumbnails…")
    warmed = thumbs.warm(conn, limit=90, log=log)
    path, count = library.write_json(conn)
    log(f"library.json updated ({count} models)")

    return {
        "command": "search",
        "source": args.source,
        "query": args.query,
        "author": author or None,
        "reported": total,
        "fetched": len(models),
        "kept": len(kept),
        "examined": examined,
        "skipped": reused,
        "reused": reused,
        "exhausted": summary["exhausted"] if summary else None,
        "thumbnails": warmed,
        "library": str(path),
        "libraryCount": count,
    }


_AUTHOR_ORDER = {
    "best_match": "newest",
    "latest": "newest",
    "popular": "popular",
    "rating": "rating",
    "makes_count": "makes",
}


def _filter_signature(
    source: str,
    query: str,
    *,
    licenses: list[str],
    tags: list[str],
    exclude_tags: list[str],
    tag_mode: str,
    paid: str,
    restricted: bool = False,
) -> str:
    payload = json.dumps(
        {
            "source": source,
            "query": " ".join(sorted(re.split(r"\s+", query.strip().lower()))),
            "licenses": sorted({str(v).strip().lower() for v in licenses if str(v).strip()}),
            "tags": sorted({str(v).strip().lower() for v in tags if str(v).strip()}),
            "tag_mode": tag_mode,
            "exclude": sorted({str(v).strip().lower() for v in exclude_tags if str(v).strip()}),
            "paid": paid,
            "restricted": bool(restricted),
        },
        sort_keys=True,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _search_signature(
    author_id: str,
    query: str,
    *,
    order: str,
    licenses: list[str],
    tags: list[str],
    exclude_tags: list[str],
    tag_mode: str,
    paid: str,
    restricted: bool = False,
) -> str:
    payload = json.dumps(
        {
            "author": str(author_id or ""),
            "order": order,
            "filters": _filter_signature(
                "",
                query,
                licenses=licenses,
                tags=tags,
                exclude_tags=exclude_tags,
                tag_mode=tag_mode,
                paid=paid,
                restricted=restricted,
            ),
        },
        sort_keys=True,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _author_scan(
    source,
    value: str,
    query: str,
    *,
    order: str,
    max_results: int,
    scan_budget: int,
    fresh: bool,
    licenses: list[str],
    tags: list[str],
    exclude_tags: list[str],
    tag_mode: str,
    paid: str,
    restricted: bool = False,
    conn,
    log,
) -> dict[str, Any]:
    try:
        ref = authors_mod.parse_line(value)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    if ref is None:
        raise CommandError("no author given")
    if ref.source != source.name:
        raise CommandError(
            f"that is a {label_of(ref.source)} profile - run it with --source "
            f"{ref.source} (Site: {label_of(ref.source)} in the fetch dialog)"
        )

    try:
        user = source.resolve_user(
            ref.handle, **({"restricted": True} if restricted else {})
        )
    except SystemExit as exc:
        raise CommandError(str(exc)) from None

    author_id = str(user["id"])
    label = user.get("publicUsername") or ref.handle
    fsig = _filter_signature(
        source.name,
        query,
        licenses=licenses,
        tags=tags,
        exclude_tags=exclude_tags,
        tag_mode=tag_mode,
        paid=paid,
        restricted=restricted,
    )
    sig = _search_signature(
        author_id,
        query,
        order=order,
        licenses=licenses,
        tags=tags,
        exclude_tags=exclude_tags,
        tag_mode=tag_mode,
        paid=paid,
        restricted=restricted,
    )
    if fresh:
        db.scan_forget(conn, source.name, sig)
        db.forget_verdicts(conn, source.name, fsig)
        log("  --fresh: forgot what this search had already judged")

    state = db.scan_state(conn, source.name, sig)
    decided = dict(db.verdicts(conn, source.name, fsig))
    resuming = bool(state) and not state.get("exhausted") and not fresh
    start_cursor = state.get("cursor") if resuming else None

    log(
        f'author {label} (id {author_id}): {"resuming" if resuming else "from the top"}, '
        f"{len(decided)} model(s) already judged with these filters, "
        f"examining up to {scan_budget} new (50 per page)"
    )

    needles = [n for n in re.split(r"\s+", query.lower()) if n]
    examined = 0
    skipped = 0
    matched: list[dict[str, Any]] = []
    rejected: list[str] = []

    stopped: dict[str, str] = {"why": ""}
    page_new = {"count": 0}

    license_ids: list[str] = []
    if getattr(source, "filters_author_licenses", False):
        license_ids = source.resolve_license_ids(licenses)

    def stop(page_ids: list[str], page_length: int) -> bool:
        if len(matched) >= max_results or examined >= scan_budget:
            stopped["why"] = "budget"
            return True
        if page_length and page_new["count"] == 0:
            stopped["why"] = "known"
            return True
        return False

    def on_page(batch, _cursor) -> None:
        nonlocal examined, skipped
        page_new["count"] = 0
        for model in batch:
            model_id = str(model.get("id"))
            if model_id in decided:
                skipped += 1
                continue
            examined += 1
            page_new["count"] += 1
            keep = (not needles or _text_match(model, needles)) and authors_mod.matches(
                model,
                licenses=licenses,
                tags=tags,
                exclude_tags=exclude_tags,
                tag_mode=tag_mode,
                paid=paid,
            )
            decided[model_id] = keep
            if keep:
                matched.append(model)
            else:
                rejected.append(model_id)

    walk = source.author_models(
        author_id,
        ordering=_AUTHOR_ORDER.get(order, "newest"),
        page_size=50,
        max_results=min(MAX_SCAN_CAP * 2, scan_budget * 4 + 200),
        start_cursor=start_cursor,
        on_page=on_page,
        should_stop=stop,
        license_ids=license_ids,
        **({"restricted": True} if restricted else {}),
    )

    db.record_verdicts(
        conn,
        source.name,
        fsig,
        matched_ids=[str(m["id"]) for m in matched],
        rejected_ids=rejected,
    )
    up_to_date = walk.exhausted or stopped["why"] == "known"
    resume_cursor = None if up_to_date else walk.cursor
    db.scan_save_state(
        conn,
        source.name,
        sig,
        author=label,
        params=(
            f'q="{query}" order={order} tags={sorted(tags)} mode={tag_mode} '
            f"exclude={sorted(exclude_tags)} licenses={sorted(licenses)}"
        ),
        cursor=resume_cursor,
        exhausted=up_to_date,
        examined=examined,
        matched=len(matched),
    )

    log(
        f"  examined {examined} new model(s), skipped {skipped} already judged, "
        f"{len(matched)} matched, {walk.pages} page(s) read"
    )
    if up_to_date:
        log("  this search is up to date for this author - nothing unjudged left")
    else:
        log("  run the same command again to carry on deeper - it skips all of this")

    return {
        "author": label,
        "models": matched,
        "examined": examined,
        "matched": len(matched),
        "skipped": skipped,
        "exhausted": up_to_date,
        "cursor": resume_cursor,
    }


def _browse(argv: list[str], *, log, db_path) -> dict[str, Any]:
    parser = _Parser(add_help=False)
    parser.add_argument("url")
    parser.add_argument("--source", default="cults3d")
    parser.add_argument("--max", dest="max_results", type=int, default=60)
    parser.add_argument("--pages", type=int, default=10)
    parser.add_argument("-t", "--tag", action="append", default=[])
    parser.add_argument("-l", "--license", action="append", default=[])
    parser.add_argument("--tag-mode", dest="tag_mode", default="any", choices=("any", "all"))
    parser.add_argument("--exclude-tag", action="append", default=[])
    parser.add_argument("--paid", default="any", choices=("any", "free", "paid"))
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Forget what these exact filters already judged and judge everything again.",
    )
    args = parser.parse_args(argv)

    if args.source not in SOURCES:
        raise CommandError(f"unknown site {args.source!r}")
    max_results = max(1, min(args.max_results, MAX_RESULTS_CAP))
    licenses = _csv(args.license)
    tags = _csv(args.tag)
    exclude_tags = _csv(args.exclude_tag)

    sess = _session_for(args.source)
    source = open_source(args.source, sess)
    try:
        browse = getattr(source, "browse", None)
        if not callable(browse):
            raise CommandError(f"{args.source} cannot browse a listing URL")
        log(f"opening {args.url} in Chrome ({source.label})")
        models, seen = browse(
            args.url, max_results=max_results, page_limit=args.pages, log=log
        )
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            close()

    conn = db.connect(db_path)
    try:
        sig = _filter_signature(
            args.source,
            "",
            licenses=licenses,
            tags=tags,
            exclude_tags=exclude_tags,
            tag_mode=args.tag_mode,
            paid=args.paid,
        )
        if args.fresh:
            db.forget_verdicts(conn, args.source, sig)
            log("--fresh: forgot what these filters already judged")
        judged = db.verdicts(conn, args.source, sig)
        examined = 0
        reused = 0
        matched_ids: list[str] = []
        rejected_ids: list[str] = []
        kept = []
        for model in models:
            model_id = str(model.get("id"))
            if model_id in judged:
                reused += 1
                if judged[model_id]:
                    kept.append(model)
                continue
            examined += 1
            keep = authors_mod.matches(
                model,
                licenses=licenses,
                tags=tags,
                exclude_tags=exclude_tags,
                tag_mode=args.tag_mode,
                paid=args.paid,
            )
            if keep:
                kept.append(model)
                matched_ids.append(model_id)
            else:
                rejected_ids.append(model_id)
        db.record_verdicts(
            conn,
            args.source,
            sig,
            matched_ids=matched_ids,
            rejected_ids=rejected_ids,
        )
        kept = kept[:max_results]
        log(
            f"{len(models)} models read, {examined} newly judged, "
            f"{reused} already judged with these filters, {len(kept)} kept"
        )

        db.upsert_models(conn, kept)
        log("caching thumbnails…")
        warmed = thumbs.warm(conn, limit=90, log=log)
        path, count = library.write_json(conn)
    finally:
        conn.close()
    log(f"library.json updated ({count} models)")

    return {
        "command": "browse",
        "source": args.source,
        "url": args.url,
        "reported": seen,
        "fetched": len(models),
        "examined": examined,
        "reused": reused,
        "kept": len(kept),
        "thumbnails": warmed,
        "library": str(path),
        "libraryCount": count,
    }


def _catalog(argv: list[str], *, log, db_path) -> dict[str, Any]:
    parser = _Parser(add_help=False)
    parser.add_argument("links", nargs="+")
    args = parser.parse_args(argv)

    targets: list[tuple[str, str, str]] = []
    problems: list[str] = []
    for text in args.links:
        try:
            source_name, ident = links.detect(text)
        except links.LinkError as exc:
            problems.append(str(exc))
            log(f"! {text}: {exc}")
            continue
        targets.append((text, source_name, ident))
    if not targets:
        raise CommandError(problems[0] if problems else "no model links given")

    added: list[dict[str, Any]] = []
    conn = db.connect(db_path)
    try:
        for text, source_name, ident in targets:
            log(f"reading {source_name} {ident}")
            session = _session_for(source_name)
            source = open_source(source_name, session)
            try:
                record = source.detail(ident)
            except Exception as exc:
                message = f"{text}: {exc}"
                problems.append(message)
                log(f"! {message}")
                continue
            finally:
                close = getattr(source, "close", None)
                if callable(close):
                    close()

            db.upsert_models(conn, [record])
            thumbs.ensure(source_name, str(record["id"]), record.get("image_url"))
            added.append(
                {
                    "source": source_name,
                    "id": str(record["id"]),
                    "title": record.get("name"),
                }
            )
            log(f"  + {record.get('name')} ({record.get('license_abbr') or 'licence ?'})")

        path, count = library.write_json(conn)
    finally:
        conn.close()
    log(f"library.json updated ({count} models)")

    return {
        "command": "catalog",
        "added": added,
        "kept": len(added),
        "problems": problems,
        "library": str(path),
        "libraryCount": count,
    }


def catalog(
    urls: list[str],
    *,
    log: Callable[[str], None] = print,
    db_path: str | None = None,
) -> dict[str, Any]:
    return _catalog([str(url) for url in urls], log=log, db_path=db_path)


def _authors(argv: list[str], *, log, db_path) -> dict[str, Any]:
    filters = authors_mod.load_filters()
    parser = _Parser(add_help=False)
    parser.add_argument("--file", default=None)
    parser.add_argument("-l", "--license", action="append")
    parser.add_argument("-t", "--tag", action="append")
    parser.add_argument("--exclude-tag", action="append")
    parser.add_argument("--max-per-author", type=int, default=None)
    parser.add_argument("--order", default=None)
    args = parser.parse_args(argv)

    licenses = _csv(args.license) or list(filters.get("licenses") or [])
    tags = _csv(args.tag) or list(filters.get("tags") or [])
    exclude_tags = _csv(args.exclude_tag) or list(filters.get("exclude_tags") or [])
    max_per_author = args.max_per_author or int(filters.get("max_per_author") or 200)
    ordering = args.order or str(filters.get("ordering") or "newest")

    log(
        "scanning authors "
        f"(licenses={licenses or 'any'}, tags={tags or 'any'}, "
        f"exclude={exclude_tags or 'none'}, max/author={max_per_author})"
    )
    refs = authors_mod.parse_authors_file(args.file)
    log(f"{len(refs)} author(s) in list")
    if not refs:
        raise CommandError("authors.txt has no entries")

    summary = authors_mod.scan(
        refs,
        licenses=licenses,
        tags=tags,
        exclude_tags=exclude_tags,
        max_per_author=max_per_author,
        ordering=ordering,
        db_path=db_path,
        log=log,
    )

    conn = db.connect(db_path)
    log("caching thumbnails…")
    summary["thumbnails"] = thumbs.warm(conn, limit=150, log=log)
    path, count = library.write_json(conn)
    summary["library"] = str(path)
    summary["libraryCount"] = count
    return summary


def _thumbnails(argv: list[str], *, log, db_path) -> dict[str, Any]:
    parser = _Parser(add_help=False)
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args(argv)
    conn = db.connect(db_path)
    result = thumbs.warm(conn, limit=max(0, args.limit), log=log)
    log(f"thumbnails cached: {result['cached']}, failed: {result['failed']}")
    return {"command": "thumbnails", **result}
