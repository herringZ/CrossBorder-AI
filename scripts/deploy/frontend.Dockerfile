# CrossBorder AI 前端镜像（React + Vite 多阶段构建 / 非 root）
# 构建上下文 = ./frontend（见 docker-compose.yml 的 frontend.build.context）
# 说明：本 Dockerfile 由 Infra 维护，COPY 源路径均相对 frontend/ 解析。
#
# 阶段 1：Node 构建 SPA 静态产物到 /app/dist（固定 node:20-alpine）
FROM node:20-alpine AS build
WORKDIR /app

# 先仅复制依赖清单以利用层缓存
COPY package.json package-lock.json ./
RUN npm ci

# 复制前端源码并构建（tsc --noEmit && vite build）
COPY . .
ARG VITE_API_BASE_URL=/api
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

# 阶段 2：nginx-unprivileged 提供静态站点（非 root，监听 8080；SPA history fallback）
FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime
COPY --from=build /app/dist /usr/share/nginx/html
# SPA fallback + 自带 /healthz（供容器 healthcheck 使用，不依赖上游）
RUN printf '%s\n' \
    'server {' \
    '    listen 8080;' \
    '    server_name _;' \
    '    root /usr/share/nginx/html;' \
    '    index index.html;' \
    '    location = /healthz { add_header Content-Type text/plain; return 200 "ok"; }' \
    '    location / { try_files $uri $uri/ /index.html; }' \
    '}' > /etc/nginx/conf.d/default.conf
EXPOSE 8080
