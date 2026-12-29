# GameVault

[![CI](https://github.com/adiuv0/gamevault/actions/workflows/ci.yml/badge.svg)](https://github.com/adiuv0/gamevault/actions/workflows/ci.yml)
[![Docker Hub](https://img.shields.io/docker/v/adiuv0/gamevault?sort=semver&label=docker)](https://hub.docker.com/r/adiuv0/gamevault)

Self-hosted game screenshot manager. Import your Steam screenshots, back up Steam and Special K captures from your gaming PC automatically, upload manually, annotate, search, and share — all from a dark, gaming-themed web UI built for Unraid.

The current release is **1.3.0** ([changelog](CHANGELOG.md)). Updating? Read [Updating](#updating) first: several releases include one-way database migrations.

## Features

- **Steam Import** — bulk-import screenshots from your Steam Community profile with live progress tracking, dated by when each screenshot was taken rather than when Steam uploaded it
- **Special K & HDR** — imports Special K captures, and shows JPEG XR and 16-bit PNG HDR screenshots through tone-mapped thumbnails and previews, with JXR captures in real HDR on HDR screens
- **One capture, several files** — Steam's JPG and Special K's JXR/PNG of the same moment are kept together as one capture, with a review queue for possible duplicates
- **Manual Upload** — drag-and-drop upload with automatic thumbnail generation and EXIF metadata extraction
- **GameVault Sync** — a Windows tray app that backs up new Steam and Special K screenshots from your gaming PC on its own; sign in once with your password ([desktop/README.md](desktop/README.md))
- **Game Library** — grid and list views, cover art, per-game screenshot counts, and metadata from Steam/SteamGridDB/IGDB
- **Viewer** — steps through every capture of a game, zooms to actual size, has an address for each capture you can bookmark or send, and works by mouse, touch or [keys](#viewer-keys)
- **Annotations** — rich text editor (Markdown) for adding notes to any screenshot
- **Full-Text Search** — FTS5-powered search across game names, filenames, descriptions, and annotations with BM25 ranking
- **Timeline View** — browse captures by day and play session, with streaks, a clickable capture calendar, most captured games, "on this day" and an hour-of-day chart
- **Share Links** — generate public links with OpenGraph and Twitter Card meta tags for rich previews on Discord, Slack, etc.
- **Public Gallery** — a read-only `/gallery` for visitors, showing the games you leave marked public (new games start public)
- **Trash with Undo** — deleted games and screenshots can be brought back for 30 days, and adding a deleted game again restores it
- **Single-User Auth** — JWT-based authentication with password setup, change, and optional disable for LAN-only setups; GameVault Sync signs in with its own revocable device token
- **Metadata Cascade** — automatic game metadata fetching from Steam Store API, SteamGridDB, and IGDB
- **Built for big libraries** — keyset-paginated, virtualized galleries; Timeline and Search stay in the milliseconds at 10,000 captures ([benchmark](docs/PERFORMANCE_BASELINE.md))

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.12, FastAPI, aiosqlite (SQLite + WAL + FTS5) |
| Frontend | React 19, TypeScript, Vite 7, Tailwind CSS v4, Zustand, react-virtuoso |
| Image Processing | Pillow, imagecodecs (JPEG XR), NumPy |
| Steam Scraping | httpx, BeautifulSoup4, lxml |
| Auth | bcrypt, PyJWT |
| Desktop app | Python, tkinter (sv-ttk), pystray, PyInstaller |
| Container | Multi-stage Docker (Node 22 alpine + Python 3.12 slim) |

## Quick Start

### Docker Compose

```yaml
services:
  gamevault:
    image: adiuv0/gamevault:latest
    container_name: gamevault
    restart: unless-stopped
    ports:
      - "8080:8080"
    volumes:
      - ./data:/data
    environment:
      - GAMEVAULT_SECRET_KEY=your-random-secret-key-here
      - GAMEVAULT_BASE_URL=http://localhost:8080
      - TZ=America/Chicago
```

```bash
docker compose up -d
```

Then open `http://localhost:8080` and set your password on first visit.

### Docker Run

```bash
docker run -d \
  --name gamevault \
  -p 8080:8080 \
  -v ./data:/data \
  -e GAMEVAULT_SECRET_KEY=your-random-secret-key-here \
  -e GAMEVAULT_BASE_URL=http://localhost:8080 \
  adiuv0/gamevault:latest
```

### Unraid

An XML template is included for Unraid's Docker UI. See [Unraid Installation](#unraid-installation) below.

## Configuration

All configuration is done through environment variables:

### Required

| Variable | Description |
|----------|-------------|
| `GAMEVAULT_SECRET_KEY` | Random string for JWT signing. Generate with: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `GAMEVAULT_BASE_URL` | Public URL for share links (e.g., `https://screenshots.yourdomain.com`) |

### Optional — API Keys

These enable richer game metadata and cover art. Add them anytime from the Settings page.

| Variable | Description | Get one at |
|----------|-------------|-----------|
| `GAMEVAULT_STEAM_API_KEY` | Steam Web API key for game metadata | [steamcommunity.com/dev/apikey](https://steamcommunity.com/dev/apikey) |
| `GAMEVAULT_STEAMGRIDDB_API_KEY` | Community-curated cover art | [steamgriddb.com/profile/preferences/api](https://www.steamgriddb.com/profile/preferences/api) |
| `GAMEVAULT_IGDB_CLIENT_ID` | IGDB/Twitch client ID (non-Steam games) | [api-docs.igdb.com](https://api-docs.igdb.com/#getting-started) |
| `GAMEVAULT_IGDB_CLIENT_SECRET` | IGDB/Twitch client secret | Same as above |

### Optional — Tuning

| Variable | Default | Description |
|----------|---------|-------------|
| `GAMEVAULT_DISABLE_AUTH` | `false` | Disable password auth (LAN-only setups) |
| `GAMEVAULT_IMPORT_RATE_LIMIT_MS` | `1000` | Delay between Steam requests during import |
| `GAMEVAULT_IMPORT_CONCURRENCY` | `2` | Images decoded at once per imported game (1-16); each large JXR needs about 450 MB while decoding |
| `GAMEVAULT_MAX_UPLOAD_SIZE_MB` | `512` | Per-file upload limit in MiB, including HDR originals |
| `GAMEVAULT_MAX_UPLOAD_BATCH_SIZE_MB` | `8192` | Whole multipart request limit in MiB |
| `GAMEVAULT_MAX_UPLOAD_FILES` | `200` | Maximum files in one upload batch |
| `GAMEVAULT_THUMBNAIL_QUALITY` | `85` | JPEG quality for thumbnails (1-100) |
| `GAMEVAULT_PREVIEW_MAX_WIDTH` | `1920` | Width of the viewer's preview image (800-7680); originals are untouched |
| `GAMEVAULT_THUMBNAIL_DIR` | `/data/cache/thumbnails` | Fast local storage for generated thumbnails |
| `GAMEVAULT_TOKEN_EXPIRY_DAYS` | `30` | Browser login token lifetime |
| `GAMEVAULT_CORS_ORIGINS` | empty | Extra allowed origins, comma-separated, if the UI is served from another host |
| `GAMEVAULT_SPECIALK_ALLOWED_ROOTS` | empty | Folders the server-side Special K importer may scan; required when auth is disabled |
| `GAMEVAULT_FORCE_CHOWN` | `false` | Re-own every file under `/data` on start (only needed after copying files in as root) |
| `TZ` | `UTC` | Container timezone |

Every variable, plus the preferences stored in the database, is described in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Volumes

| Container Path | Purpose |
|---------------|---------|
| `/data` | Database (`gamevault.db`), generated-thumbnail cache, config |
| `/data/library` | Full-size screenshot files, organized by game |

You can mount `/data/library` separately if you want screenshots on a different drive or array:

```yaml
volumes:
  - /mnt/user/appdata/gamevault:/data
  - /mnt/user/screenshots:/data/library
```

Keep `/data/cache/thumbnails` on SSD-backed appdata. Existing installations can
move legacy thumbnails there from **Settings > Library Stats > Migrate thumbnails**.

## Unraid Installation

1. Go to **Docker** tab in the Unraid web UI
2. Click **Add Container**
3. Set **Repository** to `adiuv0/gamevault:latest`
4. Use the included [`unraid-template.xml`](unraid-template.xml) or manually configure:
   - **Port**: 8080 (pick another host port, such as 8088, if another container already uses 8080)
   - **App Data**: `/mnt/user/appdata/gamevault` -> `/data`
   - **Library**: `/mnt/user/screenshots/gamevault` -> `/data/library`
   - **Secret Key**: your generated key
   - **Base URL**: the address you open GameVault at, including the host port (for example `http://192.168.1.100:8088`); share links are built from it
5. Click **Apply**

All API keys and tuning parameters are available as fields in the Unraid Docker UI when using the template (tuning fields sit under **Show more settings**).

## Updating

`:latest` always points at the newest release, so on Unraid an update is **Force Update** on the container. From 1.5.1 on, the server backs up its database to `/data/backups` before an update changes it, so there is nothing to do first. When updating *from* 1.5.0 or older, you can take that backup yourself:

```bash
docker exec gamevault python -m backend.backup create /data/backups
```

Migrations run by themselves at startup; some follow-up work (regrouping captures in 1.2.0, correcting Steam capture dates in 1.2.3) continues in the background. After updating to 1.2.0 or later from an older release, run **Settings > Repair image cache** once so JPEG XR and TIFF captures get full-size renders. [docs/MIGRATIONS.md](docs/MIGRATIONS.md) lists every supported upgrade path and how to roll back.

## Viewer Keys

| Key | Does |
| --- | --- |
| Left / Right | Previous / next capture |
| `F` | Mark as favourite |
| `I` | Show details and the note |
| `H` | Switch between the files of a capture (JPG, JXR, PNG) |
| `Z`, `+`, `-`, `0` | Zoom to actual size, in, out, back to fit |
| Delete | Move the capture to the trash |
| Esc or Back | Close |

With a mouse, click or scroll to zoom and drag to look around. On a phone, swipe sideways to step, pinch or double-tap to zoom, and swipe down to close.

## GameVault Sync

GameVault Sync is a small Windows tray app for the gaming PC. It finds Steam and Special K screenshot folders on its own, uploads new captures (newest first) and never re-sends a file it already synced, so deleting a screenshot in GameVault sticks. Download `GameVaultSync-Setup.exe` (or the portable `GameVaultSync.exe`) from the [latest release](https://github.com/adiuv0/gamevault/releases/latest), run it, and sign in with your GameVault address and password. See [desktop/README.md](desktop/README.md) for details.

## Steam Import

The Steam Import wizard walks you through 3 steps:

1. **Account** — enter your Steam ID or profile URL. A Steam Web API key saved in Settings makes the import faster and more reliable; without one GameVault reads your screenshot pages instead. The `steamLoginSecure` and `sessionid` cookies are optional and only needed to reach private screenshots
2. **Game Selection** — pick which games to import
3. **Import** — watch live progress with per-game and overall progress bars

The importer handles:
- Rate limiting (configurable, default 1 req/sec)
- Duplicate detection by Steam screenshot ID and file hash
- Capture dates read from Steam's original file names (posted dates only as a fallback)
- Mature content gates
- Import cancellation
- Automatic thumbnail generation

## Data & Backups

Original screenshots and application state normally live in the `/data` volume.

For a verified live snapshot of the database and effective secret key:

```bash
docker exec gamevault python -m backend.backup create /data/backups
docker exec gamevault python -m backend.backup verify /data/backups/<bundle-name>
```

This uses SQLite's online backup API, includes committed WAL data, and does not
modify the source database. It intentionally excludes original images, generated
previews, and upload staging. The command refuses to publish a snapshot while a
browser upload is unfinished.

For a complete backup including irreplaceable originals, stop the container and
copy the whole data volume:

```bash
docker stop gamevault
cp -r ./data ./data-backup-$(date +%Y%m%d)
docker start gamevault
```

Do not copy `gamevault.db` by itself while the app is running. See
[Migration and Recovery Notes](docs/MIGRATIONS.md) for restoration and rollback.

## Building from Source

```bash
git clone https://github.com/adiuv0/gamevault.git
cd gamevault

# Build Docker image
docker build -t gamevault .

# Or run locally for development
cd frontend && npm install && npm run dev &
# (the dev server proxies /api to port 8080, so run the backend there)
cd .. && pip install -e ".[dev]" && uvicorn backend.main:app --reload --port 8080
```

## Publishing

Every push to `main` that passes CI publishes `adiuv0/gamevault:latest` and
`:sha-<commit>` to Docker Hub (`.github/workflows/docker-publish.yml`), plus
`:<version>` the first time that version from `backend/version.py` ships. It needs
a Docker Hub read/write access token in the `DOCKERHUB_TOKEN` repository secret;
without one the workflow skips the push. After a merge, a force update in Unraid
pulls the new image.

## Running Tests

```bash
pip install -e ".[dev]"

# Main test suite (about 400 tests)
python -m pytest tests/ -q

# Legacy standalone scripts, kept out of pytest collection
python tests/test_phase4_steam_import.py
python tests/test_phase5_metadata_timeline.py

# Desktop app
cd desktop && pip install -r requirements.txt pytest && python -m pytest -q

# Frontend lint, build and browser tests
cd frontend && npm ci && npm run lint && npm run build && npm run test:e2e
```

CI runs all of these on every pull request. A separate Security workflow runs `pip-audit`, `npm audit` and a Trivy scan of the Docker image, so a new advisory is visible without blocking a release.

## Documentation

Reference docs live in [docs/](docs/README.md):

- [Changelog](CHANGELOG.md) — what's in each release
- [User Guide](docs/USER_GUIDE.md) — every feature walked through end-to-end
- [Configuration](docs/CONFIGURATION.md) — env vars, DB-stored preferences, backups
- [API Reference](docs/API_REFERENCE.md) — every REST endpoint
- [Architecture](docs/ARCHITECTURE.md) — how the code is organized
- [Migrations and recovery](docs/MIGRATIONS.md) — upgrade paths, backups, rollback
- [GameVault Sync](desktop/README.md) — the Windows tray app

## License

[MIT](LICENSE)
