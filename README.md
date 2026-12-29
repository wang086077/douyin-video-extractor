# 抖音视频提取与下载工具 (douyin-video-extractor)

[简体中文](README.md) | [English](README.en.md) | [中文使用教程](docs/tutorial.zh-CN.md) | [English Tutorial](docs/tutorial.en.md)

基于 **Python + FastAPI + Playwright** 构建的轻量级抖音视频解析与批量下载工具，提供 **中文 Web 管理界面**、**CLI 命令行工具**、**FastAPI REST 接口** 以及 **Docker / Windows 一键运行** 支持。

---

## 功能特性

| 模块 | 实现内容 |
|---|---|
| **核心解析** | 自动识别抖音 App 分享文案、`v.douyin.com` 短链接、`/video/`、`/note/`、`iesdouyin.com/share/`、`modal_id` 链接及纯视频 ID，支持多行批量去重与短链重定向解析 |
| **视频提取** | 基于 Playwright 无头浏览器，融合网络响应拦截、SSR (`RENDER_DATA` / `_ROUTER_DATA`) 解析与 DOM 回退，提取高清无水印视频地址、备用源、标题、作者信息、封面图与互动数据 |
| **下载引擎** | 异步并发批量下载、原子临时文件写入、实时进度/网速/剩余时间推送、指数退避失败重试与备用 CDN 轮换、可选下载封面与元数据 JSON |
| **Web 界面** | 简洁中文界面，支持实时链接识别、内嵌视频预览、SSE 实时进度监控、下载队列筛选、失败重试、本地视频在线播放与参数配置 |
| **命令行 (CLI)** | `douyin-extract` 命令行工具，支持 `parse` / `extract` / `download` / `serve` 子命令、文件批量导入、Rich 实时进度条与 JSON 输出 |
| **REST API** | FastAPI 接口与 OpenAPI (`/docs`) 文档、SSE 实时事件流、安全媒体代理预览与本地文件下载 |
| **部署方式** | 提供 `Dockerfile`、`docker-compose.yml` 与 Windows 一键启动脚本 (`scripts/start_windows.bat` / `.ps1`) |
| **测试与 CI** | 完整的单元测试与集成测试套件，配合 GitHub Actions（Ruff 代码检查 + Linux/Windows 测试 + Docker 构建检查） |

---

## 快速开始

### 1. 本地安装（Linux / macOS / Windows）

要求 **Python >= 3.11**。

```bash
git clone https://github.com/wang086077/douyin-video-extractor.git
cd douyin-video-extractor

# 创建并激活虚拟环境（推荐）
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

# 安装项目及依赖
pip install -e .

# 安装 Playwright Chromium 浏览器内核
playwright install chromium
```

### 2. 启动中文 Web 界面与 API 服务

```bash
douyin-extract serve --host 127.0.0.1 --port 8000
```

打开浏览器访问：
- Web 管理界面：`http://127.0.0.1:8000`
- Swagger API 文档：`http://127.0.0.1:8000/docs`

### 3. Windows 一键本地运行

无需手动配置命令行，直接双击或运行：
- 批处理脚本：[`scripts/start_windows.bat`](scripts/start_windows.bat)
- PowerShell 脚本：`powershell -ExecutionPolicy Bypass -File scripts/start_windows.ps1`

脚本会自动创建 `.venv`、安装依赖与 Chromium，并自动启动 Web 界面。

### 4. Docker 部署

```bash
cp .env.example .env
docker compose up -d --build
```

服务默认监听 `http://localhost:8000`，下载的视频会持久化保存到宿主机 `./downloads` 目录。

---

## CLI 命令行示例

```bash
# 1. 识别分享文案中的抖音链接（--resolve 可解析短链真实视频 ID）
douyin-extract parse "4.82 复制打开抖音，看看【作者的作品】https://v.douyin.com/iRNBho6u/" --resolve

# 2. 提取视频元数据（支持 --json 输出给脚本集成）
douyin-extract extract "https://www.douyin.com/video/7321456789012345678" --json

# 3. 批量下载并同时保存封面与元数据
douyin-extract download -f urls.txt -o ./downloads -c 3 -r 3 --cover --metadata

# 4. 启动 Web 服务
douyin-extract serve --port 8000 --output ./downloads
```

---

## FastAPI 接口概览

| 方法与路径 | 说明 |
|---|---|
| `GET /health` | 服务健康检查 |
| `POST /api/v1/parse` | 解析分享文案/短链/视频链接 |
| `POST /api/v1/extract` | 提取单个视频地址、标题、作者与封面 |
| `POST /api/v1/extract/batch` | 批量提取多个视频信息 |
| `POST /api/v1/downloads` | 创建单个或批量下载任务 |
| `GET /api/v1/downloads` | 查询全部下载任务 |
| `GET /api/v1/downloads/events` | SSE 实时推送下载进度与状态 |
| `POST /api/v1/downloads/{task_id}/retry` | 重试失败或取消的下载任务 |
| `POST /api/v1/downloads/{task_id}/cancel` | 取消进行中的下载任务 |
| `DELETE /api/v1/downloads/{task_id}` | 删除任务记录（可选 `?delete_file=true`） |
| `GET /api/v1/downloads/{task_id}/file` | 下载或在线预览本地视频文件 |
| `GET /api/v1/proxy/media?url=...` | 抖音官方 CDN 媒体安全代理（防防盗链 403） |
| `GET / PATCH /api/v1/settings` | 查看或热更新下载目录、并发数与重试策略 |

---

## 项目结构

```text
douyin-video-extractor/
├── src/douyin_extractor/
│   ├── parser.py        # 分享文案、短链、视频链接识别与重定向解析
│   ├── extractor.py     # Playwright 视频元数据与流地址提取引擎
│   ├── downloader.py    # 异步批量下载引擎（并发、进度推送、指数退避重试）
│   ├── service.py       # 应用服务门面层
│   ├── cli.py           # Rich 命令行工具
│   ├── api/             # FastAPI 应用与路由
│   └── web/static/      # 中文 Web 界面 (HTML / CSS / JS)
├── tests/
│   ├── unit/            # 单元测试
│   └── integration/     # FastAPI 与端到端下载集成测试
├── scripts/             # Windows 本地运行脚本
├── docs/                # 中英文详细使用教程
├── Dockerfile
├── docker-compose.yml
└── .github/workflows/ci.yml
```

---

## 开发与测试

```bash
pip install -e ".[dev]"
ruff check src tests
pytest -v
```

---

## 免责声明

本项目仅供个人技术学习与合法授权的内容备份使用。请严格遵守平台服务条款与相关法律法规，尊重原创作者版权，切勿用于任何未经授权的商业用途或大规模爬取。
