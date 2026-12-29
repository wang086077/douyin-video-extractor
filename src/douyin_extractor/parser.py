"""Core parser for Douyin share copy, short links, and video URLs."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

import httpx

from douyin_extractor.config import DEFAULT_USER_AGENT
from douyin_extractor.exceptions import LinkParseError, ShortUrlResolveError
from douyin_extractor.models import LinkType, ParsedLink

# Matches http(s)://... or bare v.douyin.com/... / www.douyin.com/... URLs inside share text
_URL_CANDIDATE_RE = re.compile(
    r"(?:https?://)?(?:(?:v|www|m)\.)?(?:douyin|iesdouyin)\.com/[^\s<>\"'`\u4e00-\u9fff]+",
    re.IGNORECASE,
)

# Common trailing punctuation that often follows a pasted link in Chinese/English text
_TRAILING_PUNCT = ".,;:!?)]}，。；：！？）】》\"'、"

# Video ID patterns across known Douyin URL path structures
_PATH_VIDEO_ID_RE = re.compile(r"/(?:video|note|slides)/(\d{15,22})(?:/|$|\?)")
_SHARE_VIDEO_ID_RE = re.compile(r"/share/(?:video|note|slides)/(\d{15,22})(?:/|$|\?)")
_SHORT_CODE_RE = re.compile(r"^/([A-Za-z0-9_-]{4,32})/?$")
_PURE_ID_RE = re.compile(r"^\d{15,22}$")

# Share-copy noise phrases stripped when inferring a title hint
_SHARE_NOISE_PATTERNS = [
    re.compile(r"^\s*\d+(?:\.\d+)?\s+"),
    re.compile(r"复制打开抖音[，,。]?\s*看看"),
    re.compile(r"复制此链接[，,。]?打开(?:Dou音|抖音)搜索[，,。]?直接观看视频[!！。]?"),
    re.compile(r"长按复制此条消息[，,。]?打开抖音搜索[，,。]?查看TA的更多作品[!！。]?"),
    re.compile(r"\b\d{2}/\d{2}\b"),
    re.compile(r"[A-Za-z0-9@._-]{2,8}\s+[A-Za-z]{2,4}:/"),
]


def _clean_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip(_TRAILING_PUNCT)
    if not cleaned.lower().startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    return cleaned


def _extract_title_hint(raw_text: str, matched_url: str) -> str | None:
    """Best-effort extraction of human-readable caption hint from Douyin share copy."""
    snippet = raw_text.replace(matched_url, " ")
    # Also remove bare url without scheme if original omitted scheme
    bare = re.sub(r"^https?://", "", matched_url, flags=re.IGNORECASE)
    snippet = snippet.replace(bare, " ")
    for pattern in _SHARE_NOISE_PATTERNS:
        snippet = pattern.sub(" ", snippet)
    snippet = re.sub(r"\s+", " ", snippet).strip(" -—|·:：，,。!?！？")
    if len(snippet) < 2:
        return None
    return snippet[:120]


def classify_url(url: str, raw_input: str | None = None) -> ParsedLink:
    """Classify a single Douyin URL and extract its video ID if directly present."""
    cleaned = _clean_url(url)
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    query = parse_qs(parsed.query)

    if not host or not (
        host == "douyin.com"
        or host.endswith(".douyin.com")
        or host == "iesdouyin.com"
        or host.endswith(".iesdouyin.com")
    ):
        raise LinkParseError(f"不支持的链接域名: {host or url}")

    title_hint = _extract_title_hint(raw_input, url) if raw_input else None

    # 1. Short link: v.douyin.com/<code>
    if host == "v.douyin.com":
        if not _SHORT_CODE_RE.match(path):
            raise LinkParseError(f"无效的抖音短链接格式: {cleaned}")
        return ParsedLink(
            raw_input=raw_input or url,
            url=cleaned,
            normalized_url=cleaned,
            link_type=LinkType.SHORT_URL,
            video_id=None,
            share_title_hint=title_hint,
            resolved=False,
        )

    # 2. Share URL: iesdouyin.com/share/video/<id> or m.douyin.com/share/video/<id>
    share_match = _SHARE_VIDEO_ID_RE.search(path)
    if share_match:
        video_id = share_match.group(1)
        return ParsedLink(
            raw_input=raw_input or url,
            url=cleaned,
            normalized_url=f"https://www.douyin.com/video/{video_id}",
            link_type=LinkType.SHARE_URL,
            video_id=video_id,
            share_title_hint=title_hint,
            resolved=True,
        )

    # 3. Direct video / note URL: www.douyin.com/video/<id> or /note/<id>
    path_match = _PATH_VIDEO_ID_RE.search(path)
    if path_match:
        video_id = path_match.group(1)
        link_type = LinkType.NOTE_URL if "/note/" in path else LinkType.VIDEO_URL
        canonical_segment = "note" if link_type == LinkType.NOTE_URL else "video"
        return ParsedLink(
            raw_input=raw_input or url,
            url=cleaned,
            normalized_url=f"https://www.douyin.com/{canonical_segment}/{video_id}",
            link_type=link_type,
            video_id=video_id,
            share_title_hint=title_hint,
            resolved=True,
        )

    # 4. Modal query parameter: ?modal_id=<id> (e.g. /discover, /jingxuan, /user/...)
    modal_ids = query.get("modal_id") or query.get("vid") or query.get("aweme_id")
    if modal_ids and _PURE_ID_RE.match(modal_ids[0]):
        video_id = modal_ids[0]
        return ParsedLink(
            raw_input=raw_input or url,
            url=cleaned,
            normalized_url=f"https://www.douyin.com/video/{video_id}",
            link_type=LinkType.MODAL_URL,
            video_id=video_id,
            share_title_hint=title_hint,
            resolved=True,
        )

    raise LinkParseError(f"未能从链接中识别出抖音视频 ID: {cleaned}")


def share_url(text: str) -> str:
    """Extract the first strict HTTPS Douyin share/video URL from text.

    Preserves backwards compatibility with the original single-file module API.
    Raises `ValueError` if no valid HTTPS Douyin link is found.
    """
    from urllib.parse import urlsplit

    allowed_hosts = {"v.douyin.com", "www.douyin.com", "douyin.com"}
    for candidate in re.findall(r"https?://[^\s<>，。！？]+", text or ""):
        cleaned = candidate.rstrip(".,);]")
        parts = urlsplit(cleaned)
        if (
            parts.scheme == "https"
            and parts.hostname in allowed_hosts
            and not parts.username
            and not parts.password
            and parts.port in (None, 443)
        ):
            return cleaned
    raise ValueError("No supported Douyin HTTPS link found")


class DouyinLinkParser:
    """Recognizes and normalizes Douyin share text, short links, and video URLs."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        proxy: str | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.timeout = timeout
        self.proxy = proxy
        self.user_agent = user_agent
        self._external_client = http_client

    def parse_many(self, text: str) -> list[ParsedLink]:
        """Extract all distinct Douyin links from free-form text or multi-line input."""
        if not text or not text.strip():
            return []

        results: list[ParsedLink] = []
        seen_keys: set[str] = set()

        # Process line-by-line so share_title_hint stays scoped to each item
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue

            matches = list(_URL_CANDIDATE_RE.finditer(stripped))
            if matches:
                for match in matches:
                    raw_url = match.group(0)
                    try:
                        parsed = classify_url(raw_url, raw_input=stripped)
                    except LinkParseError:
                        continue
                    dedup_key = parsed.video_id or parsed.normalized_url.rstrip("/")
                    if dedup_key not in seen_keys:
                        seen_keys.add(dedup_key)
                        results.append(parsed)
            elif _PURE_ID_RE.match(stripped):
                video_id = stripped
                if video_id not in seen_keys:
                    seen_keys.add(video_id)
                    canonical = f"https://www.douyin.com/video/{video_id}"
                    results.append(
                        ParsedLink(
                            raw_input=stripped,
                            url=canonical,
                            normalized_url=canonical,
                            link_type=LinkType.VIDEO_ID,
                            video_id=video_id,
                            share_title_hint=None,
                            resolved=True,
                        )
                    )

        return results

    def parse_one(self, text: str) -> ParsedLink:
        """Extract the first valid Douyin link from text or raise LinkParseError."""
        links = self.parse_many(text)
        if not links:
            raise LinkParseError("未识别到有效的抖音分享文案、短链接或视频链接")
        return links[0]

    async def resolve_short_url(self, link: ParsedLink) -> ParsedLink:
        """Follow HTTP redirects on a Douyin short link to discover its canonical video ID."""
        if link.link_type != LinkType.SHORT_URL or (link.resolved and link.video_id):
            return link

        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }

        current_url = link.url
        max_hops = 6

        async def _follow(client: httpx.AsyncClient) -> str:
            nonlocal current_url
            for _ in range(max_hops):
                response = await client.get(current_url, headers=headers, follow_redirects=False)
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        break
                    if location.startswith("/"):
                        parsed_cur = urlparse(current_url)
                        location = f"{parsed_cur.scheme}://{parsed_cur.netloc}{location}"
                    current_url = location
                    # Stop early once redirect target yields a video ID
                    try:
                        resolved_candidate = classify_url(current_url, raw_input=link.raw_input)
                        if resolved_candidate.video_id:
                            return current_url
                    except LinkParseError:
                        continue
                else:
                    return str(response.url)
            return current_url

        try:
            if self._external_client is not None:
                final_url = await _follow(self._external_client)
            else:
                client_kwargs: dict = {"timeout": self.timeout}
                if self.proxy:
                    client_kwargs["proxy"] = self.proxy
                async with httpx.AsyncClient(**client_kwargs) as client:
                    final_url = await _follow(client)
        except httpx.HTTPError as exc:
            raise ShortUrlResolveError(f"短链接重定向解析失败: {exc}") from exc

        try:
            target = classify_url(final_url, raw_input=link.raw_input)
        except LinkParseError as exc:
            raise ShortUrlResolveError(
                f"短链接跳转目标不是有效的抖音视频页面: {final_url}"
            ) from exc

        return ParsedLink(
            raw_input=link.raw_input,
            url=link.url,
            normalized_url=target.normalized_url,
            link_type=LinkType.SHORT_URL,
            video_id=target.video_id,
            share_title_hint=link.share_title_hint or target.share_title_hint,
            resolved=True,
        )

    async def parse_and_resolve(self, text: str) -> list[ParsedLink]:
        """Parse all links in text and resolve any short links."""
        parsed_links = self.parse_many(text)
        resolved: list[ParsedLink] = []
        seen_ids: set[str] = set()
        for link in parsed_links:
            item = await self.resolve_short_url(link) if link.link_type == LinkType.SHORT_URL else link
            dedup_key = item.video_id or item.normalized_url.rstrip("/")
            if dedup_key not in seen_ids:
                seen_ids.add(dedup_key)
                resolved.append(item)
        return resolved
