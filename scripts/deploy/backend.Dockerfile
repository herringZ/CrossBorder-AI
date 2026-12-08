# syntax=docker/dockerfile:1.7
# =============================================================================
# CrossBorder AI 后端镜像（多阶段 / 固定基础镜像 / 非 root）
# -----------------------------------------------------------------------------
# - 构建上下文 = ./backend（见 docker-compose.yml 的 backend.build.context）
# - 多阶段：builder 安装依赖到独立 venv，runtime 仅复制 venv + 源码（更小攻击面）
# - 固定基础镜像：python:3.12-slim（生产建议进一步按 digest 固定，见 docs/P2.11_DOCKER_DEPLOYMENT.md）
# - 非 root：以 app(uid=10001) 运行
# - 同一镜像供 backend / worker / beat / migrate 复用，仅 command 不同
# =============================================================================

# ---------- 阶段 1：构建依赖（可编译 C 扩展） ----------
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /build
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt

# ---------- 阶段 2：运行时 ----------
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PATH=/opt/venv/bin:$PATH \
    PIP_NO_CACHE_DIR=1
WORKDIR /app

# 非 root 用户
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app . .

USER app
EXPOSE 8000

# 容器存活探针：仅依赖进程内 /health/live（不探 DB/Redis，避免依赖抖动误杀容器）
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
