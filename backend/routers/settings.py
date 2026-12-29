"""Application settings routes."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_auth
from backend.config import settings
from backend.database import get_db
from backend.services import hdr_redo_service, preview_service
from backend.services.storage_stats import get_storage_sizes
from backend.services.filesystem import (
    format_file_size,
)
from backend.services.hdr_processor import DEFAULT_TONE_MAP, TONE_MAP_ALGORITHMS
from backend.services.image_processor import invalidate_tone_map_cache
from backend.services.performance_diagnostics import get_snapshot, reset_snapshot
from backend.services.thumbnail_cache_service import migrate_legacy_thumbnails

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_auth)])

# Keys that hold sensitive values — listed via has_<x> flags only.
_SECRET_KEYS = {
    "steam_api_key",
    "steamgriddb_api_key",
    "igdb_client_id",
    "igdb_client_secret",
}

# Plain user-preference keys — value is returned as-is.
_PREFERENCE_KEYS = {
    "specialk_path",
    "tone_map_algorithm",
    "tone_map_exposure",
}


async def get_effective_key(key_name: str) -> str:
    """Get a key value: DB overrides env var (env var only used for secrets)."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key_name,)
    )
    row = await cursor.fetchone()
    if row and row[0]:
        return row[0]
    return getattr(settings, key_name, "")


async def _read_preference(key_name: str, default: str = "") -> str:
    """Get a preference value from the DB (no env-var fallback)."""
    db = await get_db()
    cursor = await db.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key_name,)
    )
    row = await cursor.fetchone()
    if row and row[0]:
        return row[0]
    return default


async def _tone_map_look() -> tuple[str, float]:
    """The saved tone-map algorithm and exposure."""
    algorithm = await _read_preference("tone_map_algorithm", DEFAULT_TONE_MAP)
    try:
        exposure = float(await _read_preference("tone_map_exposure", "1.0"))
    except ValueError:
        exposure = 1.0
    return algorithm, exposure


@router.get("")
async def get_settings():
    """Get application settings (secrets redacted)."""
    lib_size, cache_size = await get_storage_sizes()

    # Database stats
    db = await get_db()

    cursor = await db.execute("SELECT COUNT(*) FROM games")
    game_count = (await cursor.fetchone())[0]

    cursor = await db.execute("SELECT COUNT(*) FROM logical_captures")
    screenshot_count = (await cursor.fetchone())[0]

    cursor = await db.execute("SELECT COUNT(*) FROM annotations")
    annotation_count = (await cursor.fetchone())[0]

    cursor = await db.execute("SELECT COUNT(*) FROM share_links WHERE is_active = 1")
    active_share_count = (await cursor.fetchone())[0]

    cursor = await db.execute(
        "SELECT (SELECT COUNT(*) FROM steam_import_sessions) + (SELECT COUNT(*) FROM specialk_import_sessions)"
    )
    import_session_count = (await cursor.fetchone())[0]

    # Check effective API key status (DB overrides env vars)
    has_steam = bool(await get_effective_key("steam_api_key"))
    has_griddb = bool(await get_effective_key("steamgriddb_api_key"))
    has_igdb = bool(
        await get_effective_key("igdb_client_id")
        and await get_effective_key("igdb_client_secret")
    )

    # User preferences
    specialk_path = await _read_preference("specialk_path", "")
    tone_map_algorithm, tone_map_exposure = await _tone_map_look()

    return {
        "base_url": settings.base_url,
        "library_dir": str(settings.library_dir),
        "thumbnail_dir": str(settings.thumbnail_dir),
        "auth_disabled": settings.disable_auth,
        "import_rate_limit_ms": settings.import_rate_limit_ms,
        "thumbnail_quality": settings.thumbnail_quality,
        "preview_max_width": settings.preview_max_width,
        "max_upload_size_mb": settings.max_upload_size_mb,
        "max_upload_batch_size_mb": settings.max_upload_batch_size_mb,
        "max_upload_files": settings.max_upload_files,
        "token_expiry_days": settings.token_expiry_days,
        "has_steam_api_key": has_steam,
        "has_steamgriddb_api_key": has_griddb,
        "has_igdb_credentials": has_igdb,
        "library_size": format_file_size(lib_size),
        "library_size_bytes": lib_size,
        "thumbnail_cache_size": format_file_size(cache_size),
        "thumbnail_cache_size_bytes": cache_size,
        # Database stats
        "game_count": game_count,
        "screenshot_count": screenshot_count,
        "annotation_count": annotation_count,
        "active_share_count": active_share_count,
        "import_session_count": import_session_count,
        # Special K + HDR preferences
        "specialk_path": specialk_path,
        "tone_map_algorithm": tone_map_algorithm,
        "tone_map_exposure": tone_map_exposure,
    }


class ApiKeyUpdate(BaseModel):
    key_name: str
    value: str


@router.put("/api-keys")
async def save_api_key(body: ApiKeyUpdate):
    """Save an API key to the database (overrides env var)."""
    if body.key_name not in _SECRET_KEYS:
        raise HTTPException(status_code=400, detail=f"Unknown key: {body.key_name}")
    if not body.value.strip():
        raise HTTPException(status_code=400, detail="Value cannot be empty")

    db = await get_db()
    await db.execute(
        """INSERT INTO app_settings (key, value) VALUES (?, ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
        (body.key_name, body.value.strip()),
    )
    await db.commit()
    return {"message": f"{body.key_name} saved"}


@router.delete("/api-keys/{key_name}")
async def delete_api_key(key_name: str):
    """Remove a saved API key from the database (falls back to env var)."""
    if key_name not in _SECRET_KEYS:
        raise HTTPException(status_code=400, detail=f"Unknown key: {key_name}")

    db = await get_db()
    await db.execute("DELETE FROM app_settings WHERE key = ?", (key_name,))
    await db.commit()
    return {"message": f"{key_name} removed"}


# ── User preference endpoints ────────────────────────────────────────────────


class PreferenceUpdate(BaseModel):
    specialk_path: str | None = None
    tone_map_algorithm: str | None = None
    tone_map_exposure: float | None = Field(default=None, ge=0.05, le=8.0)


@router.put("/preferences")
async def save_preferences(body: PreferenceUpdate):
    """Save Special K + HDR tone-map preferences."""
    updates: list[tuple[str, str]] = []

    if body.specialk_path is not None:
        # Allow clearing the path with an empty string.
        updates.append(("specialk_path", body.specialk_path.strip()))

    if body.tone_map_algorithm is not None:
        if body.tone_map_algorithm not in TONE_MAP_ALGORITHMS:
            raise HTTPException(
                status_code=400,
                detail=f"tone_map_algorithm must be one of {sorted(TONE_MAP_ALGORITHMS)}",
            )
        updates.append(("tone_map_algorithm", body.tone_map_algorithm))

    if body.tone_map_exposure is not None:
        updates.append(("tone_map_exposure", f"{body.tone_map_exposure:.3f}"))

    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    db = await get_db()
    look_before = await _tone_map_look()
    for key, value in updates:
        if value == "":
            await db.execute("DELETE FROM app_settings WHERE key = ?", (key,))
        else:
            await db.execute(
                """INSERT INTO app_settings (key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (key, value),
            )
    await db.commit()

    # The Settings form sends every field, so compare instead of trusting the keys.
    if await _tone_map_look() != look_before:
        # The next thumbnail reads the new values, and a running redo begins again.
        invalidate_tone_map_cache()
        await hdr_redo_service.look_changed()

    return {"message": "Preferences saved"}


@router.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "ok"}


@router.get("/performance")
async def get_performance_diagnostics():
    """Return bounded runtime timings collected by this application process."""
    return get_snapshot()


@router.delete("/performance")
async def reset_performance_diagnostics():
    """Clear runtime timings without changing library or application data."""
    return reset_snapshot()


@router.post("/thumbnail-cache/migrate")
async def migrate_thumbnail_cache():
    """Move existing generated thumbnails from library storage to cache."""
    return await migrate_legacy_thumbnails()


@router.get("/preview-cache/backfill")
async def get_preview_backfill():
    """Return the latest durable preview-cache audit."""
    return await preview_service.get_latest_backfill_job()


@router.post("/preview-cache/backfill")
async def start_preview_backfill(background_tasks: BackgroundTasks):
    """Start or resume generation of browser-friendly large previews."""
    job = await preview_service.start_backfill_job()
    background_tasks.add_task(preview_service.run_backfill_job, job["id"])
    return job


@router.get("/hdr/redo")
async def get_hdr_redo():
    """How many HDR files the library has, and the state of the last redo."""
    return await hdr_redo_service.get_status()


@router.post("/hdr/redo")
async def start_hdr_redo():
    """Convert every HDR file again with the saved settings, or continue a stopped run."""
    return await hdr_redo_service.start()


@router.delete("/hdr/redo")
async def stop_hdr_redo():
    """Stop the redo after the file it is working on."""
    return await hdr_redo_service.stop()
