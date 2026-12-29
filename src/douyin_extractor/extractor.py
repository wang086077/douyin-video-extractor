"""Playwright-based Douyin video metadata and stream URL extractor."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import unquote

import httpx

from douyin_extractor.config import DEFAULT_MOBILE_USER_AGENT, Settings
from douyin_extractor.exceptions import ExtractionBlockedError, VideoExtractError
from douyin_extractor.models import (
    AuthorInfo,
    BatchExtractItem,
    LinkType,
    ParsedLink,
    VideoInfo,
    VideoStats,
)
from douyin_extractor.parser import DouyinLinkParser

logger = logging.getLogger(__name__)

_RENDER_DATA_RE = re.compile(
    r'<script[^>]+id=["\']RENDER_DATA["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_ROUTER_DATA_RE = re.compile(
    r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*;?\s*</script>",
    re.IGNORECASE | re.DOTALL,
)

_BLOCK_KEYWORDS = (
    "验证码中间页",
    "请完成下列验证",
    "安全验证",
    "滑动验证",
    "ttwid",
    "verifycenter",
    "captcha",
)


def normalize_stream_url(url: str) -> str:
    """Normalize Douyin media URLs and prefer watermark-free `/play/` endpoints."""
    cleaned = url.strip()
    if cleaned.startswith("//"):
        cleaned = f"https:{cleaned}"
    elif cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[len("http://") :]
    if "/playwm/" in cleaned:
        cleaned = cleaned.replace("/playwm/", "/play/")
    return cleaned


def _first_non_empty_url(obj: Any) -> str | None:
    if isinstance(obj, str) and obj.strip():
        return normalize_stream_url(obj)
    if isinstance(obj, dict):
        url_list = obj.get("url_list")
        if isinstance(url_list, list):
            for entry in url_list:
                if isinstance(entry, str) and entry.strip():
                    return normalize_stream_url(entry)
    return None


def _collect_video_urls(video_obj: dict[str, Any]) -> list[str]:
    """Collect candidate MP4 stream URLs ordered by highest bitrate first."""
    candidates: list[str] = []

    # 1. Prefer highest-bitrate stream in bit_rate list
    bit_rates = video_obj.get("bit_rate")
    if isinstance(bit_rates, list) and bit_rates:
        sorted_rates = sorted(
            (b for b in bit_rates if isinstance(b, dict)),
            key=lambda b: (b.get("bit_rate") or 0),
            reverse=True,
        )
        for rate in sorted_rates:
            play_addr = rate.get("play_addr")
            if isinstance(play_addr, dict):
                for raw in play_addr.get("url_list") or []:
                    if isinstance(raw, str) and raw.strip():
                        candidates.append(normalize_stream_url(raw))

    # 2. Primary play_addr / download_addr
    for key in ("play_addr", "play_addr_h264", "download_addr"):
        addr = video_obj.get(key)
        if isinstance(addr, dict):
            for raw in addr.get("url_list") or []:
                if isinstance(raw, str) and raw.strip():
                    candidates.append(normalize_stream_url(raw))

    # Deduplicate preserving order
    seen: set[str] = set()
    ordered: list[str] = []
    for url in candidates:
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_aweme_detail(
    aweme: dict[str, Any],
    *,
    source_url: str | None = None,
    fallback_video_id: str | None = None,
) -> VideoInfo:
    """Parse a Douyin `aweme_detail` JSON dictionary into a `VideoInfo` model."""
    video_id = str(aweme.get("aweme_id") or aweme.get("awemeId") or fallback_video_id or "").strip()
    if not video_id:
        raise VideoExtractError("响应数据中缺少视频 ID (aweme_id)")

    video_obj = aweme.get("video") or {}
    if not isinstance(video_obj, dict):
        raise VideoExtractError("响应数据中缺少视频媒体信息 (video)")

    stream_urls = _collect_video_urls(video_obj)
    if not stream_urls:
        raise VideoExtractError(f"未能从视频 {video_id} 中提取到可用的播放地址")

    author_raw = aweme.get("author") or {}
    if not isinstance(author_raw, dict):
        author_raw = {}

    avatar_url = (
        _first_non_empty_url(author_raw.get("avatar_larger"))
        or _first_non_empty_url(author_raw.get("avatar_medium"))
        or _first_non_empty_url(author_raw.get("avatar_thumb"))
        or _first_non_empty_url(author_raw.get("avatarUri"))
    )
    author = AuthorInfo(
        name=str(author_raw.get("nickname") or "未知作者").strip() or "未知作者",
        uid=str(author_raw["uid"]) if author_raw.get("uid") is not None else None,
        sec_uid=author_raw.get("sec_uid") or author_raw.get("secUid"),
        unique_id=author_raw.get("unique_id") or author_raw.get("short_id") or None,
        avatar_url=avatar_url,
    )

    cover_url = (
        _first_non_empty_url(video_obj.get("origin_cover"))
        or _first_non_empty_url(video_obj.get("cover"))
        or _first_non_empty_url(video_obj.get("dynamic_cover"))
    )

    stats_raw = aweme.get("statistics") or aweme.get("stats") or {}
    if not isinstance(stats_raw, dict):
        stats_raw = {}
    stats = VideoStats(
        digg_count=_safe_int(stats_raw.get("digg_count") or stats_raw.get("diggCount")),
        comment_count=_safe_int(stats_raw.get("comment_count") or stats_raw.get("commentCount")),
        share_count=_safe_int(stats_raw.get("share_count") or stats_raw.get("shareCount")),
        collect_count=_safe_int(stats_raw.get("collect_count") or stats_raw.get("collectCount")),
    )

    title = str(aweme.get("desc") or aweme.get("preview_title") or "").strip()
    duration = video_obj.get("duration")
    width = video_obj.get("width")
    height = video_obj.get("height")
    create_time = aweme.get("create_time") or aweme.get("createTime")

    return VideoInfo(
        video_id=video_id,
        source_url=source_url or f"https://www.douyin.com/video/{video_id}",
        title=title or f"抖音视频_{video_id}",
        author=author,
        video_url=stream_urls[0],
        fallback_urls=stream_urls[1:],
        cover_url=cover_url,
        duration_ms=_safe_int(duration) if duration is not None else None,
        width=_safe_int(width) if width is not None else None,
        height=_safe_int(height) if height is not None else None,
        create_time=_safe_int(create_time) if create_time is not None else None,
        statistics=stats,
    )


def _find_aweme_dict(payload: Any) -> dict[str, Any] | None:
    """Recursively locate an aweme detail dictionary inside nested Douyin JSON blobs."""
    if isinstance(payload, dict):
        if "aweme_detail" in payload and isinstance(payload["aweme_detail"], dict):
            return payload["aweme_detail"]
        if "aweme" in payload and isinstance(payload["aweme"], dict):
            detail = payload["aweme"].get("detail")
            if isinstance(detail, dict):
                return detail
        if "item_list" in payload and isinstance(payload["item_list"], list):
            for item in payload["item_list"]:
                if isinstance(item, dict) and (item.get("aweme_id") or item.get("video")):
                    return item
        if payload.get("aweme_id") and isinstance(payload.get("video"), dict):
            return payload
        for value in payload.values():
            found = _find_aweme_dict(value)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_aweme_dict(item)
            if found is not None:
                return found
    return None


def extract_from_render_data(
    html: str,
    *,
    source_url: str,
    fallback_video_id: str | None = None,
) -> VideoInfo | None:
    """Extract `VideoInfo` from `<script id="RENDER_DATA">` SSR payload if present."""
    match = _RENDER_DATA_RE.search(html)
    if not match:
        return None
    raw_content = unquote(match.group(1).strip())
    try:
        data = json.loads(raw_content)
    except json.JSONDecodeError:
        return None
    aweme = _find_aweme_dict(data)
    if not aweme:
        return None
    return parse_aweme_detail(aweme, source_url=source_url, fallback_video_id=fallback_video_id)


def _parse_router_data_json(html: str) -> Any | None:
    """Decode `window._ROUTER_DATA` JSON payload from HTML if present."""
    match = _ROUTER_DATA_RE.search(html)
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def _find_filter_entry(payload: Any) -> dict[str, Any] | None:
    """Recursively locate the first filter entry inside Douyin's `filter_list`."""
    if isinstance(payload, dict):
        filter_list = payload.get("filter_list")
        if isinstance(filter_list, list):
            for entry in filter_list:
                if isinstance(entry, dict) and (
                    entry.get("notice") or entry.get("detail_msg") or entry.get("filter_reason")
                ):
                    return entry
        for value in payload.values():
            found = _find_filter_entry(value)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_filter_entry(item)
            if found is not None:
                return found
    return None


def extract_filter_reason_from_router_data(html: str) -> str | None:
    """Extract a human-readable unavailability reason from `_ROUTER_DATA.filter_list`."""
    data = _parse_router_data_json(html)
    if data is None:
        return None
    entry = _find_filter_entry(data)
    if not entry:
        return None

    notice = str(entry.get("notice") or "").strip()
    detail_msg = str(entry.get("detail_msg") or "").strip()
    reason_code = str(entry.get("filter_reason") or "").strip()

    parts: list[str] = []
    if notice:
        parts.append(notice)
    if detail_msg and detail_msg != notice:
        parts.append(detail_msg)
    message = "：".join(parts) if parts else "视频不可访问"
    if reason_code:
        message = f"{message} ({reason_code})"
    return message


def extract_from_router_data(
    html: str,
    *,
    source_url: str,
    fallback_video_id: str | None = None,
) -> VideoInfo | None:
    """Extract `VideoInfo` from `window._ROUTER_DATA` SSR payload if present."""
    data = _parse_router_data_json(html)
    if data is None:
        return None
    aweme = _find_aweme_dict(data)
    if not aweme:
        return None
    return parse_aweme_detail(aweme, source_url=source_url, fallback_video_id=fallback_video_id)


def detect_block_reason(html: str, page_title: str = "", url: str = "") -> str | None:
    """Detect whether Douyin returned a verification / CAPTCHA / login-wall page."""
    combined = f"{page_title} {url}".lower()
    if "verifycenter" in combined or "captcha" in combined:
        return "触发了抖音安全验证页面，请配置有效的 Cookie 或稍后重试"
    if any(kw in page_title for kw in ("验证码中间页", "安全验证", "滑动验证")):
        return "触发了抖音人机验证页面，请配置有效的 Cookie 或在非无头模式下手动确认环境"
    # Check short HTML bodies that explicitly display verification prompts
    if len(html) < 25000 and any(kw in html for kw in ("请完成下列验证", "验证码中间页")):
        return "触发了抖音访问验证拦截，建议配置 DOUYIN_COOKIE 后重试"
    return None


def _parse_cookie_string(cookie_header: str) -> list[dict[str, Any]]:
    """Convert a raw `Cookie` header string into Playwright cookie dictionaries."""
    cookies: list[dict[str, Any]] = []
    for part in cookie_header.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name:
            cookies.append(
                {
                    "name": name,
                    "value": value,
                    "domain": ".douyin.com",
                    "path": "/",
                }
            )
    return cookies


_TRANSIENT_NAVIGATION_ERRORS = (
    "navigating",
    "execution context was destroyed",
    "cannot find context",
)


class DouyinExtractor:
    """Async video extractor using mobile share SSR first with Playwright Chromium fallback."""

    def __init__(
        self,
        settings: Settings | None = None,
        parser: DouyinLinkParser | None = None,
        *,
        detail_wait_timeout: float = 5.0,
        http_client: httpx.AsyncClient | None = None,
        use_mobile_share: bool = True,
    ) -> None:
        self.settings = settings or Settings()
        self.parser = parser or DouyinLinkParser(
            proxy=self.settings.proxy,
            user_agent=self.settings.user_agent,
        )
        self.detail_wait_timeout = detail_wait_timeout
        self._external_http_client = http_client
        self.use_mobile_share = use_mobile_share
        self._playwright: Any = None
        self._browser: Any = None
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> DouyinExtractor:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def _ensure_browser(self) -> Any:
        async with self._lock:
            if self._browser is not None:
                return self._browser
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:
                raise VideoExtractError(
                    "未安装 Playwright，请运行 `pip install playwright && playwright install chromium`"
                ) from exc

            self._playwright = await async_playwright().start()
            launch_kwargs: dict[str, Any] = {
                "headless": self.settings.headless,
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            }
            if self.settings.proxy:
                launch_kwargs["proxy"] = {"server": self.settings.proxy}

            try:
                self._browser = await self._playwright.chromium.launch(**launch_kwargs)
            except Exception as exc:
                await self.close()
                raise VideoExtractError(
                    f"启动 Chromium 失败，请确认已执行 `playwright install chromium`: {exc}"
                ) from exc
            return self._browser

    async def close(self) -> None:
        """Close the shared Playwright browser instance if open."""
        async with self._lock:
            if self._browser is not None:
                with contextlib.suppress(Exception):
                    await self._browser.close()
                self._browser = None
            if self._playwright is not None:
                with contextlib.suppress(Exception):
                    await self._playwright.stop()
                self._playwright = None

    async def _extract_via_mobile_share(self, resolved: ParsedLink) -> VideoInfo | None:
        """Fast-path SSR extraction via `iesdouyin.com/share/{segment}/{video_id}/`."""
        if not resolved.video_id:
            return None

        segment = "note" if resolved.link_type == LinkType.NOTE_URL else "video"
        share_url = f"https://www.iesdouyin.com/share/{segment}/{resolved.video_id}/"
        headers = {
            "User-Agent": DEFAULT_MOBILE_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        if self.settings.cookie:
            headers["Cookie"] = self.settings.cookie

        timeout = max(5.0, min(self.settings.extract_timeout_ms / 1000.0, 20.0))

        try:
            if self._external_http_client is not None:
                response = await self._external_http_client.get(
                    share_url,
                    headers=headers,
                    follow_redirects=True,
                )
            else:
                client_kwargs: dict[str, Any] = {
                    "timeout": timeout,
                    "follow_redirects": True,
                }
                if self.settings.proxy:
                    client_kwargs["proxy"] = self.settings.proxy
                async with httpx.AsyncClient(**client_kwargs) as client:
                    response = await client.get(share_url, headers=headers)
        except httpx.HTTPError as exc:
            logger.debug("Mobile share SSR request failed for %s: %s", share_url, exc)
            return None

        if response.status_code != 200:
            logger.debug(
                "Mobile share SSR returned HTTP %s for %s", response.status_code, share_url
            )
            return None

        html = response.text
        try:
            info = extract_from_router_data(
                html,
                source_url=resolved.normalized_url,
                fallback_video_id=resolved.video_id,
            )
        except VideoExtractError as exc:
            logger.debug("Mobile share _ROUTER_DATA lacked playable stream: %s", exc)
            info = None
        if info is not None:
            return info

        filter_reason = extract_filter_reason_from_router_data(html)
        if filter_reason:
            raise VideoExtractError(f"视频不可用 ({resolved.video_id}): {filter_reason}")

        with contextlib.suppress(VideoExtractError):
            info = extract_from_render_data(
                html,
                source_url=resolved.normalized_url,
                fallback_video_id=resolved.video_id,
            )
            if info is not None:
                return info

        return None

    async def _read_page_snapshot(
        self,
        page: Any,
        *,
        attempts: int = 3,
    ) -> tuple[str, str, str]:
        """Read page HTML/title/URL resiliently across mid-navigation Playwright races."""
        last_exc: Exception | None = None
        for attempt in range(max(1, attempts)):
            try:
                html = await page.content()
                page_title = await page.title()
                final_url = page.url
                return html, page_title, final_url
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                is_transient = any(token in msg for token in _TRANSIENT_NAVIGATION_ERRORS)
                if is_transient and attempt < attempts - 1:
                    with contextlib.suppress(Exception):
                        if hasattr(page, "wait_for_load_state"):
                            await page.wait_for_load_state("domcontentloaded", timeout=3000)
                    await asyncio.sleep(0.25)
                    continue
                raise VideoExtractError(
                    f"读取抖音页面内容失败 ({getattr(page, 'url', '')}): {exc}"
                ) from exc
        raise VideoExtractError(
            f"读取抖音页面内容失败 ({getattr(page, 'url', '')}): {last_exc}"
        )

    async def extract_from_parsed(self, parsed: ParsedLink) -> VideoInfo:
        """Extract `VideoInfo` for an already-parsed Douyin link (mobile SSR first, Playwright fallback)."""
        resolved = await self.parser.resolve_short_url(parsed)
        target_url = resolved.normalized_url

        # Strategy 0: Fast mobile share page SSR (`iesdouyin.com/share/...` + `_ROUTER_DATA`)
        if self.use_mobile_share and resolved.video_id:
            mobile_info = await self._extract_via_mobile_share(resolved)
            if mobile_info is not None:
                return mobile_info

        browser = await self._ensure_browser()

        context = await browser.new_context(
            user_agent=self.settings.user_agent,
            locale="zh-CN",
            viewport={"width": 1280, "height": 800},
        )
        try:
            if self.settings.cookie:
                cookies = _parse_cookie_string(self.settings.cookie)
                if cookies:
                    await context.add_cookies(cookies)

            page = await context.new_page()
            captured_aweme: dict[str, Any] | None = None
            detail_event = asyncio.Event()

            async def _handle_response(response: Any) -> None:
                nonlocal captured_aweme
                if captured_aweme is not None:
                    return
                url = getattr(response, "url", "")
                if (
                    "/aweme/v1/web/aweme/detail" not in url
                    and "/web/api/v2/aweme/iteminfo" not in url
                ):
                    return
                try:
                    if response.status != 200:
                        return
                    payload = await response.json()
                    found = _find_aweme_dict(payload)
                    if found:
                        captured_aweme = found
                        detail_event.set()
                except Exception:
                    return

            page.on("response", _handle_response)

            try:
                await page.goto(
                    target_url,
                    wait_until="domcontentloaded",
                    timeout=self.settings.extract_timeout_ms,
                )
            except Exception as exc:
                raise VideoExtractError(f"打开抖音页面失败 ({target_url}): {exc}") from exc

            # Give detail API or video player a brief window to settle
            try:
                await asyncio.wait_for(detail_event.wait(), timeout=self.detail_wait_timeout)
            except TimeoutError:
                with contextlib.suppress(Exception):
                    await page.wait_for_selector("video", timeout=3000)

            # Strategy 1: Intercepted aweme detail API response
            if captured_aweme is not None:
                return parse_aweme_detail(
                    captured_aweme,
                    source_url=target_url,
                    fallback_video_id=resolved.video_id,
                )

            html, page_title, final_url = await self._read_page_snapshot(page)

            # Strategy 2: Embedded SSR data (RENDER_DATA or _ROUTER_DATA)
            for ssr_parser in (extract_from_render_data, extract_from_router_data):
                info = ssr_parser(
                    html,
                    source_url=target_url,
                    fallback_video_id=resolved.video_id,
                )
                if info is not None:
                    return info

            filter_reason = extract_filter_reason_from_router_data(html)
            if filter_reason:
                raise VideoExtractError(
                    f"视频不可用 ({resolved.video_id or 'unknown'}): {filter_reason}"
                )

            # Check if blocked by CAPTCHA / verification page before DOM fallback
            block_reason = detect_block_reason(html, page_title=page_title, url=final_url)
            if block_reason:
                raise ExtractionBlockedError(block_reason)

            # Strategy 3: DOM fallback (<video> + OpenGraph metadata)
            dom_data = await self._extract_from_dom(page)
            if dom_data and dom_data.get("video_url"):
                video_id = resolved.video_id or "unknown"
                title = (
                    dom_data.get("title")
                    or resolved.share_title_hint
                    or page_title.replace(" - 抖音", "").strip()
                    or f"抖音视频_{video_id}"
                )
                return VideoInfo(
                    video_id=video_id,
                    source_url=target_url,
                    title=title,
                    author=AuthorInfo(name=dom_data.get("author") or "未知作者"),
                    video_url=normalize_stream_url(dom_data["video_url"]),
                    fallback_urls=[
                        normalize_stream_url(u)
                        for u in dom_data.get("fallback_urls", [])
                        if u and u != dom_data["video_url"]
                    ],
                    cover_url=(
                        normalize_stream_url(dom_data["cover_url"])
                        if dom_data.get("cover_url")
                        else None
                    ),
                )

            raise VideoExtractError(
                f"未能从页面提取到视频信息 ({target_url})，视频可能已删除、设为私密或需要登录态 Cookie"
            )
        finally:
            await context.close()

    async def _extract_from_dom(self, page: Any) -> dict[str, Any] | None:
        """Fallback DOM inspection for `<video>` sources and meta tags."""
        try:
            return await page.evaluate(
                """() => {
                    const sources = [];
                    const video = document.querySelector('video');
                    if (video) {
                        if (video.currentSrc && !video.currentSrc.startsWith('blob:')) {
                            sources.push(video.currentSrc);
                        }
                        if (video.src && !video.src.startsWith('blob:')) {
                            sources.push(video.src);
                        }
                        video.querySelectorAll('source').forEach((src) => {
                            if (src.src && !src.src.startsWith('blob:')) {
                                sources.push(src.src);
                            }
                        });
                    }
                    const meta = (selector) => {
                        const el = document.querySelector(selector);
                        return el ? (el.getAttribute('content') || '').trim() : '';
                    };
                    const title = meta('meta[property="og:title"]')
                        || meta('meta[name="description"]')
                        || (document.querySelector('h1')?.textContent || '').trim();
                    const cover = meta('meta[property="og:image"]')
                        || (video?.getAttribute('poster') || '');
                    const authorEl = document.querySelector('[data-e2e="video-author-name"], .account-name, a[href*="/user/"]');
                    const author = authorEl ? (authorEl.textContent || '').trim().replace(/^@/, '') : '';
                    return {
                        video_url: sources[0] || '',
                        fallback_urls: sources.slice(1),
                        title,
                        cover_url: cover,
                        author,
                    };
                }"""
            )
        except Exception:
            return None

    async def extract(self, text: str) -> VideoInfo:
        """Parse a single Douyin link or share text and extract its `VideoInfo`."""
        parsed = self.parser.parse_one(text)
        return await self.extract_from_parsed(parsed)

    async def extract_batch(
        self,
        inputs: Sequence[str],
        *,
        concurrency: int = 2,
    ) -> list[BatchExtractItem]:
        """Extract metadata for multiple links concurrently with error isolation."""
        sem = asyncio.Semaphore(max(1, concurrency))

        async def _worker(raw: str) -> BatchExtractItem:
            async with sem:
                try:
                    video = await self.extract(raw)
                    return BatchExtractItem(input=raw, success=True, video=video)
                except Exception as exc:
                    return BatchExtractItem(input=raw, success=False, error=str(exc))

        return list(await asyncio.gather(*(_worker(item) for item in inputs)))
