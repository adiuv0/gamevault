"""Game management service: CRUD operations and folder management."""

import logging
import sqlite3

from backend.database import get_db, transaction
from backend.services.filesystem import (
    ensure_game_directories,
    get_game_dir,
    sanitize_folder_name,
)
from backend.services.performance_diagnostics import measure_async

logger = logging.getLogger(__name__)


# GV-013: explicit allowlist for ORDER BY fragments. Any caller-supplied
# sort token is translated through this map; an unknown token falls back
# to GAME_DEFAULT_SORT instead of becoming part of a SQL string.
GAME_SORT_CLAUSES: dict[str, str] = {
    "name": "g.name ASC",
    "date": "g.last_screenshot_date DESC NULLS LAST",
    "count": "g.screenshot_count DESC",
}
GAME_DEFAULT_SORT = "g.name ASC"


@measure_async("database", "game_list_private", threshold_ms=250)
async def list_games(sort: str = "name") -> list[dict]:
    """List all games with sorting."""
    db = await get_db()

    order_clause = GAME_SORT_CLAUSES.get(sort, GAME_DEFAULT_SORT)

    cursor = await db.execute(f"""
        SELECT g.* FROM games g
        ORDER BY {order_clause}
    """)

    columns = [desc[0] for desc in cursor.description]
    rows = await cursor.fetchall()
    return [dict(zip(columns, row)) for row in rows]


async def list_empty_games() -> list[dict]:
    """Games without any screenshot. The stored count lags behind while an upload runs."""
    db = await get_db()
    cursor = await db.execute(
        """SELECT id, name FROM games g
           WHERE NOT EXISTS (SELECT 1 FROM screenshots WHERE game_id = g.id) ORDER BY name"""
    )
    return [{"id": row[0], "name": row[1]} for row in await cursor.fetchall()]


async def get_game(game_id: int) -> dict | None:
    """Get a single game by ID."""
    db = await get_db()
    cursor = await db.execute("SELECT * FROM games WHERE id = ?", (game_id,))
    columns = [desc[0] for desc in cursor.description]
    row = await cursor.fetchone()
    if row is None:
        return None
    return dict(zip(columns, row))


async def get_game_by_name(name: str) -> dict | None:
    """Get a game by display name (case-insensitive).

    Case-insensitive matching is what prevents the Special K importer from
    creating ``Cyberpunk 2077`` alongside an existing ``CYBERPUNK 2077``
    or ``cyberpunk 2077``. Manual create routes also use this for the
    duplicate-name guard, so two games with the same name (modulo case)
    never coexist.
    """
    db = await get_db()
    cursor = await db.execute(
        "SELECT * FROM games WHERE LOWER(name) = LOWER(?) LIMIT 1",
        (name,),
    )
    columns = [desc[0] for desc in cursor.description]
    row = await cursor.fetchone()
    if row is None:
        return None
    return dict(zip(columns, row))


async def get_game_by_steam_app_id(app_id: int) -> dict | None:
    """Get a game by its Steam app ID."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT * FROM games WHERE steam_app_id = ?", (app_id,)
    )
    columns = [desc[0] for desc in cursor.description]
    row = await cursor.fetchone()
    if row is None:
        return None
    return dict(zip(columns, row))


async def create_game(
    name: str,
    steam_app_id: int | None = None,
    **extra_fields,
) -> dict:
    """Create a new game and its directory structure.

    Returns the created game dict.
    """
    db = await get_db()

    folder_name = sanitize_folder_name(name)

    # Ensure unique folder name
    existing_dir = get_game_dir(folder_name)
    counter = 1
    original_folder = folder_name
    while existing_dir.exists():
        folder_name = f"{original_folder} ({counter})"
        existing_dir = get_game_dir(folder_name)
        counter += 1

    # Create directories on disk
    ensure_game_directories(folder_name)

    # Insert into database
    fields = {
        "name": name,
        "folder_name": folder_name,
        "steam_app_id": steam_app_id,
        **{k: v for k, v in extra_fields.items() if v is not None},
    }

    columns = ", ".join(fields.keys())
    placeholders = ", ".join(["?"] * len(fields))
    values = list(fields.values())

    cursor = await db.execute(
        f"INSERT INTO games ({columns}) VALUES ({placeholders})",
        values,
    )
    await db.commit()

    return await get_game(cursor.lastrowid)


class GameNameConflictError(ValueError):
    """Another game already uses the requested name."""


async def update_game(game_id: int, **fields) -> dict | None:
    """Update game fields. Only non-None values are updated.

    A rename also rewrites the game's name in the search index, in the same
    commit. Raises ``GameNameConflictError`` when another game has the name.
    """
    db = await get_db()

    updates = {k: v for k, v in fields.items() if v is not None}
    if not updates:
        return await get_game(game_id)

    new_name = updates.get("name")
    if new_name is not None:
        # Names match case-insensitively everywhere else (importers, sync app),
        # so two games that differ only by case would be ambiguous.
        other = await get_game_by_name(new_name)
        if other and other["id"] != game_id:
            raise GameNameConflictError(f"A game named '{other['name']}' already exists")

    set_clauses = [f"{key} = ?" for key in updates]
    set_clauses.append("updated_at = datetime('now')")
    try:
        await db.execute(
            f"UPDATE games SET {', '.join(set_clauses)} WHERE id = ?",
            [*updates.values(), game_id],
        )
        if new_name is not None:
            # Search matches on the game name stored per screenshot.
            await db.execute(
                """UPDATE screenshots_fts_content SET game_name = ?
                   WHERE game_name IS NOT ?
                     AND rowid IN (SELECT id FROM screenshots WHERE game_id = ?)""",
                (new_name, new_name, game_id),
            )
        await db.commit()
    except sqlite3.IntegrityError as exc:
        await db.rollback()
        if "games.name" in str(exc):
            raise GameNameConflictError(f"A game named '{new_name}' already exists") from exc
        raise

    return await get_game(game_id)


async def delete_game(game_id: int) -> dict | None:
    """Move a game with all its screenshots to the trash. ``None`` if it doesn't exist.

    The files stay on disk until the trash is emptied. Adding the game again before
    that brings it back.
    """
    from backend.services import trash_service

    async with transaction() as db:
        game = await get_game(game_id)
        if game is None:
            return None
        cursor = await db.execute("SELECT * FROM screenshots WHERE game_id = ? ORDER BY id", (game_id,))
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns, row)) for row in await cursor.fetchall()]
        trash_id = await trash_service.put(db, "game", game, rows)
        await db.execute("DELETE FROM games WHERE id = ?", (game_id,))
    return {
        "game_name": game["name"],
        "deleted_captures": len({row["capture_group_id"] or row["id"] for row in rows}),
        "deleted_files": len(rows),
        "trash_ids": [trash_id],
    }


async def update_screenshot_stats(game_id: int, *, commit: bool = True) -> None:
    """Recalculate denormalized screenshot stats for a game."""
    db = await get_db()
    game_id = await resolve_game_id(game_id)

    cursor = await db.execute(
        """SELECT
            COUNT(DISTINCT COALESCE(capture_group_id, id)) as count,
            MIN(taken_at) as first_date,
            MAX(taken_at) as last_date
        FROM screenshots
        WHERE game_id = ?""",
        (game_id,),
    )
    row = await cursor.fetchone()
    count, first_date, last_date = row

    await db.execute(
        """UPDATE games SET
            screenshot_count = ?,
            first_screenshot_date = ?,
            last_screenshot_date = ?,
            updated_at = datetime('now')
        WHERE id = ?""",
        (count, first_date, last_date, game_id),
    )
    if commit:
        await db.commit()


async def get_or_create_game(
    name: str,
    steam_app_id: int | None = None,
    *,
    from_trash: bool = False,
    **extra_fields,
) -> dict:
    """Get an existing game or create a new one.

    Matches on steam_app_id first (if provided), then name. ``from_trash`` is for a
    person adding the game: if it was deleted, it comes back with its screenshots.
    """
    if from_trash:
        from backend.services import trash_service

        await trash_service.bring_back(name, steam_app_id)

    if steam_app_id:
        game = await get_game_by_steam_app_id(steam_app_id)
        if game:
            return game

    game = await get_game_by_name(name)
    if game:
        return game

    return await create_game(name, steam_app_id, **extra_fields)


@measure_async("database", "game_list_public", threshold_ms=250)
async def list_public_games(sort: str = "name") -> list[dict]:
    """List all public games with sorting."""
    db = await get_db()

    order_clause = GAME_SORT_CLAUSES.get(sort, GAME_DEFAULT_SORT)

    cursor = await db.execute(f"""
        SELECT g.* FROM games g
        WHERE g.is_public = 1
        ORDER BY {order_clause}
    """)

    columns = [desc[0] for desc in cursor.description]
    rows = await cursor.fetchall()
    return [dict(zip(columns, row)) for row in rows]


async def resolve_game_id(game_id: int) -> int:
    db = await get_db()
    cursor = await db.execute("SELECT target_id FROM game_redirects WHERE source_id = ?", (game_id,))
    row = await cursor.fetchone()
    return row[0] if row else game_id


async def merge_games(source_id: int, target_id: int) -> dict:
    """Atomically combine records, leaving irreplaceable originals at their paths."""
    from backend.services.screenshot_service import _sync_fts

    if source_id == target_id:
        raise ValueError("Cannot merge a game into itself")
    async with transaction() as db:
        source = await get_game(source_id)
        target = await get_game(target_id)
        if not source:
            raise ValueError(f"Source game {source_id} not found")
        if not target:
            raise ValueError(f"Target game {target_id} not found")
        cursor = await db.execute("SELECT id FROM screenshots WHERE game_id = ?", (source_id,))
        ids = [row[0] for row in await cursor.fetchall()]
        await db.execute(
            "UPDATE screenshots SET game_id = ?, updated_at = datetime('now') WHERE game_id = ?",
            (target_id, source_id),
        )
        # Running workers may still hold the old game ID and file paths.
        await db.execute("UPDATE upload_jobs SET game_id = ? WHERE game_id = ?", (target_id, source_id))
        await db.execute("UPDATE duplicate_candidates SET game_id = ? WHERE game_id = ?", (target_id, source_id))
        await db.execute("UPDATE game_redirects SET target_id = ? WHERE target_id = ?", (target_id, source_id))
        await db.execute("INSERT INTO game_redirects VALUES (?, ?)", (source_id, target_id))
        if not target.get("cover_image_path") and source.get("cover_image_path"):
            await db.execute(
                """UPDATE games SET cover_image_path = ?, accent_color = ?,
                       updated_at = datetime('now') WHERE id = ?""",
                (source["cover_image_path"], source.get("accent_color"), target_id),
            )
        # Keep the Steam app ID, or the next Steam import recreates the source game.
        if not target.get("steam_app_id") and source.get("steam_app_id"):
            await db.execute("UPDATE games SET steam_app_id = ? WHERE id = ?",
                             (source["steam_app_id"], target_id))
        for screenshot_id in ids:
            await _sync_fts(screenshot_id, commit=False)
        await update_screenshot_stats(target_id, commit=False)
        await db.execute("DELETE FROM games WHERE id = ?", (source_id,))
    return {"moved": len(ids), "had_collisions": 0, "source_id": source_id,
            "target_id": target_id, "target_name": target["name"]}


async def save_cover_image(game_id: int, image_data: bytes, filename: str = "cover.jpg") -> str:
    """Save cover art for a game and update the database.

    Returns the relative path to the cover image.
    """
    game = await get_game(game_id)
    if not game:
        raise ValueError(f"Game {game_id} not found")

    cover_path = get_game_dir(game["folder_name"]) / filename
    cover_path.write_bytes(image_data)

    rel_path = f"{game['folder_name']}/{filename}"
    from backend.services.cover_accent import accent_for_cover

    await update_game(
        game_id, cover_image_path=rel_path, accent_color=await accent_for_cover(rel_path)
    )
    return rel_path
