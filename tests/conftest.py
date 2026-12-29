"""Shared pytest fixtures for unit and integration tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from douyin_extractor.config import Settings
from douyin_extractor.models import AuthorInfo, VideoInfo, VideoStats


@pytest.fixture
def sample_aweme_detail() -> dict[str, Any]:
    return {
        "aweme_id": "7321456789012345678",
        "desc": "春日西湖航拍实录 #风景 #旅行",
        "create_time": 1712345678,
        "author": {
            "nickname": "航拍小王",
            "uid": "1008610010",
            "sec_uid": "MS4wLjABAAAA_test_sec_uid",
            "unique_id": "hangpai_wang",
            "avatar_thumb": {
                "url_list": ["https://p3-pc.douyinpic.com/aweme/100x100/avatar.jpeg"]
            },
        },
        "video": {
            "duration": 18400,
            "width": 1080,
            "height": 1920,
            "origin_cover": {
                "url_list": ["https://p3-sign.douyinpic.com/tos-cn-p-0015/cover.jpeg"]
            },
            "play_addr": {
                "url_list": [
                    "https://v26-web.douyinvod.com/playwm/low.mp4",
                ]
            },
            "bit_rate": [
                {
                    "bit_rate": 800_000,
                    "play_addr": {
                        "url_list": ["https://v26-web.douyinvod.com/playwm/720p.mp4"]
                    },
                },
                {
                    "bit_rate": 2_400_000,
                    "play_addr": {
                        "url_list": [
                            "https://v26-web.douyinvod.com/playwm/1080p.mp4",
                            "https://v3-web.douyinvod.com/play/1080p-backup.mp4",
                        ]
                    },
                },
            ],
        },
        "statistics": {
            "digg_count": 12540,
            "comment_count": 328,
            "share_count": 910,
            "collect_count": 2045,
        },
    }


@pytest.fixture
def sample_video_info() -> VideoInfo:
    return VideoInfo(
        video_id="7321456789012345678",
        source_url="https://www.douyin.com/video/7321456789012345678",
        title="春日西湖航拍实录",
        author=AuthorInfo(
            name="航拍小王",
            uid="1008610010",
            avatar_url="https://p3-pc.douyinpic.com/aweme/100x100/avatar.jpeg",
        ),
        video_url="https://v26-web.douyinvod.com/play/1080p.mp4",
        fallback_urls=["https://v3-web.douyinvod.com/play/1080p-backup.mp4"],
        cover_url="https://p3-sign.douyinpic.com/tos-cn-p-0015/cover.jpeg",
        duration_ms=18400,
        width=1080,
        height=1920,
        statistics=VideoStats(
            digg_count=12540,
            comment_count=328,
            share_count=910,
            collect_count=2045,
        ),
    )


@pytest.fixture
def temp_settings(tmp_path: Path) -> Settings:
    return Settings(
        download_dir=tmp_path / "downloads",
        max_concurrency=2,
        max_retries=2,
        retry_backoff=0.01,
        persist_tasks=True,
    )
