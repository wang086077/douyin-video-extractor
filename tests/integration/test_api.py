"""Integration tests for FastAPI endpoints, Web UI assets, media proxy, and download lifecycle."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from douyin_extractor.api.app import create_app
from douyin_extractor.config import Settings
from douyin_extractor.downloader import DownloadManager
from douyin_extractor.exceptions import ExtractionBlockedError
from douyin_extractor.models import VideoInfo
from douyin_extractor.service import DouyinService


def _build_test_app(
    tmp_path: Path,
    sample_video_info: VideoInfo,
    transport: httpx.MockTransport,
):
    settings = Settings(
        download_dir=tmp_path / "api_downloads",
        max_concurrency=2,
        max_retries=1,
        retry_backoff=0.01,
        persist_tasks=True,
    )
    http_client = httpx.AsyncClient(transport=transport)
    downloader = DownloadManager(settings=settings, http_client=http_client)
    service = DouyinService(settings=settings, downloader=downloader)
    service.extractor.extract = AsyncMock(return_value=sample_video_info)
    downloader.video_resolver = service.extract
    app = create_app(settings=settings, service=service)
    return app, service, http_client


@pytest.mark.asyncio
async def test_health_and_web_ui_serving(tmp_path: Path, sample_video_info: VideoInfo) -> None:
    app, service, http_client = _build_test_app(
        tmp_path,
        sample_video_info,
        httpx.MockTransport(lambda req: httpx.Response(200, content=b"ok")),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        index = await client.get("/")
        assert index.status_code == 200
        assert "抖音视频提取工坊" in index.text

        js = await client.get("/static/app.js")
        assert js.status_code == 200
        assert "EventSource" in js.text

    await http_client.aclose()
    await service.close()


@pytest.mark.asyncio
async def test_parse_and_extract_endpoints(tmp_path: Path, sample_video_info: VideoInfo) -> None:
    app, service, http_client = _build_test_app(
        tmp_path,
        sample_video_info,
        httpx.MockTransport(lambda req: httpx.Response(200, content=b"ok")),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        parse_resp = await client.post(
            "/api/v1/parse",
            json={
                "text": "复制打开抖音 https://www.douyin.com/video/7321456789012345678",
                "resolve_short_urls": False,
            },
        )
        assert parse_resp.status_code == 200
        assert parse_resp.json()["count"] == 1
        assert parse_resp.json()["links"][0]["video_id"] == "7321456789012345678"

        extract_resp = await client.post(
            "/api/v1/extract",
            json={"text": "https://www.douyin.com/video/7321456789012345678"},
        )
        assert extract_resp.status_code == 200
        assert extract_resp.json()["author"]["name"] == "航拍小王"

        batch_resp = await client.post(
            "/api/v1/extract/batch",
            json={"urls": ["https://www.douyin.com/video/7321456789012345678"]},
        )
        assert batch_resp.status_code == 200
        assert batch_resp.json()["succeeded"] == 1

        # Blocked extraction maps to HTTP 429
        service.extractor.extract = AsyncMock(
            side_effect=ExtractionBlockedError("触发验证码")
        )
        blocked_resp = await client.post(
            "/api/v1/extract",
            json={"text": "https://www.douyin.com/video/7321456789012345678"},
        )
        assert blocked_resp.status_code == 429

    await http_client.aclose()
    await service.close()


@pytest.mark.asyncio
async def test_download_lifecycle_retry_file_serving_and_delete(
    tmp_path: Path,
    sample_video_info: VideoInfo,
) -> None:
    video_bytes = b"API_INTEGRATION_MP4_DATA" * 64
    fail_mode = {"fail": True}

    def media_handler(request: httpx.Request) -> httpx.Response:
        if fail_mode["fail"]:
            return httpx.Response(502, text="Bad Gateway")
        return httpx.Response(
            200,
            headers={"content-length": str(len(video_bytes))},
            content=video_bytes,
        )

    app, service, http_client = _build_test_app(
        tmp_path,
        sample_video_info,
        httpx.MockTransport(media_handler),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Enqueue download (will fail because fail_mode=True)
        create_resp = await client.post(
            "/api/v1/downloads",
            json={"videos": [sample_video_info.model_dump(mode="json")]},
        )
        assert create_resp.status_code == 202
        task_id = create_resp.json()["tasks"][0]["task_id"]

        # Wait briefly for background failure
        for _ in range(50):
            detail = (await client.get(f"/api/v1/downloads/{task_id}")).json()
            if detail["status"] == "failed":
                break
            await asyncio.sleep(0.02)
        assert detail["status"] == "failed"

        # 2. Switch upstream to healthy and retry via API
        fail_mode["fail"] = False
        retry_resp = await client.post(f"/api/v1/downloads/{task_id}/retry")
        assert retry_resp.status_code == 200

        for _ in range(50):
            detail = (await client.get(f"/api/v1/downloads/{task_id}")).json()
            if detail["status"] == "completed":
                break
            await asyncio.sleep(0.02)
        assert detail["status"] == "completed"
        saved_path = Path(detail["file_path"])
        assert saved_path.is_file()

        # 3. Fetch downloaded video file via inline and attachment routes
        file_resp = await client.get(f"/api/v1/downloads/{task_id}/file?inline=1")
        assert file_resp.status_code == 200
        assert file_resp.content == video_bytes

        # 4. Delete task + local file
        del_resp = await client.delete(f"/api/v1/downloads/{task_id}?delete_file=true")
        assert del_resp.status_code == 200
        assert not saved_path.exists()

    await http_client.aclose()
    await service.close()


@pytest.mark.asyncio
async def test_proxy_media_ssrf_protection_and_settings_patch(
    tmp_path: Path,
    sample_video_info: VideoInfo,
) -> None:
    app, service, http_client = _build_test_app(
        tmp_path,
        sample_video_info,
        httpx.MockTransport(lambda req: httpx.Response(200, content=b"ok")),
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Disallowed external / loopback URL must be rejected
        for bad_url in (
            "http://127.0.0.1:8000/health",
            "https://evil.example.com/video.mp4",
            "file:///etc/passwd",
        ):
            resp = await client.get("/api/v1/proxy/media", params={"url": bad_url})
            assert resp.status_code == 403

        # Settings read & update
        s_get = await client.get("/api/v1/settings")
        assert s_get.status_code == 200
        assert s_get.json()["max_concurrency"] == 2

        s_patch = await client.patch(
            "/api/v1/settings",
            json={"max_concurrency": 5, "max_retries": 4},
        )
        assert s_patch.status_code == 200
        assert s_patch.json()["max_concurrency"] == 5
        assert s_patch.json()["max_retries"] == 4

    await http_client.aclose()
    await service.close()
