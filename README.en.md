# Douyin Video Extractor

[简体中文](README.md) | [English](README.en.md) | [中文使用教程](docs/tutorial.zh-CN.md) | [English Tutorial](docs/tutorial.en.md)

A lightweight **Python + FastAPI + Playwright** toolkit for parsing Douyin share copy, extracting video metadata and stream URLs, and downloading videos in batches via a **Chinese Web UI**, **CLI**, or **REST API**.

---

## Features

| Module | Capabilities |
|---|---|
| **Core Parser** | Recognizes Douyin share text, `v.douyin.com` short links, `/video/`, `/note/`, `iesdouyin.com/share/`, `modal_id` URLs, and raw video IDs; supports multi-line batch deduplication and short-URL redirect resolution |
| **Video Extractor** | Powered by Playwright Chromium; combines network API interception, SSR (`RENDER_DATA` / `_ROUTER_DATA`) parsing, and DOM fallback to extract stream URLs, fallback URLs, title, author profile, cover image, and engagement stats |
| **Download Engine** | Async concurrent batch downloads, atomic `.part` file writing, real-time progress/speed/ETA tracking, exponential backoff retries with CDN URL rotation, optional cover and metadata JSON export |
| **Web UI** | Clean Chinese Web interface featuring live link detection, inline video preview via safe media proxy, real-time SSE download manager, retry/cancel controls, local playback modal, and runtime settings |
| **CLI Tool** | `douyin-extract` command with `parse`, `extract`, `download`, and `serve` subcommands, batch URL file support, Rich progress bars, and `--json` output |
| **REST API** | FastAPI endpoints with interactive OpenAPI (`/docs`), SSE live progress stream, safe media proxy, and local file streaming |
| **Deployment** | Ready-to-use `Dockerfile`, `docker-compose.yml`, and Windows one-click launch scripts (`scripts/start_windows.bat` & `.ps1`) |
| **Testing & CI** | Unit and integration test suites running on GitHub Actions (Ruff lint, Linux & Windows pytest matrix, Docker build check) |

---

## Quick Start

### 1. Local Installation (Linux / macOS / Windows)

Requires **Python >= 3.11**.

```bash
git clone https://github.com/wang086077/douyin-video-extractor.git
cd douyin-video-extractor

python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1

pip install -e .
playwright install chromium
```

### 2. Launch Web UI & API Server

```bash
douyin-extract serve --host 127.0.0.1 --port 8000
```

Open in your browser:
- Web UI: `http://127.0.0.1:8000`
- Swagger API Docs: `http://127.0.0.1:8000/docs`

### 3. Windows One-Click Local Run

Double-click [`scripts/start_windows.bat`](scripts/start_windows.bat) or run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1
```

### 4. Docker Deployment

```bash
cp .env.example .env
docker compose up -d --build
```

Downloaded videos are persisted to `./downloads` on the host.

---

## CLI Usage

```bash
# Parse share copy or short links (resolve short link redirects with --resolve)
douyin-extract parse "4.82 复制打开抖音 https://v.douyin.com/iRNBho6u/" --resolve

# Extract metadata (use --json for scripting)
douyin-extract extract "https://www.douyin.com/video/7321456789012345678" --json

# Batch download from a file with cover images and metadata JSON
douyin-extract download -f urls.txt -o ./downloads -c 3 -r 3 --cover --metadata

# Start FastAPI server + Web UI
douyin-extract serve --port 8000 --output ./downloads
```

---

## API Overview

| Endpoint | Description |
|---|---|
| `GET /health` | Health check |
| `POST /api/v1/parse` | Parse Douyin share text / URLs |
| `POST /api/v1/extract` | Extract single video metadata and stream URLs |
| `POST /api/v1/extract/batch` | Batch extract multiple videos |
| `POST /api/v1/downloads` | Enqueue single or batch downloads |
| `GET /api/v1/downloads` | List all download tasks |
| `GET /api/v1/downloads/events` | SSE live progress stream |
| `POST /api/v1/downloads/{task_id}/retry` | Retry a failed or cancelled task |
| `POST /api/v1/downloads/{task_id}/cancel` | Cancel an active download |
| `DELETE /api/v1/downloads/{task_id}` | Remove task (optional `?delete_file=true`) |
| `GET /api/v1/downloads/{task_id}/file` | Stream or download completed local MP4 |
| `GET /api/v1/proxy/media?url=...` | Safe media proxy for official Douyin CDNs |
| `GET / PATCH /api/v1/settings` | Inspect or update download settings at runtime |

---

## Development & Testing

```bash
pip install -e ".[dev]"
ruff check src tests
pytest -v
```

---

## Disclaimer

This project is intended strictly for personal learning and authorized content archival. Please respect content creators' copyrights and comply with platform terms of service and local laws.
