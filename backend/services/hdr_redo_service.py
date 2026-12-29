"""Convert the HDR captures already in the library again, with the current settings.

Thumbnails, previews and full-size renders are made once, at import. After the
conversion or its settings change, this job makes them again from the originals. A
4K capture takes a second or two, so a large library takes hours: the job works on
one file at a time, survives restarts, and can be stopped and continued.

One ``maintenance_jobs`` row records a run. A run that ends sets ``total`` to what it
processed, so a completed row with less than its total was stopped by the user.
"""

import asyncio
import logging
import time
from pathlib import Path

from backend.database import get_db, transaction
from backend.services.filesystem import safe_library_path
from backend.services.hdr_processor import is_hdr_source
from backend.services.image_processor import generate_thumbnails_with_hash

JOB_KIND = "hdr_redo"

logger = logging.getLogger(__name__)

_IS_HDR = "(s.is_hdr = 1 OR lower(COALESCE(s.format, '')) IN ('jxr', 'wdp'))"

_task: asyncio.Task | None = None
_look_again = False
# When the current run began and what it has converted since, for the time left.
_pace: tuple[float, int] = (0.0, 0)


async def _latest_job(db) -> dict | None:
    cursor = await db.execute(
        """SELECT id, status, cursor_id, total, processed, errors, created_at, completed_at
           FROM maintenance_jobs WHERE kind = ? ORDER BY id DESC LIMIT 1""",
        (JOB_KIND,),
    )
    row = await cursor.fetchone()
    return dict(zip((column[0] for column in cursor.description), row)) if row else None


async def _count_files(db) -> int:
    cursor = await db.execute(f"SELECT COUNT(*) FROM screenshots s WHERE {_IS_HDR}")
    return (await cursor.fetchone())[0]


async def _new_job(db) -> None:
    await db.execute(
        "INSERT INTO maintenance_jobs (kind, total) VALUES (?, ?)",
        (JOB_KIND, await _count_files(db)),
    )


def _is_stopped(job: dict | None) -> bool:
    return bool(job) and job["status"] == "completed" and job["processed"] < job["total"]


async def get_status() -> dict:
    """What the Settings page shows: how many HDR files there are, and the last run."""
    db = await get_db()
    job = await _latest_job(db)
    status = {
        "files": await _count_files(db),
        "state": "idle", "processed": 0, "total": 0, "errors": 0,
        "seconds_left": None, "finished_at": None,
    }
    if job is None:
        return status
    if job["status"] in ("pending", "running"):
        state = "running"
    elif job["status"] == "failed":
        state = "failed"
    else:
        state = "stopped" if _is_stopped(job) else "done"
    started, converted = _pace
    if state == "running" and converted >= 3:
        each = (time.monotonic() - started) / converted
        status["seconds_left"] = round(each * max(job["total"] - job["processed"], 0))
    return status | {
        "state": state,
        "processed": job["processed"],
        "total": job["total"],
        "errors": job["errors"],
        "finished_at": job["completed_at"],
    }


async def start() -> dict:
    """Start a run, or continue one that was stopped or failed."""
    async with transaction() as db:
        job = await _latest_job(db)
        if job and (job["status"] == "failed" or _is_stopped(job)):
            await db.execute(
                """UPDATE maintenance_jobs SET status = 'pending', error_message = NULL,
                       completed_at = NULL, updated_at = datetime('now') WHERE id = ?""",
                (job["id"],),
            )
        elif job is None or job["status"] == "completed":
            await _new_job(db)
    _ensure_running()
    return await get_status()


async def stop() -> dict:
    """Stop after the file being converted now. ``start`` continues from there."""
    db = await get_db()
    await db.execute(
        """UPDATE maintenance_jobs SET status = 'completed', completed_at = datetime('now'),
               updated_at = datetime('now')
           WHERE kind = ? AND status IN ('pending', 'running', 'failed')""",
        (JOB_KIND,),
    )
    await db.commit()
    return await get_status()


async def look_changed() -> None:
    """Begin again after the settings changed, so no run mixes two looks."""
    async with transaction() as db:
        job = await _latest_job(db)
        if job is None:
            return
        active = job["status"] in ("pending", "running")
        await db.execute(
            """UPDATE maintenance_jobs SET status = 'completed', total = processed,
                   completed_at = COALESCE(completed_at, datetime('now')),
                   updated_at = datetime('now') WHERE id = ?""",
            (job["id"],),
        )
        if active:
            await _new_job(db)
    if active:
        _ensure_running()


async def resume() -> None:
    """Continue a run that a restart interrupted. Called at startup."""
    job = await _latest_job(await get_db())
    if job and job["status"] in ("pending", "running"):
        _ensure_running()


async def shut_down() -> None:
    """Cancel the worker; its job stays queued for the next start."""
    global _task
    task, _task = _task, None
    if task is not None and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _ensure_running() -> None:
    global _task, _look_again
    _look_again = True
    if _task is None or _task.done():
        _task = asyncio.create_task(_work(), name="gamevault-hdr-redo")


async def _work() -> None:
    global _look_again, _pace
    job_id = None
    while True:
        db = await get_db()
        job = await _latest_job(db)
        if job is None or job["status"] not in ("pending", "running"):
            # A run started while this query was answered must not be missed.
            if not _look_again:
                return
            _look_again = False
            continue
        _look_again = False
        if job["id"] != job_id:
            job_id = job["id"]
            _pace = (time.monotonic(), 0)
        try:
            await _convert_next(db, job)
        except Exception as error:  # noqa: BLE001 - start() or a restart continues the run
            logger.warning("Converting HDR captures again stopped: %s", error)
            await db.rollback()
            await db.execute(
                """UPDATE maintenance_jobs SET status = 'failed', error_message = ?,
                       updated_at = datetime('now')
                   WHERE id = ? AND status IN ('pending', 'running')""",
                (str(error)[:500], job_id),
            )
            await db.commit()
            job_id = None


async def _convert_next(db, job: dict) -> None:
    """Convert the next file of a run, or end the run."""
    global _pace
    # Files added after the run began already have the current look.
    cursor = await db.execute(
        f"""SELECT s.id, s.file_path, s.filename, g.folder_name
            FROM screenshots s JOIN games g ON g.id = s.game_id
            WHERE s.id > ? AND s.uploaded_at <= ? AND {_IS_HDR}
            ORDER BY s.id LIMIT 1""",
        (job["cursor_id"], job["created_at"]),
    )
    row = await cursor.fetchone()
    if row is None:
        await db.execute(
            """UPDATE maintenance_jobs SET status = 'completed', total = processed,
                   completed_at = datetime('now'), updated_at = datetime('now')
               WHERE id = ? AND status IN ('pending', 'running')""",
            (job["id"],),
        )
        await db.commit()
        return

    screenshot_id, file_path, filename, folder = row
    failed = 0
    try:
        await _convert(db, screenshot_id, file_path, filename, folder)
    except (OSError, ValueError) as error:
        failed = 1
        logger.warning("Could not convert screenshot %s again: %s", screenshot_id, error)
    # A run that was stopped or replaced meanwhile keeps its own end.
    await db.execute(
        """UPDATE maintenance_jobs SET cursor_id = ?, processed = processed + 1,
               errors = errors + ?, updated_at = datetime('now'),
               status = CASE status WHEN 'pending' THEN 'running' ELSE status END
           WHERE id = ? AND cursor_id = ?""",
        (screenshot_id, failed, job["id"], job["cursor_id"]),
    )
    await db.commit()
    _pace = (_pace[0], _pace[1] + 1)


async def _convert(db, screenshot_id: int, file_path: str, filename: str, folder: str) -> None:
    try:
        source = safe_library_path(file_path)
    except Exception as error:  # an unsafe stored path answers like a missing file
        raise FileNotFoundError(file_path) from error
    if not source.exists():
        raise FileNotFoundError(source)

    def render() -> tuple:
        return (*generate_thumbnails_with_hash(source, folder, Path(filename).stem),
                is_hdr_source(source))

    small, medium, preview, picture_hash, is_hdr = await asyncio.to_thread(render)
    if not all((small, medium, preview)):
        raise ValueError(f"no picture could be made from {source}")
    # updated_at is part of the image addresses, so browsers fetch the new pictures.
    await db.execute(
        """UPDATE screenshots SET thumbnail_path_sm = ?, thumbnail_path_md = ?, preview_path = ?,
               perceptual_hash = COALESCE(?, perceptual_hash), is_hdr = ?,
               updated_at = datetime('now')
           WHERE id = ?""",
        (small, medium, preview, picture_hash, int(is_hdr), screenshot_id),
    )
