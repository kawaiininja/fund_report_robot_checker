# 生产环境 TLS 终结指南

应用（FastAPI/Uvicorn）**不内置 HTTPS**，生产环境应在反向代理层终结 TLS，将明文 HTTP 转发到容器内 `127.0.0.1:8000`（或 Docker 网络 `api:8000`）。

> **证书不进 git**：Let's Encrypt / 云厂商证书仅部署在服务器或密钥管理系统，勿提交仓库。

## 推荐架构

```
客户端 ──HTTPS──► Nginx/Caddy ──HTTP──► frontend:80 (nginx 静态 + 反代 /api、/uploads)
                                              │
                                         api:8000 (uvicorn，Compose 内网)
```

`frontend` 镜像见 `frontend/Dockerfile`（多阶段 Node 构建 + nginx）。Compose 默认映射 `8080:80`；也可仅绑定本机并由外层再终结 TLS。

## Caddy 示例（自动 HTTPS）

```caddyfile
your-domain.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Caddy 默认自动申请与续期 Let's Encrypt 证书。HTTP→HTTPS 重定向由 Caddy 自动处理。宿主机需将 Compose `frontend` 端口绑到 `127.0.0.1:8080`。

## Nginx 示例

```nginx
server {
    listen 80;
    server_name your-domain.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name your-domain.example.com;

    ssl_certificate     /etc/letsencrypt/live/your-domain.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/your-domain.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## Docker Compose 生产编排

`docker-compose.prod.yml` 将 `frontend` 暴露为 `8080:80`，`api` 仅 Compose 内网 `expose: 8000`。常见做法：

1. 仅在本机绑定 `127.0.0.1:8080:80`，由宿主机 Nginx/Caddy 反代到 frontend。
2. 或外层 Caddy/Nginx 与 Compose 同网，反代 `http://frontend:80`（由 frontend nginx 再转 `/api`、`/uploads` 到 `api:8000`）。
3. 若只要直接打 API（无前端容器），可临时给 `api` 加回 `ports: ["127.0.0.1:8000:8000"]`。

Compose 文件顶部注释说明了 TLS 由外部反代负责，应用容器内仍监听 HTTP。

## Redis 密码

生产 Redis 启用 `--requirepass`，通过环境变量 `REDIS_PASSWORD` 注入：

```bash
export REDIS_PASSWORD=$(openssl rand -hex 16)
docker-compose -f docker-compose.prod.yml up -d
```

`REDIS_URL` 格式：`redis://:${REDIS_PASSWORD}@redis:6379/0`

## 相关文件

| 文件 | 说明 |
|------|------|
| `docker-compose.prod.yml` | `frontend` + Redis auth、`REDIS_URL` 含密码 |
| `frontend/Dockerfile` | 多阶段构建：Node → nginx 静态 + 反代 |
| `.github/workflows/ci.yml` | `pip-audit` 依赖漏洞扫描 |
| `backend/requirements-lock.txt` | 可复现依赖锁 |

## 运维确认清单

- [ ] 域名 DNS 指向服务器
- [ ] 反代配置生效，HTTP 自动跳转 HTTPS
- [ ] 证书续期策略（Caddy 自动 / certbot cron）
- [ ] `REDIS_PASSWORD`、`JWT_SECRET`、`POSTGRES_PASSWORD` 已轮换为强随机值
- [ ] 应用日志/监控可关联 `X-Request-ID`（见 `/api/health`）
