"""Configuration settings for Douyin Video Extractor."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.5 Mobile/15E148 Safari/604.1"
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


@dataclass
class Settings:
    """Runtime settings loaded from environment variables or explicit arguments."""

    download_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DOUYIN_DOWNLOAD_DIR", "./downloads"))
    )
    max_concurrency: int = field(default_factory=lambda: _env_int("DOUYIN_MAX_CONCURRENCY", 3))
    max_retries: int = field(default_factory=lambda: _env_int("DOUYIN_MAX_RETRIES", 3))
    retry_backoff: float = field(default_factory=lambda: _env_float("DOUYIN_RETRY_BACKOFF", 1.5))
    chunk_size: int = field(default_factory=lambda: _env_int("DOUYIN_CHUNK_SIZE", 65536))
    headless: bool = field(default_factory=lambda: _env_bool("DOUYIN_HEADLESS", True))
    extract_timeout_ms: int = field(
        default_factory=lambda: _env_int("DOUYIN_EXTRACT_TIMEOUT_MS", 30000)
    )
    download_timeout: float = field(
        default_factory=lambda: _env_float("DOUYIN_DOWNLOAD_TIMEOUT", 60.0)
    )
    proxy: str | None = field(default_factory=lambda: os.getenv("DOUYIN_PROXY") or None)
    cookie: str | None = field(default_factory=lambda: os.getenv("DOUYIN_COOKIE") or None)
    user_agent: str = field(
        default_factory=lambda: os.getenv("DOUYIN_USER_AGENT", DEFAULT_USER_AGENT)
    )
    host: str = field(default_factory=lambda: os.getenv("DOUYIN_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("DOUYIN_PORT", 8000))
    persist_tasks: bool = field(default_factory=lambda: _env_bool("DOUYIN_PERSIST_TASKS", True))

    def __post_init__(self) -> None:
        self.download_dir = Path(self.download_dir)
        self.max_concurrency = max(1, min(self.max_concurrency, 20))
        self.max_retries = max(0, min(self.max_retries, 10))
        self.retry_backoff = max(0.0, self.retry_backoff)

    @property
    def tasks_state_file(self) -> Path:
        return self.download_dir / ".tasks.json"
