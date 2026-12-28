---
name: handoff
description: 多 AI 工具任务交接协议与调度台。当需要在 WorkBuddy、DSH、Claude Code、Cursor、Codex 等多个 AI 工具之间共享任务状态、接力协作、按目标能力分流附件、自动串联多工具时使用。提供事件溯源状态、租约令牌防并发、游标收件箱、OpenAI 兼容接口直连（DeepSeek）、GUI 与命令行两种界面；纯 Python 标准库、无守护进程、不联网。
agent_created: true
---

# handoff

让不同 AI 工具在同一个工作目录里共享任务状态、接力完成任务的命令行工具与桌面应用。

- **命令行版**：`handoff.exe`（或 `python -m handoff`）
- **图形界面版**：`handoff_gui.exe`（或 `python -m handoff gui`）

## 核心机制

- **单写者事件日志**：每个工具只写自己的 `.handoff/events/<actor>.jsonl`，状态由纯函数从事件流推导（事件溯源）。
- **租约 + 令牌**：`claim → heartbeat → result/release`，token 递增、过期可抢，防止并发冲突。
- **游标收件箱**：工具只看别家写入的新事件，不重复处理。
- **共享上下文**：`artifacts/<任务>-thread.md` 只追加不覆盖，跨工具接力靠它。

## 常用命令

```powershell
handoff init                 # 建 .handoff/、artifacts/、生成 AGENTS.md
handoff inbox --as 工具名     # 看别人离开后的新进展
handoff claim <任务> --as 工具名 --ttl 900
handoff result <任务> --as 工具名 --token 1 --text "结论" --artifact artifacts/x.md
handoff summary [任务]        # 结构化摘要（决策/文件/待办）
handoff search <关键词>       # 搜索任务
handoff run <任务> --with A --with B   # 多工具自动串联
```

## 接入 AI 工具

1. `handoff init` 生成 `AGENTS.md`，任何能跑命令的工具读它就知道流程。
2. 复制 `runners.example.json` 为 `runners.json` 并按需配置：
   - `command`：任意本地可执行程序（如 DSH 无头 CLI）
   - `workbuddy`：WorkBuddy（ACP 协议）
   - `openai`：OpenAI 兼容接口直连（如 DeepSeek，Key 只从环境变量 `DEEPSEEK_API_KEY` 读，绝不落盘）

完整说明见 [README.md](./README.md)。
