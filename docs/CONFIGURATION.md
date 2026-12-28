# GameVault Configuration Reference

Two layers of configuration:

1. **Environment variables** (`GAMEVAULT_*`) — set at container start, used
   for paths, secrets, and tuning.
2. **`app_settings` DB table** — runtime preferences set via the web UI
   (API keys, Special K path, tone-map settings, password hash).

DB values **override** env vars when both are set for the same key.

For installation see the main [README.md](../README.md). For per-feature
behavior see [USER_GUIDE.md](USER_GUIDE.md).

---

## Environment Variables

All env vars use the `GAMEVAULT_` prefix and are loaded by `pydantic-settings`
in [backend/config.py](../backend/config.py). They can also be set via a
`.env` file in the project root.

### Required (effectively)

| Variable | Default | Notes |
|---|---|---|
| `GAMEVAULT_SECRET_KEY` | auto-generated on first run | JWT signing key and key material for encrypted pending-import payloads. If left default, GameVault generates a random 32-byte hex key on first boot and persists it to `/data/.secret_key` so tokens and queued imports survive restarts. Set this explicitly to a long random value (e.g. `python -c "import secrets; print(secrets.token_hex(32))"`) for production deployments. Do not change it while import jobs are pending. |
| `GAMEVAULT_BASE_URL` | `http://localhost:8080` | Public URL for share links. Set to your real public URL or share previews on Discord/Slack/etc. won't work. |

### Paths

| Variable | Default | Notes |
|---|---|---|
| `GAMEVAULT_DATA_DIR` | `/data` | Holds `gamevault.db`, `.secret_key`, cache, and library by default. |
| `GAMEVAULT_LIBRARY_DIR` | `/data/library` | Per-game original screenshots and metadata. Mount on a separate drive or array for large collections. |
| `GAMEVAULT_THUMBNAIL_DIR` | `/data/cache/thumbnails` | Generated 300px, 800px, and large-preview JPEGs. Keep this on fast local or SSD-backed appdata storage. |
| `GAMEVAULT_DB_PATH` | `/data/gamevault.db` | SQLite database file (WAL mode). |

### Authentication

| Variable | Default | Notes |
|---|---|---|
| `GAMEVAULT_DISABLE_AUTH` | `false` | If `true`, all auth checks are skipped. Only safe behind a trusted reverse proxy that does its own auth. |
| `GAMEVAULT_TOKEN_EXPIRY_DAYS` | `30` | JWT lifetime. Tokens are not revocable, so shorter is more secure if you don't have separate session management. |

### Optional API Keys

These can also be set in the UI (Settings → API Keys). DB-stored values
take precedence over env vars.

| Variable | Purpose |
|---|---|
| `GAMEVAULT_STEAM_API_KEY` | Steam Web API key. Faster screenshot discovery + richer Steam Store metadata. |
| `GAMEVAULT_STEAMGRIDDB_API_KEY` | High-quality cover art from SteamGridDB. |
| `GAMEVAULT_IGDB_CLIENT_ID` | Twitch/IGDB client ID for non-Steam metadata. |
| `GAMEVAULT_IGDB_CLIENT_SECRET` | Twitch/IGDB client secret. |

### Tuning

| Variable | Default | Notes |
|---|---|---|
| `GAMEVAULT_IMPORT_RATE_LIMIT_MS` | `1000` | Delay between Steam HTML requests during import. Lower = faster but may hit Steam's rate limiter. |
| `GAMEVAULT_IMPORT_CONCURRENCY` | `2` | Screenshots processed at once per Steam or Special K game (1-16). Each slot decodes one image, so raise it on hosts with spare cores and RAM; large JXR files need roughly 200 MB each while decoding. |
| `GAMEVAULT_MAX_UPLOAD_SIZE_MB` | `512` | Per-file upload limit in MiB, enforced during multipart parsing. |
| `GAMEVAULT_MAX_UPLOAD_BATCH_SIZE_MB` | `8192` | Total multipart request limit in MiB, including form overhead. |
| `GAMEVAULT_MAX_UPLOAD_FILES` | `200` | Maximum files per multipart request. |
| `GAMEVAULT_THUMBNAIL_QUALITY` | `85` | JPEG quality (1-100) for generated thumbnails. |
| `GAMEVAULT_PREVIEW_MAX_WIDTH` | `1920` | Maximum width of the browser viewer derivative (800-7680). Originals are unaffected. |
| `GAMEVAULT_CORS_ORIGINS` | `""` | Comma-separated list of additional origins beyond the localhost defaults. Required if you serve the frontend from a different host than the backend. |
| `GAMEVAULT_SPECIALK_ALLOWED_ROOTS` | `""` | Comma-separated absolute paths the Special K importer is allowed to scan. **Required when `GAMEVAULT_DISABLE_AUTH=true`** — otherwise the endpoint refuses with HTTP 403. When auth is enabled, an empty value falls back to "any path" for backward compatibility. See [Special K import safety](#special-k-import-safety) below. |
| `GAMEVAULT_FORCE_CHOWN` | `false` | `true` re-owns every file under `/data` on start. Normally only needed after copying files into the library as root; see [Entrypoint behavior](#entrypoint-behavior). |
| `TZ` | `UTC` | Container timezone. Affects timestamps in logs and the `taken_at` displayed in the UI. |

### Auto-managed

These are set automatically and rarely need overriding:

- `GAMEVAULT_DATA_DIR`, `GAMEVAULT_LIBRARY_DIR`, `GAMEVAULT_THUMBNAIL_DIR`, `GAMEVAULT_DB_PATH` are
  baked into the Docker image.

---

## DB-stored Preferences (`app_settings` table)

Schema: `(key TEXT PRIMARY KEY, value TEXT NOT NULL)`. Managed via the
Settings page and the `PUT /api/settings/preferences` /
`PUT /api/settings/api-keys` endpoints — don't write directly.

### Preferences (set via `PUT /api/settings/preferences`)

| Key | Type | Range / Values | Default | Notes |
|---|---|---|---|---|
| `specialk_path` | string | any path | `""` | Pre-fills the Special K Import page. Server-side path. |
| `tone_map_algorithm` | enum | `reinhard` \| `aces` \| `clip` | `reinhard` | Used when generating SDR thumbnails for HDR sources. |
| `tone_map_exposure` | float | `0.05` – `8.0` | `1.0` | Multiplier applied before tone-mapping. |

Tone-map settings are read by [`image_processor.py`](../backend/services/image_processor.py)
from an in-memory cache that is invalidated when preferences change. Changes take
effect on the next display derivative generated; existing thumbnails and previews
are not regenerated automatically.

### API Keys (set via `PUT /api/settings/api-keys`)

| Key | Notes |
|---|---|
| `steam_api_key` | Plain-text storage. |
| `steamgriddb_api_key` | "" |
| `igdb_client_id` | "" |
| `igdb_client_secret` | "" |

The `get_effective_key(name)` helper reads the DB first, then falls back
to the matching env var on the `Settings` Pydantic object. Used wherever
metadata or scraping code needs an API key.

### Runtime Performance Data

The Settings page displays process-local timing aggregates for gallery queries, media
delivery, image processing, and imports. Collection is always bounded to 256 recent
samples per named operation for percentiles and resets when the process restarts or the
Settings reset control is used. It is not stored in SQLite and contains no image paths,
filenames, query strings, tokens, or request bodies.

The **Typical** column is p95: 95 percent of recent samples completed at or below that
duration. A row is highlighted when p95 exceeds the operation's threshold or a recent
sample recorded an error. Slow operations also appear in container logs as rate-limited,
structured `slow_operation` warnings.

### Auth-managed

- `auth_password_hash` — bcrypt hash of the user's password. Set by
  `POST /api/auth/setup` and `POST /api/auth/change-password`. Cleared
  only by direct DB manipulation.

---

## Tone Mapping in Practice

Setting `tone_map_algorithm` and `tone_map_exposure` only affects future
thumbnail generation. To regenerate existing thumbnails after changing
these settings, you currently need to:

1. Note the IDs of the screenshots you want to regenerate
2. Download the originals, then delete the entries and empty the Trash (a copy
   still in the Trash comes back with its old thumbnails)
3. Re-import or re-upload the originals

A bulk-regeneration endpoint is not implemented (yet). If you want one,
file an issue.

### Algorithm reference

| Algorithm | Formula | Behavior |
|---|---|---|
| `reinhard` | `x / (1 + x)` | Soft rolloff. `0 → 0`, `1 → 0.5`, `∞ → 1`. The default. |
| `aces` | Narkowicz approximation | Filmic curve, slightly more contrast and saturation. |
| `clip` | `min(x, 1.0)` | Hard clip. Fastest, blows highlights. |

After tone-mapping, the linear-ish output is encoded with the sRGB OETF
(industry-standard for SDR displays).

---

## Library Layout on Disk

```
{GAMEVAULT_DATA_DIR}/                                # default /data
├── gamevault.db                                     # SQLite (WAL)
├── gamevault.db-wal                                 # WAL log
├── gamevault.db-shm                                 # WAL shared memory
├── .secret_key                                      # auto-generated JWT key
├── upload-staging/                                  # active browser-upload jobs
├── library/                                         # GAMEVAULT_LIBRARY_DIR
│   ├── Cyberpunk 2077/
│   │   ├── screenshots/
│   │   │   ├── Cyberpunk 2077 2025_01_03 14_22.jpg
│   │   │   ├── steam_3041234567890123.jpg           # from Steam import
│   │   │   ├── specialk_20251204_201822_001.jxr    # from Special K import
│   │   │   └── specialk_20251204_201833_002.png
│   │   ├── metadata/                                # reserved, currently unused
│   │   └── cover.jpg                                # auto-fetched cover
│   └── Elden Ring/
│       └── ...
├── cache/thumbnails/                                # GAMEVAULT_THUMBNAIL_DIR
│   └── Cyberpunk 2077/
│       ├── 300/                                     # grid cards
│       ├── 800/                                     # responsive grid images
│       └── 1920/                                    # bounded viewer previews
└── ...
```

The `screenshots/` directory holds the **original** files at their native
format and resolution. `GAMEVAULT_THUMBNAIL_DIR` holds disposable SDR JPEG
derivatives shown in the UI. HDR JXR/PNG screenshots are downloaded from
the gallery as the original file via `GET /api/screenshots/{id}/image`.
`upload-staging/` contains only active browser uploads; completed and failed
jobs clean their staging directories automatically. Keep it with the database
when moving or restoring an installation that may have pending uploads.

---

## Backups

### Live state snapshot

GameVault can safely snapshot its database while the container is running:

```bash
docker exec gamevault python -m backend.backup create /data/backups
docker exec gamevault python -m backend.backup verify /data/backups/<bundle-name>
```

The command uses SQLite's online backup API, so all committed transactions in an
active WAL are included in one standalone `gamevault.db`. It verifies SQLite
integrity, foreign keys, migration metadata, and SHA-256 checksums before atomically
publishing the bundle. The effective secret key is included so pending encrypted
imports and authentication state remain recoverable.

State bundles are sensitive: the database can contain password hashes, API keys,
share links, annotations, and encrypted pending-import payloads, and the bundle also
contains the signing/encryption key. Store them with the same care as the live data.

A state bundle deliberately excludes:

- Original screenshots and covers under `GAMEVAULT_LIBRARY_DIR`
- Generated previews under `GAMEVAULT_THUMBNAIL_DIR`
- Browser-upload bodies under `upload-staging/`

Creation is refused when the database snapshot contains an unfinished browser
upload. Wait for the upload to finish and retry.

### Automatic backup before an upgrade

When a new version has database migrations to run, the server first writes a state
bundle to `<data dir>/backups/gamevault-state-before-<version>-<time>` and keeps the
newest three. Bundles you create yourself are never removed.

### Complete backup

For a point-in-time copy that includes irreplaceable originals, stop GameVault and
copy the entire data and separately mounted library paths:

```bash
docker stop gamevault
cp -r /mnt/user/appdata/gamevault /mnt/user/backups/gamevault-$(date +%Y%m%d)
docker start gamevault
```

If `GAMEVAULT_LIBRARY_DIR` points outside `GAMEVAULT_DATA_DIR`, back up that path too.
Do not copy only `gamevault.db` while the container is running: committed data may
still reside in `gamevault.db-wal`.

Restore and rollback procedures are in [MIGRATIONS.md](MIGRATIONS.md).

---

## Migrations

Schema changes are applied automatically on startup by
[backend/migrations/runner.py](../backend/migrations/runner.py). Migrations
are listed in order in `MIGRATIONS`; an `_migrations` table tracks which
have been applied so they only run once.

SQLite runs in WAL mode with `synchronous=NORMAL`. A power loss can roll back
the last few commits but cannot corrupt the database; originals are written to
the library before their rows are committed either way.

Current migrations:

- `m001_initial` — all core tables, indexes, FTS5 virtual table, triggers
- `m002_gallery` — adds `is_public` column to `games`
- `m003_specialk` — adds `specialk_import_sessions` table
- `m004_resanitize_annotations` — re-sanitizes stored annotations
- `m005_drop_tags` — removes unused placeholder tag tables
- `m006_gallery_indexes` — adds gallery and import lookup indexes
- `m007_capture_groups` — adds logical captures and perceptual hashes
- `m008_duplicate_review` — adds duplicate review and maintenance jobs
- `m009_preview_cache` — tracks generated large-preview state
- `m010_durable_import_jobs` — adds the encrypted Steam and Special K job queue
- `m011_durable_upload_jobs` — adds browser-upload jobs and per-file replay state
- `m012_hdr_classification` — stores HDR classification for capture matching
- `m013_merge_redirects` — keeps in-flight uploads working after a game merge
- `m014_logical_capture_views` — gives search and timeline the gallery's capture semantics
- `m015_capture_primary` — stores each capture's representative row (kept current by
  triggers) and indexes it, so timeline and search no longer rank the whole table per query
- `m016_device_tokens` — GameVault Sync sign-ins (hashed per-PC tokens)

To add a new migration: create `mNNN_<name>.py` with an
`async upgrade(db)` function and append it to `MIGRATIONS` in
`runner.py`. Migrations run inside a single connection — if `upgrade`
fails the migration record won't be inserted, so it'll be retried next
boot.

---

## Reverse Proxy Notes

GameVault is a single FastAPI app on port 8080 (configurable via
uvicorn's `--port`). All endpoints are under `/api`, `/share`,
`/assets`, or static SPA files. Standard reverse-proxy config works:

- WebSockets are not used; SSE is over plain HTTP
- For SSE to work through nginx, set `proxy_buffering off;` (the
  `X-Accel-Buffering: no` response header tries to do this automatically)
- If proxying to a different hostname, set `GAMEVAULT_BASE_URL` to your
  public URL
- Set `GAMEVAULT_CORS_ORIGINS` if your frontend is served from a
  different origin

### Login rate limiting behind a proxy

Login (`POST /api/auth/login`) and password change (`POST /api/auth/change-password`)
are independently rate-limited at 5 failed attempts per IP per 15-minute
window. The per-IP key is read from `request.client.host`, which behind a
proxy will be the proxy's address — not the real client IP. Two options:

1. **Let the proxy do the rate limiting.** Most reverse proxies have
   built-in support and can key on `X-Forwarded-For`:
   - **nginx**: `limit_req_zone $binary_remote_addr zone=auth:10m rate=10r/m;`
     applied to `/api/auth/`
   - **Traefik**: a `RateLimit` middleware on the auth router
   - **Caddy**: the `rate_limit` plugin
   This is the recommended approach for any internet-exposed deployment.

2. **Trust the proxy via Uvicorn's `--proxy-headers`.** Run uvicorn with
   `--proxy-headers --forwarded-allow-ips=<your-proxy-ip>`. GameVault
   will then see real client IPs in `request.client.host` and the
   built-in limiter will work as intended. Don't enable this unless you
   actually have a trusted proxy in front — without one, attackers can
   spoof `X-Forwarded-For` and bypass rate limiting entirely.

The in-process limiter is sufficient for single-instance LAN setups; for
public deployments lean on the proxy.

## Entrypoint behavior

[`entrypoint.sh`](../entrypoint.sh) runs as root on container start, makes
`/data` writable for the `gamevault` user, then drops to that user via
`gosu`. Mounted volumes arrive owned by the host user (often UID 99 on
Unraid), so ownership has to be fixed once.

Since 1.2.2 the full `chown -R gamevault:gamevault /data` runs only when
`/data` or `/data/library` itself isn't owned by `gamevault` yet (first
start, or a volume copied in as another user). Otherwise only top-level
folders under `/data` that aren't ours are fixed. Earlier versions walked
every file on every start, which was slow for large libraries and woke up
Unraid's array disks.

**Notes:**

- Set `GAMEVAULT_FORCE_CHOWN=true` to force the full recursive pass, for
  example after copying files into the library as root.
- The chown is recursive when it runs: bind-mounting unrelated directories
  under `/data` will rewrite their ownership. Mount only what GameVault needs.

---

## Special K import safety

The [Special K Import page](USER_GUIDE.md#special-k-import-hdr--sdr) reads
files from a path the GameVault server can see. Because the path is
caller-supplied, an attacker with API access (or anyone, if auth is off)
could otherwise enumerate and copy any image-shaped file the server can
read. Two protections gate this:

| Mode | `GAMEVAULT_SPECIALK_ALLOWED_ROOTS` | Auth | Behavior |
|---|---|---|---|
| 1 | set | enabled | Scan path must resolve under one of the configured roots — strictest. Recommended for public-facing deployments. |
| 2 | empty | enabled | Any path the server can read. Backward compatible — the JWT is the authorization signal. |
| 3 | empty | **disabled** | Endpoint refuses with HTTP 403. Without an allowlist or auth, the feature would be a public file-disclosure primitive. Operator must explicitly opt in by setting the allowlist. |

To enable Mode 1, set the env var to a comma-separated list of absolute
directories:

```env
GAMEVAULT_SPECIALK_ALLOWED_ROOTS=/data/specialk,/mnt/screenshots
```

In Docker, these must be **container** paths — bind-mount your host
Special K folders into the container first, then list the in-container
mount points here.

## Sample `.env`

```env
# Required
GAMEVAULT_SECRET_KEY=replace-me-with-a-real-32-byte-hex-string
GAMEVAULT_BASE_URL=https://screenshots.example.com

# Optional API keys (or set in UI)
GAMEVAULT_STEAM_API_KEY=...
GAMEVAULT_STEAMGRIDDB_API_KEY=...
GAMEVAULT_IGDB_CLIENT_ID=...
GAMEVAULT_IGDB_CLIENT_SECRET=...

# Tuning
GAMEVAULT_MAX_UPLOAD_SIZE_MB=100
GAMEVAULT_THUMBNAIL_QUALITY=90
GAMEVAULT_TOKEN_EXPIRY_DAYS=14
TZ=America/Chicago

# Special K importer allowlist (required if GAMEVAULT_DISABLE_AUTH=true)
# GAMEVAULT_SPECIALK_ALLOWED_ROOTS=/data/specialk,/mnt/screenshots
```

For Docker Compose, see the example in the main [README.md](../README.md).
