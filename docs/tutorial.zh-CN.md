# 中文使用教程

本文档介绍如何在本地（Windows / macOS / Linux）或 Docker 环境中部署和使用 **Douyin Video Extractor**。

---

## 1. 环境准备

- Python 3.11 或 3.12
- 能够正常访问互联网的网络环境
- （可选）Docker 与 Docker Compose

### Linux / macOS 安装

```bash
git clone https://github.com/wang086077/douyin-video-extractor.git
cd douyin-video-extractor
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
playwright install chromium
```

### Windows 本地运行

方式一：直接双击项目中的 `scripts\start_windows.bat`。首次运行时会自动创建 `.venv` 虚拟环境、安装 Python 依赖与 Playwright Chromium，并打开默认浏览器访问 `http://127.0.0.1:8000`。

方式二：使用 PowerShell 自定义端口或下载目录：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows.ps1 -Port 8080 -OutputDir "D:\DouyinVideos"
```

在 Windows 上快速使用命令行子命令，可调用：

```cmd
scripts\cli_windows.bat download "https://v.douyin.com/iRNBho6u/" -o D:\DouyinVideos
```

---

## 2. Web 界面操作指南

启动服务后访问 `http://127.0.0.1:8000`：

1. **粘贴链接或分享文案**：将抖音 App 复制的整段分享口令、短链接或网页链接粘贴至顶部输入框，支持一次粘贴多行批量处理。输入框右上角会实时提示已识别到的有效链接数量。
2. **解析预览**：点击 **「解析预览」**，系统将调用 Playwright 提取视频标题、作者、封面、分辨率、互动数据与高清视频地址。点击卡片封面上的播放按钮即可直接在网页内预览视频。
3. **批量下载**：
   - 可在预览卡片中点击 **「加入下载」** 或 **「全部加入下载」**；
   - 也可以在输入框直接点击 **「直接批量下载」**，跳过手动预览一步到位。
   - 勾选 **「同时保存封面图」** 或 **「保存元数据 JSON」** 可连同 `.jpg` 封面与 `.json` 详情一起落盘。
4. **下载任务管理**：
   - 页面通过 SSE 与后端保持实时同步，展示每个任务的进度条、实时网速、剩余时间与重试次数；
   - 下载完成后可直接点击 **「播放」** 在弹窗内观看本地视频，或点击 **「保存文件」** 另存到浏览器下载目录；
   - 若因网络波动导致失败，点击 **「重试」** 即可一键重新下载。
5. **动态调整设置**：点击右上角 **「下载设置」** 可实时修改保存目录、最大并发数、最大重试次数及退避延迟。

---

## 3. CLI 命令行指南

### 3.1 解析链接 (`parse`)

```bash
douyin-extract parse "4.82 复制打开抖音，看看【作者的作品】测试标题 https://v.douyin.com/iRNBho6u/" --resolve
```

### 3.2 提取视频信息 (`extract`)

```bash
douyin-extract extract "https://www.douyin.com/video/7321456789012345678"
# 输出结构化 JSON 便于配合 jq 或自动化脚本
douyin-extract extract "https://www.douyin.com/video/7321456789012345678" --json
```

### 3.3 批量下载 (`download`)

准备一个 `urls.txt` 文件，每行放一条分享文案或视频链接：

```text
4.82 复制打开抖音，看看【创作者A】视频1 https://v.douyin.com/xxxx1/
https://www.douyin.com/video/7321456789012345678
```

执行批量下载：

```bash
douyin-extract download -f urls.txt -o ./my_videos -c 4 -r 3 --cover --metadata
```

常用参数说明：
- `-o, --output`：保存目录（默认 `./downloads`）
- `-c, --concurrency`：并发下载数（默认 `3`）
- `-r, --retries`：失败重试次数（默认 `3`）
- `--cover`：同时下载封面图 `.jpg`
- `--metadata`：同时保存元数据 `.json`
- `--cookie`：传入抖音网页 Cookie，提升稳定性
- `--proxy`：设置 HTTP/SOCKS5 代理（如 `http://127.0.0.1:7890`）
- `--no-headless`：以可见窗口启动 Chromium，便于排查页面状态

---

## 4. Docker 部署指南

```bash
# 1. 复制环境变量模板
cp .env.example .env

# 2. 按需编辑 .env 中的端口、并发数或 Cookie
# 3. 构建并启动容器
docker compose up -d --build

# 4. 查看运行日志
docker compose logs -f
```

---

## 5. API 调用示例

### 解析文案

```bash
curl -X POST http://127.0.0.1:8000/api/v1/parse \
  -H "Content-Type: application/json" \
  -d '{"text": "复制打开抖音 https://www.douyin.com/video/7321456789012345678", "resolve_short_urls": false}'
```

### 创建批量下载任务

```bash
curl -X POST http://127.0.0.1:8000/api/v1/downloads \
  -H "Content-Type: application/json" \
  -d '{
    "text": "https://www.douyin.com/video/7321456789012345678",
    "download_cover": true,
    "save_metadata": true
  }'
```

### 监听 SSE 实时进度

```bash
curl -N http://127.0.0.1:8000/api/v1/downloads/events
```

---

## 6. 常见问题排查

1. **提示 Chromium 未安装**：请执行 `playwright install chromium`（Linux 服务器可运行 `playwright install --with-deps chromium`）。
2. **触发安全验证或无法提取视频**：抖音对频繁无 Cookie 的匿名请求可能触发验证。可在 `.env` 中配置 `DOUYIN_COOKIE` 或在命令行通过 `--cookie` 传入浏览器已登录的 Cookie，并适当降低并发数。
3. **Web 预览视频时提示跨域或 403**：请通过本项目内置的 `/api/v1/proxy/media` 代理预览（Web 界面已默认启用），不要直接在浏览器新标签页打开防盗链地址。
