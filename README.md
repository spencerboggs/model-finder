# Model Finder

A local tool that collects 3D model metadata from model sites and a web app to
browse, search, rate and annotate the library.

It calls the same APIs the sites' own front ends use and reuses a signed-in
browser session, so pages are never rendered. Everything is stored in SQLite on
the local machine.

Supported sources:

| Source | Access |
| --- | --- |
| Printables | GraphQL API with browser cookies |
| Cults3D | listing and model pages read through Chrome |
| Sketchfab | public JSON API, optional personal token |

## Requirements

- Python 3.11 or newer
- Google Chrome (used for the login and for Cults3D)

## Setup

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

On macOS and Linux use `.venv/bin/python` instead.

Playwright drives the installed Chrome, so no browser download is required. If
Chrome is not found it falls back to bundled Chromium:

```bash
python -m playwright install chromium
```

## Log in

```bash
.venv/Scripts/python.exe -m modelfinder login
```

A Chrome window opens on printables.com. Sign in normally; the script polls for
the login cookies, saves them to `auth/printables_session.json` and verifies them
against the API before reporting the account it sees.

Printables uses OAuth-style cookies, not a `sessionid`: `auth.access_token`
(about two hours) plus `auth.refresh_token` (about 30 days). Only cookie names
are ever printed, never values. `whoami` shows how long the current token is
still valid.

If a login run was interrupted and the profile is locked by a Chrome window that
is still open, close that window and recover from the profile, or paste a fresh
request instead of logging in again:

```bash
.venv/Scripts/python.exe -m modelfinder login --from-profile
.venv/Scripts/python.exe -m modelfinder login --paste
```

`--cookie-file cookies.txt` does the same from a file. All three are verified
against the API before saving.

## Find and store models

```bash
# reference data
.venv/Scripts/python.exe -m modelfinder licenses
.venv/Scripts/python.exe -m modelfinder categories --grep toys

# search, newest first
.venv/Scripts/python.exe -m modelfinder search "benchy" --order latest --max-results 200

# remixable licenses only, with a category filter
.venv/Scripts/python.exe -m modelfinder search "planter" --license CC0,CC-BY,CC-BY-SA \\
    --category "Hobby & Makers" --order popular

# paid models with a price cap
.venv/Scripts/python.exe -m modelfinder search "" --paid paid --max-price 5

# one model by id, or the stored library
.venv/Scripts/python.exe -m modelfinder detail 3161
.venv/Scripts/python.exe -m modelfinder models --limit 20 --license CC0 --grep lamp
.venv/Scripts/python.exe -m modelfinder export --out exports/cc0.csv --format csv --license CC0
.venv/Scripts/python.exe -m modelfinder stats
```

Every command accepts `--json` for scripting, `--db PATH` to use another
database and `--source` to pick the site.

A model link can be catalogued directly, without a search:

```bash
.venv/Scripts/python.exe -m modelfinder add "https://www.printables.com/model/1234-planter"
.venv/Scripts/python.exe -m modelfinder add "https://sketchfab.com/3d-models/planter-<id>"
```

The page decides the site. A link that is not a single model page is refused
rather than guessed at.

## Authors

`authors.txt` holds one profile link per line; blank lines and `#` comments are
ignored:

```
https://www.printables.com/@Prusa3D/models
https://www.printables.com/@Prusa3D
@Prusa3D
printables:@Prusa3D
```

`filters.json` decides what is kept:

```json
{
  "licenses": ["CC0", "CC-BY"],
  "tags": ["planter", "functional"],
  "exclude_tags": ["nsfw"],
  "max_per_author": 200,
  "ordering": "newest"
}
```

```bash
.venv/Scripts/python.exe -m modelfinder authors
.venv/Scripts/python.exe -m modelfinder authors --license CC0 --tag planter --exclude-tag nsfw
```

The scan resolves each handle, walks that author's model pages, keeps the
matching models and rewrites `data/library.json`. Progress is remembered, so
running the same scan again continues deeper instead of rereading pages. A
single author can also be searched from the fetch dialog or with
`search "benchy" --author @Prusa3D`.

## The web app

```bash
.venv/Scripts/python.exe -m modelfinder app            # own window (default)
.venv/Scripts/python.exe -m modelfinder serve --open    # or http://127.0.0.1:8765
```

The window uses the installed Chrome or Edge with a dedicated profile in
`auth/ui_profile`, so it never mixes with everyday browsing. Closing the window
stops the server and flushes the export and snapshot, like Ctrl+C. The server
binds to `127.0.0.1` only.

The app provides:

- a grid of thumbnails with title, license, publish date and rating
- full-text fuzzy search over titles, tags, authors, categories and licenses
- sorting and license filters, one tab per site plus All models
- star ratings and notes, stored in SQLite
- fetch dialog (Ctrl+K) for searches, authors, tags, licenses and limits
- thumbnail picker for choosing which gallery image represents a model
- background fetches that keep running when the dialog is closed
- bulk selection and delete, with an undo
- cached thumbnails and full galleries, so the UI never re-downloads from the site

## Windows executable

```bash
.venv/Scripts/python.exe build_exe.py
```

The build uses PyInstaller (`modelfinder_exe.py` into `dist/ModelFinder/`),
installs that folder to `%LOCALAPPDATA%\ModelFinder` and adds **Model Finder**
to the Start Menu. Started from the Start Menu it opens the app window; started
from a terminal with arguments it behaves like `python -m modelfinder`.

The executable is a folder rather than a single file because the Playwright
driver it carries is about 100 MB and unpacking it on every launch would make
the app slow to start. `--build-only` stops after `dist/`, `--no-shortcut`
skips the Start Menu entry. A rebuild replaces the program in place; `data/`,
`auth/`, `authors.txt` and `filters.json` sit next to the executable and are
left alone.

### Packaged build

`release/ModelFinder-windows-x64.zip` contains the packaged build (about 60 MB).
It is not tracked by git, so attach it to a GitHub release instead. Extract it
anywhere and run `ModelFinder\ModelFinder.exe`. A Start Menu launch has no
console, so its output goes to `model-finder.log` next to the executable.

To rebuild the archive, run `build_exe.py --build-only` and zip
`dist/ModelFinder/` with `ModelFinder/` as the top-level folder.

## Data

SQLite at `data/models.db` (override with `--db` or `MODELFINDER_DB`):

- `models`: one row per `(source, id)` with metadata, price, ratings, dates,
  the image URL and the raw JSON
- `reviews`: your rating and notes per model, kept across re-fetches
- `licenses`, `categories`: reference data from each site
- `search_runs`: query, filters, reported total and how many were fetched

`data/library.json` is the parseable export of everything, rewritten after every
fetch and delete. `data/thumbnails/` holds the cached, downscaled images.

### Backups and recovery

`data/backups/` holds database snapshots, taken:

- at startup
- on shutdown when anything changed
- every 15 minutes while the app runs and the database changed
- after every fetch job
- before a delete, a bulk delete or a clear

The 24 newest snapshots are kept. `data/audit.log` records every removal with a
timestamp and count.

```bash
python -m modelfinder verify           # check the database, export and snapshots
python -m modelfinder backup           # snapshot now
python -m modelfinder restore --list   # list snapshots with model counts
python -m modelfinder restore startup # restore a snapshot
```

SQLite runs with `synchronous = FULL` and every change is committed before the
request answers, so closing the window or losing power cannot corrupt the
database. Copying the project folder, or just `data/`, while the app is stopped
is a complete backup.

## Being a good citizen

- one paced request stream (`REQUEST_MIN_INTERVAL`, 0.8s) plus jitter
- image downloads spaced separately and capped at 3 concurrent
- browser `User-Agent`, `Origin` and `Referer` headers
- exponential backoff on 429 and 5xx responses
- results, images and pagination cached, so re-runs cost almost nothing

## HTTP API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/library` | all models with reviews and meta |
| POST | `/api/review` | `{source,id,rating,notes}` (rating 0 clears) |
| GET | `/api/authors` | contents of `authors.txt` |
| POST | `/api/authors` | `{text}` validates and saves `authors.txt` |
| POST | `/api/delete` | `{source,id}` removes one model and its review |
| GET | `/api/undo` | the delete that can still be undone |
| POST | `/api/undo` | restore the last delete |
| POST | `/api/clear` | `{confirm:"DELETE"}` empties the library |
| GET | `/api/thumb/<source>/<id>` | cached thumbnail |
| POST | `/api/command` | `{command}` starts a job, answers its id |
| GET | `/api/job/<id>` | job state, log lines and result |
| GET | `/api/job/active` | the running job, for the background panel |
| GET | `/api/sources` | per-site label, count and session state |
| POST | `/api/login` | opens a site's Chrome login or saves pasted cookies |
| GET | `/api/images/<source>/<id>` | gallery image URLs and the current choice |
| GET | `/api/image` | cached proxy for one candidate image |
| POST | `/api/thumbnail` | `{source,id,url}` chooses the thumbnail |
| POST | `/api/export` | rewrite `data/library.json` |
| GET | `/api/export/download` | download that JSON |

## Adding another site

Create `modelfinder/sources/<site>.py` with a class exposing `name`, `label`,
`whoami()`, `search(query, **kwargs)`, `detail(model_id)`, `resolve_user(ref)`,
`author_models(user_id, **kwargs)` and, for a browser-driven site, `browse(url)`,
normalising results to the column names in `db.upsert_models`. Add `enrich(models)`
when a listing omits fields the model's own record has, and a line in
`modelfinder/links.py` so pasted model links can be catalogued.

Register the class in `SOURCES` and its details (label, origin, login URL, image
hosts, cookie domain and login cookie name) in `SPECS`, both in
`modelfinder/sources/__init__.py`. Add its domain to `DOMAIN_SOURCES` in
`authors.py` if author scans make sense. Sessions and Chrome profiles are named
per site (`auth/<source>_session.json`, `auth/browser_profile_<source>`), and the
tabs, login button, database, JSON export and image cache pick the site up
automatically, since models are keyed by `(source, id)`.
