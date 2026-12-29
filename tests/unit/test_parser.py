"""Unit tests for Douyin share text, short link, and URL parsing."""

from __future__ import annotations

import httpx
import pytest

from douyin_extractor.exceptions import LinkParseError, ShortUrlResolveError
from douyin_extractor.models import LinkType
from douyin_extractor.parser import DouyinLinkParser, classify_url


def test_parse_share_copy_with_short_link() -> None:
    parser = DouyinLinkParser()
    text = (
        "4.82 复制打开抖音，看看【航拍小王的作品】春日西湖航拍实录 "
        "https://v.douyin.com/iRNBho6u/ 07/23 r@E.hO GvF:/"
    )
    parsed = parser.parse_one(text)
    assert parsed.link_type == LinkType.SHORT_URL
    assert parsed.url == "https://v.douyin.com/iRNBho6u/"
    assert parsed.video_id is None
    assert parsed.resolved is False
    assert parsed.share_title_hint is not None
    assert "航拍小王" in parsed.share_title_hint


def test_parse_direct_video_and_note_urls() -> None:
    v = classify_url("https://www.douyin.com/video/7321456789012345678?previous_page=main")
    assert v.link_type == LinkType.VIDEO_URL
    assert v.video_id == "7321456789012345678"
    assert v.normalized_url == "https://www.douyin.com/video/7321456789012345678"

    n = classify_url("https://www.douyin.com/note/7321456789012345679")
    assert n.link_type == LinkType.NOTE_URL
    assert n.video_id == "7321456789012345679"
    assert n.normalized_url == "https://www.douyin.com/note/7321456789012345679"


def test_parse_iesdouyin_share_and_modal_urls() -> None:
    share = classify_url(
        "https://www.iesdouyin.com/share/video/7321456789012345678/?region=CN&mid=123"
    )
    assert share.link_type == LinkType.SHARE_URL
    assert share.video_id == "7321456789012345678"
    assert share.normalized_url == "https://www.douyin.com/video/7321456789012345678"

    modal = classify_url("https://www.douyin.com/jingxuan?modal_id=7321456789012345680")
    assert modal.link_type == LinkType.MODAL_URL
    assert modal.video_id == "7321456789012345680"
    assert modal.normalized_url == "https://www.douyin.com/video/7321456789012345680"


def test_parse_strips_trailing_chinese_punctuation_and_bare_scheme() -> None:
    parser = DouyinLinkParser()
    text = "快看这个视频 v.douyin.com/AbCd1234/，超好看！"
    parsed = parser.parse_one(text)
    assert parsed.url == "https://v.douyin.com/AbCd1234/"
    assert parsed.link_type == LinkType.SHORT_URL


def test_parse_many_deduplicates_and_handles_pure_video_id() -> None:
    parser = DouyinLinkParser()
    text = """
    https://www.douyin.com/video/7321456789012345678
    https://www.iesdouyin.com/share/video/7321456789012345678/?region=CN
    7321456789012345679
    https://v.douyin.com/iRNBho6u/
    https://v.douyin.com/iRNBho6u
    """
    links = parser.parse_many(text)
    assert len(links) == 3
    assert [link.video_id for link in links] == [
        "7321456789012345678",
        "7321456789012345679",
        None,
    ]


def test_parse_invalid_input_raises() -> None:
    parser = DouyinLinkParser()
    with pytest.raises(LinkParseError):
        parser.parse_one("这是一段没有任何链接的普通文本")

    with pytest.raises(LinkParseError):
        classify_url("https://example.com/video/7321456789012345678")


@pytest.mark.asyncio
async def test_resolve_short_url_follows_redirect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://v.douyin.com/iRNBho6u/":
            return httpx.Response(
                302,
                headers={
                    "location": "https://www.iesdouyin.com/share/video/7321456789012345678/?region=CN"
                },
            )
        return httpx.Response(200, text="ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        parser = DouyinLinkParser(http_client=client)
        parsed = parser.parse_one("https://v.douyin.com/iRNBho6u/")
        resolved = await parser.resolve_short_url(parsed)

    assert resolved.resolved is True
    assert resolved.video_id == "7321456789012345678"
    assert resolved.normalized_url == "https://www.douyin.com/video/7321456789012345678"


@pytest.mark.asyncio
async def test_resolve_short_url_invalid_target_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://www.douyin.com/404"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        parser = DouyinLinkParser(http_client=client)
        parsed = parser.parse_one("https://v.douyin.com/deadlink/")
        with pytest.raises(ShortUrlResolveError):
            await parser.resolve_short_url(parsed)
