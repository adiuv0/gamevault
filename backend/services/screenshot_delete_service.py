"""Move captures, or one file of a capture, to the trash.

A capture is a logical screenshot: Steam's JPG and Special K's JXR/PNG of one
moment are grouped into one. Deleting a capture takes every file in it; deleting a
variant takes one file and keeps the rest, moving the note, share link and
favourite to a file that stays.

The files stay on disk until the trash is emptied (see ``trash_service``).
"""

from backend.database import get_db, transaction
from backend.services import trash_service
from backend.services.game_service import get_game, update_screenshot_stats

# Enough for a big selection in the grid, small enough for one transaction.
MAX_BULK_DELETE = 2000


async def _rows(where: str, params: tuple) -> list[dict]:
    db = await get_db()
    cursor = await db.execute(f"SELECT * FROM screenshots WHERE {where}", params)
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in await cursor.fetchall()]


async def _capture_rows(screenshot_id: int) -> list[dict]:
    """Every file of the capture ``screenshot_id`` belongs to."""
    return await _rows(
        """(game_id, COALESCE(capture_group_id, id)) IN (
               SELECT game_id, COALESCE(capture_group_id, id)
               FROM screenshots WHERE id = ?
           ) ORDER BY id""",
        (screenshot_id,),
    )


async def _hand_over_to(db, removed: dict, survivor_id: int) -> None:
    """Keep what belonged to the whole capture when one of its files goes."""
    # The capture's note reads from any of its files: move this file's note only
    # when the file that stays has none of its own.
    await db.execute(
        """UPDATE annotations SET screenshot_id = ?
           WHERE screenshot_id = ?
             AND NOT EXISTS (SELECT 1 FROM annotations WHERE screenshot_id = ?)""",
        (survivor_id, removed["id"], survivor_id),
    )
    await db.execute(
        "UPDATE share_links SET screenshot_id = ? WHERE screenshot_id = ?",
        (survivor_id, removed["id"]),
    )
    if removed.get("is_favorite"):
        await db.execute(
            "UPDATE screenshots SET is_favorite = 1 WHERE id = ?", (survivor_id,)
        )


async def delete_variant(screenshot_id: int) -> dict | None:
    """Delete one file of a capture. Returns None when it doesn't exist.

    When it was the capture's only file, the whole capture goes.
    """
    async with transaction() as db:
        members = await _capture_rows(screenshot_id)
        removed = next((row for row in members if row["id"] == screenshot_id), None)
        if removed is None:
            return None
        others = [row for row in members if row["id"] != screenshot_id]
        survivor_id = others[0]["id"] if others else None
        if survivor_id is not None:
            await _hand_over_to(db, removed, survivor_id)
            group_id = removed.get("capture_group_id") or removed["id"]
            if group_id == removed["id"]:
                # The group was named after this row: name it after a file that stays.
                await db.execute(
                    """UPDATE screenshots SET capture_group_id = ?
                       WHERE game_id = ? AND COALESCE(capture_group_id, id) = ?""",
                    (survivor_id, removed["game_id"], group_id),
                )
        trash_id = await trash_service.put(
            db,
            "file" if others else "captures",
            await get_game(removed["game_id"]),
            [removed],
            rejoin_id=survivor_id,
        )
        await update_screenshot_stats(removed["game_id"], commit=False)

    return {
        "deleted_files": 1,
        "deleted_captures": 0 if others else 1,
        "remaining_id": survivor_id,
        "trash_ids": [trash_id],
    }


async def delete_captures(screenshot_ids: list[int]) -> dict:
    """Delete whole captures (every file in each). Unknown ids are skipped."""
    async with transaction() as db:
        rows: dict[int, dict] = {}
        captures: set[tuple[int, int]] = set()
        for screenshot_id in dict.fromkeys(screenshot_ids):
            if screenshot_id in rows:
                continue
            members = await _capture_rows(screenshot_id)
            if not members:
                continue
            first = members[0]
            captures.add((first["game_id"], first.get("capture_group_id") or first["id"]))
            for row in members:
                rows[row["id"]] = row
        by_game: dict[int, list[dict]] = {}
        for row in rows.values():
            by_game.setdefault(row["game_id"], []).append(row)
        trash_ids = []
        for game_id, doomed in by_game.items():
            trash_ids.append(
                await trash_service.put(db, "captures", await get_game(game_id), doomed)
            )
            await update_screenshot_stats(game_id, commit=False)

    return {
        "deleted_files": len(rows),
        "deleted_captures": len(captures),
        "trash_ids": trash_ids,
    }
