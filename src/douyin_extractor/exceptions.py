"""Custom exception hierarchy for Douyin Video Extractor."""

from __future__ import annotations


class DouyinExtractorError(Exception):
    """Base exception for all errors raised by douyin_extractor."""


class LinkParseError(DouyinExtractorError):
    """Raised when no valid Douyin URL or video ID can be recognized."""


class ShortUrlResolveError(LinkParseError):
    """Raised when a Douyin short link cannot be resolved to a video URL."""


class VideoExtractError(DouyinExtractorError):
    """Raised when video metadata or stream URLs cannot be extracted."""


class ExtractionBlockedError(VideoExtractError):
    """Raised when Douyin presents a login wall, CAPTCHA, or anti-bot challenge."""


class DownloadError(DouyinExtractorError):
    """Raised when downloading a video file fails after retries."""


class DownloadCancelledError(DownloadError):
    """Raised when a download task is cancelled by the user."""
