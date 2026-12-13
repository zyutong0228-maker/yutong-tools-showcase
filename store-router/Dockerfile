# syntax=docker/dockerfile:1

# 基础镜像
FROM node:20-alpine AS base
RUN apk add --no-cache libc6-compat
WORKDIR /app

# 安装依赖
FROM base AS deps
COPY package.json package-lock.json ./
RUN npm ci

# 构建
FROM base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG TENCENT_MAP_KEY
ARG NEXT_PUBLIC_TENCENT_MAP_JS_KEY
ENV TENCENT_MAP_KEY=$TENCENT_MAP_KEY
ENV NEXT_PUBLIC_TENCENT_MAP_JS_KEY=$NEXT_PUBLIC_TENCENT_MAP_JS_KEY
RUN npm run build

# 运行
FROM base AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV PORT=3000
COPY --from=builder /app/public ./public
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
EXPOSE 3000
CMD ["node", "server.js"]
