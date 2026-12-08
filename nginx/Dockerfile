# CrossBorder AI 边缘 nginx 镜像（非 root，nginx-unprivileged 监听 8080）
# 反向代理：/api、/health、/docs 等 -> backend:8000；/ -> frontend:8080（SPA）
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY conf.d/default.conf /etc/nginx/conf.d/default.conf
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null 2>&1 || exit 1
