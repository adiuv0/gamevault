"""Upload processing service with progress tracking."""

import asyncio
import json as _json
import logging
import os
import shutil
import re
from datetime import datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from backend.services import trash_service
from backend.services.filesystem import get_screenshots_dir, sanitize_filename
from backend.services.game_service import get_game, update_screenshot_stats
from backend.services.hdr_processor import is_jxr
from backend.services.image_processor import (
    compute_sha256,
    describe_image,
    generate_thumbnails_with_hash,
    validate_image,
)
from backend.services.performance_diagnostics import recorder
from backend.services.screenshot_service import (
    check_duplicate_hash,
    create_screenshot,
    get_screenshot,
    get_screenshot_by_source_key,
)

logger = logging.getLogger(__name__)

# Whitelist of allowed image formats (Pillow format name → safe extension).
# Files whose detected format is not in this map are rejected.
ALLOWED_IMAGE_FORMATS: dict[str, str] = {
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "bmp": ".bmp",
    "tiff": ".tiff",
    "gif": ".gif",
    "jxr": ".jxr",
}


# In-memory progress tracking for SSE
_progress_queues: dict[str, asyncio.Queue] = {}


def create_task_id() -> str:
    """Generate a unique task ID for upload tracking."""
    return str(uuid4())


def get_progress_queue(task_id: str) -> asyncio.Queue:
    """Get or create a progress queue for a task."""
    if task_id not in _progress_queues:
        _progress_queues[task_id] = asyncio.Queue()
    return _progress_queues[task_id]


def cleanup_progress(task_id: str) -> None:
    """Remove a progress queue when done."""
    _progress_queues.pop(task_id, None)


async def emit_progress(task_id: str, event: dict) -> None:
    """Emit a progress event to the SSE stream."""
    queue = _progress_queues.get(task_id)
    if queue:
        await queue.put(event)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


_STEAM_NAME_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})_\d+$")
_GENERIC_NAME_DATE = re.compile(
    r"(\d{4})[-_.](\d{2})[-_.](\d{2})[ _T-](\d{2})[-_.:h](\d{2})[-_.:m](\d{2})"
)


def capture_time_from_filename(name: str | None) -> datetime | None:
    """A capture time spelled out in an uploaded file's own name, if any."""
    if not name:
        return None
    stem = Path(name).stem
    for pattern in (_STEAM_NAME_DATE, _GENERIC_NAME_DATE):
        match = pattern.search(stem)
        if match:
            try:
                parsed = datetime(*(int(part) for part in match.groups()))
            except ValueError:
                continue
            if 1990 <= parsed.year <= datetime.now().year + 1:
                return parsed
    return None


def _generate_filename(game_name: str, taken_at: datetime | None, original_ext: str) -> str:
    """Generate a screenshot filename.

    Format: GameName YYYY_MM_DD HH_MM counter.ext
    """
    if taken_at:
        date_part = taken_at.strftime("%Y_%m_%d %H_%M")
    else:
        date_part = datetime.now().strftime("%Y_%m_%d %H_%M")

    safe_name = sanitize_filename(game_name)
    # Truncate game name if too long
    if len(safe_name) > 60:
        safe_name = safe_name[:60].rstrip()

    base = f"{safe_name} {date_part}"
    ext = original_ext.lower()
    if not ext.startswith("."):
        ext = f".{ext}"

    return f"{base}{ext}"


def _copy_exclusive(source: Path, destination: Path, *, allow_link: bool = True) -> None:
    """Copy into a new file, failing instead of overwriting one that appeared meanwhile.

    The name is chosen with an exists() check first; a concurrent upload (the
    sync endpoint and the durable worker run side by side) could pick the same
    minute-precision name, and copy2 would silently overwrite its file.

    When staging and the library share a filesystem, a hard link moves the file
    without writing it again; link() also refuses an existing name, so it is
    exclusive too. Separate mounts (the usual Docker layout) fall back to a copy.
    Pass ``allow_link=False`` when the source is the user's own file (a Special K
    folder), so editing it later can't change the library original.
    """
    if allow_link:
        try:
            os.link(source, destination)
            return
        except FileExistsError:
            raise
        except OSError:
            pass
    with open(source, "rb") as reader:
        # Opened outside the try: if the name is taken, that file is not ours to remove.
        writer = open(destination, "xb")  # noqa: SIM115
        try:
            with writer:
                shutil.copyfileobj(reader, writer, 1024 * 1024)
            shutil.copystat(source, destination)
        except BaseException:
            # Never leave a truncated original behind under the claimed name.
            destination.unlink(missing_ok=True)
            raise


def _ensure_unique_filename(directory: Path, filename: str) -> str:
    """Ensure a filename is unique within a directory by appending a counter."""
    path = directory / filename
    if not path.exists():
        return filename

    stem = path.stem
    ext = path.suffix
    counter = 1
    while True:
        new_name = f"{stem} ({counter}){ext}"
        if not (directory / new_name).exists():
            return new_name
        counter += 1


async def process_upload(
    task_id: str,
    game_id: int,
    temp_files: list[tuple[int, str, Path]],
    taken_at_override: str | None = None,
    *,
    taken_at_hint: str | None = None,
    durable: bool = False,
    emit_complete: bool = True,
) -> list[dict]:
    """Process uploaded files: validate, extract metadata, save, create DB records.

    Emits SSE progress events for each file.
    """
    from backend.services.game_service import resolve_game_id
    game_id = await resolve_game_id(game_id)
    game = await get_game(game_id)
    if not game:
        if durable:
            raise ValueError(f"Game ID {game_id} not found")
        logger.error("process_upload: game_id=%d not found", game_id)
        await emit_progress(task_id, {
            "type": "error",
            "message": f"Game ID {game_id} not found",
        })
        await emit_progress(task_id, {"type": "complete"})
        return []

    folder_name = game["folder_name"]
    screenshots_dir = get_screenshots_dir(folder_name)
    screenshots_dir.mkdir(parents=True, exist_ok=True)

    total = len(temp_files)
    results = []
    logger.info("process_upload: game=%s (%d), %d files, dir=%s",
                game["name"], game_id, total, screenshots_dir)

    async def report(event: dict) -> None:
        if durable:
            from backend.services.upload_job_service import record_upload_event

            await record_upload_event(task_id, event)
        await emit_progress(task_id, event)

    await report({
        "type": "start",
        "total_files": total,
        "game_name": game["name"],
    })

    for position, (file_index, original_name, temp_path) in enumerate(temp_files):
        file_started = perf_counter()
        file_failed = False
        file_terminal = False
        try:
            await report({
                "type": "file_start",
                "file_index": file_index,
                "filename": original_name,
                "total_files": total,
            })

            # Validate image
            if not await asyncio.to_thread(validate_image, temp_path):
                logger.warning("process_upload: INVALID IMAGE %s (size=%d)",
                               original_name, temp_path.stat().st_size if temp_path.exists() else -1)
                await report({
                    "type": "file_error",
                    "file_index": file_index,
                    "filename": original_name,
                    "error": "Not a valid image file",
                })
                file_terminal = True
                continue

            # One header read for format, size, EXIF, date and HDR class.
            described = await asyncio.to_thread(describe_image, temp_path)

            # Determine real format from magic bytes and enforce whitelist.
            # This prevents Stored XSS via malicious extensions (e.g. .html).
            detected_format = (described["format"] or "").lower()
            if detected_format not in ALLOWED_IMAGE_FORMATS:
                await report({
                    "type": "file_error",
                    "file_index": file_index,
                    "filename": original_name,
                    "error": f"Unsupported image format: {detected_format or 'unknown'}",
                })
                file_terminal = True
                continue
            ext = ALLOWED_IMAGE_FORMATS[detected_format]

            file_size = temp_path.stat().st_size
            sha256 = await asyncio.to_thread(compute_sha256, temp_path)
            exif = described["exif"]
            date_taken_exif = described["taken_at"]

            img_data = {
                "width": described["width"],
                "height": described["height"],
                "format": detected_format,
                "file_size": file_size,
                "sha256_hash": sha256,
                "exif_data": _json.dumps(exif) if exif else None,
                "taken_at": date_taken_exif.isoformat() if date_taken_exif else None,
                "is_hdr": described["is_hdr"],
            }

            source_key = f"upload:{task_id}:{file_index}"
            if durable:
                existing_source = await get_screenshot_by_source_key(game_id, source_key)
                if existing_source:
                    results.append(existing_source)
                    await report({
                        "type": "file_complete",
                        "file_index": file_index,
                        "filename": existing_source["filename"],
                        "screenshot_id": existing_source["id"],
                        "total_files": total,
                        "completed": position + 1,
                    })
                    file_terminal = True
                    continue

            # Check for duplicates by hash BEFORE generating thumbnails
            dup = await check_duplicate_hash(img_data["sha256_hash"])
            if dup is None and await trash_service.restore_for_upload(sha256, game):
                # Deleted earlier and still in the trash: it's back, note and all.
                found = await check_duplicate_hash(sha256)
                back = await get_screenshot(found["id"]) if found else None
                if back:
                    results.append(back)
                    await report({
                        "type": "file_complete",
                        "file_index": file_index,
                        "filename": back["filename"],
                        "screenshot_id": back["id"],
                        "total_files": total,
                        "completed": position + 1,
                    })
                    file_terminal = True
                    continue
            if dup:
                logger.info("process_upload: DUPLICATE %s (hash=%s, dup_of=%s)",
                            original_name, img_data["sha256_hash"][:12], dup['filename'])
                await report({
                    "type": "file_skipped",
                    "file_index": file_index,
                    "filename": original_name,
                    "reason": f"Duplicate of {dup['filename']}",
                })
                file_terminal = True
                continue

            # Determine taken_at: an explicit override, then the file's EXIF date,
            # then the client's hint (Steam's capture time or the file's modified
            # time), which dates PNG/JXR captures that carry no EXIF at all.
            taken_at = _parse_iso(taken_at_override)
            if not taken_at and img_data.get("taken_at"):
                taken_at = datetime.fromisoformat(img_data["taken_at"])
            if not taken_at:
                taken_at = _parse_iso(taken_at_hint)
            if not taken_at:
                # Steam's own screenshot folder names each file after the moment
                # it was taken (20250213131307_1.jpg) and writes no EXIF.
                taken_at = capture_time_from_filename(original_name)

            # Generate final filename and save
            filename = _generate_filename(game["name"], taken_at, ext)
            if durable:
                from backend.services.upload_job_service import (
                    get_reserved_target,
                    reserve_target,
                )

                reserved = await get_reserved_target(task_id, file_index)
                if reserved is None:
                    filename = _ensure_unique_filename(screenshots_dir, filename)
                    filename = await reserve_target(task_id, file_index, filename)
                else:
                    filename = reserved
            else:
                filename = _ensure_unique_filename(screenshots_dir, filename)
            final_path = screenshots_dir / filename

            while True:
                if final_path.exists():
                    existing_hash = await asyncio.to_thread(compute_sha256, final_path)
                    if durable and existing_hash == sha256:
                        break  # replay of a copy that finished before a restart
                    if durable:
                        raise FileExistsError(f"Upload destination already exists: {filename}")
                    filename = _ensure_unique_filename(screenshots_dir, filename)
                    final_path = screenshots_dir / filename
                    continue
                try:
                    await asyncio.to_thread(_copy_exclusive, temp_path, final_path)
                    break
                except FileExistsError:
                    continue  # another upload claimed this name first; re-check
            logger.info("process_upload: SAVED %s -> %s (%d bytes)",
                        original_name, final_path, final_path.stat().st_size)

            # Generate thumbnails
            sm, md, preview, perceptual_hash = await asyncio.to_thread(
                generate_thumbnails_with_hash, final_path, folder_name, Path(filename).stem
            )
            if sm is None and is_jxr(final_path):
                # validate_image only reads a JXR's header; this was the full decode.
                final_path.unlink(missing_ok=True)
                raise ValueError("Not a valid image file")

            # Create file_path relative to library
            rel_path = f"{folder_name}/screenshots/{filename}"

            # Create DB record
            screenshot = await create_screenshot(
                game_id=game_id,
                filename=filename,
                file_path=rel_path,
                source="upload",
                recalculate_stats=False,
                thumbnail_path_sm=sm,
                thumbnail_path_md=md,
                preview_path=preview,
                file_size=img_data.get("file_size"),
                width=img_data.get("width"),
                height=img_data.get("height"),
                format=img_data.get("format"),
                taken_at=taken_at.isoformat() if taken_at else None,
                sha256_hash=img_data.get("sha256_hash"),
                exif_data=img_data.get("exif_data"),
                perceptual_hash=perceptual_hash,
                source_key=source_key,
                is_hdr=img_data["is_hdr"],
            )

            results.append(screenshot)

            await report({
                "type": "file_complete",
                "file_index": file_index,
                "filename": filename,
                "screenshot_id": screenshot["id"],
                "total_files": total,
                "completed": position + 1,
            })
            file_terminal = True

        except Exception as e:
            file_failed = True
            logger.exception("process_upload: EXCEPTION for %s", original_name)
            await report({
                "type": "file_error",
                "file_index": file_index,
                "filename": original_name,
                "error": str(e),
            })
            file_terminal = True
        finally:
            recorder.record(
                "import",
                "browser_file",
                (perf_counter() - file_started) * 1000,
                threshold_ms=5000,
                error=file_failed,
            )
            if not durable or file_terminal:
                try:
                    temp_path.unlink(missing_ok=True)
                except Exception:
                    pass

    if results:
        await update_screenshot_stats(game_id)

    if emit_complete:
        await report({
            "type": "complete",
            "total_processed": len(results),
            "total_files": total,
        })

    return results
