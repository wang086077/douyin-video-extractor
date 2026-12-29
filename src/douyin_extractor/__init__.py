"""Douyin Video Extractor: Python + FastAPI + Playwright video extraction & download toolkit."""

from douyin_extractor.api.app import create_app
from douyin_extractor.cli import VERSION as __version__
from douyin_extractor.cli import main
from douyin_extractor.config import Settings
from douyin_extractor.downloader import DownloadManager
from douyin_extractor.extractor import DouyinExtractor
from douyin_extractor.models import (
    AuthorInfo,
    DownloadStatus,
    DownloadTask,
    LinkType,
    ParsedLink,
    VideoInfo,
    VideoStats,
)
from douyin_extractor.parser import DouyinLinkParser, share_url
from douyin_extractor.service import DouyinService

__all__ = [
    "AuthorInfo",
    "DouyinExtractor",
    "DouyinLinkParser",
    "DouyinService",
    "DownloadManager",
    "DownloadStatus",
    "DownloadTask",
    "LinkType",
    "ParsedLink",
    "Settings",
    "VideoInfo",
    "VideoStats",
    "__version__",
    "create_app",
    "main",
    "share_url",
]
