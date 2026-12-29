"""Unit tests for the douyin-extract CLI tool."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from douyin_extractor.cli import main
from douyin_extractor.config import Settings
from douyin_extractor.downloader import DownloadManager
from douyin_extractor.models import VideoInfo
from douyin_extractor.service import DouyinService


def test_cli_parse_json(capsys) -> None:
    exit_code = main(
        [
            "parse",
            "4.82 复制打开抖音 https://www.douyin.com/video/7321456789012345678",
            "--json",
        ]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["video_id"] == "7321456789012345678"


def test_cli_parse_from_file(tmp_path: Path, capsys) -> None:
    urls_file = tmp_path / "urls.txt"
    urls_file.write_text(
        "https://www.douyin.com/video/7321456789012345678\n"
        "https://v.douyin.com/iRNBho6u/\n",
        encoding="utf-8",
    )
    exit_code = main(["parse", "-f", str(urls_file), "--json"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 2


def test_cli_parse_missing_file_returns_nonzero() -> None:
    assert main(["parse", "-f", "/nonexistent/urls.txt"]) == 1


def test_cli_extract_json_with_mock_service(sample_video_info: VideoInfo, capsys) -> None:
    service = DouyinService(settings=Settings(persist_tasks=False))
    service.extractor.extract = AsyncMock(return_value=sample_video_info)

    exit_code = main(
        ["extract", "https://www.douyin.com/video/7321456789012345678", "--json"],
        service=service,
    )
    assert exit_code == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 1
    assert data[0]["success"] is True
    assert data[0]["video"]["author"]["name"] == "航拍小王"


def test_cli_download_json_with_mock_service(
    tmp_path: Path,
    sample_video_info: VideoInfo,
    capsys,
) -> None:
    video_bytes = b"CLI_MP4_BYTES" * 16

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-length": str(len(video_bytes))},
            content=video_bytes,
        )

    settings = Settings(download_dir=tmp_path / "cli_out", persist_tasks=False, retry_backoff=0.0)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    downloader = DownloadManager(settings=settings, http_client=client)
    service = DouyinService(settings=settings, downloader=downloader)
    service.extractor.extract = AsyncMock(return_value=sample_video_info)
    downloader.video_resolver = service.extract

    exit_code = main(
        [
            "download",
            "https://www.douyin.com/video/7321456789012345678",
            "--metadata",
            "--json",
        ],
        service=service,
    )
    assert exit_code == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 1
    assert data[0]["status"] == "completed"
    assert Path(data[0]["file_path"]).read_bytes() == video_bytes
    assert Path(data[0]["metadata_path"]).exists()
