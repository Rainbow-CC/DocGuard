# 报告审核 Agent 扩展模板

本模板供平台工程师新增报告审核类型时使用；它不属于 Agent 的运行时输入。

新增的 Agent skill 应具有以下 front matter：

```yaml
---
name: docx-<report-type>-audit
description: 使用 DocGuard 通用 DOCX 证据流水线审核 <报告类型>，并原子交付结构化 findings。
---
```

## 固定流程

1. 将与 `SKILL.md` 中 `name` 同名的技能目录放在 `DOCGUARD_SKILL_ROOT` 下。
2. 把审核规则放入 `references/<report-type>/review-rules.md`。Agent 定义的 `skill_ref` 指定技能名，`rule_pack_ref` 设为 `<report-type>/review-rules.md`。
3. 使用 `load_skill_resource` 读取规则和 `references/finding-contract.md`。用 `read_audit_input` 从 offset 0 顺序读取全部证据。可通过 `read_visual_facts` 获取已有视觉反馈。
4. 调用 `submit_findings` 提交 findings。无发现时提交空数组。DocGuard 填充运行身份、验证证据并原子保存结果。
