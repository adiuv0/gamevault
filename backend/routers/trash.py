"""The trash: list deleted games and screenshots, bring them back, or remove them for good."""

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import require_auth
from backend.services import trash_service
from backend.services.filesystem import safe_media_path

router = APIRouter(prefix="/api/trash", tags=["trash"], dependencies=[Depends(require_auth)])


@router.get("")
async def list_trash():
    """Everything deleted in the last 30 days, newest first."""
    return {"items": await trash_service.list_items(), "keep_days": trash_service.KEEP_DAYS}


@router.delete("")
async def empty_trash():
    """Remove everything in the trash for good, with its files."""
    items = await trash_service.list_items()
    return await trash_service.delete_for_good([item["id"] for item in items])


@router.get("/files/{file_id}/thumb")
async def get_trash_thumbnail(file_id: int):
    """The small thumbnail of a deleted file."""
    row = await trash_service.get_file_row(file_id)
    if row is None or not row.get("thumbnail_path_sm"):
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    path = safe_media_path(row["thumbnail_path_sm"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.get("/{trash_id}/captures")
async def list_trash_captures(
    trash_id: int, offset: int = Query(0, ge=0), limit: int = Query(60, ge=1, le=200)
):
    """The captures of one delete, to bring back only some of them."""
    return {"captures": await trash_service.list_captures(trash_id, offset, limit)}


class RestoreRequest(BaseModel):
    # Leave out to bring back everything in this delete.
    captures: list[int] | None = Field(default=None, min_length=1, max_length=2000)


@router.post("/{trash_id}/restore")
async def restore_from_trash(trash_id: int, data: RestoreRequest | None = None):
    """Bring back a delete, or some of its captures, with notes, favourites and links."""
    result = await trash_service.restore(trash_id, data.captures if data else None)
    if result is None:
        raise HTTPException(status_code=404, detail="This is no longer in the trash")
    if result["missing_files"] and not (result["restored_files"] or result["already_there"]):
        raise HTTPException(
            status_code=409,
            detail="The original files aren't in the library folder, so there is nothing "
                   "to bring back. Check that the library folder is available.",
        )
    return result


@router.delete("/{trash_id}")
async def delete_from_trash(trash_id: int):
    """Remove one delete from the trash for good, with its files."""
    result = await trash_service.delete_for_good([trash_id])
    if not result["deleted"]:
        raise HTTPException(status_code=404, detail="This is no longer in the trash")
    return result
