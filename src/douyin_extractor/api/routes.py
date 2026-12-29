"""REST API, SSE progress stream, and safe media proxy routes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse

from douyin_extractor.config import DEFAULT_USER_AGENT
from douyin_extractor.exceptions import (
    ExtractionBlockedError,
    LinkParseError,
    VideoExtractError,
)
from douyin_extractor.models import (
    BatchExtractRequest,
    BatchExtractResponse,
    CreateDownloadRequest,
    CreateDownloadResponse,
    DownloadTask,
    ExtractRequest,
    ParseRequest,
    ParseResponse,
    SettingsResponse,
    UpdateSettingsRequest,
    VideoInfo,
)
from douyin_extractor.service import DouyinService

router = APIRouter(prefix="/api/v1", tags=["douyin"])

_ALLOWED_MEDIA_HOST_SUFFIXES = (
    "douyin.com",
    "douyinpic.com",
    "douyinvod.com",
    "douyincdn.com",
    "iesdouyin.com",
    "byteimg.com",
    "bytedance.com",
    "ibytedtos.com",
    "snssdk.com",
    "amemv.com",
    "zjcdn.com",
    "pstatp.com",
    "toutiaovod.com",
)


def _get_service(request: Request) -> DouyinService:
    return request.app.state.service


def is_allowed_media_url(url: str) -> bool:
    """Validate that a proxied media URL targets an expected Douyin/ByteDance CDN host."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(
        host == suffix or host.endswith(f".{suffix}")
        for suffix in _ALLOWED_MEDIA_HOST_SUFFIXES
    )


@router.post("/parse", response_model=ParseResponse, summary="识别抖音分享文案、短链接和视频链接")
async def parse_links(payload: ParseRequest, request: Request) -> ParseResponse:
    service = _get_service(request)
    try:
        links = await service.parse(
            payload.text,
            resolve_short_urls=payload.resolve_short_urls,
        )
    except LinkParseError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ParseResponse(count=len(links), links=links)


@router.post("/extract", response_model=VideoInfo, summary="提取单个抖音视频地址、标题、作者与封面")
async def extract_video(payload: ExtractRequest, request: Request) -> VideoInfo:
    service = _get_service(request)
    try:
        return await service.extract(payload.text)
    except LinkParseError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ExtractionBlockedError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except VideoExtractError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.post(
    "/extract/batch",
    response_model=BatchExtractResponse,
    summary="批量提取多个抖音视频信息",
)
async def extract_batch(payload: BatchExtractRequest, request: Request) -> BatchExtractResponse:
    service = _get_service(request)
    inputs: list[str] = []
    if payload.urls:
        inputs.extend(u.strip() for u in payload.urls if u and u.strip())
    if payload.text:
        parsed = service.parser.parse_many(payload.text)
        inputs.extend(link.url for link in parsed)

    if not inputs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="未检测到有效的抖音链接，请输入分享文案或视频 URL",
        )

    # Deduplicate preserving order
    unique_inputs = list(dict.fromkeys(inputs))
    results = await service.extract_batch(unique_inputs, concurrency=2)
    succeeded = sum(1 for item in results if item.success)
    return BatchExtractResponse(
        total=len(results),
        succeeded=succeeded,
        failed=len(results) - succeeded,
        results=results,
    )


@router.post(
    "/downloads",
    response_model=CreateDownloadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="创建单个或批量下载任务",
)
async def create_downloads(
    payload: CreateDownloadRequest,
    request: Request,
) -> CreateDownloadResponse:
    service = _get_service(request)
    raw_inputs: list[str] = []
    if payload.urls:
        raw_inputs.extend(u.strip() for u in payload.urls if u and u.strip())
    if payload.text:
        parsed = service.parser.parse_many(payload.text)
        raw_inputs.extend(link.url for link in parsed)

    unique_raw = list(dict.fromkeys(raw_inputs))
    videos = payload.videos or []

    if not unique_raw and not videos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请提供至少一个有效的抖音链接、分享文案或已解析的视频信息",
        )

    tasks = service.enqueue_downloads(
        raw_inputs=unique_raw,
        videos=videos,
        download_cover=payload.download_cover,
        save_metadata=payload.save_metadata,
    )
    return CreateDownloadResponse(count=len(tasks), tasks=tasks)


@router.get("/downloads", response_model=list[DownloadTask], summary="获取下载任务列表")
async def list_downloads(request: Request) -> list[DownloadTask]:
    service = _get_service(request)
    return service.downloader.list_tasks()


@router.get("/downloads/events", summary="SSE 实时推送下载任务进度与状态")
async def stream_download_events(request: Request) -> StreamingResponse:
    service = _get_service(request)
    queue = service.downloader.subscribe()

    async def event_generator() -> AsyncIterator[str]:
        try:
            snapshot = [t.model_dump(mode="json") for t in service.downloader.list_tasks()]
            yield f"event: snapshot\ndata: {json.dumps({'tasks': snapshot}, ensure_ascii=False)}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=15.0)
                    event_name = message.get("event", "task_update")
                    data = json.dumps(message, ensure_ascii=False)
                    yield f"event: {event_name}\ndata: {data}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            service.downloader.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/downloads/{task_id}", response_model=DownloadTask, summary="获取单个下载任务详情")
async def get_download(task_id: str, request: Request) -> DownloadTask:
    service = _get_service(request)
    task = service.downloader.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return task


@router.post("/downloads/{task_id}/retry", response_model=DownloadTask, summary="重试失败或已取消的任务")
async def retry_download(task_id: str, request: Request) -> DownloadTask:
    service = _get_service(request)
    try:
        return await service.downloader.retry_task(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/downloads/{task_id}/cancel", response_model=DownloadTask, summary="取消进行中的下载任务")
async def cancel_download(task_id: str, request: Request) -> DownloadTask:
    service = _get_service(request)
    try:
        return await service.downloader.cancel_task(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.delete("/downloads/{task_id}", summary="删除下载任务记录（可选同时删除本地文件）")
async def delete_download(
    task_id: str,
    request: Request,
    delete_file: bool = Query(default=False, description="是否同时删除本地已下载文件"),
) -> dict[str, bool]:
    service = _get_service(request)
    deleted = await service.downloader.delete_task(task_id, delete_file=delete_file)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return {"deleted": True}


@router.get("/downloads/{task_id}/file", summary="下载或在线预览本地已保存的视频文件")
async def download_local_file(
    task_id: str,
    request: Request,
    inline: bool = Query(default=False, description="是否以浏览器内嵌预览方式返回"),
) -> FileResponse:
    service = _get_service(request)
    task = service.downloader.get_task(task_id)
    if task is None or not task.file_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="视频文件不存在")
    path = Path(task.file_path)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="本地视频文件已被移除")

    if inline:
        return FileResponse(path=path, media_type="video/mp4")
    return FileResponse(
        path=path,
        media_type="video/mp4",
        filename=task.filename or path.name,
    )


@router.get("/proxy/media", summary="安全媒体代理（用于前端预览抖音封面与视频流）")
async def proxy_media(
    request: Request,
    url: str = Query(..., min_length=10, description="允许的抖音 CDN 媒体地址"),
) -> StreamingResponse:
    if not is_allowed_media_url(url):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅允许代理抖音/字节跳动官方 CDN 域名下的媒体资源",
        )

    service = _get_service(request)
    headers = {
        "User-Agent": service.settings.user_agent or DEFAULT_USER_AGENT,
        "Referer": "https://www.douyin.com/",
    }
    range_header = request.headers.get("range")
    if range_header:
        headers["Range"] = range_header

    client_kwargs: dict = {"timeout": httpx.Timeout(30.0, connect=10.0)}
    if service.settings.proxy:
        client_kwargs["proxy"] = service.settings.proxy

    client = httpx.AsyncClient(**client_kwargs)
    try:
        upstream_req = client.build_request("GET", url, headers=headers)
        upstream_resp = await client.send(upstream_req, stream=True, follow_redirects=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"代理拉取媒体失败: {exc}",
        ) from exc

    if upstream_resp.status_code >= 400:
        status_code = upstream_resp.status_code
        await upstream_resp.aclose()
        await client.aclose()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"上游媒体服务器返回状态码 {status_code}",
        )

    response_headers: dict[str, str] = {"Cache-Control": "public, max-age=300"}
    for key in ("content-length", "content-range", "accept-ranges"):
        if key in upstream_resp.headers:
            response_headers[key] = upstream_resp.headers[key]

    media_type = upstream_resp.headers.get("content-type", "application/octet-stream")

    async def body_iterator() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream_resp.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await upstream_resp.aclose()
            await client.aclose()

    return StreamingResponse(
        body_iterator(),
        status_code=upstream_resp.status_code,
        media_type=media_type,
        headers=response_headers,
    )


@router.get("/settings", response_model=SettingsResponse, summary="获取当前下载与解析设置")
async def get_settings(request: Request) -> SettingsResponse:
    s = _get_service(request).settings
    return SettingsResponse(
        download_dir=str(s.download_dir),
        max_concurrency=s.max_concurrency,
        max_retries=s.max_retries,
        retry_backoff=s.retry_backoff,
        headless=s.headless,
    )


@router.patch("/settings", response_model=SettingsResponse, summary="更新运行时下载配置")
async def update_settings(payload: UpdateSettingsRequest, request: Request) -> SettingsResponse:
    service = _get_service(request)
    service.downloader.update_settings(
        download_dir=payload.download_dir,
        max_concurrency=payload.max_concurrency,
        max_retries=payload.max_retries,
        retry_backoff=payload.retry_backoff,
    )
    s = service.settings
    return SettingsResponse(
        download_dir=str(s.download_dir),
        max_concurrency=s.max_concurrency,
        max_retries=s.max_retries,
        retry_backoff=s.retry_backoff,
        headless=s.headless,
    )
