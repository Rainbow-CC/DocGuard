# DocGuard Linux 容器部署

创建 `deploy/runtime`，确保容器用户 UID 10001 可以读写。复制 `.env.example` 为 `deploy/.env`，配置 `DEEPSEEK_API_KEY` 和 `DASHSCOPE_API_KEY`。在 `deploy` 目录运行：

```bash
docker compose build
docker compose run --rm docguard /app/.venv/bin/python /app/init/apply_sql.py --database-path /var/lib/docguard/docguard.sqlite3
docker compose up -d
docker compose logs -f docguard
```

镜像包含 LibreOffice Draw、Poppler、中文字体和 ADK。已有部署使用相同的初始化命令升级数据库。应用在 `http://127.0.0.1:8000` 提供服务，数据和日志保存在 `deploy/runtime`。
