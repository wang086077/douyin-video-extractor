"""Command-line interface for Douyin Video Extractor."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Table

from douyin_extractor.config import Settings
from douyin_extractor.models import DownloadStatus, DownloadTask
from douyin_extractor.service import DouyinService

VERSION = "0.2.0"


def _collect_inputs(raw_inputs: Sequence[str], input_file: Path | None) -> str:
    parts = [item for item in raw_inputs if item and item.strip()]
    if input_file is not None:
        if not input_file.is_file():
            raise FileNotFoundError(f"输入文件不存在: {input_file}")
        parts.append(input_file.read_text(encoding="utf-8"))
    return "\n".join(parts)


def _build_settings_from_args(args: argparse.Namespace) -> Settings:
    settings = Settings()
    if getattr(args, "output", None):
        settings.download_dir = Path(args.output)
    if getattr(args, "concurrency", None) is not None:
        settings.max_concurrency = args.concurrency
    if getattr(args, "retries", None) is not None:
        settings.max_retries = args.retries
    if getattr(args, "backoff", None) is not None:
        settings.retry_backoff = args.backoff
    if getattr(args, "proxy", None):
        settings.proxy = args.proxy
    if getattr(args, "cookie", None):
        settings.cookie = args.cookie
    if getattr(args, "no_headless", False):
        settings.headless = False
    if getattr(args, "host", None):
        settings.host = args.host
    if getattr(args, "port", None) is not None:
        settings.port = args.port
    # CLI one-off runs should not overwrite server task state unless serving
    if getattr(args, "command", None) != "serve":
        settings.persist_tasks = False
    return settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="douyin-extract",
        description="抖音视频解析、提取与批量下载命令行工具 (Python + FastAPI + Playwright)",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {VERSION}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # parse
    p_parse = subparsers.add_parser("parse", help="识别分享文案、短链接和视频链接")
    p_parse.add_argument("inputs", nargs="*", help="分享文案、短链接或视频 URL")
    p_parse.add_argument("-f", "--file", type=Path, help="包含多条链接的文本文件")
    p_parse.add_argument("--resolve", action="store_true", help="跟随短链接重定向解析出视频 ID")
    p_parse.add_argument("--proxy", help="HTTP/SOCKS5 代理地址")
    p_parse.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出")

    # extract
    p_extract = subparsers.add_parser("extract", help="提取视频地址、标题、作者与封面信息")
    p_extract.add_argument("inputs", nargs="*", help="分享文案、短链接或视频 URL")
    p_extract.add_argument("-f", "--file", type=Path, help="包含多条链接的文本文件")
    p_extract.add_argument("--cookie", help="抖音 Cookie 字符串")
    p_extract.add_argument("--proxy", help="HTTP/SOCKS5 代理地址")
    p_extract.add_argument("--no-headless", action="store_true", help="显示 Chromium 浏览器窗口")
    p_extract.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出")

    # download
    p_dl = subparsers.add_parser("download", help="批量下载抖音视频（带进度条与失败重试）")
    p_dl.add_argument("inputs", nargs="*", help="分享文案、短链接或视频 URL")
    p_dl.add_argument("-f", "--file", type=Path, help="包含多条链接的文本文件")
    p_dl.add_argument("-o", "--output", type=Path, help="视频保存目录（默认 ./downloads）")
    p_dl.add_argument("-c", "--concurrency", type=int, help="最大并发下载数（默认 3）")
    p_dl.add_argument("-r", "--retries", type=int, help="失败最大重试次数（默认 3）")
    p_dl.add_argument("--backoff", type=float, help="重试退避基准秒数（默认 1.5）")
    p_dl.add_argument("--cover", action="store_true", help="同时下载视频封面图 (.jpg)")
    p_dl.add_argument("--metadata", action="store_true", help="同时保存视频元数据 (.json)")
    p_dl.add_argument("--cookie", help="抖音 Cookie 字符串")
    p_dl.add_argument("--proxy", help="HTTP/SOCKS5 代理地址")
    p_dl.add_argument("--no-headless", action="store_true", help="显示 Chromium 浏览器窗口")
    p_dl.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出结果")

    # serve
    p_serve = subparsers.add_parser("serve", help="启动 FastAPI 接口与中文 Web 管理界面")
    p_serve.add_argument("--host", default=None, help="监听地址（默认 0.0.0.0）")
    p_serve.add_argument("--port", type=int, default=None, help="监听端口（默认 8000）")
    p_serve.add_argument("-o", "--output", type=Path, help="默认视频保存目录")
    p_serve.add_argument("-c", "--concurrency", type=int, help="最大并发下载数")
    p_serve.add_argument("-r", "--retries", type=int, help="失败最大重试次数")
    p_serve.add_argument("--cookie", help="抖音 Cookie 字符串")
    p_serve.add_argument("--proxy", help="HTTP/SOCKS5 代理地址")
    p_serve.add_argument("--no-headless", action="store_true", help="显示 Chromium 浏览器窗口")

    return parser


async def _cmd_parse(
    args: argparse.Namespace,
    service: DouyinService,
    console: Console,
) -> int:
    combined = _collect_inputs(args.inputs, args.file)
    links = await service.parse(combined, resolve_short_urls=args.resolve)

    if args.as_json:
        print(json.dumps([item.model_dump(mode="json") for item in links], ensure_ascii=False, indent=2))
        return 0 if links else 1

    if not links:
        console.print("[red]未识别到有效的抖音链接。[/red]")
        return 1

    table = Table(title=f"已识别 {len(links)} 条抖音链接")
    table.add_column("#", style="dim", width=4)
    table.add_column("类型", style="cyan")
    table.add_column("视频 ID", style="green")
    table.add_column("标准化地址")
    for idx, link in enumerate(links, start=1):
        table.add_row(str(idx), link.link_type.value, link.video_id or "-", link.normalized_url)
    console.print(table)
    return 0


async def _cmd_extract(
    args: argparse.Namespace,
    service: DouyinService,
    console: Console,
) -> int:
    combined = _collect_inputs(args.inputs, args.file)
    links = service.parser.parse_many(combined)
    if not links:
        if args.as_json:
            print(json.dumps({"error": "未识别到有效的抖音链接"}, ensure_ascii=False))
        else:
            console.print("[red]未识别到有效的抖音链接。[/red]")
        return 1

    results = await service.extract_batch([link.url for link in links], concurrency=2)

    if args.as_json:
        print(
            json.dumps(
                [item.model_dump(mode="json") for item in results],
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if all(item.success for item in results) else 1

    table = Table(title="抖音视频提取结果")
    table.add_column("状态", width=6)
    table.add_column("视频 ID", style="cyan")
    table.add_column("作者", style="magenta")
    table.add_column("标题")
    table.add_column("视频地址 / 错误信息")

    for item in results:
        if item.success and item.video:
            v = item.video
            table.add_row("[green]成功[/green]", v.video_id, v.author.name, v.title[:40], v.video_url)
        else:
            table.add_row("[red]失败[/red]", "-", "-", item.input[:40], item.error or "提取失败")

    console.print(table)
    return 0 if all(item.success for item in results) else 1


async def _cmd_download(
    args: argparse.Namespace,
    service: DouyinService,
    console: Console,
) -> int:
    combined = _collect_inputs(args.inputs, args.file)
    links = service.parser.parse_many(combined)
    if not links:
        if args.as_json:
            print(json.dumps({"error": "未识别到有效的抖音链接"}, ensure_ascii=False))
        else:
            console.print("[red]未识别到有效的抖音链接。[/red]")
        return 1

    if args.as_json:
        tasks = await service.downloader.download_batch(
            [link.url for link in links],
            download_cover=args.cover,
            save_metadata=args.metadata,
        )
        print(
            json.dumps(
                [task.model_dump(mode="json") for task in tasks],
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if all(t.status == DownloadStatus.COMPLETED for t in tasks) else 1

    progress_map: dict[str, TaskID] = {}
    with Progress(
        SpinnerColumn(),
        TextColumn("[bold]{task.description}"),
        BarColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:

        def _on_progress(task: DownloadTask) -> None:
            label = (
                task.video_info.title[:28]
                if task.video_info and task.video_info.title
                else task.source_input[:28]
            )
            status_suffix = ""
            if task.status == DownloadStatus.EXTRACTING:
                status_suffix = " [cyan](提取中)[/cyan]"
            elif task.status == DownloadStatus.RETRYING:
                status_suffix = f" [yellow](第 {task.attempt} 次重试)[/yellow]"
            elif task.status == DownloadStatus.COMPLETED:
                status_suffix = " [green](完成)[/green]"
            elif task.status == DownloadStatus.FAILED:
                status_suffix = " [red](失败)[/red]"

            bar_id = progress_map.get(task.task_id)
            if bar_id is None:
                bar_id = progress.add_task(
                    f"{label}{status_suffix}",
                    total=task.total_bytes or 100,
                    completed=task.downloaded_bytes if task.total_bytes else int(task.progress),
                )
                progress_map[task.task_id] = bar_id
            else:
                if task.total_bytes:
                    progress.update(
                        bar_id,
                        description=f"{label}{status_suffix}",
                        total=task.total_bytes,
                        completed=task.downloaded_bytes,
                    )
                else:
                    progress.update(
                        bar_id,
                        description=f"{label}{status_suffix}",
                        total=100,
                        completed=task.progress,
                    )

        tasks = await service.downloader.download_batch(
            [link.url for link in links],
            download_cover=args.cover,
            save_metadata=args.metadata,
            on_progress=_on_progress,
        )

    succeeded = [t for t in tasks if t.status == DownloadStatus.COMPLETED]
    failed = [t for t in tasks if t.status != DownloadStatus.COMPLETED]

    console.print(
        f"\n[bold]下载完成:[/bold] 成功 [green]{len(succeeded)}[/green] / 共 {len(tasks)}，"
        f"保存目录: [cyan]{service.settings.download_dir.resolve()}[/cyan]"
    )
    for task in failed:
        console.print(f"  [red]✗[/red] {task.source_input}: {task.error}")

    return 0 if not failed else 1


def _cmd_serve(args: argparse.Namespace, settings: Settings, console: Console) -> int:
    import uvicorn

    from douyin_extractor.api.app import create_app

    app = create_app(settings=settings)
    console.print(
        f"[bold green]Douyin Video Extractor Web 服务已启动:[/bold green] "
        f"http://{settings.host}:{settings.port}"
    )
    uvicorn.run(app, host=settings.host, port=settings.port)
    return 0


async def _run_async(
    args: argparse.Namespace,
    settings: Settings,
    console: Console,
    service: DouyinService | None = None,
) -> int:
    owns_service = service is None
    svc = service or DouyinService(settings=settings)
    try:
        if args.command == "parse":
            return await _cmd_parse(args, svc, console)
        if args.command == "extract":
            return await _cmd_extract(args, svc, console)
        if args.command == "download":
            return await _cmd_download(args, svc, console)
        return 1
    finally:
        if owns_service:
            await svc.close()


def main(
    argv: Sequence[str] | None = None,
    *,
    service: DouyinService | None = None,
) -> int:
    """CLI entry point returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    settings = _build_settings_from_args(args)
    console = Console()

    if args.command == "serve":
        return _cmd_serve(args, settings, console)

    try:
        return asyncio.run(_run_async(args, settings, console, service=service))
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        return 1
    except KeyboardInterrupt:
        console.print("\n[yellow]已中断操作。[/yellow]")
        return 130


if __name__ == "__main__":
    sys.exit(main())
