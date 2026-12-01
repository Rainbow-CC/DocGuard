# DocGuard 当前审核设计

DocGuard 把一次 DOCX 审核分成三段。应用先用本机工具提取可定位的证据，Google ADK Agent 再按指定 Skill 和规则审核，最后应用校验结论并生成报告。这样，同一次审核从文档预处理到网页高亮都能使用同一组证据 ID，模型输出也必须经过可复核的交付流程。

## 1. 一次审核如何执行

```mermaid
flowchart TD
    A["上传 DOCX"] --> B["创建任务并快照审核定义"]
    DB["SQLite 中的审核类型与 Agent 绑定"] --> B
    B --> C["后台任务准备执行轮次"]
    C --> D["本机 Python 提取结构与图件"]
    D --> E["生成统一证据包"]
    E --> F["按配置调用 Qwen 生成视觉事实"]
    F --> G["应用进程内运行 Google ADK Agent"]
    S["磁盘上的 SKILL.md 和规则文件"] --> G
    G --> H["提交并校验 Findings"]
    H --> I["收集全部 Agent 结果并生成 Markdown"]
    I --> J["查询任务、查看证据或下载报告"]
```

1. **上传文档。** `POST /api/v1/agents/{agent_id}/uploads` 将 DOCX 保存到本机上传目录，返回文件名、内容 SHA-256 和 `source_uri`。前端用这些字段构造任务输入。这里的 `agent_id` 用于组织上传目录，任务实际运行的 Agent 由审核类型绑定决定。
2. **创建任务。** `POST /api/v1/tasks` 根据 `review_type_id` 解析审核类型，保存状态为 `queued` 的任务并返回 HTTP 202。FastAPI 的 `BackgroundTasks` 在当前应用进程中调度 `AuditTaskService.run()`。
3. **准备执行轮次。** 服务在结果目录建立新的 `AuditAttempt`，写入 `input-manifest.json`，按绑定的 Agent 生成 `AgentRun`。任务进入 `running`，本轮共用一次 DOCX 预处理。
4. **执行审核。** 本轮各 `AgentRun` 通过线程池并行执行，最多同时运行 8 个。每个 Agent 按自己的维度、范围、Skill 和规则读取证据，提交一个对应的结果文件。默认技术架构审核目前只绑定一个内容审核 Agent。
5. **收集并生成报告。** 服务进入 `collecting`，扫描并校验本轮的结果文件。全部预期结果到齐后，应用按维度组织 Findings，生成 Markdown 并将任务标记为 `completed`。

代码入口见 [FastAPI 接口](../src/docguard/api/app.py) 和 [任务编排](../src/docguard/services/tasks.py)。

## 2. 定义、模型与 Skill 从哪里来

SQLite 分开保存审核类型、Agent 定义和绑定关系，以便同一个 Agent 定义服务多个审核类型。应用启动时，`ReviewTypeRegistry` 读取启用的审核类型及其 Agent 绑定，并按绑定的 `position` 装配 Agent 列表。

| 配置 | 作用 | 当前默认 |
| --- | --- | --- |
| `review_type_definitions` | 定义可选审核产品、视觉策略和报告 Profile | `technical-architecture@1.0.0`，开启视觉分析 |
| `agent_definitions` | 定义 Agent 的 ID、版本、维度、范围、Skill 和规则引用 | `content-reviewer@2.0.0`，维度为 `content` |
| `review_type_agent_definitions` | 绑定审核类型版本与一个或多个 Agent 定义 | 默认绑定内容审核 Agent |
| `DOCGUARD_ADK_MODEL` | 指定新任务实际使用的审核模型 | `deepseek/deepseek-v4-flash` |
| `DOCGUARD_SKILL_ROOT` | 指定本机 Skill 根目录 | 仓库根目录 |

创建任务时，服务把审核类型、Profile 和 Agent 定义复制到任务记录，并用 `DOCGUARD_ADK_MODEL` 填入快照里的 `agent_model_ref`。因此排队和执行之间的配置变更只影响后续新建的任务。任务快照保存的是 Skill 和规则的引用及版本字段，实际文件在运行时从磁盘读取。复查历史运行时，需要用到对应版本的规则文件。

ADK 根据当前 `AgentRun` 的 `skill_ref` 找到同名目录并加载 `SKILL.md`，根据 `rule_pack_ref` 读取该目录 `references/` 下的规则。默认内容审核使用 `docx-tech-architecture-audit`，规则为 `references/technical-architecture/review-rules.md`。仓库同时提供 `docx-tech-format-audit`，可通过 Agent 定义及绑定接入。

**审核执行器固定为 Google ADK。** 创建任务接口仍可省略或传入 `agent_backend=google_adk`，两种写法进入同一执行路径。历史后端值用于读取旧任务记录。已有数据库可通过 `init/apply_sql.py` 应用迁移，将默认绑定切换到 ADK Agent。

代码入口见 [审核类型注册表](../src/docguard/services/profiles.py)、[默认审核定义](../init/sql/002_seed_technical_architecture.sql) 和 [数据库迁移](../init/sql/003_switch_default_to_adk.sql)。

## 3. 本机预处理与视觉分析

`NativeDocxPreprocessor` 把本地 `file://` URI 转回宿主路径，并用应用正在运行的 Python 解释器调用脚本。提取器从 DOCX 内部的 OOXML 生成接受修订后的视图，提取段落、表格、文本格式及可见图件，同时生成供格式审核使用的文本章节树。证据包进一步为对象分配统一定位方式。

| 证据 ID | 指向 |
| --- | --- |
| `block:<索引>` | 段落、标题等文本块 |
| `table:<索引>` | 表格及其单元格内容 |
| `image:<图片 ID>` | 图件及其所在章节和关联文本 |

普通位图由 Pillow 转为 PNG。EMF、WMF 先用 LibreOffice Draw 转为临时 PDF，再按 `os.name` 选择栅格化工具。

| 宿主 | 渲染链路 |
| --- | --- |
| Windows | LibreOffice Draw → `pypdfium2` → PNG |
| Linux | LibreOffice Draw → Poppler `pdftoppm` → PNG |

主链路使用 300 DPI。两端复用白边裁剪逻辑，尽量保留图件自己的文字和连线。PDF 路径失败时会尝试 LibreOffice PNG 导出，提取器在证据包中记录降级或失败提示。可通过 `DOCGUARD_SOFFICE` 指定本机 LibreOffice 可执行文件。

启用视觉分析时，应用用内置技术架构视觉模板构建提示词，再通过 DashScope 的 Qwen 模型逐张分析已渲染 PNG。最多处理 50 张图，最多 10 路并发。缓存按图片内容、提示词、适配器和模型识别。单图分析失败会写入失败记录，该图对内容 Agent 显示为缺少视觉事实，其余审核仍可进行。

代码入口见 [本机预处理](../src/docguard/services/preprocessing.py)、[DOCX 提取器](../docx-tech-architecture-audit/scripts/extract_docx_structure.py) 和 [视觉适配器与缓存](../src/docguard/services/vision.py)。

## 4. Agent 如何读取证据和交付

每个 `AgentRun` 创建独立的 ADK `LlmAgent`、`Runner` 和 SQLite 会话。会话使用 `app_name=docguard` 和 `user_id=task_id`，返回的 `session_id` 随 AgentRun 保存在任务记录里。文本模型通过 `LiteLlm` 接入，默认从 `DEEPSEEK_API_KEY` 读取 DeepSeek 密钥。单次执行的默认总超时为 900 秒，可用 `DOCGUARD_ADK_TIMEOUT_SECONDS` 调整。Runner 的模型调用上限为 256 次。

| 工具 | 责任 |
| --- | --- |
| `list_skills`、`load_skill`、`load_skill_resource` | 在本轮已挂载的 Skill 中查看说明和规则 |
| `read_audit_input` | 分页读取本轮证据，按 `next_offset` 继续 |
| `read_visual_facts` | 在内容审核中按图片 ID 读取应用已生成的视觉事实 |
| `submit_findings` | 校验并交付最终的 Findings 数组，允许提交空数组 |

内容审核读取章节、段落、表格和候选图件清单。格式审核只读取预处理生成的 `block-formatting-context.json`，包括章节路径、标题和段落格式，提交时只接受范围内的文本块引用。Agent 通过专用工具访问本轮证据，工具集提供的是证据读取和结果提交能力。

提交前，应用检查 Agent 已加载指定 Skill、规则及 Finding 契约，并从第一个证据页连续读完所给的记录。每条 Finding 的 `evidence_ids` 必须与非空 `evidence_refs` 相符。应用核对证据是否存在、摘录是否出现在对应证据中、表格选择器能否定位目标，以及图片区域的类型和坐标约束。校验错误通过工具结果返回，Agent 可以在本轮修正并重新提交。

校验通过后，应用补齐任务与轮次 ID、输入哈希、审核类型和 Profile、Agent 版本以及模型引用，封装为 `docguard-agent-result-v1`。结果先写入同目录临时文件，再原子替换为最终的 `*.findings.json`。有效结果文件是 Runner 成功完成审核的依据，模型的普通答复只作为会话内容。

代码入口见 [ADK 执行](../src/docguard/services/adk.py)、[产物读写与校验](../src/docguard/services/artifacts.py) 和 [Finding 契约](../docx-tech-architecture-audit/references/finding-contract.md)。

## 5. 状态、产物和排查入口

任务正常按 `queued → running → collecting → completed` 推进。预处理异常、产物校验失败，或 Agent 执行出错且有结果缺失时，任务会进入 `failed`。已完整落盘且通过校验的结果仍可被收集。结果缺失且未记录执行错误时，任务维持 `collecting`。后台任务随进程运行，已写入的 ADK 会话和事件保存在磁盘上。重启后可通过 `POST /api/v1/tasks/{task_id}/collect` 重新收集已有结果，该接口仅执行收集。

默认状态与报告保存在 SQLite，过程产物按任务和执行轮次保存在本机。

```text
data/
├── docguard.sqlite3
├── adk-sessions.db
├── uploads/<agent_id>/<upload_id>/source.docx
└── results/<task_id>/<attempt_id>/
    ├── input-manifest.json
    ├── work/
    │   ├── extracted/
    │   ├── audit-context.md
    │   ├── audit-evidence.json
    │   ├── vision-responses/
    │   └── <dimension>[.<scope>].adk-tools.jsonl
    ├── evidence/
    │   ├── audit-evidence.json
    │   └── rendered/
    └── findings/
        └── <dimension>[.<scope>].findings.json
```

- **先看任务状态。** `GET /api/v1/tasks/{task_id}` 返回任务、执行轮次、各 AgentRun 状态和错误。日志默认位于 `logs/docguard.log`。
- **再看证据。** 网页用 `GET /api/v1/tasks/{task_id}/evidence` 展示定位信息，并通过图件接口获取 PNG。图件漏转时，可先查看证据包中的提取和渲染警告。
- **查看模型消息和工具返回值。** 从任务卡片进入对应的 [ADK Web 会话](#7-adk-执行观测)。
- **定位 Agent 工具调用。** 每个运行的 `adk-tools.jsonl` 记录工具名称和 ADK invocation ID。启用 `DOCGUARD_ACTION_CHAIN_EXPORT_ENABLED` 后，可以通过 `/api/v1/tasks/{task_id}/action-chain.md` 下载工具调用列表。
- **下载报告。** `GET /api/v1/tasks/{task_id}/report.md` 返回应用生成的 Markdown。报告按审核维度归组，保留每条 Finding 的证据关系。

接口手工测试见 [Windows API 手工测试](windows-curl-manual-tests.md)，新增 Skill 见 [报告审核 Agent 扩展模板](report-review-skill-template.md)。

## 6. 运行方式

以下命令从项目根目录开始执行。三种方式都需要配置 `DEEPSEEK_API_KEY` 用于文本审核，以及 `DASHSCOPE_API_KEY` 用于图文审核。原生运行读取项目根目录的 `.env`，Docker Compose 读取 `deploy/.env`。

### Windows 原生运行

在 PowerShell 中执行。安装好 `uv` 后，可以由它安装 Python 3.12。需要审核内嵌 EMF/WMF 图件时，安装带 Draw 的 Windows 版 LibreOffice。项目会查找 `soffice.com`，自定义安装路径可通过 `.env` 中的 `DOCGUARD_SOFFICE` 指定。Windows 所需的 `pypdfium2` 会随 Python 依赖安装。

```powershell
uv python install 3.12
uv sync --locked --python 3.12
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

填入密钥并保存后，初始化数据库、启动服务：

```powershell
uv run --locked python init/apply_sql.py --database-path .\data\docguard.sqlite3
uv run --locked uvicorn docguard.api.app:app --host 127.0.0.1 --port 8000
```

### Linux 原生运行（Debian / Ubuntu）

先安装 `uv`，再安装宿主机的渲染工具和中文字体：

```bash
sudo apt update
sudo apt install -y libreoffice-draw poppler-utils fonts-noto-cjk

uv python install 3.12
uv sync --locked --python 3.12
test -f .env || cp .env.example .env
nano .env
```

填入密钥并保存后，初始化数据库、启动服务：

```bash
uv run --locked python init/apply_sql.py --database-path ./data/docguard.sqlite3
uv run --locked uvicorn docguard.api.app:app --host 127.0.0.1 --port 8000
```

需要从另一台机器直接访问 Linux 服务时，可将绑定地址改为 `0.0.0.0`，通过服务器地址和 8000 端口访问。两种原生方式的初始化命令都可以重复运行。若设置了 `DOCGUARD_DATABASE_PATH` 或要升级已有数据库，初始化命令应指向服务实际使用的同一个 SQLite 文件。

### Docker Compose 运行（Linux 宿主机）

宿主机需要 Docker 和 Docker Compose。镜像负责安装 Python、ADK、LibreOffice Draw、Poppler 和中文字体。先准备持久化目录和环境配置：

```bash
mkdir -p deploy/runtime
sudo chown 10001:10001 deploy/runtime
test -f deploy/.env || cp .env.example deploy/.env
nano deploy/.env
```

保存密钥后，在 `deploy` 目录构建、初始化并启动：

```bash
cd deploy
docker compose build
docker compose run --rm docguard /app/.venv/bin/python /app/init/apply_sql.py \
  --database-path /var/lib/docguard/docguard.sqlite3
docker compose up -d
docker compose logs -f docguard
```

Compose 将容器的 8000 端口映射到宿主机的 8000 端口。SQLite、上传文件、日志和审核产物保存在宿主机的 `deploy/runtime`。已有容器部署升级时，保留这个目录并再次运行初始化命令。 [容器部署说明](../deploy/README.md)

### 启动后验证

打开 [DocGuard 首页](http://127.0.0.1:8000)，上传一份 DOCX 并选择 **技术架构报告审核**。也可以先访问 [健康检查](http://127.0.0.1:8000/healthz)，预期返回 `{"status":"ok"}`。

## 7. ADK 执行观测

保持 DocGuard 运行，在项目根目录的另一个终端启动 ADK Web。

```bash
uv run --locked python tools/run_adk_web.py
```

1. 在 **DocGuard** 上传文档并发起审核。
2. 展开对应任务卡片，点击 **ADK Events · Agent 名称**。默认技术架构任务显示 **ADK Events · content-reviewer**。
3. 在打开的 ADK Web 会话中切换到 **Events**，查看模型消息、工具调用参数和工具返回值。

**日常观测从 DocGuard 的任务卡片进入。** 链接会自动带上 `app=docguard`、`userId=<任务 ID>` 和 `session=<会话 ID>`。每个 AgentRun 有自己的会话。直接打开 ADK Web 首页时，Sessions 默认只查 `user` 旗下的会话，因此可能显示 `No sessions found for user 'user'`。

### 运行中查看

预处理结束、Agent 开始执行后，ADK 会创建会话并陆续写入 Events。当前 DocGuard 在进入结果收集阶段时才把会话 ID 写回任务记录，任务卡片的链接会在此后出现。需要提前查看时，可通过 ADK Web 的会话接口查询任务下已创建的会话。

```powershell
$taskId = '<任务 ID>'
Invoke-RestMethod "http://127.0.0.1:8001/apps/docguard/users/$taskId/sessions"
```

将返回的 `id` 用作 `session`，打开下面的地址。刷新页面可读取新写入的事件。

```text
http://127.0.0.1:8001/dev-ui/?app=docguard&userId=<任务ID>&session=<会话ID>
```

### 会话存储

两个进程共用项目根目录下的 `data/adk-sessions.db`。可用 `DOCGUARD_ADK_SESSION_DB` 覆盖此位置，相对路径从项目根目录解析。调试端口默认是 8001，可用 `DOCGUARD_ADK_WEB_PORT` 调整。启动脚本只监听本机回环地址，会话库可能包含文档证据和模型响应。

共享库提供 **Events** 所需的会话数据。**Traces** 面板的调用耗时来自独立的 Trace 采集，当前接入覆盖会话事件。
