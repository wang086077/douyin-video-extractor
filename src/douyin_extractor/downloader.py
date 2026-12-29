"""Async batch video download engine with progress tracking and retry logic."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiofiles
import httpx

from douyin_extractor.config import DEFAULT_USER_AGENT, Settings
from douyin_extractor.exceptions import DownloadCancelledError, DownloadError
from douyin_extractor.models import DownloadStatus, DownloadTask, VideoInfo

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[DownloadTask], Awaitable[None] | None]
VideoResolver = Callable[[str], Awaitable[VideoInfo]]

_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


def sanitize_filename(name: str, fallback: str = "douyin_video", max_length: int = 80) -> str:
    """Sanitize a string into a cross-platform (Windows/Linux/macOS) safe filename stem."""
    cleaned = _INVALID_FILENAME_RE.sub("_", name or "")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" ._")
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" ._")
    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned or fallback


def build_unique_filepath(directory: Path, video: VideoInfo, extension: str = ".mp4") -> Path:
    """Build a collision-free file path inside `directory` for `video`."""
    directory.mkdir(parents=True, exist_ok=True)
    author_part = sanitize_filename(video.author.name, fallback="author", max_length=24)
    title_part = sanitize_filename(video.title, fallback=f"video_{video.video_id}", max_length=60)
    stem = f"{author_part}_{title_part}_{video.video_id}"
    candidate = directory / f"{stem}{extension}"
    counter = 1
    while candidate.exists() or Path(f"{candidate}.part").exists():
        candidate = directory / f"{stem}_{counter}{extension}"
        counter += 1
    return candidate


class DownloadManager:
    """Manages concurrent video downloads with retries, cancellation, and SSE notifications."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        video_resolver: VideoResolver | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or Settings()
        self.video_resolver = video_resolver
        self._external_client = http_client

        self._tasks: dict[str, DownloadTask] = {}
        self._running_handles: dict[str, asyncio.Task[DownloadTask]] = {}
        self._cancelled_ids: set[str] = set()
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._semaphore = asyncio.Semaphore(self.settings.max_concurrency)
        self._persist_lock = asyncio.Lock()

        self.settings.download_dir.mkdir(parents=True, exist_ok=True)
        if self.settings.persist_tasks:
            self._load_persisted_tasks()

    # --- Persistence ---

    def _load_persisted_tasks(self) -> None:
        state_file = self.settings.tasks_state_file
        if not state_file.exists():
            return
        try:
            raw = json.loads(state_file.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return
            for entry in raw:
                task = DownloadTask.model_validate(entry)
                if task.status in {
                    DownloadStatus.PENDING,
                    DownloadStatus.EXTRACTING,
                    DownloadStatus.DOWNLOADING,
                    DownloadStatus.RETRYING,
                }:
                    task.status = DownloadStatus.FAILED
                    task.error = "服务已重启，任务中断，请点击重试"
                self._tasks[task.task_id] = task
        except Exception as exc:
            logger.warning("Failed to load persisted task state: %s", exc)

    async def _persist_tasks(self) -> None:
        if not self.settings.persist_tasks:
            return
        async with self._persist_lock:
            try:
                self.settings.download_dir.mkdir(parents=True, exist_ok=True)
                payload = [
                    task.model_dump(mode="json")
                    for task in self.list_tasks()
                ]
                tmp_path = self.settings.tasks_state_file.with_suffix(".json.tmp")
                tmp_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                os.replace(tmp_path, self.settings.tasks_state_file)
            except Exception as exc:
                logger.warning("Failed to persist tasks state: %s", exc)

    # --- Settings update ---

    def update_settings(
        self,
        *,
        download_dir: Path | str | None = None,
        max_concurrency: int | None = None,
        max_retries: int | None = None,
        retry_backoff: float | None = None,
    ) -> None:
        if download_dir is not None:
            self.settings.download_dir = Path(download_dir)
            self.settings.download_dir.mkdir(parents=True, exist_ok=True)
        if max_concurrency is not None:
            self.settings.max_concurrency = max(1, min(max_concurrency, 20))
            self._semaphore = asyncio.Semaphore(self.settings.max_concurrency)
        if max_retries is not None:
            self.settings.max_retries = max(0, min(max_retries, 10))
        if retry_backoff is not None:
            self.settings.retry_backoff = max(0.0, retry_backoff)

    # --- Event subscriptions (SSE) ---

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    async def _emit(
        self,
        event: str,
        task: DownloadTask,
        callback: ProgressCallback | None = None,
    ) -> None:
        task.updated_at = datetime.now(UTC)
        if callback is not None:
            result = callback(task)
            if asyncio.iscoroutine(result):
                await result

        message = {"event": event, "task": task.model_dump(mode="json")}
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in self._subscribers:
            try:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(message)
            except Exception:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    # --- Querying ---

    def list_tasks(self) -> list[DownloadTask]:
        return sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)

    def get_task(self, task_id: str) -> DownloadTask | None:
        return self._tasks.get(task_id)

    # --- Creating & running tasks ---

    def create_task(
        self,
        source_input: str,
        *,
        video_info: VideoInfo | None = None,
        download_cover: bool = False,
        save_metadata: bool = False,
        max_retries: int | None = None,
    ) -> DownloadTask:
        task = DownloadTask(
            task_id=uuid.uuid4().hex[:12],
            source_input=source_input,
            status=DownloadStatus.PENDING,
            video_info=video_info,
            max_retries=self.settings.max_retries if max_retries is None else max_retries,
            download_cover=download_cover,
            save_metadata=save_metadata,
        )
        self._tasks[task.task_id] = task
        return task

    def enqueue(
        self,
        source_input: str,
        *,
        video_info: VideoInfo | None = None,
        download_cover: bool = False,
        save_metadata: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> DownloadTask:
        """Create a task and schedule it in the background event loop."""
        task = self.create_task(
            source_input,
            video_info=video_info,
            download_cover=download_cover,
            save_metadata=save_metadata,
        )
        handle = asyncio.create_task(self.run_task(task.task_id, on_progress=on_progress))
        self._running_handles[task.task_id] = handle
        return task

    async def download_video(
        self,
        video_info: VideoInfo,
        *,
        download_cover: bool = False,
        save_metadata: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> DownloadTask:
        """Directly download a single extracted `VideoInfo` and await completion."""
        task = self.create_task(
            video_info.source_url,
            video_info=video_info,
            download_cover=download_cover,
            save_metadata=save_metadata,
        )
        return await self.run_task(task.task_id, on_progress=on_progress)

    async def download_batch(
        self,
        items: list[VideoInfo | str],
        *,
        download_cover: bool = False,
        save_metadata: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> list[DownloadTask]:
        """Download a batch of `VideoInfo` objects or raw links concurrently."""
        tasks: list[DownloadTask] = []
        for item in items:
            if isinstance(item, VideoInfo):
                t = self.create_task(
                    item.source_url,
                    video_info=item,
                    download_cover=download_cover,
                    save_metadata=save_metadata,
                )
            else:
                t = self.create_task(
                    item,
                    download_cover=download_cover,
                    save_metadata=save_metadata,
                )
            tasks.append(t)

        coros = [self.run_task(t.task_id, on_progress=on_progress) for t in tasks]
        return list(await asyncio.gather(*coros))

    async def run_task(
        self,
        task_id: str,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> DownloadTask:
        """Execute a single queued task under the concurrency semaphore."""
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"任务不存在: {task_id}")

        self._cancelled_ids.discard(task_id)
        await self._emit("task_update", task, on_progress)

        try:
            async with self._semaphore:
                if task_id in self._cancelled_ids:
                    raise DownloadCancelledError("任务已取消")

                # Step 1: Extract VideoInfo if not already supplied
                if task.video_info is None:
                    if self.video_resolver is None:
                        raise DownloadError("未配置视频解析器，无法从链接提取视频地址")
                    task.status = DownloadStatus.EXTRACTING
                    task.error = None
                    await self._emit("task_update", task, on_progress)
                    task.video_info = await self.video_resolver(task.source_input)

                if task_id in self._cancelled_ids:
                    raise DownloadCancelledError("任务已取消")

                # Step 2: Download video with retry + fallback URL rotation
                await self._download_with_retries(task, on_progress=on_progress)

                # Step 3: Optional cover & metadata artifacts
                if task.file_path and task.video_info:
                    final_path = Path(task.file_path)
                    if task.download_cover and task.video_info.cover_url:
                        cover_path = await self._download_cover(task.video_info.cover_url, final_path)
                        if cover_path is not None:
                            task.cover_path = str(cover_path)
                    if task.save_metadata:
                        meta_path = final_path.with_suffix(".json")
                        meta_path.write_text(
                            task.video_info.model_dump_json(indent=2),
                            encoding="utf-8",
                        )
                        task.metadata_path = str(meta_path)

                task.status = DownloadStatus.COMPLETED
                task.progress = 100.0
                task.eta_seconds = 0.0
                task.error = None
                task.completed_at = datetime.now(UTC)
                await self._emit("task_completed", task, on_progress)
        except (asyncio.CancelledError, DownloadCancelledError):
            task.status = DownloadStatus.CANCELLED
            task.speed_bps = 0.0
            task.eta_seconds = None
            task.error = "用户已取消下载"
            await self._emit("task_cancelled", task, on_progress)
        except Exception as exc:
            task.status = DownloadStatus.FAILED
            task.speed_bps = 0.0
            task.eta_seconds = None
            task.error = str(exc)
            await self._emit("task_failed", task, on_progress)
        finally:
            self._running_handles.pop(task_id, None)
            await self._persist_tasks()

        return task

    async def _download_with_retries(
        self,
        task: DownloadTask,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        assert task.video_info is not None
        urls = task.video_info.all_video_urls
        if not urls:
            raise DownloadError("视频对象中不包含有效的下载地址")

        total_attempts = task.max_retries + 1
        last_error: Exception | None = None

        for attempt in range(1, total_attempts + 1):
            if task.task_id in self._cancelled_ids:
                raise DownloadCancelledError("任务已取消")

            task.attempt = attempt
            task.status = DownloadStatus.DOWNLOADING
            task.error = None
            task.downloaded_bytes = 0
            task.progress = 0.0
            task.speed_bps = 0.0
            task.eta_seconds = None
            await self._emit("task_update", task, on_progress)

            target_url = urls[(attempt - 1) % len(urls)]
            dest_path = build_unique_filepath(self.settings.download_dir, task.video_info, ".mp4")
            part_path = Path(f"{dest_path}.part")

            try:
                await self._stream_to_file(
                    task=task,
                    url=target_url,
                    part_path=part_path,
                    on_progress=on_progress,
                )
                os.replace(part_path, dest_path)
                task.filename = dest_path.name
                task.file_path = str(dest_path.resolve())
                return
            except (asyncio.CancelledError, DownloadCancelledError):
                self._safe_unlink(part_path)
                raise
            except Exception as exc:
                self._safe_unlink(part_path)
                last_error = exc
                logger.warning(
                    "Download attempt %d/%d failed for task %s (%s): %s",
                    attempt,
                    total_attempts,
                    task.task_id,
                    target_url,
                    exc,
                )
                if attempt < total_attempts:
                    task.status = DownloadStatus.RETRYING
                    task.error = f"第 {attempt} 次下载失败，准备重试: {exc}"
                    task.speed_bps = 0.0
                    task.eta_seconds = None
                    await self._emit("task_retrying", task, on_progress)
                    delay = self.settings.retry_backoff * (2 ** (attempt - 1))
                    if delay > 0:
                        await asyncio.sleep(delay)

        raise DownloadError(f"下载失败（已重试 {task.max_retries} 次）: {last_error}")

    async def _stream_to_file(
        self,
        *,
        task: DownloadTask,
        url: str,
        part_path: Path,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        headers = {
            "User-Agent": self.settings.user_agent or DEFAULT_USER_AGENT,
            "Referer": "https://www.douyin.com/",
            "Accept": "*/*",
        }

        async def _do_stream(client: httpx.AsyncClient) -> None:
            async with client.stream("GET", url, headers=headers, follow_redirects=True) as response:
                if response.status_code >= 400:
                    raise DownloadError(f"HTTP {response.status_code} 请求失败")

                content_length = response.headers.get("content-length")
                total_bytes = int(content_length) if content_length and content_length.isdigit() else None
                task.total_bytes = total_bytes

                start_time = time.monotonic()
                last_emit = start_time
                downloaded = 0

                async with aiofiles.open(part_path, "wb") as fp:
                    async for chunk in response.aiter_bytes(chunk_size=self.settings.chunk_size):
                        if task.task_id in self._cancelled_ids:
                            raise DownloadCancelledError("任务已取消")
                        if not chunk:
                            continue
                        await fp.write(chunk)
                        downloaded += len(chunk)
                        task.downloaded_bytes = downloaded

                        now = time.monotonic()
                        elapsed = max(now - start_time, 1e-6)
                        speed = downloaded / elapsed
                        task.speed_bps = speed
                        if total_bytes and total_bytes > 0:
                            task.progress = min(99.9, round((downloaded / total_bytes) * 100.0, 2))
                            remaining = max(0, total_bytes - downloaded)
                            task.eta_seconds = round(remaining / speed, 1) if speed > 0 else None

                        if now - last_emit >= 0.12:
                            last_emit = now
                            await self._emit("task_progress", task, on_progress)

                if downloaded == 0:
                    raise DownloadError("下载到的视频内容为空 (0 bytes)")

                task.downloaded_bytes = downloaded
                if task.total_bytes is None:
                    task.total_bytes = downloaded
                task.progress = 100.0
                await self._emit("task_progress", task, on_progress)

        if self._external_client is not None:
            await _do_stream(self._external_client)
        else:
            client_kwargs: dict[str, Any] = {
                "timeout": httpx.Timeout(self.settings.download_timeout, connect=15.0),
            }
            if self.settings.proxy:
                client_kwargs["proxy"] = self.settings.proxy
            async with httpx.AsyncClient(**client_kwargs) as client:
                await _do_stream(client)

    async def _download_cover(self, cover_url: str, video_path: Path) -> Path | None:
        cover_path = video_path.with_suffix(".jpg")
        headers = {
            "User-Agent": self.settings.user_agent or DEFAULT_USER_AGENT,
            "Referer": "https://www.douyin.com/",
        }
        try:
            if self._external_client is not None:
                resp = await self._external_client.get(cover_url, headers=headers, follow_redirects=True)
            else:
                client_kwargs: dict[str, Any] = {"timeout": 20.0}
                if self.settings.proxy:
                    client_kwargs["proxy"] = self.settings.proxy
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.get(cover_url, headers=headers, follow_redirects=True)
            if resp.status_code < 400 and resp.content:
                async with aiofiles.open(cover_path, "wb") as fp:
                    await fp.write(resp.content)
                return cover_path
        except Exception as exc:
            logger.warning("Cover download skipped for %s: %s", cover_url, exc)
        return None

    # --- Task control ---

    async def retry_task(
        self,
        task_id: str,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> DownloadTask:
        """Reset and re-enqueue a failed or cancelled task."""
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"任务不存在: {task_id}")
        if task_id in self._running_handles and not self._running_handles[task_id].done():
            return task

        self._cancelled_ids.discard(task_id)
        task.status = DownloadStatus.PENDING
        task.error = None
        task.progress = 0.0
        task.downloaded_bytes = 0
        task.speed_bps = 0.0
        task.eta_seconds = None
        task.attempt = 0
        task.completed_at = None

        handle = asyncio.create_task(self.run_task(task_id, on_progress=on_progress))
        self._running_handles[task_id] = handle
        await self._emit("task_update", task, on_progress)
        return task

    async def cancel_task(self, task_id: str) -> DownloadTask:
        """Cancel a running or pending download task."""
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError(f"任务不存在: {task_id}")
        self._cancelled_ids.add(task_id)
        handle = self._running_handles.get(task_id)
        if handle is not None and not handle.done():
            handle.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await handle
        elif task.status in {DownloadStatus.PENDING, DownloadStatus.EXTRACTING, DownloadStatus.RETRYING}:
            task.status = DownloadStatus.CANCELLED
            task.error = "用户已取消下载"
            await self._emit("task_cancelled", task)
            await self._persist_tasks()
        return task

    async def delete_task(self, task_id: str, *, delete_file: bool = False) -> bool:
        """Remove a task from history (cancelling first if active) and optionally delete files."""
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if task_id in self._running_handles:
            await self.cancel_task(task_id)
        self._tasks.pop(task_id, None)
        if delete_file:
            for path_str in (task.file_path, task.cover_path, task.metadata_path):
                if path_str:
                    self._safe_unlink(Path(path_str))
        await self._persist_tasks()
        return True

    async def close(self) -> None:
        """Cancel any active tasks gracefully on shutdown."""
        active_ids = list(self._running_handles.keys())
        for task_id in active_ids:
            await self.cancel_task(task_id)

    @staticmethod
    def _safe_unlink(path: Path) -> None:
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
