"""Game management routes."""

import logging
import mimetypes

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.auth import require_auth
from backend.models.game import GameCreate, GameCreateResponse, GameListResponse, GameResponse, GameUpdate
from backend.models.screenshot import ScreenshotListResponse
from backend.services import game_service, trash_service
from backend.services.filesystem import safe_library_path
from backend.services.screenshot_service import list_screenshots, list_screenshots_cursor

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/games", tags=["games"], dependencies=[Depends(require_auth)])


@router.get("", response_model=GameListResponse)
async def list_games(sort: str = "name"):
    """List all games."""
    games = await game_service.list_games(sort=sort)
    return {"games": games, "total": len(games)}


@router.post("", response_model=GameCreateResponse, status_code=201)
async def create_game(data: GameCreate):
    """Create a new game, or bring it back with its screenshots if it was deleted."""
    # Check for duplicate name
    existing = await game_service.get_game_by_name(data.name)
    if existing:
        raise HTTPException(status_code=409, detail="Game with this name already exists")

    restored = await trash_service.bring_back(data.name, data.steam_app_id)
    if restored:
        game = await game_service.get_game(restored["game_id"])
        if game:
            return {**game, "restored_captures": restored["restored_captures"]}

    game = await game_service.create_game(
        name=data.name,
        steam_app_id=data.steam_app_id,
    )
    return game


# ── Static path routes (must come BEFORE /{game_id} to avoid conflicts) ─────

@router.post("/cleanup-empty")
async def cleanup_empty_games():
    """Delete all games that have 0 screenshots, without keeping them in the trash.

    Useful for cleaning up placeholder games created by a failed sync.
    Returns the count and names of deleted games.
    """
    deleted = []
    for game in await game_service.list_empty_games():
        result = await game_service.delete_game(game["id"])
        if result is None:
            continue
        deleted.append(game["name"])
        # An upload can finish in between: a game with files stays in the trash.
        if not result["deleted_files"]:
            await trash_service.delete_for_good(result["trash_ids"])

    return {"deleted_count": len(deleted), "deleted_games": deleted}


class GameByNameRequest(BaseModel):
    name: str


class GameMergeRequest(BaseModel):
    target_id: int


@router.post("/{source_id}/merge")
async def merge_into(source_id: int, body: GameMergeRequest):
    """Merge ``source_id`` into ``body.target_id``.

    Used to consolidate accidental duplicate games (typically the Special K
    importer's name-only matching producing a separate row from a Steam
    import). Moves all screenshots over (DB + files + thumbnails),
    transfers the cover if the target has none, and deletes the source
    game record. Annotations and share-links travel with their screenshots
    automatically (they FK to screenshot IDs).
    """
    if source_id == body.target_id:
        raise HTTPException(status_code=400, detail="Cannot merge a game into itself")
    try:
        result = await game_service.merge_games(source_id, body.target_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return result


@router.post("/by-name")
async def get_or_create_by_name(req: GameByNameRequest):
    """Get or create a game by display name.

    Used by GameVault Sync for Special K imports — the local folder
    name (cleaned client-side) becomes the canonical game name. If a game
    with that name already exists (e.g. from a Steam import), it's returned
    as-is so the two sources merge into one library entry.
    """
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name cannot be empty")
    game = await game_service.get_or_create_game(name=name)
    return game


@router.get("/by-steam-appid/{app_id}")
async def get_or_create_by_steam_appid(
    app_id: int,
    name: str | None = Query(default=None, max_length=200),
):
    """Get or create a game by its Steam app ID.

    Used by the sync app to resolve games before uploading.
    Tries to resolve the real game name via Steam Store API first.
    If the game already exists with a placeholder name ("App {id}"),
    re-fetches the real name from Steam. ``name`` is the name the sync app
    read from the game's local install; it is used when the store can't be
    reached, instead of the placeholder.
    """
    fallback = " ".join((name or "").split()) or None
    existing = await game_service.get_game_by_steam_app_id(app_id)

    # If game exists but still has a placeholder name, try to resolve it
    if existing:
        current_name = existing.get("name", "")
        if current_name.startswith("App ") and current_name[4:].isdigit():
            try:
                from backend.services.metadata_service import fetch_steam_metadata
                steam_data = await fetch_steam_metadata(app_id)
                better = (steam_data or {}).get("name") or fallback
            except Exception:
                better = fallback
            if better:
                try:
                    await game_service.update_game(existing["id"], name=better)
                except game_service.GameNameConflictError:
                    # Another game already has the real name (usually a Special K
                    # import). Keep the placeholder; the two can be merged from
                    # the game page.
                    logger.warning("Game %d keeps its placeholder name: '%s' is taken", existing["id"], better)
                existing = await game_service.get_game(existing["id"])
        return existing

    # New game — try to get the real name from Steam Store API before creating
    resolved = fallback or f"App {app_id}"
    try:
        from backend.services.metadata_service import fetch_steam_metadata
        steam_data = await fetch_steam_metadata(app_id)
        if steam_data and steam_data.get("name"):
            resolved = steam_data["name"]
    except Exception:
        pass  # Fall back to the local or generic name

    game = await game_service.get_or_create_game(
        name=resolved,
        steam_app_id=app_id,
    )
    return game


# ── Dynamic path routes (/{game_id}) ────────────────────────────────────────

@router.get("/{game_id}")
async def get_game(game_id: int):
    """Get game details."""
    game = await game_service.get_game(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    return game


@router.put("/{game_id}", response_model=GameResponse)
async def update_game(game_id: int, data: GameUpdate):
    """Update game metadata."""
    name = data.name.strip() if data.name is not None else None
    if name == "":
        raise HTTPException(status_code=422, detail="Name cannot be empty")
    try:
        game = await game_service.update_game(
            game_id,
            name=name,
            steam_app_id=data.steam_app_id,
            developer=data.developer,
            publisher=data.publisher,
            release_date=data.release_date,
            genres=data.genres,
            description=data.description,
            is_public=data.is_public,
        )
    except game_service.GameNameConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    return game


@router.delete("/{game_id}")
async def delete_game(game_id: int):
    """Move a game and all its screenshots to the trash."""
    result = await game_service.delete_game(game_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return {"message": "Game moved to the trash", **result}


@router.get("/{game_id}/cover")
async def get_cover(game_id: int):
    """Serve game cover image."""
    game = await game_service.get_game(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    if not game.get("cover_image_path"):
        raise HTTPException(status_code=404, detail="No cover image")

    cover_path = safe_library_path(game["cover_image_path"])
    if not cover_path.exists():
        raise HTTPException(status_code=404, detail="Cover image file not found")

    return FileResponse(
        cover_path,
        # Covers are saved as fetched: .jpg, .png or .webp.
        media_type=mimetypes.guess_type(cover_path.name)[0] or "image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/{game_id}/screenshots", response_model=ScreenshotListResponse)
async def get_game_screenshots(
    game_id: int,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    sort: str = "date_desc",
    cursor: str | None = None,
):
    """List screenshots for a game."""
    game = await game_service.get_game(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    using_cursor = cursor is not None or page == 1
    next_cursor = None
    if using_cursor:
        try:
            screenshots, total, next_cursor = await list_screenshots_cursor(
                game_id, cursor or None, limit, sort
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    else:
        screenshots, total = await list_screenshots(game_id, page, limit, sort)
    return {
        "screenshots": screenshots,
        "total": total,
        "page": page,
        "limit": limit,
        "has_more": next_cursor is not None if using_cursor else (page * limit) < total,
        "next_cursor": next_cursor,
    }


@router.post("/{game_id}/refresh-metadata")
async def refresh_metadata(game_id: int):
    """Re-fetch game metadata from external sources."""
    from backend.services.metadata_service import fetch_and_apply_metadata

    game = await game_service.get_game(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    result = await fetch_and_apply_metadata(game_id)
    return result
