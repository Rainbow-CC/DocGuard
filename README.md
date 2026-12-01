# DocGuard

## 设计思路

面向 DOCX 技术文档的证据驱动审核服务骨架。

处理流程：

1. 【Agent】执行脚本，将docx 文档解包，利用linux LibreOffice 将visio对象转pdf再栅格化为高精度png（extract_docx_structure.py)，预处理过的内容如下：
   ```text
   ./work
   ├── ./work/audit-context.md
   ├── ./work/audit-evidence.json
   ├── ./work/extracted
   │   ├── ./work/extracted/document-structure.json
   │   ├── ./work/extracted/embeddings
   │   │   ├── ./work/extracted/embeddings/oleObject1.bin
   │   │   ├── ./work/extracted/embeddings/oleObject13.bin
   │   │   ├── ./work/extracted/embeddings/oleObject3.bin
   │   │   ├── ./work/extracted/embeddings/oleObject4.bin
   │   │   ├── ./work/extracted/embeddings/oleObject7.bin
   │   │   └── ./work/extracted/embeddings/oleObject9.bin
   │   ├── ./work/extracted/media
   │   │   ├── ./work/extracted/media/image10.emf
   │   │   ├── ./work/extracted/media/image14.emf
   │   │   ├── ./work/extracted/media/image3.emf
   │   │   ├── ./work/extracted/media/image5.emf
   │   │   ├── ./work/extracted/media/image6.emf
   │   │   └── ./work/extracted/media/image8.emf
   │   └── ./work/extracted/rendered (所有图片渲染为png)
   │       ├── ./work/extracted/rendered/image-0c6494f30b864b08.png
   │       ├── ./work/extracted/rendered/image-37bba1471c9829bc.png
   │       ├── ./work/extracted/rendered/image-3c8e0c86d3eab436.png
   │       ├── ./work/extracted/rendered/image-6874fc73fe63d8cc.png
   │       ├── ./work/extracted/rendered/image-de2cbb75a0bcd333.png
   │       └── ./work/extracted/rendered/image-edf49e27f6407c0e.png
   ├── ./work/vision-prompt.txt
   └── ./work/vision-responses (视觉理解应答)
       ├── ./work/vision-responses/image-0c6494f30b864b08.raw.txt
       ├── ./work/vision-responses/image-37bba1471c9829bc.raw.txt
       ├── ./work/vision-responses/image-3c8e0c86d3eab436.raw.txt
       ├── ./work/vision-responses/image-6874fc73fe63d8cc.raw.txt
       ├── ./work/vision-responses/image-de2cbb75a0bcd333.raw.txt
       └── ./work/vision-responses/image-edf49e27f6407c0e.raw.txt
   ```

2. 构建视觉提示词，架构图降维为json

3. 构建 audit-context， 文本化表示整个docx的结构、内容；

4. 依据skill 里的审核规则，audit-context， 生成结构化审批意见（findings）

5. 结束 与应用的sse 会话，应用从指定路径获取findings，evidence，渲染审核报告；



## 设计亮点

### 1. Evidence-first

DocGuard 不把证据当作报告中的装饰文本，而是把它作为审核结果的第一等数据。Skill 在审核前将 DOCX 拆解为可引用的审计包：`audit-context.md` 提供可读上下文，`audit-evidence.json` 提供稳定的 block、表格和图片 ID，渲染后的图件保存在同一 attempt 中。Finding 通过 `evidence_refs` 指向 `block:<index>`、`table:<index>` 或 `image:<id>`，并携带原文摘录、解释，以及可选的表格单元格选择器或图片区域。指定输出内容（finding）必须包含evidence字段和详细信息，输出内容有专门的校验脚本检查，如果不输出则会校验失败，提示信息返回agent继续工作。

例如，审计包中的一段表格证据和 Finding 中的引用可以一一对应：

```json
// audit-evidence.json：原始、可定位的文档内容
{
  "block_index": 35,
  "type": "table",
  "rows": [
    ["系统全称", "系统简称"],
    ["数据中台", "数管平台"]
  ]
}

// findings.json：审核结论对该证据的引用
{
  "evidence_id": "table:35",
  "role": "primary",
  "quote": "数据中台 | 数管平台",
  "explanation": "该表将“数据中台”简称为“数管平台”，与正文中的系统名称不一致。",
  "selector": {
    "row_match": {"系统全称": "数据中台"},
    "columns": ["系统全称", "系统简称"]
  },
  "region": null
}
```

应用据此校验 `quote` 是否来自 `table:35`，并在证据阅读器中准确高亮对应行和单元格。段落证据使用 `block:<index>`，图件证据使用 `image:<id>`；后者可通过归一化的 `region` 标出图中的具体区域。



### 2. Finding 契约

Skill 负责判断，程序负责接受与呈现。

`finding-v1` 是平台和所有审核 Skill 之间的稳定边界。它统一定义了规则标识、分类、判定、严重性、置信度、问题描述、影响、修订建议、验收标准、根因键及证据引用等字段；Skill 只能按此结构原子交付自己的 `findings/<dimension>[.<scope>].findings.json`，不得直接生成最终 Markdown/PDF 报告，也不得私自扩展字段。

这份契约在两端同时落地，而不是只写在提示词里：

- **Skill 端**：[`finding-contract.md`](doc-audit-integrate-skill/references/finding-contract.md) 规定必填字段、枚举值、证据引用及定位语义，并通过交付前校验脚本阻止无效工件。
- **程序端**：[`Finding`](src/docguard/domain/models.py) 使用 Pydantic 固化同一 schema 与值域，工件收集器再结合实际 evidence bundle 做二次校验、合并与渲染。

双侧约束使 Skill 可以独立演进审核规则，而平台仍能稳定地存储、去重、展示、下载并回归测试所有审核类型的结果；`evidence_ids` 保留兼容读取，新的可定位体验则以 `evidence_refs` 为准。

### 3. 框架与业务解耦

平台主流程只处理任务生命周期、attempt、工件收集、契约校验、Finding 合并和报告渲染；它不理解某一类文档应检查什么。具体业务规则放在 review pack 和 Skill 中，审核类型通过版本化的 `ReviewTypeDefinition` 绑定 Agent/skill、规则包、视觉策略、核心契约版本和 `AuditProfile`。创建任务时冻结完整定义与 Profile 快照，使同一输入可以按当时的规则和提示词版本重跑、追溯。

```mermaid
flowchart LR
    T["平台通用流程\n任务 / attempt / 工件 / 校验 / 报告"] --> C["Finding + Evidence 契约"]
    R1["技术架构规则包 + Skill"] --> C
    R2["其他审核类型规则包 + Skill"] --> C
    C --> O["统一的 Finding 存储、复核界面与报告"]
```

新增审核类型的主要工作是增加规则包和符合契约的 Skill，而不是复制 API、存储、证据阅读器或报告链路，基础设施升级为队列、对象存储或 PostgreSQL 时不改变审核业务语义。

### 4. 证据渲染

效果图：

![](docs/picture/evidence-render.png)

## 技术架构

完整执行路径、配置来源和产物说明见 [DocGuard 当前审核设计](docs/current-audit-design.md)。

DOCX 上传 → 本机 Python 预处理 → Google ADK 审核 → 证据校验 → Markdown 报告

DocGuard 提取接受修订后的文本、表格、格式和最终可见图件，生成 `audit-context.md` 和 `audit-evidence.json`。普通图片由 Pillow 处理。Windows 使用 LibreOffice Draw 和 PDFium 将 EMF/WMF 渲染成 PNG，Linux 使用 LibreOffice Draw 和 Poppler。两条路径复用 300 DPI 配置和裁剪逻辑。

SQLite 中的审核类型绑定 Agent 定义、规则包、视觉策略和 Profile。创建任务时冻结这些配置。DocGuard 直接用 ADK Runner 执行 Agent，从与 `SKILL.md` 同名的目录加载 Skill。技术架构内容审核默认启用，文本格式审核 Skill 可以通过 Agent 定义注册。扩展说明见 [报告审核 Agent 扩展模板](docs/report-review-skill-template.md)。

Agent 读取本次审核证据与按图生成的视觉事实，通过 `submit_findings` 提交结构化结果。DocGuard 补齐运行身份，校验引用 ID、原文摘录、表格选择器和图件区域，再原子交付结果。应用根据结果生成报告。

```text
data/results/<task_id>/<attempt_id>/
├── input-manifest.json
├── work/
│   ├── audit-context.md
│   ├── audit-evidence.json
│   └── vision-responses/
├── findings/
│   └── content.findings.json
└── evidence/
    ├── audit-evidence.json
    └── rendered/
```

## 快速开始

- Windows 安装含 Draw 的 LibreOffice。应用从 PATH 或标准安装目录查找 `soffice.com`，可用 `DOCGUARD_SOFFICE` 覆盖。Python 依赖会安装 `pypdfium2`。
- Linux 安装 LibreOffice Draw、Poppler 和常用中文字体。Debian/Ubuntu 可安装 `libreoffice-draw poppler-utils fonts-noto-cjk`。
- 使用 uv 和 Python 3.12+。复制 `.env.example` 为 `.env`，配置文本审核的 `DEEPSEEK_API_KEY` 和逐图视觉事实提取的 `DASHSCOPE_API_KEY`。可通过 `DOCGUARD_ADK_MODEL` 指定 DeepSeek 模型。
- 已有部署对原 SQLite 文件运行同一初始化命令，切换默认审核 Agent 定义。历史任务记录继续可读。

```bash
uv sync --locked
uv run python init/apply_sql.py --database-path ./data/docguard.sqlite3
uv run uvicorn docguard.api.app:app
```

打开 `http://127.0.0.1:8000` 上传 DOCX 并创建审核。也可参考 [Windows API 手工测试](docs/windows-curl-manual-tests.md) 或 [Linux 容器部署](deploy/README.md)。

```bash
uv run pytest -m "not integration"
uv run ruff check .
```
