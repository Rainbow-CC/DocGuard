# DocGuard Windows API 手工测试

先按 [README](../README.md) 安装依赖、配置模型密钥、初始化 SQLite 并启动服务。在 PowerShell 中运行：

```powershell
$base = "http://127.0.0.1:8000"
$upload = curl.exe --fail-with-body -s -F "file=@C:/docs/architecture.docx" "$base/api/v1/agents/reviewer/uploads" | ConvertFrom-Json
$request = @{
    review_type_id = "technical-architecture"
    document = @{
        filename = $upload.filename
        content_sha256 = $upload.content_sha256
        source_uri = $upload.source_uri
    }
} | ConvertTo-Json -Depth 4
$task = Invoke-RestMethod "$base/api/v1/tasks" -Method Post -ContentType "application/json" -Body $request
Invoke-RestMethod "$base/api/v1/tasks/$($task.task_id)"
```

状态变为 `completed` 后下载报告：

```powershell
Invoke-WebRequest "$base/api/v1/tasks/$($task.task_id)/report.md" -OutFile "report.md"
```

如果任务失败，在详情中查看 `error` 和 `attempts`。图件转换警告位于任务证据包。启用 `DOCGUARD_ACTION_CHAIN_EXPORT_ENABLED` 后，`/api/v1/tasks/{task_id}/action-chain.md` 提供 ADK 工具调用列表。
