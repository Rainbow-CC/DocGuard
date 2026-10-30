# 内网部署（Linux x86_64）

搬运 `docguard-all-images.tar` 和 `docguard-offline-config.tar.gz` 到目标机。目标机须已安装 Docker Engine 和 Compose v2。
镜像包包含 `docguard:demo`、`docguard-openclaw:2026.9.3`、`openclaw-docguard-sandbox:2026.9.3`；基础镜像层已包含，无需另行拉取。

```bash
sudo mkdir -p /opt/docguard
sudo tar -xzf docguard-offline-config.tar.gz -C /opt/docguard
docker image load -i docguard-all-images.tar
cd /opt/docguard
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

按 `docs/docker-deploy-server.md` 第 4 节设置路径、权限和 OpenClaw 配置：

- `DOCGUARD_REPO_HOST=/opt/docguard`
- `DOCGUARD_RUNTIME_HOST=/opt/docguard/deploy/runtime`
- `OPENCLAW_HOST_HOME=/opt/openclaw-docguard-state`
- `DOCKER_GID` 使用目标机 `stat -c '%g' /var/run/docker.sock` 输出
- 填写模型 API Key 和独立 Gateway Token；按需要修改监听地址

请勿在内网执行部署手册中的安装、git clone 或镜像构建命令。完成第 4 节后执行：

```bash
docker compose --env-file deploy/.env -f deploy/compose.yaml config --quiet
docker image inspect docguard:demo docguard-openclaw:2026.9.3 openclaw-docguard-sandbox:2026.9.3 >/dev/null
docker compose --env-file deploy/.env -f deploy/compose.yaml run --rm --no-deps --pull never \
  docguard /app/.venv/bin/python /app/init/apply_sql.py \
  --database-path /var/lib/docguard/docguard.sqlite3
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d --no-build --pull never
docker compose --env-file deploy/.env -f deploy/compose.yaml ps
curl -fsS http://127.0.0.1:8000/healthz
```

继续执行部署手册第 6 节的 Skill 安装和权限修复，以及第 7 节验证。
默认 OpenClaw 路由需要 `MINIMAX_API_KEY`；切换到 DSH 需要 `MINIMAX_CN_API_KEY`。
`DASHSCOPE_API_KEY` 可选：配置时使用 Qwen 视觉预处理及缓存；未配置时由内容审核 Agent 直接读取原始渲染 PNG，不使用视觉缓存，此时审核模型和工具须支持图片输入。当前配置使用外部模型 API；内网必须允许这些接口访问，或另行配置可达且兼容的模型服务。仅导入镜像不能提供离线模型推理。

镜像包不含已有数据库、上传文档和运行状态，亦不含真实密钥。需要迁移数据时请另行备份持久化目录。
