FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DOUYIN_DOWNLOAD_DIR=/app/downloads \
    DOUYIN_HOST=0.0.0.0 \
    DOUYIN_PORT=8000 \
    DOUYIN_HEADLESS=true

WORKDIR /app

# Install curl for healthcheck and libatomic1 required by Playwright's bundled Node driver
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --upgrade pip \
    && pip install . \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /app/downloads

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["douyin-extract", "serve", "--host", "0.0.0.0", "--port", "8000"]
