# DocGuard DSH 全离线部署包（2026-10-21）

适用：RHEL 8、Linux x86_64/amd64、systemd。只运行 DocGuard + 容器内 DSH，无需其他镜像、源码、Docker socket 或外部审核容器。以下目标机操作全部使用本目录已有文件，不包含联网下载安装、镜像拉取、构建或在线依赖安装。

## 1. 包内容与部署前提

- `docguard-dsh.tar`：镜像 `docguard:dsh-2026-10-21`，含 Python 依赖、LibreOffice、Poppler、字体、DSH SDK/原生 runtime 和两套审核 Skill。
- `docker-29.1.3.tgz`、`docker-compose-linux-x86_64`：从本项目 migration 目录复制的现有离线安装文件。
- `docker.service`：Docker 静态二进制安装使用的 systemd 服务。
- `compose.yaml`：仅一个 DSH 应用服务，无 build 配置，`pull_policy: never`。
- `.env.example`、`runtime-routes.json`、`dsh-settings.yaml`：内网配置模板。
- `verify-offline.py`、`BUILD-INFO.txt`、`SHA256SUMS`：无网络启动检查、构建记录、文件校验。

目标机须已具备 root/sudo、tar、sha256sum、systemd、iptables，以及 Linux 容器需要的内核 namespace/cgroup/overlay 支持。建议为运行数据预留至少 10 GiB 空间。若基础系统缺少这些组件，须通过单位提供的 RHEL 8 离线安装介质或匹配本机版本的完整 RPM 依赖集补齐；本包未提供这些发行版 RPM，不能承诺覆盖任意裁剪版系统。

**全离线审核还需要已部署的内网模型服务。** 本包不含模型权重或模型服务器。模型应兼容所选 DSH provider 的 API，并支持图片输入；本模板使用 `deepseek-official` provider 的可配置接口地址。若内网服务仅提供 Anthropic 等其他协议，需要另行适配 provider，不能仅替换 URL。未提供内网模型信息前，本包可完成服务启动验证，但不能承诺真实审核可用。

按当前要求，内网 adapter 尚未就绪，模型参数全部保留占位符。后续修改位置和协议适配方式见本目录 `MODEL-ADAPTER-配置指引.md`。

本包强制清空 `DASHSCOPE_API_KEY`：不调用独立视觉服务，也不复用视觉缓存。内容 Agent 直接查看渲染 PNG；DSH 图片读取目录已作适配。模型或工具不支持图片时会要求说明审核局限性，不能将纯文本模型视为已经完成图片审核。格式 Agent 保持文本审核。

## 2. 搬运与校验

### 最终文件树（内网核查用）

将 `migration/2026-10-21/` **里面的全部文件**复制到 `/opt/docguard-dsh/`，不要再套一层 `2026-10-21/`。下图是安装并启动后的目标位置；标记“生成”的文件初次搬运时不存在，无需手工创建其内容。

```text
/opt/docguard-dsh/                       # 目标机部署根目录，所有 compose 命令均在这里执行
├── compose.yaml                        # 服务定义：仅 docguard，禁止拉取，无构建步骤
├── .env.example                        # 隐藏文件：环境变量模板，随包搬运
├── .env                                # [手工生成] 从 .env.example 复制；实际内网地址/模型/密钥
├── runtime-routes.json                 # 内容与格式审核的 DSH provider/model 绑定；需要编辑
├── dsh-settings.yaml                   # DSH provider/默认模型配置；需要编辑
├── docguard-dsh.tar                     # 离线镜像归档，docker load 的输入文件
├── docker-29.1.3.tgz                    # Docker 离线安装归档
├── docker-compose-linux-x86_64          # Compose 离线安装文件
├── docker.service                      # systemd 服务模板
├── verify-offline.py                    # 无网络检查脚本
├── README-内网部署.md                    # 本手册
├── MODEL-ADAPTER-配置指引.md             # 模型占位符和 adapter 修改位置
├── BUILD-INFO.txt                       # 镜像版本与验证记录
├── SHA256SUMS                          # 原始交付文件校验清单
├── docker-static/                      # [安装时生成] Docker 归档解压目录，可保留用于核查
│   └── docker/                         # docker、dockerd、containerd、runc 等二进制
└── runtime/                            # [手工建目录，应用生成内容] 所有持久化业务数据
    ├── docguard.sqlite3                 # [初始化生成] 正式数据库
    ├── logs/                          # [运行生成] 应用日志
    ├── uploads/                       # [上传后生成] 原始文档
    ├── results/                       # [审核后生成] 按任务/attempt 保存工件
    │   └── <task_id>/<attempt_id>/
    │       ├── input-manifest.json
    │       ├── work/                  # 审计上下文、原始渲染 PNG 等
    │       ├── evidence/              # 证据包
    │       ├── findings/              # 共享结果目录，DSH 实际结果位于下面的 agent-work
    │       └── agent-work/<agent>/
    │           ├── visual-inputs/     # 无视觉 Key 时内容 Agent 的 PNG 副本，按需生成
    │           └── findings/          # 对应 DSH Agent 交付的 findings JSON
    └── dsh/                           # [容器入口/DSH 生成] DSH 持久化状态
        ├── settings.yaml              # 每次容器启动从部署根目录 dsh-settings.yaml 复制
        ├── skills/                    # 容器入口自动建立的镜像内 Skill 链接
        ├── home/
        ├── cache/
        ├── profiles/                  # DSH 按需生成
        └── sessions/                  # 实际模型会话后按需生成

/usr/local/bin/                         # 第 3 节安装后的位置
├── docker
├── dockerd
├── containerd
├── ctr
├── containerd-shim-runc-v2
├── runc
├── docker-proxy
└── docker-init

/usr/local/lib/docker/cli-plugins/
└── docker-compose                     # 从 docker-compose-linux-x86_64 安装并改名

/etc/systemd/system/
└── docker.service                     # 从部署目录复制后 systemctl daemon-reload
```

只有前四个配置项需要重点核查：`compose.yaml`、`.env`、`runtime-routes.json`、`dsh-settings.yaml`。**都保留在 `/opt/docguard-dsh/`，不要手工复制到容器或 `runtime/dsh/` 里修改。** 其中三个模型配置文件的具体修改位置见 `MODEL-ADAPTER-配置指引.md`。更改后按第 7 节重建服务容器，不构建镜像。

宿主机和容器的对应关系如下；容器内路径用于理解日志，无需在宿主机创建 `/app` 或 `/var/lib/docguard`：

| 目标机宿主路径 | 容器内路径 | 如何生效 |
| --- | --- | --- |
| `/opt/docguard-dsh/runtime/` | `/var/lib/docguard/` | 可写持久化挂载 |
| `/opt/docguard-dsh/runtime-routes.json` | `/app/deploy/runtime-routes.json` | 只读挂载 |
| `/opt/docguard-dsh/dsh-settings.yaml` | `/opt/docguard-dsh-config/settings.yaml` | 只读挂载；入口再复制到持久化 DSH 目录 |
| `/opt/docguard-dsh/.env` | 不作为文件挂载 | Compose 读取并传为环境变量；部分变量由 compose.yaml 固定 |

镜像内的 `/app/src`、`/app/init`、两套 Skill、`/app/.venv` 已随镜像导入，不需要另外搬运源码。`docker load` 将镜像交给 Docker 管理，不会在部署目录解压出程序目录；Docker 内部数据位置以 `docker info --format '{{.DockerRootDir}}'` 为准，无需手动搬放镜像层。

搬运完成后先执行下面的校验命令，再编辑配置。修改配置后，其校验值自然会与原始 `SHA256SUMS` 不同；`.env` 和 `runtime/` 是本机生成内容，不在交付校验清单中。初次启动没有 uploads、results、profiles、sessions 属正常现象，应按实际发生的操作核查。

把本日期目录整体复制到目标机 `/opt/docguard-dsh`（包括隐藏的 `.env.example`）。切换到 root 后操作：

```bash
sudo -i
cd /opt/docguard-dsh
uname -m
cat /etc/redhat-release
sha256sum -c SHA256SUMS
command -v tar sha256sum systemctl iptables
```

架构必须为 `x86_64`，校验全部成功。若已有 Docker Engine/Compose，先用 `docker version`、`docker compose version` 检查，可直接跳到第 4 节；不要覆盖正在承载其他业务的 Docker 安装。

## 3. 离线安装 Docker 与 Compose（仅未安装时）

```bash
cd /opt/docguard-dsh
mkdir -p docker-static
tar -xzf docker-29.1.3.tgz -C docker-static
install -m 0755 docker-static/docker/* /usr/local/bin/
install -d -m 0755 /usr/local/lib/docker/cli-plugins
install -m 0755 docker-compose-linux-x86_64 /usr/local/lib/docker/cli-plugins/docker-compose
getent group docker >/dev/null || groupadd --system docker
install -m 0644 docker.service /etc/systemd/system/docker.service
systemctl daemon-reload
systemctl enable --now docker
docker version
docker compose version
docker info
```

不运行 `hello-world`，因为它会尝试获取额外镜像。若 daemon 启动失败，用 `journalctl -u docker -n 100 --no-pager` 查看本机缺失的内核/iptables/系统组件，并用离线介质补齐。服务由 dockerd 管理其内置 containerd，不依赖另装 containerd 服务。

## 4. 导入镜像并验证离线运行

```bash
cd /opt/docguard-dsh
docker image load -i docguard-dsh.tar
docker image inspect docguard:dsh-2026-10-21
docker run --rm -i --network none --pull never \
  -e DSH_HOME=/var/lib/docguard/dsh \
  -e DOCGUARD_DSH_HOME=/var/lib/docguard/dsh \
  -e HOME=/var/lib/docguard/dsh/home \
  -e XDG_CACHE_HOME=/var/lib/docguard/dsh/cache \
  -e DSH_PERMISSION_MODE=danger-full-access \
  docguard:dsh-2026-10-21 /app/.venv/bin/python - < verify-offline.py
```

此检查使用临时容器和临时数据库，无网络，验证 SDK stdio 握手、缺少视觉 Key 的新代码及应用 `/healthz`，不调用真实模型，不修改正式数据。

## 5. 配置内网模型和持久化目录

```bash
cd /opt/docguard-dsh
cp -n .env.example .env
chmod 600 .env
install -d -m 750 -o 10001 -g 10001 runtime
vi .env runtime-routes.json dsh-settings.yaml
```

必须替换以下模板项（不要把真实 Key 写入说明或聊天）：

1. `.env` 中 `DEEPSEEK_BASE_URL`：换为容器可达的**内网** API 地址，例如 `http://10.20.30.40:8001/v1`，不要填公网域名或容器内的 `127.0.0.1`。
2. `.env` 中 `DEEPSEEK_API_KEY`：填写内网服务认可的凭据；无鉴权服务按其要求配置。
3. 将 `.env`、`runtime-routes.json` 两条路由和 `dsh-settings.yaml` 中的 `INTRANET_MODEL_NAME` 全部改为真实模型 ID。路由绑定的 provider/model 会优先于环境变量，因此不能只修改 `.env`。
4. 默认监听 `127.0.0.1:8000`。若要内网其他机器访问，修改 `DOCGUARD_BIND_ADDRESS` 为目标机内网 IP，并按单位策略配置本机防火墙；应用当前无登录鉴权，使用受控内网访问。

如需内网自签名证书，应将单位 CA 加入容器信任配置，不要关闭证书校验。不要填入公网模型地址。本包不设置公网模型 URL；容器网络用于访问内网模型，外网隔离由内网网络策略保障。离线运行不等于给正式服务加 `--network none`，后者也会阻断内网模型。

Compose 的 `:Z` 挂载适用于 RHEL SELinux。不要将此运行目录作为其他容器共享卷；不要关闭 SELinux。容器使用 UID/GID `10001:10001`。DSH 使用 `danger-full-access` 在当前非 root 容器内执行审核脚本，仅处理受信任任务，不挂载宿主机 Docker socket。

## 6. 初始化数据库并启动

```bash
cd /opt/docguard-dsh
docker compose --env-file .env -f compose.yaml config --quiet
docker compose --env-file .env -f compose.yaml run --rm --no-deps --pull never \
  docguard /app/.venv/bin/python /app/init/apply_sql.py \
  --database-path /var/lib/docguard/docguard.sqlite3
docker compose --env-file .env -f compose.yaml up -d --no-build --pull never
docker compose --env-file .env -f compose.yaml ps
docker compose --env-file .env -f compose.yaml exec -T docguard \
  /app/.venv/bin/python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/healthz').read().decode())"
```

预期健康检查为 `healthy`、接口返回 `{"status":"ok"}`。这仅说明应用正常，不代表模型推理成功。打开 `http://目标机内网IP:8000`（受监听地址限制），上传一份带图片的测试 DOCX 并选择 DSH 实际审核，确认内网模型协议、模型名、图片工具、最终 findings 及证据均正确。日志中无视觉 Key 时应出现 `vision.agent_direct`，不应调用 Qwen。

## 7. 日常维护、升级和数据

```bash
cd /opt/docguard-dsh
docker compose --env-file .env -f compose.yaml logs --tail=100 docguard
# 修改环境变量或路由后重建服务容器（不构建镜像、不拉取）
docker compose --env-file .env -f compose.yaml up -d --force-recreate --no-build --pull never
# 停止服务
docker compose --env-file .env -f compose.yaml stop
```

`runtime/` 保存 SQLite、上传文件、审核结果、日志和 DSH 会话。备份时先停止服务再整体备份，随后重新启动；升级前保留旧镜像和数据备份。不要删除 `runtime/`，不要使用 `down -v`。本包没有已有生产数据或真实密钥，首次初始化不能替代旧环境的数据迁移。内网目标机不需要 pip/uv/apt/yum 联网安装，也不需要克隆项目或安装 Skill。
