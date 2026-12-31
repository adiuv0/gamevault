# GameVault Architecture

A guided tour of how GameVault is built — for contributors, future-you,
or anyone forking the project.

For a feature-by-feature user view, see [USER_GUIDE.md](USER_GUIDE.md).
For REST endpoints, see [API_REFERENCE.md](API_REFERENCE.md). For runtime
configuration, see [CONFIGURATION.md](CONFIGURATION.md).

## Stack at a Glance

| Layer | Technology |
|---|---|
| Backend framework | Python 3.12, FastAPI |
| Database | SQLite via aiosqlite (WAL + FTS5) |
| Image processing | Pillow (SDR), imagecodecs + numpy (HDR JXR) |
| HTTP client | httpx (async) |
| HTML parsing | BeautifulSoup + lxml |
| Auth | bcrypt + PyJWT |
| Frontend | React 19 + TypeScript + Vite 7 |
| Styling | Tailwind CSS v4 |
| State | Zustand stores |
| Routing | react-router-dom 7 |
| Virtualized grids | react-virtuoso |
| Desktop app | tkinter (sv-ttk) + pystray, PyInstaller + Inno Setup |
| Container | Multi-stage Docker (node:22-alpine + python:3.12-slim) |

---

## Repository Layout

```
gamevault/
├── backend/                    # FastAPI app
│   ├── main.py                 # App factory, lifespan, router registration, SPA fallback
│   ├── auth.py                 # bcrypt hashing, JWT encoding, require_auth dependency
│   ├── config.py               # Settings (pydantic-settings) singleton
│   ├── database.py             # aiosqlite connection management
│   ├── migrations/             # Schema migrations (m001-m020) + runner
│   ├── version.py              # APP_VERSION, the single backend version source
│   ├── models/                 # Pydantic request/response models
│   ├── routers/                # FastAPI routers (one per feature)
│   └── services/               # Domain logic — DB writes, file I/O, external APIs
├── frontend/                   # React SPA
│   ├── src/
│   │   ├── App.tsx             # Routes
│   │   ├── api/                # Typed API clients (one per backend router)
│   │   ├── components/         # Reusable UI (gallery, games, layout, screenshots, shared, upload)
│   │   ├── lib/                # Constants, types, helpers
│   │   ├── pages/              # Top-level route components
│   │   └── stores/             # Zustand stores (auth, view, import progress)
│   └── vite.config.ts
├── desktop/                    # GameVault Sync, the gaming-PC app (own pyproject + tests)
│   ├── gamevault_sync/         # sources, engine, service, gui, tray, api, state
│   ├── packaging/              # PyInstaller build + Inno Setup installer
│   └── tests/
├── cli/
│   └── gamevault_sync.py       # Old entry point; starts the desktop app
├── tests/                      # pytest suites
├── benchmarks/                 # Large-library gallery benchmark
├── .github/workflows/          # ci, docker-publish, desktop
├── docs/                       # This documentation set
├── Dockerfile                  # Multi-stage build
├── docker-compose.yml          # Example deployment
├── entrypoint.sh               # gosu privilege drop
├── pyproject.toml              # Backend deps + ruff/pytest config
├── requirements.txt            # Mirror of pyproject deps for Docker
└── unraid-template.xml         # Unraid Docker UI template
```

---

## Backend

### Application bootstrap

[`backend/main.py`](../backend/main.py) wires everything:

1. Configure logging (INFO by default; httpx/httpcore quieted to WARNING)
2. Build the FastAPI `app` with a lifespan context manager
3. On startup: ensure data dirs exist, load/generate the JWT secret key,
   `init_db()` (which runs migrations)
4. Mount the router for each feature
5. Mount static frontend assets and an SPA fallback

The lifespan handler also closes the DB on shutdown.

### Routers ↔ Services split

Each feature has a router (HTTP layer) and a service (domain layer).
Routers parse request models, call services, and shape responses.
Services do the actual work — DB writes, filesystem I/O, external HTTP
calls.

| Feature | Router | Service(s) |
|---|---|---|
| Auth | [`routers/auth.py`](../backend/routers/auth.py) | `backend.auth` |
| Games | [`routers/games.py`](../backend/routers/games.py) | `services/game_service.py` |
| Screenshots | [`routers/screenshots.py`](../backend/routers/screenshots.py) | `services/screenshot_service.py` |
| Trash | [`routers/trash.py`](../backend/routers/trash.py) | `services/trash_service.py`, `services/screenshot_delete_service.py` |
| Upload | [`routers/upload.py`](../backend/routers/upload.py) | `services/upload_service.py` |
| Steam Import | [`routers/steam_import.py`](../backend/routers/steam_import.py) | `services/steam_scraper.py`, `services/steam_import_service.py` |
| Special K Import | [`routers/specialk_import.py`](../backend/routers/specialk_import.py) | `services/specialk_import_service.py` |
| Search | [`routers/search.py`](../backend/routers/search.py) | `services/search_service.py` |
| Timeline | [`routers/timeline.py`](../backend/routers/timeline.py) | `services/timeline_service.py` |
| Metadata | [`routers/metadata.py`](../backend/routers/metadata.py) | `services/metadata_service.py` |
| Settings | [`routers/settings.py`](../backend/routers/settings.py) | (inline) |
| Sharing | [`routers/share.py`](../backend/routers/share.py) | `services/share_service.py` |
| Public Gallery | [`routers/gallery.py`](../backend/routers/gallery.py) | reuses `game_service` + `screenshot_service` |

Cross-cutting helpers:

- [`services/filesystem.py`](../backend/services/filesystem.py) — sanitization, directory layout, library size
- [`services/image_processor.py`](../backend/services/image_processor.py) — Pillow-based hash, EXIF, dimensions, and display-derivative generation. Routes HDR sources through `hdr_processor`.
- [`services/hdr_processor.py`](../backend/services/hdr_processor.py) — JXR magic detection + decode (lazy `imagecodecs`), PNG colour encoding (cICP, ICC, sRGB, gAMA) and 16-bit decode, natural/ACES/Reinhard/clip tone-map, sRGB OETF.
- [`services/hdr_redo_service.py`](../backend/services/hdr_redo_service.py) — resumable job that converts the HDR files already in the library again.
- [`services/preview_service.py`](../backend/services/preview_service.py) — durable, resumable preview-cache audits and backfill.
- [`services/backup_service.py`](../backend/services/backup_service.py) — verified SQLite online backups that include committed WAL state without modifying originals.
- [`services/performance_diagnostics.py`](../backend/services/performance_diagnostics.py) — bounded runtime timing aggregates and media-stream instrumentation.

### Authentication flow

`require_auth` is a FastAPI dependency added to the protected routers via
`Depends(require_auth)`. It:

1. Lets through public paths (`/api/auth/*`, `/api/health`,
   `/api/gallery/*`, `/share/*`)
2. Returns immediately if `GAMEVAULT_DISABLE_AUTH=true`
3. Checks for password setup state — sends 403 `setup_required` if no
   password is set yet (except for the `/api/auth/setup` endpoint itself)
4. Reads the JWT from `Authorization: Bearer <token>` or `?token=<jwt>`
   query param (the latter for SSE)
5. Decodes and validates the JWT signature + expiration

The query-string fallback is needed because `EventSource` can't set
custom headers.

Login rate limiting (5 fails / 15 min / IP) lives inside
`routers/auth.py` as a simple in-memory dict — not distributed, but
sufficient for single-instance deployments.

### Database

Connections are task-owned (`backend/database.py`). Each asyncio task
(a request, an import worker) borrows one connection for its lifetime, so
one task's commit or rollback never touches another's work. When the task
ends, uncommitted work is rolled back and the connection goes back to a
small idle pool (8), so requests skip opening a connection and warming
SQLite's page cache. WAL mode lets readers run beside the single writer;
the busy timeout is 5 seconds. Writes that read before they write use
`transaction()` / `@atomic`, which take the writer lock up front with
`BEGIN IMMEDIATE`.

**FTS5.** The schema includes:

- `screenshots_fts_content` — a regular table with mirrored searchable
  columns (rowid = screenshot id)
- `screenshots_fts` — an FTS5 virtual table with `content=screenshots_fts_content`
- Triggers on `_content` insert/delete/update keep the FTS index in sync

`_sync_fts` in `screenshot_service.py` upserts into `_content`; the
triggers do the rest. Search queries use the FTS5 virtual table directly
with BM25 ranking.

**Migrations.** [`migrations/runner.py`](../backend/migrations/runner.py)
maintains an `_migrations` table that tracks which files have been
applied. Each migration is a Python module with an `async upgrade(db)`
function. Migrations run sequentially during `init_db`.

**Trash.** [`services/trash_service.py`](../backend/services/trash_service.py)
moves deleted rows into `trash_items` (one per delete) and `trash_files` (the
screenshot row, its notes and share links as JSON) and leaves every file where it
is. Restoring inserts the rows again under their old ids; ids are never reused.
Files are unlinked only when an item leaves the trash for good, by hand or after 30
days, and only if no live row and no other item uses them. A deleted screenshot
also leaves its hash and Steam id in `deleted_screenshots`, which holds back Sync
and the importers. A deleted game leaves no such record, so it can always be added
again: `bring_back` restores it for `POST /api/games` and both importers, and
`restore_for_upload` when one of its files arrives.

### Performance diagnostics

Runtime diagnostics are deliberately process-local and bounded. Named decorators time
gallery queries, thumbnail/preview generation, and import operations. A pure ASGI
middleware measures media delivery through the final streamed response body and records
bytes sent. Each operation keeps lifetime counts, averages, maxima, slow/error totals,
and a 256-sample window for p50/p95 calculations.

Only fixed stage and operation names are recorded. Request paths, image paths, filenames,
query strings, tokens, and bodies are excluded. Slow operations emit rate-limited,
structured container-log warnings. The authenticated Settings endpoint exposes the same
aggregates; resetting it has no effect on durable data.

### Image pipeline

The big-picture flow for any incoming image:

```
Source (upload / Steam / Special K)
        │
        ▼
[validate_image]  ← magic-byte check; for JXR uses imagecodecs decode
        │
        ▼
[describe_image: format, dimensions, EXIF]  [compute_sha256]
        │
        ▼
   check_duplicate_hash  ← skip if already stored
        │
        ▼
   Save original to library/<game>/screenshots/<filename>
        │
        ▼
[generate_thumbnails_with_hash]
        │
        ├─ if HDR source or 16-bit PNG:
        │     hdr_processor.render()
        │       → decode_jxr / decode_hdr_png
        │       → tone_map, HDR only (algorithm + exposure from app_settings)
        │       → to_8bit_srgb
        │       → encode_hdr_jpeg, JXR with the natural look only (the full-size render)
        │     → resize → JPEG → save to cache widths 300, 800, and 1920
        │
        └─ else: Pillow open → convert RGB → resize → JPEG → save
        │
        ▼
   create_screenshot (DB record + FTS sync + game stats update)
```

The `image_processor` module is synchronous because Pillow is. The async
import services call into it via `asyncio.to_thread` for off-loop
execution.

#### HDR specifics

- **Detection** — JXR by magic bytes (`II\xbc`); HDR PNG by its colour chunks
  (`read_png_encoding`: PQ or HLG). Bit depth says nothing: a 16-bit PNG can be SDR.
- **Decode** — `imagecodecs.jpegxr_decode` returns a numpy array in the
  source's native dtype; `decode_jxr` returns float32 linear scRGB (1.0 = 80 nits).
  `_png_to_scrgb` does the same for PNGs, BT.2020 and P3 colours included.
- **Tone map** — natural / ACES / Reinhard / hard clip (see
  [CONFIGURATION.md](CONFIGURATION.md#algorithm-reference)). The
  algorithm and exposure are read from the in-memory settings cache, which is
  invalidated when preferences change.
- **Encode** — sRGB OETF then `astype(uint8)`.
- **HDR in the viewer** — `encode_hdr_jpeg` writes the full-size render of a JXR as an
  Ultra HDR JPEG: the natural SDR picture plus a gain map. Any failure there leaves
  the SDR render.
- **Memory** — tone mapping works on 64 rows at a time. A 4K JXR peaks at about 450 MB.
- **Original preservation** — the JXR/PNG file is copied untouched to the library.

#### Why imagecodecs is lazy-imported

`imagecodecs` is large (~150 MB on Linux x86_64). It's only needed for
JXR decode, so `_get_imagecodecs()` imports it on first JXR encounter.
Tests that don't decode JXR don't pay the import cost.

### Steam scraping

[`steam_scraper.py`](../backend/services/steam_scraper.py) is a hybrid:

- **Game discovery** — HTML scrape of the Steam Community screenshot
  grid page. The game filter dropdown
  (`#sharedfiles_filterselect_app_filterable`) reveals every game with
  screenshots. With cookies, private screenshots' games are also visible.
- **Per-game screenshots** — Steam Web API
  (`IPublishedFileService/GetUserFiles`) when an API key is available;
  HTML scraping of the grid page as fallback.
- **Critical detail** — query `filetype=4` (the
  `EPublishedFileInfoMatchingFileType` enum) returns `file_url` populated
  with the full-res CDN link. Using `filetype=5` (the response-only
  `EWorkshopFileType` enum) returns results but with empty `file_url`.

Per-screenshot metadata (description, posted date) is parsed from
detail-page HTML when not available via API.

- **Capture time** — neither the API (`time_created`) nor the page
  ("Posted") says when a screenshot was taken, only when Steam posted it,
  and Steam posts a session or several days of them as one batch. The
  image CDN's `Content-Disposition` carries the original file name
  (`<appid>_screenshots_YYYYMMDDHHMMSS_N.jpg`, local time of the capturing
  PC; thumbnails are separate uploads with the same stamp), which
  `capture_time_from_name` turns into `taken_at`. The posted time is kept
  in `screenshots.steam_posted_at`; NULL there marks a row whose capture
  time has not been looked up.
  [`steam_capture_times.py`](../backend/services/steam_capture_times.py)
  looks those up with name-only requests, both in the background job
  `m018` queues and when an import meets a screenshot it already has.
- **Grid thumbnails** — the current grid serves a separate 200px file with
  no resize parameters, so only a thumbnail URL *with* parameters is
  turned into the full image's address; otherwise the detail page is read.

### SSE progress

Three import/upload flows stream progress to the client. Steam and Special K
first create a session and encrypted job payload in one SQLite transaction.
Browser uploads stream request bodies into `/data/upload-staging`, atomically
activate the staging directory, then commit the job and per-file state before
returning a task ID. [`import_job_service.py`](../backend/services/import_job_service.py)
runs both job types through one fair in-process worker and returns interrupted
work to `pending` on startup.

Import logic is idempotent by source ID or content hash. Special K and browser
uploads also reserve their destination filename before copying and adopt an
identical destination or screenshot row left behind by a crash in either commit
window.

Live progress uses a shared pattern:

1. Service holds an in-memory `dict[int, asyncio.Queue]` keyed by session ID
2. The router's progress endpoint reads from the queue and writes
   `text/event-stream`
3. `done` is the terminal event — when the client sees it, it closes
   EventSource
4. Cancellation is a separate `dict[int, bool]` flag the service polls
   between batches

The event queues and cancellation flags remain process-local. Session counters,
upload file state, and job state are durable. Reconnecting after restart first
receives a database-backed snapshot, followed by live events or the terminal
event. Upload staging is removed only after every file reaches a terminal state;
incomplete request bodies that never returned a task ID are cleaned on startup.

This is intentionally simple — no Redis, no broker. The single worker matches
the single-instance, single-user deployment model. A multi-instance deployment
would need an external queue or stronger cross-process claim semantics.

### Special K import

[`specialk_import_service.py`](../backend/services/specialk_import_service.py)
is a filesystem-driven mirror of the Steam importer. Key differences:

- No HTTP client — all I/O is local disk
- Game discovery walks the top-level subdirectories of the configured
  root path
- HDR/SDR detection by extension (`.jxr` always HDR) and folder hint
  (`HDR/` / `SDR/` / `LDR/` / `JXR/` substrings in any path component)
- Game name cleanup heuristic in `_clean_game_name` — strip `.exe`,
  split CamelCase + letter→digit boundaries

The same screenshot pipeline is reused, so HDR thumbnails come for free.

### Metadata cascade

[`metadata_service.py`](../backend/services/metadata_service.py) tries
each provider in order:

1. **Steam Store API** — no key required. Fetches name, description,
   developer, publisher, release date, genres, header image. Only when
   the game has a `steam_app_id`.
2. **SteamGridDB** — requires `steamgriddb_api_key`. Fetches a high-quality
   600×900 cover (preferred over Steam's header image).
3. **IGDB** — requires `igdb_client_id` + `igdb_client_secret`. Fallback
   for non-Steam games or anything Steam doesn't have.

The result is merged onto the game record with a "don't overwrite
existing fields" policy — so manually edited metadata isn't clobbered by
later refreshes.

`fetch_and_apply_metadata` is called after every game is created during
import. `POST /api/metadata/fetch-all` walks every game looking for
incomplete records and fills them in (with internal rate-limiting to be
polite to upstreams).

### Sharing

Tokens are 16-byte URL-safe random strings (`secrets.token_urlsafe(16)`).
The share page (`/share/{token}`) is served by the backend — not the SPA
— so OpenGraph crawlers like Discordbot don't have to execute JavaScript
to see the meta tags.

The share page is a self-contained HTML document built from a
multi-line f-string template in
[`routers/share.py`](../backend/routers/share.py). Inline styles, no
JavaScript, no external assets except the screenshot itself.

---

## Frontend

### Routing

[`App.tsx`](../frontend/src/App.tsx) sets up two route trees:

- `/gallery/*` — public gallery, wrapped in `GalleryShell`, no auth
- everything else — wrapped in `AuthGate` then `AppShell` (sidebar + top bar)

Both shells wrap their routes in `RouteErrorBoundary`, so a render error or a
stale lazy-loaded chunk after a container update shows a reload prompt instead
of a blank page. Unknown paths get a 404 page.

The auth gate redirects to `/login` if there's no token, or to `/setup`
if no password has been created.

### State management

Two Zustand stores in [`stores/`](../frontend/src/stores):

- `authStore` — current JWT, login state. Token mirrors `localStorage`.
- `viewStore` — UI preferences (grid vs list, sort order). Mirrors
  `localStorage`.

Server data is fetched with `useEffect` + `useState`; there is no
client-side query cache.

### Gallery delivery

Admin and public game galleries request 50 logical captures at a time. The
first response includes an opaque, sort-bound cursor; subsequent requests use
keyset pagination while legacy numbered pages remain available. The shared
`VirtualizedScreenshotGrid` uses `react-virtuoso` with window scrolling, so
loaded captures remain available to the viewer but only the visible grid
window and overscan buffer stay mounted in the DOM.

The open capture is in the address (`?capture=<id>`, `useCaptureParam`), on the
game, Timeline, Search and public gallery pages. The viewer steps by id through
`GET /api/screenshots/{id}/order`, so it isn't limited to the pages the grid has
loaded; Search uses its own result order and asks for more near the end.
`useScrollRestoration` returns to the old scroll position on Back and Forward.

The reproducible 10,000-capture benchmark measures both paths. In the
2026-08-19 local verification run, the deepest cursor page had a 17.3 ms
median versus 25.3 ms for the equivalent offset page.

### API clients

One TypeScript module in [`api/`](../frontend/src/api/) per backend
router. Each exports typed functions wrapping fetch + `Authorization`
header. The shared `client.ts` provides:

- `api.get` / `post` / `put` / `delete` — typed JSON requests
- `api.uploadFiles` — multipart/form-data with progress callbacks (for
  the upload page)
- `api.connectSSE` — generic EventSource helper
- `tokenQs()` — returns `?token=<jwt>` for SSE/img URLs

### Pages

| Route | Component | Purpose |
|---|---|---|
| `/` | [`LibraryPage`](../frontend/src/pages/LibraryPage.tsx) | Game grid/list, "Add Game", "Fix Metadata", "Clean Up Empty" |
| `/games/:id` | [`GamePage`](../frontend/src/pages/GamePage.tsx) | One game's screenshots + metadata |
| `/timeline` | [`TimelinePage`](../frontend/src/pages/TimelinePage.tsx) | Day-grouped chronological view |
| `/upload` | [`UploadPage`](../frontend/src/pages/UploadPage.tsx) | Drag-and-drop with SSE progress |
| `/import/steam` | [`SteamImportPage`](../frontend/src/pages/SteamImportPage.tsx) | 3-step wizard |
| `/import/specialk` | [`SpecialKImportPage`](../frontend/src/pages/SpecialKImportPage.tsx) | 3-step filesystem importer |
| `/search` | [`SearchPage`](../frontend/src/pages/SearchPage.tsx) | FTS5 search + filters |
| `/settings` | [`SettingsPage`](../frontend/src/pages/SettingsPage.tsx) | All runtime config |
| `/login` / `/setup` | [`LoginPage`](../frontend/src/pages/LoginPage.tsx) | Combined screen |
| `/gallery/...` | [`pages/gallery/*`](../frontend/src/pages/gallery/) | Public gallery |

### Theme

Tailwind v4 is configured in [`index.css`](../frontend/src/index.css)
with CSS custom properties for the dark theme. Color tokens follow a
semantic naming pattern (`bg-bg-primary`, `text-text-secondary`,
`border-border`, `accent-primary` / `success` / `warning` / `danger`).
There's no light theme.

---

## Desktop app: GameVault Sync

[`desktop/gamevault_sync`](../desktop/gamevault_sync) is a tkinter app (sv-ttk
theme, pystray tray icon) shipped as a PyInstaller build with an Inno Setup
installer. It replaced the single-file `cli/gamevault_sync.py`, which now just
starts it. The pieces:

- **`sources`** finds Steam (registry, then common paths) and Special K
  (SKIF's registry path, the real Documents folder, install folders), then
  lists captures with `os.scandir`, statting files but not reading them.
  Steam: every account's `userdata/<id>/760/remote/<appid>/screenshots/`;
  names come from `appmanifest_*.acf` across all libraries in
  `libraryfolders.vdf`, and non-Steam games are named from the binary
  `shortcuts.vdf`. Special K: each folder under `Profiles` is a game, with
  `.png`/`.jxr` collected recursively and the folder name cleaned like the
  server's importer does. Each file gets a `taken_at_hint` from
  `screenshots.vdf`, the file name, or its modified time.
- **`state`** is a small SQLite file remembering, per path, size, mtime,
  SHA-256 and status (`synced`, `rejected`). Unchanged files are skipped
  without being opened; a synced file is never sent again, so deletions in
  GameVault stick. There is one file per server, named by the `instance` id
  from `GET /api/health`, so a new address for the same server keeps it and
  another server (or a one-off `--sync-once` against one) never touches it.
  Uploads that fail for a reason that may pass get a `retry_at` that grows
  from 1 minute to 6 hours; only "not an image", "unsupported format", 400,
  413, 415 and 422 mark a file `rejected`. A damaged file is renamed
  `.corrupt-…` and started fresh.
- **`engine`** runs one pass: scan, hash only new or changed files (skipping
  any modified in the last 3 s), `POST /api/screenshots/check-hashes` in
  batches of 500, resolve each game that has new files (cached), then upload
  newest first with two workers through `POST /api/upload/sync`, whose
  `uploaded`/`skipped`/`errors` lists say whether a file was stored, already
  there, or refused.
  - Steam games resolve with `GET /api/games/by-steam-appid/{id}?name=…`,
    passing the local name for when the server can't reach the Steam store.
  - Special K and non-Steam games resolve with `POST /api/games/by-name`.
- **`service`** loops in a background thread, by default every 60 s. It backs
  off while the server is unreachable, stops on a 401 ("signed out"), and does
  a counting-only pass until the user confirms the first sync.
- **`gui`/`tray`** read the service's status snapshot on a 250 ms timer, so
  no Tk call ever happens off the main thread. A failing command or callback
  is logged and shown, and never stops the timer. Quitting hides the window
  at once, gives a running upload 3 s, then ends the process.
- **Single instance**: a `Local\GameVaultSync` mutex on Windows (a localhost
  socket elsewhere) keeps one copy running; a second launch asks the first,
  over that socket, to show its window.
- **HTTPS** is verified against the OS certificate store (`truststore`). An
  address typed without `http://` gets https only, unless it looks like a home
  network or Tailscale name, so the password never falls back to plain http
  over the internet.

**Sign-in** is a device token, not the browser JWT. `POST
/api/auth/devices/pair` takes the password and returns a `gvd_…` token,
stored as a SHA-256 hash in `device_tokens` (`m016`). `require_auth`
recognises the prefix and allows such tokens only on the five sync endpoints
(plus `DELETE /api/auth/devices/current` to sign out), from the
`Authorization` header only. Tokens never expire. They are revoked one by one
from Settings, all at once when the password changes, and replaced when the
same install (a random `install_id` the app keeps) pairs again.

### Why two Special K paths?

There are two distinct ways to import Special K screenshots:

| Path | Reads from | Use when |
|---|---|---|
| **Web UI: Special K Import page** | Server-side filesystem | GameVault and Special K both run on the same machine, or you have a bind-mount |
| **GameVault Sync app** | Gaming-PC filesystem | GameVault runs remotely (e.g. Unraid) and can't see your gaming PC's drives |

They produce identical library entries (same hash dedup, same metadata
shape). Pick whichever matches your deployment topology.

---

## Testing

Tests live in [`tests/`](../tests). Run with:

```bash
pip install -e ".[dev]"
python -m pytest tests/ -v
```

[`conftest.py`](../tests/conftest.py) overrides env vars before any
backend module imports, redirecting paths to a `tempfile.mkdtemp()`
directory and disabling auth so tests can hit endpoints freely.

Test files, roughly by area:

- **Core** — [`test_core_services.py`](../tests/test_core_services.py)
  (DB init, schema, FTS, filesystem, image processing, auth, search,
  timeline), [`test_phase6_share_settings.py`](../tests/test_phase6_share_settings.py)
- **Steam** — [`test_steam_parsers.py`](../tests/test_steam_parsers.py)
  (HTML fixtures), [`test_steam_capture_times.py`](../tests/test_steam_capture_times.py)
- **HDR and images** — `test_hdr_conversion.py`, `test_hdr_jpeg.py`, `test_specialk_hdr.py`, `test_full_render.py`,
  `test_preview_cache.py`, `test_tone_map_cache.py`
- **Captures and duplicates** — `test_capture_primary.py`,
  `test_duplicate_review.py`, `test_game_merge.py`
- **Imports and uploads** — `test_durable_import_jobs.py`,
  `test_durable_upload_jobs.py`, `test_import_hardening.py`
- **Performance** — `test_performance_foundation.py`,
  `test_performance_diagnostics.py`, `test_cursor_pagination.py`,
  `test_large_library_benchmark.py`
- **Security** — `test_security_phase1.py` to `phase3`, `test_device_tokens.py`
- **Releases** — [`test_release_recovery.py`](../tests/test_release_recovery.py)
  upgrades a fixture database from every shipped release
  (`SUPPORTED_RELEASE_SCHEMAS`) and checks that every version surface agrees;
  `test_audit_regressions.py`, `test_review_regressions.py` and
  `test_release_1_2_2.py` pin fixed bugs.
- [`test_phase4_steam_import.py`](../tests/test_phase4_steam_import.py),
  [`test_phase5_metadata_timeline.py`](../tests/test_phase5_metadata_timeline.py)
  — legacy standalone runners, excluded from pytest collection; run them
  with `python tests/test_phaseN_*.py`.

`pytest -q` runs about 400 tests. The desktop app has its own suite in
`desktop/tests`, and the frontend has Playwright tests in `frontend/e2e`.
CI ([`ci.yml`](../.github/workflows/ci.yml)) runs all of them plus lint and
an image build; a passing run on `main` publishes the Docker image.
[`security.yml`](../.github/workflows/security.yml) runs `pip-audit`,
`npm audit` and a Trivy scan separately, so a new advisory for a dependency
is reported without blocking a release.

---

## Releases

The version lives in `backend/version.py`, `pyproject.toml`, and
`frontend/package.json` / `package-lock.json` (the sidebar reads it from
`package.json` at build time). A test fails if they disagree, if
`CHANGELOG.md` has no heading for the version, or if the health example in
`API_REFERENCE.md` is stale. A release that adds a migration also adds the
previous version to `SUPPORTED_RELEASE_SCHEMAS`.

[`docker-publish.yml`](../.github/workflows/docker-publish.yml) runs after CI
passes on `main` and pushes `adiuv0/gamevault:latest` and `:sha-<commit>`,
plus `:<version>` the first time a version ships.
[`desktop.yml`](../.github/workflows/desktop.yml) builds GameVault Sync on
Windows and, for `v*` tags, attaches the installer and portable exe to the
GitHub release.

---

## Docker Build

Multi-stage:

1. **`frontend-builder`** — `node:22-alpine`, runs `npm ci` then `npm run
   build`, leaves the built SPA in `frontend/dist/`.
2. **Production image** — `python:3.12-slim`, installs system libs
   (`libjpeg62-turbo-dev`, `libpng-dev`, `libwebp-dev`, `libxml2-dev`,
   `libxslt1-dev`, `gosu`), pip-installs from `requirements.txt`, copies
   the backend code and the built frontend, creates a non-root
   `gamevault` user.

`entrypoint.sh` runs as root, makes sure `/data` and `/data/library` belong
to the gamevault user, then `exec gosu gamevault "$@"`. The recursive
`chown -R /data` only runs when those top-level folders are not owned yet
(first start, or a volume copied in as another user) or when
`GAMEVAULT_FORCE_CHOWN=true`, because walking every library file spins up
Unraid's array disks on each start.

The `imagecodecs` wheel (~50–150 MB) is the heaviest dependency — bundles
its own native libs so no apt packages are needed for it. Rest of Pillow
needs the libjpeg/libpng/libwebp packages.

---

## Hot Spots — where to start reading

If you're new to the code, this is the order I'd recommend:

1. [`backend/main.py`](../backend/main.py) — see how the app is composed
2. [`backend/services/screenshot_service.py`](../backend/services/screenshot_service.py)
   — central CRUD with FTS sync
3. [`backend/services/image_processor.py`](../backend/services/image_processor.py)
   + [`hdr_processor.py`](../backend/services/hdr_processor.py) — the
   pipeline most data flows through
4. [`backend/services/specialk_import_service.py`](../backend/services/specialk_import_service.py)
   or [`steam_import_service.py`](../backend/services/steam_import_service.py)
   — how SSE-progressed bulk operations are structured
5. [`frontend/src/pages/SpecialKImportPage.tsx`](../frontend/src/pages/SpecialKImportPage.tsx)
   — how the frontend consumes SSE
6. [`frontend/src/pages/SettingsPage.tsx`](../frontend/src/pages/SettingsPage.tsx)
   — patterns for runtime preferences

---

## Known Constraints + Future Work

- **Single-user.** All endpoints assume one logical user. Adding
  multi-user would require schema changes (per-screenshot ownership) and
  auth changes (separate sessions, role checks).
- **Single-instance.** Progress queues + cancel flags + login rate
  limiting are in-process. Scaling beyond one process means
  externalizing all three (Redis pub/sub for SSE, persistent storage for
  rate limiting).
- **No per-screenshot tags.** Earlier schemas had unused `tags` and
  `screenshot_tags` tables; they were dropped in m005. Adding tags later
  means a new migration plus router/service/UI work.
- **JXR EXIF.** `imagecodecs` doesn't expose JXR IFD metadata, so JXR
  uploads have no EXIF data and `taken_at` falls back to file mtime.
