"""Unit tests for the async batch download engine, progress reporting, and retry logic."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from douyin_extractor.config import Settings
from douyin_extractor.downloader import DownloadManager, build_unique_filepath, sanitize_filename
from douyin_extractor.models import DownloadStatus, DownloadTask, VideoInfo


def test_sanitize_filename_and_unique_path(tmp_path: Path, sample_video_info: VideoInfo) -> None:
    assert sanitize_filename('a<b>c:d/e\\f|g?h*"') == "a_b_c_d_e_f_g_h"
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("   ", fallback="default") == "default"

    first = build_unique_filepath(tmp_path, sample_video_info)
    first.write_bytes(b"mp4")
    second = build_unique_filepath(tmp_path, sample_video_info)
    assert second != first
    assert second.name.endswith("_1.mp4")


@pytest.mark.asyncio
async def test_single_download_with_progress_cover_and_metadata(
    temp_settings: Settings,
    sample_video_info: VideoInfo,
) -> None:
    video_bytes = b"FAKE_MP4_STREAM_" * 2048
    cover_bytes = b"\xff\xd8\xff\xe0FAKE_JPEG"

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == sample_video_info.video_url:
            return httpx.Response(
                200,
                headers={"content-length": str(len(video_bytes))},
                content=video_bytes,
            )
        if str(request.url) == sample_video_info.cover_url:
            return httpx.Response(200, content=cover_bytes)
        return httpx.Response(404)

    events: list[tuple[DownloadStatus, float]] = []

    def on_progress(task: DownloadTask) -> None:
        events.append((task.status, task.progress))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = DownloadManager(settings=temp_settings, http_client=client)
        task = await manager.download_video(
            sample_video_info,
            download_cover=True,
            save_metadata=True,
            on_progress=on_progress,
        )

    assert task.status == DownloadStatus.COMPLETED
    assert task.progress == 100.0
    assert task.downloaded_bytes == len(video_bytes)
    assert task.file_path is not None
    assert Path(task.file_path).read_bytes() == video_bytes
    assert task.cover_path is not None
    assert Path(task.cover_path).read_bytes() == cover_bytes
    assert task.metadata_path is not None
    meta = json.loads(Path(task.metadata_path).read_text(encoding="utf-8"))
    assert meta["video_id"] == sample_video_info.video_id
    assert any(status == DownloadStatus.COMPLETED for status, _ in events)


@pytest.mark.asyncio
async def test_download_retries_and_rotates_to_fallback_url(
    temp_settings: Settings,
    sample_video_info: VideoInfo,
) -> None:
    requested_urls: list[str] = []
    payload = b"FALLBACK_VIDEO_BYTES" * 100

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        if url == sample_video_info.video_url:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(
            200,
            headers={"content-length": str(len(payload))},
            content=payload,
        )

    statuses: list[DownloadStatus] = []

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = DownloadManager(settings=temp_settings, http_client=client)
        task = await manager.download_video(
            sample_video_info,
            on_progress=lambda t: statuses.append(t.status),
        )

    assert task.status == DownloadStatus.COMPLETED
    assert task.attempt == 2
    assert requested_urls == [
        sample_video_info.video_url,
        sample_video_info.fallback_urls[0],
    ]
    assert DownloadStatus.RETRYING in statuses
    assert task.file_path and Path(task.file_path).read_bytes() == payload


@pytest.mark.asyncio
async def test_download_fails_after_exhausting_retries(
    temp_settings: Settings,
    sample_video_info: VideoInfo,
) -> None:
    temp_settings.max_retries = 2

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = DownloadManager(settings=temp_settings, http_client=client)
        task = await manager.download_video(sample_video_info)

    assert task.status == DownloadStatus.FAILED
    assert task.attempt == 3
    assert task.error is not None
    assert "重试 2 次" in task.error
    # Ensure no lingering .part files
    assert list(temp_settings.download_dir.glob("*.part")) == []


@pytest.mark.asyncio
async def test_batch_download_and_task_persistence(
    temp_settings: Settings,
    sample_video_info: VideoInfo,
) -> None:
    v1 = sample_video_info.model_copy(
        update={
            "video_id": "7321456789012345601",
            "title": "视频一",
            "video_url": "https://v26-web.douyinvod.com/play/v1.mp4",
            "fallback_urls": [],
        }
    )
    v2 = sample_video_info.model_copy(
        update={
            "video_id": "7321456789012345602",
            "title": "视频二",
            "video_url": "https://v26-web.douyinvod.com/play/v2.mp4",
            "fallback_urls": [],
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        data = b"V1_DATA" if "v1.mp4" in str(request.url) else b"V2_DATA"
        return httpx.Response(200, headers={"content-length": str(len(data))}, content=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = DownloadManager(settings=temp_settings, http_client=client)
        results = await manager.download_batch([v1, v2])

    assert len(results) == 2
    assert all(r.status == DownloadStatus.COMPLETED for r in results)

    # Reload manager from persisted state file
    reloaded = DownloadManager(settings=temp_settings)
    assert len(reloaded.list_tasks()) == 2
    deleted = await reloaded.delete_task(results[0].task_id, delete_file=True)
    assert deleted is True
    assert results[0].file_path and not Path(results[0].file_path).exists()
