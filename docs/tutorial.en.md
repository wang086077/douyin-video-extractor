# English Usage Guide

This guide walks through installation, Web UI workflows, CLI commands, Docker deployment, and API usage for **Douyin Video Extractor**.

---

## 1. Installation

### Prerequisites
- Python 3.11+
- (Optional) Docker & Docker Compose

### Linux / macOS

```bash
git clone https://github.com/wang086077/douyin-video-extractor.git
cd douyin-video-extractor
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium
```

### Windows Local Setup

Run `scripts\start_windows.bat` (double-click in File Explorer) or launch via PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1 -Port 8000 -OutputDir ".\downloads"
```

For CLI commands on Windows:

```cmd
scripts\cli_windows.bat download "https://v.douyin.com/iRNBho6u/" -o .\downloads
```

---

## 2. Web UI Walkthrough

Start the server (`douyin-extract serve`) and visit `http://127.0.0.1:8000`:

1. **Paste Links or Share Text**: Paste single or multi-line Douyin share messages, short URLs (`v.douyin.com/...`), or direct video URLs. The badge in the top right shows how many valid links are detected in real time.
2. **Preview Videos**: Click **解析预览** to fetch metadata and stream URLs. Click the play button on any card to preview the video inline via the built-in media proxy.
3. **Batch Download**: Enqueue individual cards, click **全部加入下载**, or use **直接批量下载** directly from the text box. Enable cover image or metadata JSON checkboxes as needed.
4. **Manage Downloads**: Monitor live SSE progress bars, transfer speed, ETA, and retry attempts. Filter by status, play completed local MP4 files in the modal player, retry failed jobs, or adjust concurrency/retries via **下载设置**.

---

## 3. CLI Reference

```bash
# Parse links from share copy
douyin-extract parse "4.82 复制打开抖音 https://v.douyin.com/iRNBho6u/" --resolve

# Extract video metadata as JSON
douyin-extract extract "https://www.douyin.com/video/7321456789012345678" --json

# Batch download from a file with 4 concurrent workers and 3 retries
douyin-extract download -f urls.txt -o ./downloads -c 4 -r 3 --cover --metadata

# Start FastAPI + Web UI
douyin-extract serve --host 0.0.0.0 --port 8000
```

Common flags:
- `-o, --output`: Target download directory (default `./downloads`)
- `-c, --concurrency`: Maximum concurrent downloads (default `3`)
- `-r, --retries`: Maximum retry attempts per task (default `3`)
- `--cover`: Save cover image alongside video (`.jpg`)
- `--metadata`: Save extracted metadata alongside video (`.json`)
- `--cookie`: Douyin web session Cookie header string
- `--proxy`: Optional HTTP or SOCKS5 proxy URL
- `--no-headless`: Run Chromium with visible window for debugging

---

## 4. Docker Deployment

```bash
cp .env.example .env
docker compose up -d --build
docker compose logs -f
```

---

## 5. REST API Examples

### Parse Links

```bash
curl -X POST http://127.0.0.1:8000/api/v1/parse \
  -H "Content-Type: application/json" \
  -d '{"text": "https://www.douyin.com/video/7321456789012345678", "resolve_short_urls": false}'
```

### Enqueue Downloads

```bash
curl -X POST http://127.0.0.1:8000/api/v1/downloads \
  -H "Content-Type: application/json" \
  -d '{"text": "https://www.douyin.com/video/7321456789012345678", "download_cover": true}'
```

### Subscribe to Live SSE Progress

```bash
curl -N http://127.0.0.1:8000/api/v1/downloads/events
```

---

## 6. Troubleshooting

- **Missing Chromium binary**: Run `playwright install chromium` (or `playwright install --with-deps chromium` on Linux).
- **Verification / anti-bot page**: Supply a valid browser Cookie via `DOUYIN_COOKIE` in `.env` or `--cookie` in the CLI, and keep concurrency modest.
- **403 when opening direct CDN URLs**: Douyin CDN endpoints require a `Referer: https://www.douyin.com/` header; always use the Web UI proxy (`/api/v1/proxy/media`) or download through the tool.
