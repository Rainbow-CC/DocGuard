# 内网模型占位符与后续适配

本包按要求保留占位符。安装、镜像导入、数据库初始化和健康检查不需要模型服务；实际审核必须在适配完成后验证。

## 配置入口

| 文件 | 必须修改的位置 | 含义 |
| --- | --- | --- |
| `.env`（从 `.env.example` 复制） | `DEEPSEEK_BASE_URL` | 内网服务的完整 API 基础地址，按服务约定是否包含 `/v1` |
| `.env` | `DEEPSEEK_API_KEY` | 只在内网本机填写凭据，不提交到代码仓库 |
| `.env` | `DOCGUARD_DSH_PROVIDER` | DSH provider 标识，模板为 `deepseek-official` |
| `.env` | `DOCGUARD_DSH_MODEL` | 实际模型 ID |
| `runtime-routes.json` | 两条路由的 `backends.dsh.provider`、`model` | 内容审核和格式审核的实际运行绑定 |
| `dsh-settings.yaml` | `llm-pi-ai.providers`、`agent-default-model` | provider 凭据配置和默认模型 |

模板中的 `INTRANET_MODEL_HOST:PORT`、`INTRANET_MODEL_NAME`、`REPLACE_LOCALLY` 都需要替换。不要把它们当作能正常审核的默认值。当前已有两个 Skill，不需要另行安装。

## 场景 A：内网服务兼容当前 provider 的接口

保留 `deepseek-official`，填写 `.env` 的 `DEEPSEEK_BASE_URL`、`DEEPSEEK_API_KEY`，并同步修改三个文件里的模型名。此处 `deepseek-official` 是客户端协议实现的标识，不代表必须访问公网；地址通过环境变量传递给 DSH。该设置需要用你们的内网接口做实际调用验证，不能仅凭“OpenAI 兼容”名称认定所有工具调用、流式消息和图片格式都兼容。

注意：`runtime-routes.json` 里的路由绑定优先于 `.env` 的默认 provider/model；只修改环境变量可能仍调用旧模型。Compose 已挂载这两个配置文件，无需替换镜像即可更新现有 provider 的配置。

修改后在本目录运行（均为离线命令）：

```bash
docker compose --env-file .env -f compose.yaml config --quiet
docker compose --env-file .env -f compose.yaml up -d --force-recreate --no-build --pull never
docker compose --env-file .env -f compose.yaml logs --tail=100 docguard
```

## 场景 B：内网协议不兼容，需要自己实现 adapter

可以在内网实现一个协议转换服务，将接口转换为当前 DSH provider 可消费的 API；应用仍指向这个服务的内网地址。这种方案不需要修改 DocGuard 的任务/证据/结果交付逻辑。

如果选择扩展 DSH 的 provider，需要在 DSH runtime 支持的 provider/plugin 配置层注册它，然后同步修改上述三个文件的 provider/model 绑定。`dsh-settings.yaml` 不能凭空实现一个不存在的 provider。新 runtime 或插件有依赖时，应在构建端预先打入镜像，再导出新的离线镜像，目标机不执行联网安装。

如需要修改 DocGuard 对 SDK 的接入，源代码入口是：

- `src/docguard/adapters/agents.py`：`DshAgentGateway.execute_attempt()`、`continue_attempt()`，负责 SDK 启动、会话和运行时 provider/model 传参。
- `src/docguard/settings.py`：环境变量读取。
- `src/docguard/services/runtime_routes.py`：路由到运行时模型的解析。
- `src/docguard/services/skill_sets.py`：每个审核 Agent 的 Skill 隔离配置。
- `src/docguard/services/preprocessing.py`：没有视觉 Key 时暂存 PNG 给 DSH 内容 Agent，不经过视觉缓存。

上述路径是源码仓库路径；本部署包不要求在内网编辑源码。若修改应用代码，需要在构建端重建并重新导出镜像，单纯修改 `.env` 不会更新镜像中的 Python 代码。

adapter 必须保留工具调用和多轮会话能力，使 Agent 能读输入、看图、运行校验脚本并交付 findings 文件；只返回一段聊天文本不能替代 DocGuard 的结构化交付。图片路径不会由模型服务自动读取，需要 DSH 工具将图片内容传入支持视觉的模型。验证一份带图片的真实文档，确认输出及证据引用，而不只是检查 `/healthz`。
