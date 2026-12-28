"""Pydantic models for screenshots."""

from pydantic import BaseModel, ConfigDict, Field


class ScreenshotVariant(BaseModel):
    id: int
    filename: str
    media_version: str
    file_size: int | None = None
    width: int | None = None
    height: int | None = None
    format: str | None = None
    taken_at: str | None = None
    uploaded_at: str
    source: str = "upload"
    is_favorite: bool = False
    has_annotation: bool = False


class ScreenshotListItem(BaseModel):
    """Card-sized logical capture returned by authenticated list endpoints."""

    model_config = ConfigDict(extra="ignore")

    id: int
    game_id: int
    filename: str
    media_version: str
    taken_at: str | None = None
    uploaded_at: str
    is_favorite: bool = False
    has_annotation: bool = False
    variant_count: int = 1


class ScreenshotResponse(BaseModel):
    id: int
    game_id: int
    filename: str
    media_version: str
    file_path: str
    thumbnail_path_sm: str | None = None
    thumbnail_path_md: str | None = None
    preview_path: str | None = None
    file_size: int | None = None
    width: int | None = None
    height: int | None = None
    format: str | None = None
    taken_at: str | None = None
    uploaded_at: str
    steam_screenshot_id: str | None = None
    steam_description: str | None = None
    source: str = "upload"
    is_favorite: bool = False
    view_count: int = 0
    exif_data: str | None = None
    has_annotation: bool = False
    capture_group_id: int | None = None
    variant_count: int = 1
    variants: list[ScreenshotVariant] = Field(default_factory=list)
    created_at: str
    updated_at: str


class ScreenshotListResponse(BaseModel):
    screenshots: list[ScreenshotListItem]
    total: int
    page: int
    limit: int
    has_more: bool
    next_cursor: str | None = None


class CaptureOrderResponse(BaseModel):
    """Ids of every capture in one game, in the order the viewer steps through."""

    game_id: int
    game_name: str
    capture_id: int
    ids: list[int]


# ── Public-gallery response shapes ────────────────────────────────────────────
# These project away internal fields (file_path, sha256_hash, exif_data,
# steam_screenshot_id, source, ...) so the unauthenticated /api/gallery
# endpoints don't leak them. Use as ``response_model=`` on those routes;
# FastAPI then drops anything not declared here when serializing.


class PublicScreenshotVariant(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    filename: str
    media_version: str
    file_size: int | None = None
    width: int | None = None
    height: int | None = None
    format: str | None = None
    taken_at: str | None = None
    uploaded_at: str


class PublicScreenshotListItem(BaseModel):
    """Card-sized logical capture returned by the public gallery."""

    model_config = ConfigDict(extra="ignore")

    id: int
    game_id: int
    filename: str
    media_version: str
    taken_at: str | None = None
    uploaded_at: str
    variant_count: int = 1


class PublicScreenshot(BaseModel):
    """Slim screenshot view for unauthenticated /api/gallery responses."""

    model_config = ConfigDict(extra="ignore")

    id: int
    game_id: int
    filename: str
    media_version: str
    # No thumbnail paths: they embed the library folder and the file's SHA-256.
    width: int | None = None
    height: int | None = None
    taken_at: str | None = None
    uploaded_at: str
    variant_count: int = 1
    variants: list[PublicScreenshotVariant] = Field(default_factory=list)


class PublicScreenshotListResponse(BaseModel):
    screenshots: list[PublicScreenshotListItem]
    total: int
    page: int
    limit: int
    has_more: bool
    next_cursor: str | None = None
