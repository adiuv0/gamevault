"""The trash: deleted games, captures and single files, kept for 30 days.

A delete moves the database rows into ``trash_items`` and ``trash_files`` and
leaves the files where they are, so putting something in the trash and taking it
out again are one database transaction each and never copy or move an original.
The files go when the trash is emptied, by hand or after ``KEEP_DAYS``.

A deleted screenshot also leaves its hash in ``deleted_screenshots``, so GameVault
Sync and the importers don't bring it straight back. A deleted game leaves nothing
that could stand in the way of adding it again: creating it, importing it or
uploading its files brings it back from the trash (see ``bring_back``), and once
the trash is empty its files count as new.
"""

import asyncio
import json
import logging
from pathlib import Path

from fastapi import HTTPException

from backend.config import settings
from backend.database import get_db, transaction
from backend.services import full_render_service
from backend.services.filesystem import (
    ensure_game_directories,
    get_game_dir,
    safe_library_path,
    safe_media_path,
    thumbnail_cache_path,
)

logger = logging.getLogger(__name__)

KEEP_DAYS = 30
_PURGE_EVERY_SECONDS = 6 * 60 * 60
_PATH_FIELDS = ("file_path", "thumbnail_path_sm", "thumbnail_path_md", "preview_path")
# SQLite allows about 999 variables in one statement.
_CHUNK = 400
# The schema can't change while the server runs, so ask once per table.
_columns: dict[str, set[str]] = {}
_GAME_DETAILS = (
    "steam_app_id", "header_image_url", "developer", "publisher", "release_date",
    "genres", "description", "igdb_id", "steamgriddb_id",
)


# ── Small helpers ────────────────────────────────────────────────────────────


async def _dicts(sql: str, params=()) -> list[dict]:
    db = await get_db()
    cursor = await db.execute(sql, params)
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in await cursor.fetchall()]


async def _dicts_in(sql: str, values: list) -> list[dict]:
    """Run ``sql`` with ``{}`` as an IN list, in as many statements as it takes."""
    found: list[dict] = []
    for start in range(0, len(values), _CHUNK):
        chunk = values[start:start + _CHUNK]
        marks = ", ".join("?" for _ in chunk)
        found.extend(await _dicts(sql.replace("{}", marks), chunk * sql.count("{}")))
    return found


async def _insert(db, table: str, row: dict, *, or_ignore: bool = False) -> None:
    """Insert a saved row, leaving out columns a later version removed."""
    if table not in _columns:
        cursor = await db.execute(f"SELECT name FROM pragma_table_info('{table}')")
        _columns[table] = {name for (name,) in await cursor.fetchall()}
    fields = {key: value for key, value in row.items() if key in _columns[table]}
    await db.execute(
        f"""INSERT {'OR IGNORE ' if or_ignore else ''}INTO {table} ({', '.join(fields)})
            VALUES ({', '.join('?' for _ in fields)})""",
        list(fields.values()),
    )


def _deletion_records(rows: list[dict], game_id: int) -> list[tuple]:
    return [
        (row["sha256_hash"], row.get("filename"), game_id, row.get("steam_screenshot_id"))
        for row in rows if row.get("sha256_hash")
    ]


async def _remember_deleted(db, records: list[tuple]) -> None:
    """Keep Sync and the importers from bringing these files back by themselves."""
    await db.executemany(
        """INSERT INTO deleted_screenshots (sha256_hash, filename, game_id, steam_screenshot_id)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(sha256_hash) DO UPDATE SET
               filename = excluded.filename,
               game_id = excluded.game_id,
               steam_screenshot_id = excluded.steam_screenshot_id,
               deleted_at = datetime('now')""",
        records,
    )


# ── Putting things in ────────────────────────────────────────────────────────


async def put(
    db,
    kind: str,
    game: dict,
    rows: list[dict],
    *,
    rejoin_id: int | None = None,
) -> int:
    """Move screenshot rows of one game into the trash. Runs in the caller's transaction.

    ``rejoin_id`` is a file that stays when only part of a capture is deleted: a
    restore puts the file back into that one's capture.
    """
    ids = [row["id"] for row in rows]
    annotations: dict[int, list[dict]] = {}
    shares: dict[int, list[dict]] = {}
    for note in await _dicts_in("SELECT * FROM annotations WHERE screenshot_id IN ({})", ids):
        annotations.setdefault(note["screenshot_id"], []).append(note)
    for link in await _dicts_in("SELECT * FROM share_links WHERE screenshot_id IN ({})", ids):
        shares.setdefault(link["screenshot_id"], []).append(link)
    # Decisions such as "these two are not duplicates" would be asked again otherwise.
    pairs = {
        pair["id"]: pair
        for pair in await _dicts_in(
            """SELECT * FROM duplicate_candidates
               WHERE left_screenshot_id IN ({}) OR right_screenshot_id IN ({})""",
            ids,
        )
    }
    related: dict[str, list] = {"duplicate_candidates": list(pairs.values())}

    if kind == "game":
        related["game_redirects"] = await _dicts(
            "SELECT * FROM game_redirects WHERE target_id = ?", (game["id"],)
        )
        # Screenshots deleted one by one before the game: their records go along, or
        # a game that is added again could come back with nothing in it.
        records = await _dicts(
            """SELECT * FROM deleted_screenshots WHERE game_id = ?
               OR game_id IN (SELECT source_id FROM game_redirects WHERE target_id = ?)""",
            (game["id"], game["id"]),
        )
        related["deleted_screenshots"] = records
        await db.executemany(
            "DELETE FROM deleted_screenshots WHERE sha256_hash = ?",
            [(record["sha256_hash"],) for record in records],
        )
    else:
        await _remember_deleted(db, _deletion_records(rows, game["id"]))

    cursor = await db.execute(
        """INSERT INTO trash_items (kind, game_id, game_name, steam_app_id, game_row, related)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (kind, game["id"], game["name"], game["steam_app_id"], json.dumps(game),
         json.dumps(related)),
    )
    trash_id = cursor.lastrowid
    await db.executemany(
        """INSERT INTO trash_files
           (trash_id, screenshot_id, capture_key, rejoin_id, sha256_hash, file_size,
            row, annotations, share_links)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (trash_id, row["id"], row.get("capture_group_id") or row["id"], rejoin_id,
             row.get("sha256_hash"), row.get("file_size"), json.dumps(row),
             json.dumps(annotations.get(row["id"], [])), json.dumps(shares.get(row["id"], [])))
            for row in rows
        ],
    )
    # Search entries live in a table without a foreign key to clear them.
    marks = [(screenshot_id,) for screenshot_id in ids]
    await db.executemany("DELETE FROM screenshots_fts_content WHERE rowid = ?", marks)
    await db.executemany("DELETE FROM screenshots WHERE id = ?", marks)
    return trash_id


# ── Listing ──────────────────────────────────────────────────────────────────


async def list_items() -> list[dict]:
    """What is in the trash, newest delete first."""
    items = await _dicts(
        """SELECT t.id, t.kind, t.game_id, t.game_name,
                  strftime('%Y-%m-%dT%H:%M:%SZ', t.deleted_at) AS deleted_at,
                  strftime('%Y-%m-%dT%H:%M:%SZ', t.deleted_at, ?) AS expires_at,
                  COUNT(DISTINCT f.capture_key) AS capture_count,
                  COUNT(f.id) AS file_count,
                  COALESCE(SUM(f.file_size), 0) AS size_bytes
           FROM trash_items t LEFT JOIN trash_files f ON f.trash_id = t.id
           GROUP BY t.id ORDER BY t.id DESC""",
        (f"+{KEEP_DAYS} days",),
    )
    for item in items:
        item["previews"] = [
            row["id"] for row in await _dicts(
                """SELECT MIN(id) AS id FROM trash_files WHERE trash_id = ?
                   GROUP BY capture_key ORDER BY id LIMIT 6""",
                (item["id"],),
            )
        ]
    return items


async def list_captures(trash_id: int, offset: int = 0, limit: int = 60) -> list[dict]:
    """The captures of one delete, to bring back only some of them."""
    return await _dicts(
        """SELECT capture_key, MIN(id) AS file_id, COUNT(*) AS file_count,
                  json_extract(row, '$.filename') AS filename,
                  json_extract(row, '$.taken_at') AS taken_at
           FROM trash_files WHERE trash_id = ?
           GROUP BY capture_key ORDER BY taken_at DESC, capture_key DESC LIMIT ? OFFSET ?""",
        (trash_id, limit, offset),
    )


async def get_file_row(file_id: int) -> dict | None:
    found = await _dicts("SELECT row FROM trash_files WHERE id = ?", (file_id,))
    return json.loads(found[0]["row"]) if found else None


# ── Taking things out ────────────────────────────────────────────────────────


def _original_exists(row: dict) -> bool:
    try:
        size = safe_library_path(row.get("file_path")).stat().st_size
    except (HTTPException, OSError):
        return False
    # Another file can have taken the name if the original went missing.
    return row.get("file_size") in (None, size)


async def _live_game(game_id: int, name: str, steam_app_id: int | None) -> dict | None:
    from backend.services import game_service

    # A merge since the delete leaves a pointer to the game it went into.
    game = await game_service.get_game(await game_service.resolve_game_id(game_id))
    if game:
        return game
    if steam_app_id:
        game = await game_service.get_game_by_steam_app_id(steam_app_id)
        if game:
            return game
    return await game_service.get_game_by_name(name)


async def _game_to_restore_into(db, item: dict) -> dict:
    """The game as it is now, or recreated from the copy saved with the delete."""
    from backend.services import game_service

    saved = json.loads(item["game_row"])
    game = await _live_game(item["game_id"], item["game_name"], item["steam_app_id"])
    if game is None:
        taken = await _dicts(
            "SELECT 1 FROM games WHERE folder_name = ?", (saved["folder_name"],)
        )
        if taken:
            saved["folder_name"] = f"{saved['folder_name']} ({saved['id']})"
        await _insert(db, "games", saved)
        return await game_service.get_game(saved["id"])

    if item["kind"] == "game":
        # The game was started afresh meanwhile: fill in only what it lacks.
        missing = {
            key: saved[key] for key in _GAME_DETAILS if saved.get(key) and not game.get(key)
        }
        if saved.get("cover_image_path") and not game.get("cover_image_path"):
            missing["cover_image_path"] = saved["cover_image_path"]
            missing["accent_color"] = saved.get("accent_color")
        if missing:
            await db.execute(
                f"UPDATE games SET {', '.join(f'{key} = ?' for key in missing)} WHERE id = ?",
                [*missing.values(), game["id"]],
            )
    return game


async def _keep_note_and_heart(db, saved: dict, live_id: int) -> None:
    """The same file is already back: only its note and favourite are worth keeping."""
    from backend.services.screenshot_service import _sync_fts

    if saved["row"].get("is_favorite"):
        await db.execute("UPDATE screenshots SET is_favorite = 1 WHERE id = ?", (live_id,))
    notes = json.loads(saved["annotations"])
    if notes and not await _dicts("SELECT 1 FROM annotations WHERE screenshot_id = ?", (live_id,)):
        note = {key: value for key, value in notes[0].items() if key != "id"}
        await _insert(db, "annotations", {**note, "screenshot_id": live_id})
        await _sync_fts(live_id, commit=False)


async def restore(
    trash_id: int,
    capture_keys: list[int] | None = None,
    *,
    adding_again: bool = False,
) -> dict | None:
    """Bring back a delete, or only some of its captures. ``None`` when it's gone.

    Everything returns with the ids it had, so old links work again. Files whose
    original isn't on disk stay in the trash and are counted as missing: the library
    share may just not be there right now.
    """
    from backend.services.game_service import update_screenshot_stats
    from backend.services.screenshot_service import _sync_fts

    entries = await _dicts("SELECT id, row FROM trash_files WHERE trash_id = ?", (trash_id,))
    on_disk = await asyncio.to_thread(
        lambda: {entry["id"] for entry in entries if _original_exists(json.loads(entry["row"]))}
    )

    unneeded: list[Path] = []
    async with transaction() as db:
        found = await _dicts("SELECT * FROM trash_items WHERE id = ?", (trash_id,))
        if not found:
            return None
        item = found[0]
        files = await _dicts("SELECT * FROM trash_files WHERE trash_id = ? ORDER BY id", (trash_id,))
        if capture_keys is not None:
            wanted = set(capture_keys)
            files = [file for file in files if file["capture_key"] in wanted]
        missing = sum(file["id"] not in on_disk for file in files)
        captures: dict[int, list[dict]] = {}
        for file in files:
            if file["id"] in on_disk:
                file["row"] = json.loads(file["row"])
                captures.setdefault(file["capture_key"], []).append(file)
        files = [file for members in captures.values() for file in members]
        if missing and not files:
            # Nothing to bring back, so don't leave an empty game behind either.
            return _result(item["game_id"], item["game_name"], missing_files=missing)

        game = await _game_to_restore_into(db, item)
        game_id = game["id"]
        live = {
            row["sha256_hash"]: row
            for row in await _dicts_in(
                """SELECT id, game_id, sha256_hash, COALESCE(capture_group_id, id) AS group_id
                   FROM screenshots WHERE sha256_hash IN ({})""",
                [file["sha256_hash"] for file in files if file["sha256_hash"]],
            )
        }
        restored_files = restored_captures = 0
        already_back: list[dict] = []
        for members in captures.values():
            back = [live[file["sha256_hash"]] for file in members if file["sha256_hash"] in live]
            returning = [file for file in members if file["sha256_hash"] not in live]
            group_id = await _group_to_rejoin(members[0], back, returning, game_id)
            restored_files += len(returning)
            restored_captures += bool(returning)
            for file in returning:
                row = {**file["row"], "game_id": game_id, "capture_group_id": group_id}
                await _insert(db, "screenshots", row)
                for table in ("annotations", "share_links"):
                    for entry in json.loads(file[table]):
                        await _insert(db, table, entry, or_ignore=True)
                await _sync_fts(row["id"], commit=False)
            for file in members:
                if file["sha256_hash"] in live:
                    # The same file was added again: only its note and heart are news.
                    await _keep_note_and_heart(db, file, live[file["sha256_hash"]]["id"])
                    already_back.append(file["row"])

        await db.executemany(
            "DELETE FROM deleted_screenshots WHERE sha256_hash = ?",
            [(file["sha256_hash"],) for file in files if file["sha256_hash"]],
        )
        await _restore_related(db, item, game_id)
        if item["kind"] == "game" and not (adding_again and not files):
            # Screenshots deleted before the game was stay deleted. Not if they were
            # all it had and someone adds it again: then the imports may fill it.
            records = json.loads(item["related"]).get("deleted_screenshots", [])
            await _remember_deleted(db, _deletion_records(records, game_id))
        await db.executemany(
            "DELETE FROM trash_files WHERE id = ?", [(file["id"],) for file in files]
        )
        left = await _dicts(
            "SELECT id, sha256_hash, row FROM trash_files WHERE trash_id = ?", (trash_id,)
        )
        if not left:
            await db.execute("DELETE FROM trash_items WHERE id = ?", (trash_id,))
        elif item["kind"] == "game" and capture_keys is not None:
            # The game is back without these, so from here on they are screenshots
            # deleted from a game that exists.
            await db.execute(
                "UPDATE trash_items SET kind = 'captures', game_id = ?, related = '{}' WHERE id = ?",
                (game_id, trash_id),
            )
            await _remember_deleted(
                db, _deletion_records([json.loads(file["row"]) for file in left], game_id)
            )
        await update_screenshot_stats(game_id, commit=False)
        if already_back:
            unneeded = await _unused_files(already_back)

    await asyncio.to_thread(ensure_game_directories, game["folder_name"])
    await asyncio.to_thread(_unlink_all, unneeded)
    return _result(
        game_id, game["name"],
        restored_files=restored_files,
        restored_captures=restored_captures,
        already_there=len(already_back),
        missing_files=missing,
    )


def _result(game_id: int, game_name: str, **counts: int) -> dict:
    return {
        "game_id": game_id, "game_name": game_name,
        "restored_files": 0, "restored_captures": 0, "already_there": 0, "missing_files": 0,
        **counts,
    }


async def _group_to_rejoin(
    file: dict, back: list[dict], returning: list[dict], game_id: int
) -> int | None:
    """The capture that restored files belong to: the one that kept a sibling, or their own."""
    if file["rejoin_id"] is not None:
        # One file of a capture was deleted. The rest may have been regrouped since.
        stayed = await _dicts(
            """SELECT COALESCE(capture_group_id, id) AS group_id
               FROM screenshots WHERE id = ? AND game_id = ?""",
            (file["rejoin_id"], game_id),
        )
        if stayed:
            return stayed[0]["group_id"]
    for sibling in back:
        if sibling["game_id"] == game_id:
            return sibling["group_id"]
    ids = [entry["screenshot_id"] for entry in returning]
    if not ids:
        return None
    return file["capture_key"] if file["capture_key"] in ids else min(ids)


async def _restore_related(db, item: dict, game_id: int) -> None:
    related = json.loads(item["related"])
    pairs = related.get("duplicate_candidates", [])
    ids = {pair[side] for pair in pairs for side in ("left_screenshot_id", "right_screenshot_id")}
    live = {
        row["id"] for row in await _dicts_in(
            "SELECT id FROM screenshots WHERE id IN ({})", sorted(ids)
        )
    }
    for pair in pairs:
        if pair["left_screenshot_id"] in live and pair["right_screenshot_id"] in live:
            entry = {key: value for key, value in pair.items() if key != "id"}
            await _insert(db, "duplicate_candidates", {**entry, "game_id": game_id}, or_ignore=True)
    for redirect in related.get("game_redirects", []):
        await _insert(db, "game_redirects", {**redirect, "target_id": game_id}, or_ignore=True)
    if item["game_id"] != game_id:
        # Old links to the deleted game lead to the one it was restored into.
        await _insert(
            db, "game_redirects", {"source_id": item["game_id"], "target_id": game_id}, or_ignore=True
        )


# ── Adding a deleted game again ──────────────────────────────────────────────


async def bring_back(name: str, steam_app_id: int | None = None) -> dict | None:
    """Someone adds a game that was deleted earlier: it returns as it was.

    ``None`` when it isn't in the trash.
    """
    result: dict | None = None
    for item in await _dicts(
        """SELECT id FROM trash_items WHERE kind = 'game'
           AND (LOWER(game_name) = LOWER(?) OR (steam_app_id IS NOT NULL AND steam_app_id = ?))
           ORDER BY id DESC""",
        (name, steam_app_id),
    ):
        restored = await restore(item["id"], adding_again=True)
        if restored is None:
            continue
        logger.info("%s was added again: %d captures back from the trash, %d files missing",
                    restored["game_name"], restored["restored_captures"], restored["missing_files"])
        if result is None:
            result = restored
        else:
            for key, count in restored.items():
                if key not in ("game_id", "game_name"):
                    result[key] += count
    return result


async def restore_for_upload(sha256: str, game: dict) -> dict | None:
    """Someone uploads a file that is in the trash of the same game: use that copy.

    It returns with its note and favourite. If the whole game was deleted, all of it
    comes back.
    """
    entries = await _dicts(
        """SELECT t.id, t.kind, t.game_id, t.game_name, t.steam_app_id, f.capture_key
           FROM trash_files f JOIN trash_items t ON t.id = f.trash_id
           WHERE f.sha256_hash = ? ORDER BY t.id DESC""",
        (sha256,),
    )
    for entry in entries:
        live = await _live_game(entry["game_id"], entry["game_name"], entry["steam_app_id"])
        if live is None or live["id"] != game["id"]:
            continue
        if entry["kind"] == "game":
            return await restore(entry["id"], adding_again=True)
        return await restore(entry["id"], [entry["capture_key"]])
    return None


# ── Emptying ─────────────────────────────────────────────────────────────────


async def _unused_files(rows: list[dict]) -> list[Path]:
    """Originals, thumbnails, previews and renders nothing else needs any more.

    One pass over both tables: per-path lookups have no index to use and would cost
    a scan each.
    """
    used_paths: set[str] = set()
    used_hashes: set[str] = set()
    others = await _dicts(f"SELECT sha256_hash, {', '.join(_PATH_FIELDS)} FROM screenshots")
    others += [json.loads(entry["row"]) for entry in await _dicts("SELECT row FROM trash_files")]
    for other in others:
        if other.get("sha256_hash"):
            used_hashes.add(other["sha256_hash"])
        used_paths.update(other[field] for field in _PATH_FIELDS if other.get(field))

    files: list[Path] = []
    seen: set[str] = set()
    for row in rows:
        for field in _PATH_FIELDS:
            rel_path = row.get(field)
            if not rel_path or rel_path in seen or rel_path in used_paths:
                continue
            seen.add(rel_path)
            try:
                resolver = safe_library_path if field == "file_path" else safe_media_path
                files.append(resolver(rel_path))
            except HTTPException:
                continue  # An unsafe stored path: leave whatever is there alone.

        # The full-size render is content-addressed like the preview, so another
        # copy of the same original still needs it.
        if not full_render_service.needs_full_render(row):
            continue
        if row.get("sha256_hash") in used_hashes or row.get("preview_path") in used_paths:
            continue
        try:
            rel = await asyncio.to_thread(full_render_service.full_render_rel_path, row)
            render = thumbnail_cache_path(rel) if rel else None
        except HTTPException:
            render = None
        if render is not None and str(render) not in seen:
            seen.add(str(render))
            files.append(render)
    return files


def _unlink_all(files: list[Path]) -> int:
    removed = 0
    for path in files:
        try:
            path.unlink()
            removed += 1
        except FileNotFoundError:
            continue
        except OSError as error:
            # Permissions or a read-only share: the file stays, the rest goes on.
            logger.warning("Could not remove %s: %s", path, error)
    return removed


def _remove_empty_folders(folder_name: str) -> None:
    """Tidy up after a deleted game. Folders holding anything else stay."""
    game_dir = get_game_dir(folder_name)
    cache_dir = settings.thumbnail_dir / folder_name
    for root in (game_dir, cache_dir):
        if not root.is_dir() or root.resolve() in (
            settings.library_dir.resolve(), settings.thumbnail_dir.resolve()
        ):
            continue
        folders = sorted((path for path in root.rglob("*") if path.is_dir()), reverse=True)
        for folder in [*folders, root]:
            try:
                folder.rmdir()
            except OSError:
                continue


async def delete_for_good(trash_ids: list[int]) -> dict:
    """Remove deletes from the trash, and their files from disk."""
    async with transaction() as db:
        items = await _dicts_in("SELECT * FROM trash_items WHERE id IN ({})", trash_ids)
        saved = await _dicts_in("SELECT row FROM trash_files WHERE trash_id IN ({})", trash_ids)
        await db.executemany(
            "DELETE FROM trash_items WHERE id = ?", [(item["id"],) for item in items]
        )
        files = await _unused_files([json.loads(entry["row"]) for entry in saved]) if saved else []
        games = [json.loads(item["game_row"]) for item in items if item["kind"] == "game"]
        kept = await _dicts("SELECT folder_name, cover_image_path FROM games")
        kept += [json.loads(row["game_row"]) for row in await _dicts("SELECT game_row FROM trash_items")]
    covers = {game["cover_image_path"] for game in kept}
    folders = {game["folder_name"] for game in kept}
    for game in games:
        if game.get("cover_image_path") and game["cover_image_path"] not in covers:
            try:
                files.append(safe_library_path(game["cover_image_path"]))
            except HTTPException:
                pass
    removed = await asyncio.to_thread(_unlink_all, files)
    for game in games:
        if game["folder_name"] and game["folder_name"] not in folders:
            await asyncio.to_thread(_remove_empty_folders, game["folder_name"])
    return {"deleted": len(items), "removed_from_disk": removed}


async def delete_expired() -> int:
    expired = await _dicts(
        "SELECT id FROM trash_items WHERE deleted_at <= datetime('now', ?)",
        (f"-{KEEP_DAYS} days",),
    )
    if not expired:
        return 0
    result = await delete_for_good([item["id"] for item in expired])
    logger.info("Emptied %d expired deletes from the trash (%d files)",
                result["deleted"], result["removed_from_disk"])
    return result["deleted"]


async def keep_emptying() -> None:
    """Background task: remove what has been in the trash for ``KEEP_DAYS``."""
    while True:
        try:
            # A task of its own, so its database connection goes back to the pool.
            await asyncio.create_task(delete_expired())
        except Exception:
            logger.exception("Could not empty the trash; trying again later")
        await asyncio.sleep(_PURGE_EVERY_SECONDS)
