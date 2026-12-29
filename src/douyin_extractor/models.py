"""Pydantic data models shared across parser, extractor, downloader, CLI, and API."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class LinkType(StrEnum):
    """Categorization of recognized Douyin input links."""

    SHORT_URL = "short_url"
    VIDEO_URL = "video_url"
    NOTE_URL = "note_url"
    SHARE_URL = "share_url"
    MODAL_URL = "modal_url"
    VIDEO_ID = "video_id"


class ParsedLink(BaseModel):
    """Result of recognizing a Douyin URL from share copy or direct links."""

    raw_input: str = Field(description="Original text snippet or URL provided by the user")
    url: str = Field(description="Extracted raw Douyin URL")
    normalized_url: str = Field(description="Canonical Douyin URL (resolved if applicable)")
    link_type: LinkType = Field(description="Recognized link category")
    video_id: str | None = Field(default=None, description="Numeric aweme / video ID if known")
    share_title_hint: str | None = Field(
        default=None, description="Optional title hint inferred from share text"
    )
    resolved: bool = Field(
        default=False, description="Whether short-link redirect resolution has been performed"
    )


class AuthorInfo(BaseModel):
    """Video creator profile metadata."""

    name: str = Field(default="未知作者", description="Author display nickname")
    uid: str | None = Field(default=None, description="Numeric author UID")
    sec_uid: str | None = Field(default=None, description="Author sec_uid")
    unique_id: str | None = Field(default=None, description="Douyin handle / ID")
    avatar_url: str | None = Field(default=None, description="Author avatar image URL")


class VideoStats(BaseModel):
    """Engagement statistics for a video."""

    digg_count: int = Field(default=0, description="Likes count")
    comment_count: int = Field(default=0, description="Comments count")
    share_count: int = Field(default=0, description="Shares count")
    collect_count: int = Field(default=0, description="Favorites / bookmarks count")


class VideoInfo(BaseModel):
    """Extracted Douyin video metadata and media URLs."""

    video_id: str = Field(description="Unique Douyin aweme_id")
    source_url: str = Field(description="Canonical video page URL")
    title: str = Field(default="", description="Video caption / title")
    author: AuthorInfo = Field(default_factory=AuthorInfo, description="Creator details")
    video_url: str = Field(description="Primary downloadable MP4 URL")
    fallback_urls: list[str] = Field(
        default_factory=list, description="Backup stream URLs for retry fallback"
    )
    cover_url: str | None = Field(default=None, description="Poster / cover image URL")
    duration_ms: int | None = Field(default=None, description="Duration in milliseconds")
    width: int | None = Field(default=None, description="Video width in pixels")
    height: int | None = Field(default=None, description="Video height in pixels")
    create_time: int | None = Field(default=None, description="Unix publish timestamp")
    statistics: VideoStats = Field(default_factory=VideoStats, description="Engagement counts")
    extracted_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), description="UTC extraction timestamp"
    )

    @property
    def all_video_urls(self) -> list[str]:
        """Deduplicated ordered list of primary and fallback video URLs."""
        seen: set[str] = set()
        result: list[str] = []
        for candidate in [self.video_url, *self.fallback_urls]:
            if candidate and candidate not in seen:
                seen.add(candidate)
                result.append(candidate)
        return result


class DownloadStatus(StrEnum):
    """Lifecycle states of a download task."""

    PENDING = "pending"
    EXTRACTING = "extracting"
    DOWNLOADING = "downloading"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DownloadTask(BaseModel):
    """Represents a single video download job managed by DownloadManager."""

    task_id: str = Field(description="Unique task identifier")
    source_input: str = Field(description="Original link or share copy")
    status: DownloadStatus = Field(default=DownloadStatus.PENDING)
    video_info: VideoInfo | None = Field(default=None)
    filename: str | None = Field(default=None, description="Final saved filename")
    file_path: str | None = Field(default=None, description="Absolute or resolved path on disk")
    cover_path: str | None = Field(default=None, description="Saved cover file path if requested")
    metadata_path: str | None = Field(
        default=None, description="Saved metadata JSON path if requested"
    )
    downloaded_bytes: int = Field(default=0)
    total_bytes: int | None = Field(default=None)
    progress: float = Field(default=0.0, ge=0.0, le=100.0)
    speed_bps: float = Field(default=0.0, ge=0.0)
    eta_seconds: float | None = Field(default=None)
    attempt: int = Field(default=0)
    max_retries: int = Field(default=3)
    download_cover: bool = Field(default=False)
    save_metadata: bool = Field(default=False)
    error: str | None = Field(default=None)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = Field(default=None)


# --- API Request / Response Schemas ---


class ParseRequest(BaseModel):
    text: str = Field(..., min_length=1, description="Douyin share text, short URL, or video URLs")
    resolve_short_urls: bool = Field(
        default=False, description="Whether to follow short-link redirects"
    )


class ParseResponse(BaseModel):
    count: int
    links: list[ParsedLink]


class ExtractRequest(BaseModel):
    text: str = Field(..., min_length=1, description="Single Douyin link or share text")


class BatchExtractRequest(BaseModel):
    text: str | None = Field(default=None, description="Raw text containing one or more links")
    urls: list[str] | None = Field(default=None, description="Explicit list of links/share texts")


class BatchExtractItem(BaseModel):
    input: str
    success: bool
    video: VideoInfo | None = None
    error: str | None = None


class BatchExtractResponse(BaseModel):
    total: int
    succeeded: int
    failed: int
    results: list[BatchExtractItem]


class CreateDownloadRequest(BaseModel):
    text: str | None = Field(default=None, description="Share text or multi-line links")
    urls: list[str] | None = Field(default=None, description="Explicit list of links")
    videos: list[VideoInfo] | None = Field(
        default=None, description="Already-extracted VideoInfo objects to skip re-extraction"
    )
    download_cover: bool = Field(default=False, description="Also save cover image")
    save_metadata: bool = Field(default=False, description="Also save metadata JSON")


class CreateDownloadResponse(BaseModel):
    count: int
    tasks: list[DownloadTask]


class SettingsResponse(BaseModel):
    download_dir: str
    max_concurrency: int
    max_retries: int
    retry_backoff: float
    headless: bool


class UpdateSettingsRequest(BaseModel):
    download_dir: str | None = None
    max_concurrency: int | None = Field(default=None, ge=1, le=20)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    retry_backoff: float | None = Field(default=None, ge=0.0, le=60.0)
