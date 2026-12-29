"""High-level application service unifying parser, Playwright extractor, and download engine."""

from __future__ import annotations

from collections.abc import Sequence

from douyin_extractor.config import Settings
from douyin_extractor.downloader import DownloadManager, ProgressCallback
from douyin_extractor.extractor import DouyinExtractor
from douyin_extractor.models import (
    BatchExtractItem,
    DownloadTask,
    ParsedLink,
    VideoInfo,
)
from douyin_extractor.parser import DouyinLinkParser


class DouyinService:
    """Facade combining link parsing, Playwright video extraction, and batch downloads."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        parser: DouyinLinkParser | None = None,
        extractor: DouyinExtractor | None = None,
        downloader: DownloadManager | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.parser = parser or DouyinLinkParser(
            proxy=self.settings.proxy,
            user_agent=self.settings.user_agent,
        )
        self.extractor = extractor or DouyinExtractor(settings=self.settings, parser=self.parser)
        self.downloader = downloader or DownloadManager(
            settings=self.settings,
            video_resolver=self.extract,
        )
        if self.downloader.video_resolver is None:
            self.downloader.video_resolver = self.extract

    async def __aenter__(self) -> DouyinService:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    async def close(self) -> None:
        await self.downloader.close()
        await self.extractor.close()

    async def parse(self, text: str, *, resolve_short_urls: bool = False) -> list[ParsedLink]:
        if resolve_short_urls:
            return await self.parser.parse_and_resolve(text)
        return self.parser.parse_many(text)

    async def extract(self, text: str) -> VideoInfo:
        return await self.extractor.extract(text)

    async def extract_batch(
        self,
        inputs: Sequence[str],
        *,
        concurrency: int = 2,
    ) -> list[BatchExtractItem]:
        return await self.extractor.extract_batch(inputs, concurrency=concurrency)

    def enqueue_downloads(
        self,
        *,
        raw_inputs: Sequence[str] | None = None,
        videos: Sequence[VideoInfo] | None = None,
        download_cover: bool = False,
        save_metadata: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> list[DownloadTask]:
        created: list[DownloadTask] = []
        if videos:
            for video in videos:
                created.append(
                    self.downloader.enqueue(
                        video.source_url,
                        video_info=video,
                        download_cover=download_cover,
                        save_metadata=save_metadata,
                        on_progress=on_progress,
                    )
                )
        if raw_inputs:
            for raw in raw_inputs:
                created.append(
                    self.downloader.enqueue(
                        raw,
                        download_cover=download_cover,
                        save_metadata=save_metadata,
                        on_progress=on_progress,
                    )
                )
        return created
