"""Unit tests for Douyin video metadata parsing and Playwright extractor orchestration."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

import pytest

from douyin_extractor.config import Settings
from douyin_extractor.exceptions import ExtractionBlockedError, VideoExtractError
from douyin_extractor.extractor import (
    DouyinExtractor,
    detect_block_reason,
    extract_from_render_data,
    extract_from_router_data,
    normalize_stream_url,
    parse_aweme_detail,
)
from douyin_extractor.parser import classify_url


def test_normalize_stream_url() -> None:
    assert (
        normalize_stream_url("//v26-web.douyinvod.com/playwm/abc.mp4")
        == "https://v26-web.douyinvod.com/play/abc.mp4"
    )
    assert (
        normalize_stream_url("http://v26-web.douyinvod.com/play/abc.mp4")
        == "https://v26-web.douyinvod.com/play/abc.mp4"
    )


def test_parse_aweme_detail_selects_highest_bitrate_and_removes_watermark(
    sample_aweme_detail: dict[str, Any],
) -> None:
    info = parse_aweme_detail(sample_aweme_detail)
    assert info.video_id == "7321456789012345678"
    assert info.title == "春日西湖航拍实录 #风景 #旅行"
    assert info.author.name == "航拍小王"
    assert info.author.uid == "1008610010"
    assert info.author.avatar_url == "https://p3-pc.douyinpic.com/aweme/100x100/avatar.jpeg"
    assert info.cover_url == "https://p3-sign.douyinpic.com/tos-cn-p-0015/cover.jpeg"
    assert info.video_url == "https://v26-web.douyinvod.com/play/1080p.mp4"
    assert "https://v3-web.douyinvod.com/play/1080p-backup.mp4" in info.fallback_urls
    assert info.statistics.digg_count == 12540
    assert info.duration_ms == 18400
    assert info.width == 1080
    assert info.height == 1920


def test_parse_aweme_detail_missing_stream_raises() -> None:
    with pytest.raises(VideoExtractError):
        parse_aweme_detail({"aweme_id": "1234567890123456789", "video": {}})


def test_extract_from_render_data(sample_aweme_detail: dict[str, Any]) -> None:
    payload = {"app": {"videoDetail": {"aweme_detail": sample_aweme_detail}}}
    encoded = quote(json.dumps(payload, ensure_ascii=False))
    html = f'<html><body><script id="RENDER_DATA" type="application/json">{encoded}</script></body></html>'

    info = extract_from_render_data(
        html, source_url="https://www.douyin.com/video/7321456789012345678"
    )
    assert info is not None
    assert info.video_id == "7321456789012345678"
    assert info.author.name == "航拍小王"


def test_extract_from_router_data(sample_aweme_detail: dict[str, Any]) -> None:
    payload = {
        "loaderData": {
            "video_(id)/page": {"videoInfoRes": {"item_list": [sample_aweme_detail]}}
        }
    }
    html = f"<html><script>window._ROUTER_DATA = {json.dumps(payload, ensure_ascii=False)}</script></html>"

    info = extract_from_router_data(
        html, source_url="https://www.douyin.com/video/7321456789012345678"
    )
    assert info is not None
    assert info.video_url == "https://v26-web.douyinvod.com/play/1080p.mp4"


def test_detect_block_reason() -> None:
    assert detect_block_reason("<html>请完成下列验证</html>", page_title="验证码中间页") is not None
    assert detect_block_reason("<html><body>normal video</body></html>", page_title="抖音") is None


class _FakeResponse:
    def __init__(self, url: str, payload: dict[str, Any], status: int = 200) -> None:
        self.url = url
        self.status = status
        self._payload = payload

    async def json(self) -> dict[str, Any]:
        return self._payload


class _FakePage:
    def __init__(
        self,
        *,
        html: str = "<html></html>",
        title: str = "抖音",
        url: str = "https://www.douyin.com/video/7321456789012345678",
        api_response: _FakeResponse | None = None,
        dom_result: dict[str, Any] | None = None,
    ) -> None:
        self._html = html
        self._title = title
        self.url = url
        self._api_response = api_response
        self._dom_result = dom_result
        self._handlers: list[Any] = []

    def on(self, event: str, handler: Any) -> None:
        if event == "response":
            self._handlers.append(handler)

    async def goto(self, url: str, **kwargs: Any) -> None:
        self.url = url
        if self._api_response is not None:
            for handler in self._handlers:
                await handler(self._api_response)

    async def wait_for_selector(self, selector: str, timeout: int = 3000) -> None:
        return None

    async def content(self) -> str:
        return self._html

    async def title(self) -> str:
        return self._title

    async def evaluate(self, script: str) -> Any:
        return self._dom_result


class _FakeContext:
    def __init__(self, page: _FakePage) -> None:
        self._page = page
        self.cookies: list[dict[str, Any]] = []
        self.closed = False

    async def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        self.cookies.extend(cookies)

    async def new_page(self) -> _FakePage:
        return self._page

    async def close(self) -> None:
        self.closed = True


class _FakeBrowser:
    def __init__(self, page: _FakePage) -> None:
        self._context = _FakeContext(page)

    async def new_context(self, **kwargs: Any) -> _FakeContext:
        return self._context

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_extractor_uses_intercepted_api_response(
    sample_aweme_detail: dict[str, Any],
) -> None:
    fake_resp = _FakeResponse(
        url="https://www.douyin.com/aweme/v1/web/aweme/detail/?aweme_id=7321456789012345678",
        payload={"aweme_detail": sample_aweme_detail},
    )
    fake_page = _FakePage(api_response=fake_resp)
    extractor = DouyinExtractor(settings=Settings(cookie="ttwid=abc123; sessionid=xyz"))
    extractor._browser = _FakeBrowser(fake_page)

    parsed = classify_url("https://www.douyin.com/video/7321456789012345678")
    info = await extractor.extract_from_parsed(parsed)
    assert info.video_id == "7321456789012345678"
    assert info.video_url == "https://v26-web.douyinvod.com/play/1080p.mp4"
    assert extractor._browser._context.closed is True
    assert len(extractor._browser._context.cookies) == 2


@pytest.mark.asyncio
async def test_extractor_dom_fallback() -> None:
    fake_page = _FakePage(
        html="<html><body><video src='https://v26-web.douyinvod.com/play/dom.mp4'></video></body></html>",
        title="手工木作 - 抖音",
        dom_result={
            "video_url": "https://v26-web.douyinvod.com/playwm/dom.mp4",
            "fallback_urls": [],
            "title": "手工木作实拍",
            "cover_url": "https://p3-sign.douyinpic.com/cover.jpg",
            "author": "木匠老李",
        },
    )
    extractor = DouyinExtractor(settings=Settings(), detail_wait_timeout=0.05)
    extractor._browser = _FakeBrowser(fake_page)

    parsed = classify_url("https://www.douyin.com/video/7321456789012345678")
    info = await extractor.extract_from_parsed(parsed)
    assert info.title == "手工木作实拍"
    assert info.author.name == "木匠老李"
    assert info.video_url == "https://v26-web.douyinvod.com/play/dom.mp4"


@pytest.mark.asyncio
async def test_extractor_raises_on_verification_block() -> None:
    fake_page = _FakePage(
        html="<html><body>请完成下列验证</body></html>",
        title="验证码中间页",
    )
    extractor = DouyinExtractor(settings=Settings(), detail_wait_timeout=0.05)
    extractor._browser = _FakeBrowser(fake_page)

    parsed = classify_url("https://www.douyin.com/video/7321456789012345678")
    with pytest.raises(ExtractionBlockedError):
        await extractor.extract_from_parsed(parsed)
