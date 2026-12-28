"""Screenshot management service: CRUD, file management, FTS sync."""

import base64
import binascii
import json

from backend.database import atomic, get_db
from backend.services.capture_matching import find_variant_group, share_capture_time
from backend.services.game_service import update_screenshot_stats
from backend.services.image_processor import parse_capture_time
from backend.services.media_cache_service import media_version
from backend.services.performance_diagnostics import measure_async

# GV-013: explicit allowlist for ORDER BY fragments — see game_service for
# the rationale.
SCREENSHOT_SORT_CLAUSES: dict[str, str] = {
    "date_asc": "MIN(taken_at) ASC, MIN(id) ASC",
    "date_desc": "MAX(taken_at) DESC, MAX(id) DESC",
    "name": "MIN(filename) ASC, MIN(id) ASC",
}
SCREENSHOT_DEFAULT_SORT = SCREENSHOT_SORT_CLAUSES["date_desc"]

_VARIANT_PREFERENCE = """CASE
    WHEN COALESCE(
        s.is_hdr,
        lower(COALESCE(s.format, '')) IN ('jxr', 'wdp')
    ) = 1 THEN 1
    ELSE 0
END, s.id"""

_CURSOR_VERSION = 1

def _normalized_sort(sort: str) -> str:
    return sort if sort in SCREENSHOT_SORT_CLAUSES else "date_desc"


def _encode_screenshot_cursor(sort: str, value: str | None, tie_id: int) -> str:
    payload = json.dumps(
        {"v": _CURSOR_VERSION, "sort": sort, "value": value, "tie_id": tie_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def _decode_screenshot_cursor(encoded: str, sort: str) -> tuple[str | None, int]:
    try:
        padding = "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded + padding))
        value = payload["value"]
        tie_id = payload["tie_id"]
        if (
            payload.get("v") != _CURSOR_VERSION
            or payload.get("sort") != sort
            or (value is not None and not isinstance(value, str))
            or not isinstance(tie_id, int)
            or isinstance(tie_id, bool)
        ):
            raise ValueError
    except (
        binascii.Error,
        KeyError,
        TypeError,
        UnicodeDecodeError,
        ValueError,
        json.JSONDecodeError,
    ) as error:
        raise ValueError("Invalid or incompatible screenshot cursor") from error
    return value, tie_id


async def _capture_total(game_id: int) -> int:
    db = await get_db()
    cursor = await db.execute(
        """SELECT COUNT(DISTINCT COALESCE(capture_group_id, id))
           FROM screenshots WHERE game_id = ?""",
        (game_id,),
    )
    return (await cursor.fetchone())[0]


async def _materialize_capture_groups(game_id: int, group_ids: list[int]) -> list[dict]:
    if not group_ids:
        return []

    db = await get_db()
    placeholders = ", ".join("?" for _ in group_ids)
    cursor = await db.execute(
        f"""SELECT s.id, s.game_id, s.filename, s.taken_at, s.uploaded_at,
                   s.updated_at AS media_updated_at,
                   s.is_favorite,
                   EXISTS(
                       SELECT 1 FROM annotations a WHERE a.screenshot_id = s.id
                   ) AS has_annotation,
                   COALESCE(s.capture_group_id, s.id) AS group_id
            FROM screenshots s
            WHERE s.game_id = ?
              AND COALESCE(s.capture_group_id, s.id) IN ({placeholders})
            ORDER BY COALESCE(s.capture_group_id, s.id), {_VARIANT_PREFERENCE}""",
        (game_id, *group_ids),
    )
    variant_columns = [desc[0] for desc in cursor.description]
    variants_by_group: dict[int, list[dict]] = {group_id: [] for group_id in group_ids}
    for row in await cursor.fetchall():
        variant = dict(zip(variant_columns, row))
        group_id = variant.pop("group_id")
        variant["media_version"] = media_version(variant.pop("media_updated_at"))
        variants_by_group.setdefault(group_id, []).append(variant)

    screenshots = []
    for group_id in group_ids:
        variants = variants_by_group.get(group_id, [])
        if not variants:
            continue
        screenshot = dict(variants[0])
        screenshot["variant_count"] = len(variants)
        screenshot["is_favorite"] = any(item.get("is_favorite") for item in variants)
        screenshot["has_annotation"] = any(item.get("has_annotation") for item in variants)
        screenshots.append(screenshot)
    return screenshots


@measure_async("database", "gallery_offset", threshold_ms=250)
async def list_screenshots(
    game_id: int,
    page: int = 1,
    limit: int = 50,
    sort: str = "date_desc",
) -> tuple[list[dict], int]:
    """List screenshots for a game with pagination.

    Returns (screenshots_list, total_count).
    """
    db = await get_db()

    order_clause = SCREENSHOT_SORT_CLAUSES.get(sort, SCREENSHOT_DEFAULT_SORT)

    # Paginate logical captures, not physical variants.
    total = await _capture_total(game_id)

    # Page compact group IDs first so only variants for the visible captures
    # are materialized below.
    offset = (page - 1) * limit
    cursor = await db.execute(
        f"""SELECT COALESCE(capture_group_id, id) AS group_id
            FROM screenshots
            WHERE game_id = ?
            GROUP BY COALESCE(capture_group_id, id)
            ORDER BY {order_clause}
            LIMIT ? OFFSET ?""",
        (game_id, limit, offset),
    )
    group_ids = [row[0] for row in await cursor.fetchall()]
    return await _materialize_capture_groups(game_id, group_ids), total


@measure_async("database", "gallery_cursor", threshold_ms=250)
async def list_screenshots_cursor(
    game_id: int,
    cursor: str | None = None,
    limit: int = 50,
    sort: str = "date_desc",
) -> tuple[list[dict], int, str | None]:
    """List logical captures after an opaque, sort-bound cursor."""
    db = await get_db()
    sort = _normalized_sort(sort)
    order_clause = SCREENSHOT_SORT_CLAUSES[sort]
    having_clause = ""
    params: list[object] = [game_id]

    if cursor:
        value, tie_id = _decode_screenshot_cursor(cursor, sort)
        if sort == "date_desc":
            if value is None:
                having_clause = "HAVING MAX(taken_at) IS NULL AND MAX(id) < ?"
                params.append(tie_id)
            else:
                having_clause = """HAVING MAX(taken_at) IS NULL
                    OR MAX(taken_at) < ?
                    OR (MAX(taken_at) = ? AND MAX(id) < ?)"""
                params.extend((value, value, tie_id))
        elif sort == "date_asc":
            if value is None:
                having_clause = """HAVING (MIN(taken_at) IS NULL AND MIN(id) > ?)
                    OR MIN(taken_at) IS NOT NULL"""
                params.append(tie_id)
            else:
                having_clause = """HAVING MIN(taken_at) > ?
                    OR (MIN(taken_at) = ? AND MIN(id) > ?)"""
                params.extend((value, value, tie_id))
        else:
            if value is None:
                raise ValueError("Invalid or incompatible screenshot cursor")
            having_clause = """HAVING MIN(filename) > ?
                OR (MIN(filename) = ? AND MIN(id) > ?)"""
            params.extend((value, value, tie_id))

    if sort == "date_desc":
        sort_projection = "MAX(taken_at) AS sort_value, MAX(id) AS tie_id"
    elif sort == "date_asc":
        sort_projection = "MIN(taken_at) AS sort_value, MIN(id) AS tie_id"
    else:
        sort_projection = "MIN(filename) AS sort_value, MIN(id) AS tie_id"

    params.append(limit + 1)
    page_cursor = await db.execute(
        f"""SELECT COALESCE(capture_group_id, id) AS group_id,
                   {sort_projection}
            FROM screenshots
            WHERE game_id = ?
            GROUP BY COALESCE(capture_group_id, id)
            {having_clause}
            ORDER BY {order_clause}
            LIMIT ?""",
        params,
    )
    rows = await page_cursor.fetchall()
    has_more = len(rows) > limit
    visible_rows = rows[:limit]
    group_ids = [row[0] for row in visible_rows]
    total = await _capture_total(game_id)
    screenshots = await _materialize_capture_groups(game_id, group_ids)

    next_cursor = None
    if has_more and visible_rows:
        _, value, tie_id = visible_rows[-1]
        next_cursor = _encode_screenshot_cursor(sort, value, tie_id)
    return screenshots, total, next_cursor


@measure_async("database", "capture_order", threshold_ms=250)
async def get_capture_order(screenshot_id: int, sort: str = "date_desc") -> dict | None:
    """The order the viewer's arrows follow: every capture of this one's game.

    Only ids, so even a game with thousands of captures is a small answer. The ids
    and their order match ``list_screenshots_cursor``.
    """
    db = await get_db()
    cursor = await db.execute(
        """SELECT s.game_id, g.name, COALESCE(s.capture_group_id, s.id)
           FROM screenshots s JOIN games g ON g.id = s.game_id WHERE s.id = ?""",
        (screenshot_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    game_id, game_name, group_id = row
    cursor = await db.execute(
        f"""SELECT COALESCE(capture_group_id, id) AS group_id,
                   MAX(CASE WHEN is_capture_primary = 1 THEN id END)
            FROM screenshots
            WHERE game_id = ?
            GROUP BY COALESCE(capture_group_id, id)
            ORDER BY {SCREENSHOT_SORT_CLAUSES[_normalized_sort(sort)]}""",
        (game_id,),
    )
    captures = await cursor.fetchall()
    return {
        "game_id": game_id,
        "game_name": game_name,
        # A link can name any file of a capture; the lists show its main one.
        "capture_id": next((shown for group, shown in captures if group == group_id), screenshot_id),
        "ids": [shown for _, shown in captures if shown is not None],
    }


async def get_screenshot(screenshot_id: int) -> dict | None:
    """Get a single screenshot with annotation flag."""
    db = await get_db()
    cursor = await db.execute(
        """SELECT s.*,
            EXISTS(SELECT 1 FROM annotations a WHERE a.screenshot_id = s.id) as has_annotation
        FROM screenshots s
        WHERE s.id = ?""",
        (screenshot_id,),
    )
    columns = [desc[0] for desc in cursor.description]
    row = await cursor.fetchone()
    if row is None:
        return None
    return dict(zip(columns, row))


async def get_capture_details(screenshot_id: int) -> dict | None:
    """Get one logical capture and all physical variants for the viewer."""
    identity = await _get_capture_identity(screenshot_id)
    if identity is None:
        return None

    game_id, group_id = identity
    db = await get_db()
    cursor = await db.execute(
        f"""SELECT s.*,
                   EXISTS(
                       SELECT 1 FROM annotations a WHERE a.screenshot_id = s.id
                   ) AS has_annotation
            FROM screenshots s
            WHERE s.game_id = ?
              AND COALESCE(s.capture_group_id, s.id) = ?
            ORDER BY {_VARIANT_PREFERENCE}""",
        (game_id, group_id),
    )
    columns = [desc[0] for desc in cursor.description]
    variants = [dict(zip(columns, row)) for row in await cursor.fetchall()]
    if not variants:
        return None

    for variant in variants:
        variant["media_version"] = media_version(variant["updated_at"])

    capture = dict(variants[0])
    capture["variants"] = variants
    capture["variant_count"] = len(variants)
    capture["is_favorite"] = any(item.get("is_favorite") for item in variants)
    capture["has_annotation"] = any(item.get("has_annotation") for item in variants)
    return capture


async def get_screenshot_media(screenshot_id: int) -> dict | None:
    """Get only fields required to serve screenshot media."""
    db = await get_db()
    cursor = await db.execute(
        """SELECT id, file_path, thumbnail_path_sm, thumbnail_path_md, preview_path, format,
                  updated_at
           FROM screenshots WHERE id = ?""",
        (screenshot_id,),
    )
    columns = [desc[0] for desc in cursor.description]
    row = await cursor.fetchone()
    if row is None:
        return None
    screenshot = dict(zip(columns, row))
    screenshot["media_version"] = media_version(screenshot.pop("updated_at"))
    return screenshot


@atomic
async def create_screenshot(
    game_id: int,
    filename: str,
    file_path: str,
    source: str = "upload",
    recalculate_stats: bool = True,
    **extra_fields,
) -> dict:
    """Create a screenshot record in the database and sync FTS index."""
    db = await get_db()
    from backend.services.game_service import resolve_game_id
    game_id = await resolve_game_id(game_id)

    fields = {
        "game_id": game_id,
        "filename": filename,
        "file_path": file_path,
        "source": source,
        **{k: v for k, v in extra_fields.items() if v is not None},
    }

    if fields.get("capture_group_id") is None:
        # Steam's JPG, Special K's JXR and PNG of one moment become one capture.
        group_id = await find_variant_group(db, fields)
        if group_id is not None:
            fields["capture_group_id"] = group_id

    columns = ", ".join(fields.keys())
    placeholders = ", ".join(["?"] * len(fields))
    values = list(fields.values())

    cursor = await db.execute(
        f"INSERT INTO screenshots ({columns}) VALUES ({placeholders})",
        values,
    )
    screenshot_id = cursor.lastrowid
    if fields.get("sha256_hash"):
        # Imports and Sync skip deleted files before they get here, so a file that
        # arrives anyway was uploaded on purpose: stop treating it as deleted.
        await db.execute(
            "DELETE FROM deleted_screenshots WHERE sha256_hash = ?",
            (fields["sha256_hash"],),
        )
    if fields.get("capture_group_id") is None:
        await db.execute(
            "UPDATE screenshots SET capture_group_id = ? WHERE id = ?",
            (screenshot_id, screenshot_id),
        )
    else:
        await share_capture_time(db, game_id, fields["capture_group_id"])
    # Sync FTS index
    await _sync_fts(screenshot_id, commit=False)

    # Update game stats
    if recalculate_stats:
        await update_screenshot_stats(game_id, commit=False)

    return await get_screenshot(screenshot_id)


@atomic
async def ungroup_screenshot(screenshot_id: int) -> dict | None:
    """Detach one variant without deleting any files, notes, or share links."""
    db = await get_db()
    identity = await _get_capture_identity(screenshot_id)
    if not identity:
        return None
    game_id, group_id = identity
    members = await _get_capture_member_ids(game_id, group_id)
    others = [member for member in members if member != screenshot_id]
    if others:
        annotation = await get_annotation(screenshot_id)
        if annotation:
            # Both sides retain the previously shared note, including the case
            # where the only physical annotation belonged to the detached asset.
            for member in members:
                await db.execute(
                    """INSERT OR IGNORE INTO annotations (screenshot_id, content, content_html)
                       VALUES (?, ?, ?)""",
                    (member, annotation["content"], annotation.get("content_html")),
                )
        await db.execute(
            """UPDATE screenshots SET capture_group_id = ?, updated_at = datetime('now')
               WHERE game_id = ? AND COALESCE(capture_group_id, id) = ?""",
            (min(others), game_id, group_id),
        )
        await db.execute("UPDATE screenshots SET capture_group_id = id WHERE id = ?", (screenshot_id,))
        for other in others:
            left, right = sorted((screenshot_id, other))
            await db.execute(
                """INSERT INTO duplicate_candidates
                   (game_id, left_screenshot_id, right_screenshot_id, hash_distance, reason, confidence, status)
                   VALUES (?, ?, ?, 0, 'manual_ungroup', 'likely', 'dismissed')
                   ON CONFLICT(left_screenshot_id, right_screenshot_id)
                   DO UPDATE SET status = 'dismissed', updated_at = datetime('now')""",
                (game_id, left, right),
            )
        for member in members:
            await _sync_fts(member, commit=False)
        await update_screenshot_stats(game_id, commit=False)
    return await get_capture_details(screenshot_id)


@atomic
async def delete_screenshot(screenshot_id: int) -> bool:
    """Delete a screenshot record, its search entry and its game stats together."""
    db = await get_db()

    screenshot = await get_screenshot(screenshot_id)
    if not screenshot:
        return False

    game_id = screenshot["game_id"]

    # Remove FTS entry
    await db.execute(
        "DELETE FROM screenshots_fts_content WHERE rowid = ?",
        (screenshot_id,),
    )

    # Remove screenshot
    await db.execute("DELETE FROM screenshots WHERE id = ?", (screenshot_id,))
    await update_screenshot_stats(game_id, commit=False)

    return True


async def _get_capture_identity(screenshot_id: int) -> tuple[int, int] | None:
    db = await get_db()
    cursor = await db.execute(
        """SELECT game_id, COALESCE(capture_group_id, id)
           FROM screenshots WHERE id = ?""",
        (screenshot_id,),
    )
    row = await cursor.fetchone()
    return (row[0], row[1]) if row else None


async def _get_capture_member_ids(game_id: int, capture_group_id: int) -> list[int]:
    db = await get_db()
    cursor = await db.execute(
        """SELECT id FROM screenshots
           WHERE game_id = ? AND COALESCE(capture_group_id, id) = ?
           ORDER BY id""",
        (game_id, capture_group_id),
    )
    return [row[0] for row in await cursor.fetchall()]


@atomic
async def toggle_favorite(screenshot_id: int) -> bool:
    """Toggle favorite status for the logical capture."""
    db = await get_db()
    identity = await _get_capture_identity(screenshot_id)
    if not identity:
        raise ValueError(f"Screenshot {screenshot_id} not found")

    game_id, capture_group_id = identity
    cursor = await db.execute(
        """SELECT MAX(is_favorite) FROM screenshots
           WHERE game_id = ? AND COALESCE(capture_group_id, id) = ?""",
        (game_id, capture_group_id),
    )
    new_value = 0 if (await cursor.fetchone())[0] else 1
    await db.execute(
        """UPDATE screenshots SET is_favorite = ?, updated_at = datetime('now')
           WHERE game_id = ? AND COALESCE(capture_group_id, id) = ?""",
        (new_value, game_id, capture_group_id),
    )
    return bool(new_value)


async def check_duplicate_hash(sha256_hash: str) -> dict | None:
    """Check if a screenshot with this hash already exists."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT id, game_id, filename FROM screenshots WHERE sha256_hash = ?",
        (sha256_hash,),
    )
    row = await cursor.fetchone()
    if row:
        return {"id": row[0], "game_id": row[1], "filename": row[2]}
    return None


async def claim_unless_duplicate(key: str, sha256: str, claimed: set[str]) -> bool:
    """Check the in-flight claims and the library; claim ``key`` if it's new.

    The claim is taken before awaiting the database: claiming after the await
    let two workers holding identical files both miss the check and both import.
    The caller releases a claim returned as ``False`` when it's done.
    """
    if key in claimed:
        return True
    claimed.add(key)
    try:
        # Imports skip files the person deleted, as well as ones already stored.
        duplicate = (
            await check_duplicate_hash(sha256) is not None
            or await is_deleted_hash(sha256)
        )
    except BaseException:
        claimed.discard(key)
        raise
    if duplicate:
        claimed.discard(key)
    return duplicate


async def is_deleted_hash(sha256_hash: str) -> bool:
    """Whether a file with this hash was deleted from the library on purpose."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT 1 FROM deleted_screenshots WHERE sha256_hash = ?",
        (sha256_hash,),
    )
    return await cursor.fetchone() is not None


async def is_deleted_steam_id(steam_id: str) -> bool:
    """Whether this Steam screenshot was deleted from the library on purpose."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT 1 FROM deleted_screenshots WHERE steam_screenshot_id = ?", (steam_id,)
    )
    return await cursor.fetchone() is not None


@atomic
async def remember_deleted_steam_id(sha256_hash: str, steam_id: str) -> None:
    """Deleted before the Steam id was kept: note it, so the next import skips the download."""
    db = await get_db()
    await db.execute(
        """UPDATE deleted_screenshots SET steam_screenshot_id = ?
           WHERE sha256_hash = ? AND steam_screenshot_id IS NULL""",
        (steam_id, sha256_hash),
    )


async def check_duplicate_steam_id(steam_id: str) -> bool:
    """Check if a screenshot with this Steam ID already exists."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT 1 FROM screenshots WHERE steam_screenshot_id = ?",
        (steam_id,),
    )
    return await cursor.fetchone() is not None


async def apply_capture_time_hints(times: dict[str, str]) -> int:
    """Date stored copies that have no capture time from times a client reports.

    ``times`` maps a file's sha256 to when the copy on the client was taken.
    Only rows with ``taken_at`` NULL change; their grouped copies share the time.
    Returns how many rows were dated.
    """
    db = await get_db()
    dated = 0
    games: set[int] = set()
    for sha, when in times.items():
        captured = parse_capture_time(when) if isinstance(when, str) else None
        if captured is None:
            continue
        cursor = await db.execute(
            """SELECT id, game_id, COALESCE(capture_group_id, id) FROM screenshots
               WHERE sha256_hash = ? AND taken_at IS NULL""",
            (sha,),
        )
        for screenshot_id, game_id, group_id in await cursor.fetchall():
            await db.execute(
                "UPDATE screenshots SET taken_at = ? WHERE id = ? AND taken_at IS NULL",
                (captured.isoformat(timespec="seconds"), screenshot_id),
            )
            await share_capture_time(db, game_id, group_id)
            dated += 1
            games.add(game_id)
    for game_id in games:
        await update_screenshot_stats(game_id, commit=False)
    if dated:
        await db.commit()
    return dated


async def check_hashes_batch(hashes: list[str]) -> set[str]:
    """Return the subset of hashes the server has, or that were deleted on purpose.

    GameVault Sync uploads whatever this leaves out, so a deleted screenshot
    counts as present: otherwise the next sync would upload it again.
    """
    if not hashes:
        return set()
    db = await get_db()
    existing: set[str] = set()
    # SQLite has a variable limit (~999), so batch in chunks
    chunk_size = 400
    for i in range(0, len(hashes), chunk_size):
        chunk = hashes[i : i + chunk_size]
        placeholders = ", ".join(["?"] * len(chunk))
        cursor = await db.execute(
            f"""SELECT sha256_hash FROM screenshots WHERE sha256_hash IN ({placeholders})
                UNION
                SELECT sha256_hash FROM deleted_screenshots WHERE sha256_hash IN ({placeholders})""",
            chunk + chunk,
        )
        rows = await cursor.fetchall()
        existing.update(row[0] for row in rows)
    return existing


# ── Annotation helpers ───────────────────────────────────────────────────────

async def get_annotation(screenshot_id: int) -> dict | None:
    """Get the annotation attached to a logical capture."""
    db = await get_db()
    identity = await _get_capture_identity(screenshot_id)
    if not identity:
        return None
    game_id, capture_group_id = identity
    cursor = await db.execute(
        """SELECT a.* FROM annotations a
           JOIN screenshots s ON s.id = a.screenshot_id
           WHERE s.game_id = ? AND COALESCE(s.capture_group_id, s.id) = ?
           ORDER BY CASE WHEN s.id = ? THEN 0 ELSE 1 END,
                    a.updated_at DESC, a.id DESC
           LIMIT 1""",
        (game_id, capture_group_id, screenshot_id),
    )
    columns = [desc[0] for desc in cursor.description]
    row = await cursor.fetchone()
    if row is None:
        return None
    return dict(zip(columns, row))


async def get_screenshot_by_source_key(game_id: int, source_key: str) -> dict | None:
    """Find an idempotent import result by its stable source identity."""
    db = await get_db()
    cursor = await db.execute(
        """SELECT id FROM screenshots
           WHERE game_id = ? AND source_key = ? ORDER BY id LIMIT 1""",
        (game_id, source_key),
    )
    row = await cursor.fetchone()
    return await get_screenshot(row[0]) if row else None


@atomic
async def save_annotation(screenshot_id: int, content: str, content_html: str | None = None) -> dict:
    """Create or update the annotation for a logical capture."""
    db = await get_db()

    identity = await _get_capture_identity(screenshot_id)
    if not identity:
        raise ValueError(f"Screenshot {screenshot_id} not found")
    member_ids = await _get_capture_member_ids(*identity)
    existing = await get_annotation(screenshot_id)
    if existing:
        await db.execute(
            """UPDATE annotations SET content = ?, content_html = ?, updated_at = datetime('now')
               WHERE id = ?""",
            (content, content_html, existing["id"]),
        )
        await db.execute(
            f"""DELETE FROM annotations
                WHERE screenshot_id IN ({', '.join('?' for _ in member_ids)})
                  AND id != ?""",
            (*member_ids, existing["id"]),
        )
    else:
        await db.execute(
            "INSERT INTO annotations (screenshot_id, content, content_html) VALUES (?, ?, ?)",
            (screenshot_id, content, content_html),
        )
    # Re-sync every physical member so stale pre-group annotations disappear.
    for member_id in member_ids:
        await _sync_fts(member_id, commit=False)

    return await get_annotation(screenshot_id)


@atomic
async def delete_annotation(screenshot_id: int) -> bool:
    """Delete every annotation attached to a logical capture."""
    db = await get_db()
    identity = await _get_capture_identity(screenshot_id)
    if not identity:
        return False
    game_id, capture_group_id = identity
    member_ids = await _get_capture_member_ids(game_id, capture_group_id)
    cursor = await db.execute(
        f"DELETE FROM annotations WHERE screenshot_id IN ({', '.join('?' for _ in member_ids)})",
        member_ids,
    )
    # Re-sync FTS without annotation
    for member_id in member_ids:
        await _sync_fts(member_id, commit=False)

    return cursor.rowcount > 0


# ── FTS sync ─────────────────────────────────────────────────────────────────

async def _sync_fts(screenshot_id: int, *, commit: bool = True) -> None:
    """Sync the FTS index for a screenshot."""
    db = await get_db()

    # Get screenshot + game name + annotation
    cursor = await db.execute(
        """SELECT s.filename, s.steam_description, g.name as game_name,
                  a.content as annotation_content
           FROM screenshots s
           JOIN games g ON g.id = s.game_id
           LEFT JOIN annotations a ON a.screenshot_id = s.id
           WHERE s.id = ?""",
        (screenshot_id,),
    )
    row = await cursor.fetchone()
    if not row:
        return

    filename, steam_desc, game_name, annotation = row

    # Upsert into FTS content table (triggers handle the virtual table)
    await db.execute(
        """INSERT INTO screenshots_fts_content
           (rowid, game_name, filename, steam_description, annotation_content)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(rowid) DO UPDATE SET
               game_name = excluded.game_name,
               filename = excluded.filename,
               steam_description = excluded.steam_description,
               annotation_content = excluded.annotation_content""",
        (screenshot_id, game_name, filename, steam_desc or "", annotation or ""),
    )
    if commit:
        await db.commit()
