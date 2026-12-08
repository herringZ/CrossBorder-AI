# CrossBorder AI 边缘 nginx 镜像（非 root，nginx-unprivileged 监听 8080）
# 反向代理：/api、/health、/docs 等 -> backend:8000；/ -> frontend:8080（SPA）
# P2.12：内置生产 TLS 模板（nginx/templates/https.conf.template），供运维 envsubst 后
# 覆盖 /etc/nginx/conf.d/default.conf 实现 HTTPS 终止（真实证书由运维挂载）。
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY conf.d/default.conf /etc/nginx/conf.d/default.conf
# 生产 HTTPS 模板随镜像分发（不自动加载；由部署流程 envsubst 后启用）
COPY templates /opt/nginx-templates
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null 2>&1 || exit 1
