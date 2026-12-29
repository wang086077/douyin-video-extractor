"""End-to-end integration test exercising real HTTP streaming and retry over loopback TCP."""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from douyin_extractor.config import Settings
from douyin_extractor.models import AuthorInfo, DownloadStatus, VideoInfo
from douyin_extractor.service import DouyinService


class _MediaFixtureServer:
    """Minimal real HTTP server simulating a Douyin CDN with flaky primary + healthy backup."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.primary_hits = 0
        self.backup_hits = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/flaky.mp4":
                    outer.primary_hits += 1
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b"transient error")
                    return
                if self.path == "/video.mp4":
                    outer.backup_hits += 1
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Length", str(len(outer.payload)))
                    self.end_headers()
                    self.wfile.write(outer.payload)
                    return
                if self.path == "/cover.jpg":
                    data = b"\xff\xd8\xff\xd9"
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args) -> None:
                return None

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> _MediaFixtureServer:
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.mark.asyncio
async def test_end_to_end_parse_extract_retry_and_real_http_download(tmp_path: Path) -> None:
    expected_bytes = b"REAL_TCP_MP4_CHUNK_" * 4096

    with _MediaFixtureServer(expected_bytes) as server:
        video = VideoInfo(
            video_id="7321456789012345999",
            source_url="https://www.douyin.com/video/7321456789012345999",
            title="端到端真实网络流测试视频",
            author=AuthorInfo(name="测试创作者"),
            video_url=f"{server.base_url}/flaky.mp4",
            fallback_urls=[f"{server.base_url}/video.mp4"],
            cover_url=f"{server.base_url}/cover.jpg",
        )

        settings = Settings(
            download_dir=tmp_path / "e2e_downloads",
            max_concurrency=2,
            max_retries=2,
            retry_backoff=0.02,
            persist_tasks=True,
        )
        async with DouyinService(settings=settings) as service:
            service.extractor.extract = AsyncMock(return_value=video)

            share_text = (
                "6.28 复制打开抖音，看看【测试创作者的作品】"
                "https://www.douyin.com/video/7321456789012345999"
            )
            parsed = await service.parse(share_text)
            assert len(parsed) == 1

            queue = service.downloader.subscribe()
            tasks = await service.downloader.download_batch(
                [parsed[0].url],
                download_cover=True,
                save_metadata=True,
            )

            assert len(tasks) == 1
            task = tasks[0]
            assert task.status == DownloadStatus.COMPLETED
            assert task.attempt == 2
            assert server.primary_hits == 1
            assert server.backup_hits == 1
            assert task.file_path is not None
            assert Path(task.file_path).read_bytes() == expected_bytes
            assert task.cover_path is not None and Path(task.cover_path).is_file()
            assert task.metadata_path is not None and Path(task.metadata_path).is_file()

            # Verify SSE subscriber received completion event
            received_events: list[str] = []
            while not queue.empty():
                msg = queue.get_nowait()
                received_events.append(msg["event"])
            assert "task_completed" in received_events
            service.downloader.unsubscribe(queue)

        await asyncio.sleep(0)
