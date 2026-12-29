"""FastAPI application factory for Douyin Video Extractor."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from douyin_extractor.api.routes import router
from douyin_extractor.config import Settings
from douyin_extractor.service import DouyinService

STATIC_DIR = Path(__file__).resolve().parent.parent / "web" / "static"


def create_app(
    *,
    settings: Settings | None = None,
    service: DouyinService | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application with Web UI and REST API."""
    resolved_settings = settings or Settings()
    app_service = service or DouyinService(settings=resolved_settings)
    owns_service = service is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.service = app_service
        try:
            yield
        finally:
            if owns_service:
                await app_service.close()

    app = FastAPI(
        title="抖音视频提取与下载工具 API",
        description="基于 Python + FastAPI + Playwright 的抖音分享文案解析、视频元数据提取与批量下载服务。",
        version="0.2.0",
        lifespan=lifespan,
    )
    # Also attach immediately so non-lifespan test clients still have access
    app.state.service = app_service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(router)

    @app.get("/health", tags=["system"], summary="健康检查")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": app.version}

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_web_ui() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    return app
