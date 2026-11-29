# 多阶段：node 构建静态产物 → nginx 托管并反代 /api 到后端
FROM node:20-alpine AS build
ARG NPM_CONFIG_REGISTRY=https://registry.npmmirror.com
WORKDIR /web
COPY package.json package-lock.json ./
# 锁文件含历史 resolved 地址；always 确保统一切换到当前指定 registry。
RUN npm ci --registry="$NPM_CONFIG_REGISTRY" --replace-registry-host=always --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /web/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
