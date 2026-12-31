# GameVault User Guide

This guide walks through every feature in the GameVault web UI from a user's
perspective. For deployment and configuration, see
[CONFIGURATION.md](CONFIGURATION.md). For REST endpoint details, see
[API_REFERENCE.md](API_REFERENCE.md).

## Contents

1. [First Run & Authentication](#first-run--authentication)
2. [The Library](#the-library)
3. [Game Pages](#game-pages)
4. [Trash](#trash)
5. [Uploading Screenshots](#uploading-screenshots)
6. [Duplicate Review](#duplicate-review)
7. [Steam Import](#steam-import)
8. [Special K Import (HDR & SDR)](#special-k-import-hdr--sdr)
9. [Timeline](#timeline)
10. [Search](#search)
11. [Annotations](#annotations)
12. [Sharing](#sharing)
13. [Public Gallery](#public-gallery)
14. [Settings](#settings)
15. [GameVault Sync (Desktop App)](#gamevault-sync-desktop-app)

---

## First Run & Authentication

The first time you open GameVault you'll see a setup screen asking you to
create a password. The password must be at least 6 characters. Once set, the
password is stored as a bcrypt hash in the SQLite database and never leaves
the server.

After setup the login page appears — enter the password and you'll receive a
JWT token (default lifetime: 30 days, configurable). The token is stored in
browser `localStorage` as `gamevault_token` and sent as a `Bearer` header on
every API request.

**Disabling auth.** For LAN-only setups behind a trusted reverse proxy, set
`GAMEVAULT_DISABLE_AUTH=true` and GameVault will skip all authentication
checks. Use with care — the entire admin UI becomes public.

**Password change.** Settings → Security → "Change Password" requires the
current password.

**Rate limiting.** After 5 failed login attempts from the same IP within 15
minutes, further attempts are rejected with HTTP 429 until the window
expires.

---

## The Library

The Library page (`/`, the default landing page) lists every game you have
screenshots for. Each game shows a cover image, screenshot count, and the
date of the most recent screenshot.

**Views.** Toggle between grid (default) and list views via the top bar. The
choice is remembered per browser.

**Sorting.** The **Sort** menu next to "Add Game" orders games by name, by
latest screenshot, or by screenshot count. Like the view mode, the choice is
remembered per browser.

**Add Game.** "Add Game" creates an empty game record so you can upload to
it. Games are also created automatically by the Steam and Special K
importers, and by the upload page.

**Fix Metadata.** This button walks every game in your library and fetches
missing metadata (real game name, cover art, description, developer,
release date) from Steam Store API → SteamGridDB → IGDB in priority order.
Games that already look complete are skipped. Useful after a large import
where games were created with placeholder names like `App 1234567`.

**Clean Up Empty.** Deletes every game record that has zero screenshots,
which sometimes happens when a sync is cancelled mid-run. Confirms before
deleting.

---

## Game Pages

Click any game tile to open its page. You'll see:

- **Cover and metadata** — name, developer, release date, genres, description
- **Screenshot grid** — all captures for the game; more load as you scroll
- **Sort options** — newest first (default) or oldest first
- **Refresh metadata** — re-fetches from Steam / SteamGridDB / IGDB if you
  added an API key after the game was first imported
- **Public / Private** — whether the game appears in the public gallery at
  `/gallery`, which needs no password. New games start **Public**
- **Merge** — fold this game into another one, for example a Special K
  import that landed beside the Steam copy of the same game
- **Delete** — moves the game with its screenshots, notes and share links to
  the [Trash](#trash)

There is no rename in the web UI yet; `PUT /api/games/{id}` changes a game's
name and other details.

Click any screenshot thumbnail to open the gallery viewer. From there you
can:

- Page through screenshots with arrow keys
- Toggle favorite (heart icon)
- Open the annotation editor (note icon)
- Generate or copy a share link
- Download the original file (handy for HDR JXR/PNG)

To delete a screenshot, use the trash button in the viewer (or the `Delete`
key). For several at once, choose **Select** above the grid. Both go to the
Trash.

---

## Trash

Whatever you delete stays in the Trash for 30 days, with its notes, favourites
and share links. The message after a delete has an **Undo** button, and the
Trash page in the sidebar can bring back a whole delete or only the captures you
**Choose**. The files stay in the library folder meanwhile, so they still take
up space: **Empty trash** removes them at once.

**Changed your mind about a game?** Just add it again: with **Add Game**, a Steam
or Special K import, or by uploading one of its files. If it is still in the
Trash, it comes back with all its captures. Once the 30 days are over its files
are gone from GameVault, but nothing stops you from importing or uploading them
again.

GameVault Sync doesn't bring back what you delete. If you take a new screenshot in
a deleted game, that one starts the game afresh, and the older captures wait in
the Trash. **Check every file again** in Sync offers the server all your files
again, so a deleted game comes back with it.

---

## Uploading Screenshots

The Upload page (`/upload`) accepts drag-and-drop or click-to-browse.
Select a destination game, drop in files, and progress streams back over
Server-Sent Events.

After the upload request returns, the files are staged under GameVault's data
directory and processing survives a container or application restart. The page
reconnects to a database-backed progress snapshot automatically. An interrupted
request that never returned a task ID may need to be submitted again.

**Allowed formats:** JPEG, PNG, WebP, BMP, TIFF, GIF, JXR.

**Per-file limit:** 512 MiB by default (configurable via
`GAMEVAULT_MAX_UPLOAD_SIZE_MB`).

**Duplicate handling.** Each file's SHA-256 hash is checked against existing
screenshots. If a duplicate is found the file is skipped and you're told
which existing entry it matched. The hash check happens before thumbnails
are generated, so duplicates cost almost nothing.

**EXIF & date.** Date taken is extracted from EXIF (`DateTimeOriginal`,
`DateTimeDigitized`, `DateTime` in priority order). For JXR there's no
accessible EXIF, so the file's mtime is used.

**Display images.** Three JPEG derivatives are generated per upload: 300px and
800px thumbnails for grids, plus a bounded 1920px browser-compatibility preview.
Opening a browser-compatible screenshot loads the untouched full-resolution original.
Formats browsers cannot display, including JXR and TIFF, show the preview at once and
then swap in a full-size JPEG render made at import (captures imported before 1.2.0
get theirs from **Settings > Repair image cache**, or on first view). HDR sources are
tone-mapped to SDR for thumbnails and previews; the full-size render of a JXR also holds
the HDR version for HDR screens. Every original remains available for download.

---

## Duplicate Review

One press of a screenshot key often saves the same moment more than once: Special K
writes a JXR (and maybe a PNG), Steam writes a JPG, Game Bar a JXR and a PNG. GameVault
treats those files as one capture and pairs them automatically when they are from the
same game, are different file types, have the same shape, look nearly identical, and
were captured within five seconds of each other. The file names don't need to match.
A capture holds at most one file of each type, and in a quick burst each file joins
the shot closest to it in time. A paired capture shows one card with a file-count
badge, and the viewer header gets a toggle (for example **JXR | PNG | JPEG**, or press
**H**) to switch between the files. Every original stays available for download, and
**Ungroup** in the viewer splits a pair that shouldn't be one; an ungrouped file is
never paired back automatically.

Upgrading to a version with this matching scans the library once in the background
to pair captures imported earlier. The Duplicates page (`/duplicates`) shows its
progress, and **Scan library** runs it again. The scan saves its progress in the
database, so a restart resumes it instead of starting over.

The scan also proposes looser HDR/SDR matches it won't pair on its own, such as a
same-name pair captured minutes apart. Review the two previews:

- **Group variants** makes them one logical capture. Game totals count the group
  once, while every original file remains available.
- **Not a match** dismisses the suggestion without changing either screenshot.
  A dismissed pair is never paired automatically later.
- Use the Pending, Grouped, and Dismissed tabs to review decision history.

Two files of the same type are never paired, so ordinary burst captures stay
separate.

---

## Steam Import

The Steam Import page (`/import/steam`) imports your Steam Community
screenshots in four steps.

### Step 1 — Profile + cookies

Enter your **Steam ID** or **custom URL** (the part after
`steamcommunity.com/id/`). Optional **steamLoginSecure** and **sessionid**
cookies unlock private screenshots — paste them from your browser's
DevTools (Application → Cookies → `steamcommunity.com`). Cookies are sent
to Steam servers only; GameVault does not store them.

**Steam API key (recommended).** Add a free Steam Web API key in Settings
to use the official `IPublishedFileService/GetUserFiles` endpoint, which is
faster and more accurate than HTML scraping. With a key set, screenshot
counts shown during the game-selection step are exact. Without one, the
importer falls back to HTML scraping the screenshot grid pages.

### Step 2 — Validate

GameVault confirms the profile exists and reads its display name + avatar.
On success it auto-discovers every game with public screenshots on the
profile and shows the list.

### Step 3 — Game selection

Pick which games to import. By default all are selected. Use the filter box
when there are many games. Each row shows the screenshot count when known.

### Step 4 — Import with live progress

The progress bar shows overall completion across all games, plus per-game
counters for imported / skipped / failed. The import can be cancelled at
any time — already-imported screenshots are kept; the rest are abandoned.

**Duplicate detection.** During import, a screenshot is skipped if either
its Steam ID or its content hash matches an existing entry — this means
re-running the importer is safe and idempotent.

**Capture dates.** Steam only reports when a screenshot was *posted*, and it
posts a play session (or several days of them) in one go. GameVault reads
the real capture time from the file name Steam keeps for each screenshot,
so imports land on the day and in the order you took them. Screenshots
imported before 1.2.3 carried the posted time; the server corrects them in
the background after the update, and running the importer again corrects
any it could not reach (for example private screenshots, which need
cookies). The summary shows how many dates a run corrected.

**Cookie expiration.** If cookies expire mid-import, you'll see auth
errors in the per-game progress and the import will continue with whatever
games it can still reach. Re-extract cookies and run the importer again to
fill in the rest.

---

## Special K Import (HDR & SDR)

The Special K Import page (`/import/specialk`) imports screenshots that
[Special K](https://www.special-k.info/) writes to disk locally. Unlike the
Steam importer, this reads directly from the filesystem the GameVault
*server* can see — no cookies, no rate limits.

### How it works

You provide a **root path**. GameVault scans that path's top-level
subdirectories — each subdirectory is treated as a separate game. Inside
each game folder, JXR and PNG files are collected recursively (so it works
regardless of whether Special K is set to `<game>/HDR/`,
`<game>/Screenshots/HDR/`, or just `<game>/`).

The folder name becomes the game name after light cleanup:

- `.exe` suffix is stripped
- `CamelCase` is split into separate words
- Letter→digit boundaries are split (so `Cyberpunk2077` → `Cyberpunk 2077`)

If your folder names don't clean up nicely, you can rename the game in
GameVault later.

### HDR handling

Browsers can't display JXR files, and they show HDR PNGs in different ways. GameVault's solution:

1. The original file is copied to your library untouched
2. SDR JPEG thumbnails are generated by tone-mapping the HDR source
3. The viewer opens a full-size JPEG of a JXR that is [HDR on an HDR
   screen](#real-hdr-in-the-viewer) and SDR on any other; downloading gives you the original

The tone-mapping algorithm and exposure are configured in Settings
(see [HDR & Tone Mapping](#hdr--tone-mapping) below).

### Step-by-step

1. Open `/import/specialk`. If you've used the page before, the path is
   pre-filled from your saved preference.
2. Enter the root path **as the GameVault server sees it**. For Docker
   installs, this means the path *inside* the container — bind-mount your
   host Special K folder and use the container path here.
3. Click **Scan path**. The scanner returns the list of detected games
   with HDR/SDR badges and screenshot counts.
4. Pick which games to import (defaults to all).
5. Click **Import**. The same SSE progress UI as Steam Import shows live
   per-game progress; you can cancel at any time.

### What gets stored

Each imported screenshot:

- Original file is saved to `library/<game>/screenshots/specialk_<timestamp>_<original-stem>.<ext>`
- SHA-256 hash is computed and stored — re-running the importer skips
  files already in the database
- `taken_at` is the file's mtime (no EXIF for JXR)
- Source is recorded as `specialk_import`
- Auto-metadata fetch runs once per new game (so you get covers, etc.)

### Re-running

Running the importer again on the same path is safe — duplicates are
detected by hash. New screenshots Special K has written since the last run
will be picked up. You can keep this as a periodic sync workflow.

---

## Timeline

The Timeline page (`/timeline`) shows your screenshots grouped by day,
newest first, with each day expanded into a strip of thumbnails.

**Filters.** Per-game. The stats panel at the top shows totals —
earliest/latest screenshot, total days with activity, total games. (The API
also takes a date range; the page has no control for it yet.)

**Pagination.** Loads 20 days at a time; "Load more" fetches the next
batch.

This view is great for "what did I play last weekend" or for browsing a
specific period.

---

## Search

The Search page (`/search`) runs full-text search across every screenshot
using SQLite's FTS5 with BM25 ranking.

**What's indexed:**

- Game name (weight 5x)
- Filename (weight 1x)
- Steam description if any (weight 3x)
- Annotation content (weight 10x — annotations rank highest)

Each query word is treated as a prefix, so `cyber` matches `cyberpunk`.
Hyphens are tokenizer separators.

**Filters.** Game, date range, favorites-only.

**Sort.** Relevance (default, BM25-weighted), newest first, oldest first.

Each result shows a thumbnail, the game, the date taken, and a
~150-character preview of the annotation if one exists.

---

## Annotations

Any screenshot can have a single annotation — a free-form Markdown note.
Open the gallery viewer for the screenshot and click the note icon (or
press the keyboard shortcut). The editor accepts standard Markdown; the
HTML rendering is generated server-side via `markdown-it-py` and stored
alongside the raw text.

Annotations are indexed in FTS5 and contribute most heavily to search
relevance, so they're the best place to write playthrough notes,
build descriptions, or screenshot context you'll want to find later.

To remove an annotation, open the editor and delete its content (or use
the Delete button).

---

## Sharing

Every screenshot can have a public share link. From the gallery viewer:

1. Click **Share**
2. Copy the URL — it's of the form `https://your-server/share/<token>`

Links made here don't expire. The API can set an expiry
(`POST /api/screenshots/{id}/share?expires_in_days=7`); the viewer shows it but
has no field for it yet. The address in the link comes from `GAMEVAULT_BASE_URL`,
so set that to the address other people reach your server at.

The share page is a self-contained HTML page with:

- The screenshot at full resolution
- The game name and dimensions
- The annotation rendered as Markdown (if any)
- OpenGraph + Twitter Card meta tags so Discord/Slack/etc. show a rich
  preview

Share pages do **not** require authentication — anyone with the link can
view.

**Revoking.** Click **Share** again on a screenshot with an active link and
choose **Deactivate Link**. The link becomes inactive immediately; reusing the
same URL afterwards returns a 404.

**Tracking.** Each visit to the share page adds one to the link's view count.

---

## Public Gallery

There's a separate, no-auth-required gallery at `/gallery` that shows every
game whose `is_public` flag is `true` (the default for new games). It uses
the same gallery-viewer UI as the admin side but only exposes public games
and screenshots.

To make a game private, open it in the admin UI and toggle "Public" off.
Private games won't appear in `/gallery`, and direct URLs to their
screenshots return 404.

This is useful for building a public showcase site without exposing your
entire library.

---

## Settings

The Settings page (`/settings`) collects everything that can be configured
at runtime.

### Library Stats

Game count, screenshot count, annotation count, active share count, total
imports, and disk usage of the `library/` directory.

The storage section also includes **Repair image cache**. Use it after upgrading an
existing library or clearing the disposable thumbnail cache. It repairs thumbnails
and previews without changing originals. Progress survives a
restart, and missing originals are reported as errors without stopping the rest of
the library.

### Performance

Shows recent gallery, media, image-processing, and import timings from the running
GameVault process. **Typical** is the 95th-percentile duration; highlighted rows have
crossed their expected threshold or recorded an error. Refresh reloads the current
snapshot, while reset clears timings only and does not modify screenshots or settings.

### Configuration (read-only)

Surfaces the current values of environment variables — base URL, library
path, max upload size, thumbnail quality, viewer preview width, import rate limit,
token expiry, and auth state.

### API Keys

Optional but recommended. Stored as plain text in the `app_settings` table.
DB values override environment variables.

| Service | Purpose | Where to get one |
|---|---|---|
| Steam Web API | Fast screenshot discovery + Steam Store metadata | [steamcommunity.com/dev/apikey](https://steamcommunity.com/dev/apikey) |
| SteamGridDB | High-quality cover art | [steamgriddb.com/profile/preferences/api](https://www.steamgriddb.com/profile/preferences/api) |
| IGDB Client ID/Secret | Metadata for non-Steam games | [api-docs.igdb.com](https://api-docs.igdb.com/#getting-started) |

### Special K & HDR

- **Screenshots root path** — pre-fills the Special K Import page. Empty by
  default.
- **HDR look** — Natural, ACES, Reinhard, or Hard clip (see [HDR &
  Tone Mapping](#hdr--tone-mapping) below).
- **HDR exposure** — slider from 0.1 to 4.0. 1.0 is neutral. Lower
  darkens, higher brightens.
- **Convert again** — gives the HDR captures already in the library the look
  you saved. It runs in the background for hours if there are thousands, and
  continues after a restart. You can stop it and continue later.

### GameVault Sync

Download links for the sync app, this server's address to paste into it, and
the PCs signed in to it. **Sign out** next to a PC stops it uploading. You can
also create a token here for a script or a headless install. Every token can
only upload screenshots, and changing your password signs all of them out.

### Security

Change password (only shown if auth is enabled).

### HDR & Tone Mapping

HDR captures (JXR files and HDR PNGs) hold brighter light and stronger colours than a
normal screen can show. For the gallery, GameVault converts them to SDR in one of four
ways:

- **Natural** — the default. Dark and middle tones look as they did in the game, only
  the brightest part is compressed, and colours keep their hue. It adapts to how
  bright each capture is.
- **ACES** — a film-like curve with more contrast and saturation.
- **Reinhard** — lifts dark areas and flattens bright ones. The default before
  version 1.8.0.
- **Hard clip** — everything brighter than normal white becomes white.

A change applies to captures you add from then on. Press **Convert again** in
**Settings > Special K & HDR** to apply it to the ones you already have. The original
HDR files never change.

#### Real HDR in the viewer

With the Natural look, the viewer shows JXR captures in HDR: highlights are brighter
than white, and everything else looks the same as in SDR. You need:

- An HDR screen with HDR turned on (in Windows 11: **Settings > System > Display > HDR**).
- A browser that shows HDR photos: Chrome, Edge, or Safari 26 and later. Firefox shows
  the SDR picture.

How much brighter highlights get depends on the screen. If Windows shows normal white
very bright, little room is left above it: lower **SDR content brightness** in the HDR
settings to see more of the effect. Captures added before version 1.9.0 are HDR after
you press **Convert again**. Thumbnails are always SDR.

---

## GameVault Sync (Desktop App)

GameVault Sync is a small app for your gaming PC that uploads new screenshots
to GameVault by itself. Install it from **Settings > GameVault Sync** (or the
[latest release](https://github.com/adiuv0/gamevault/releases/latest)), enter
your server's address and password once, and it keeps running in the
notification area and starts with Windows.

- **Steam**: every Steam account's screenshots on the PC, including non-Steam
  games added to Steam, found without any setup.
- **Special K**: SDR `.png` and HDR `.jxr` captures, one folder per game under
  Special K's `Profiles` folder, also found automatically.

The first time, it shows how many screenshots aren't in GameVault yet and waits
for you to click **Start syncing**, so you can skip games first. After that it
checks about once a minute. It only reads files it hasn't seen, uploads each
one once, and doesn't re-upload screenshots you delete in GameVault.

Useful when:

- You want non-public Steam screenshots without pasting cookies
- You want screenshots in GameVault shortly after taking them
- Your GameVault server can't reach your gaming PC's files (e.g. it runs on
  Unraid) but you still want Special K captures
- Your GameVault server can't reach steamcommunity.com directly

**Server-side vs. app Special K imports.** GameVault has two ways to bring in
Special K screenshots:

- The **Special K Import page** (in the web UI) reads from a path on the
  GameVault *server*: useful when the server can see the Special K folder
  directly (e.g. running on the same Windows machine, or with a bind mount).
- **GameVault Sync** reads from your *gaming PC* and uploads over HTTP: useful
  when GameVault runs elsewhere.

Both produce the same library entries. Folder names are cleaned the same way on
both sides, so a Special K folder named like a Steam-imported game merges into
the same library entry.

Terminal options, Linux and macOS use, and building the installer are covered
in [../desktop/README.md](../desktop/README.md). `cli/gamevault_sync.py` and its
options still work; it now starts the app.
