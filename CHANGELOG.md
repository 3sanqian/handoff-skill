# 更新记录（CHANGELOG）

本项目按“安全可控 → 文件处理 → 锁与状态 → 协作入口 → 智能与体验”五个阶段迭代，全部只面向 Windows。

## 1.0.0（阶段 5：智能与体验）

### 新增
- **结构化摘要**（决策 / 文件 / 待办）：`handoff summary [任务] [--json]`；调度提示词里自动带上本任务摘要，
  历史太长时可先看摘要再读原文（`handoff/summarize.py`）。
- **token 预算**：`runners.json` 顶层 `prompt_token_budget`（默认 8000，0=不裁剪）；超预算时依次裁剪摘要与历史，
  固定部分（身份 / 本轮要求 / 协作约束）优先保留。GUI「工具」页可查看该设置。
- **任务搜索**：`handoff search <关键词> [--json] [--include-deleted] [--limit N]`，搜索任务名 / 结论 / 产物 /
  任务备注 / 共享上下文；GUI 侧边栏新增搜索框实时过滤任务列表；HTTP 接口新增 `GET /search?q=`；MCP 新增
  `handoff_search` 工具。
- **旧格式与 OCR**：旧版二进制 `.doc/.wps/.ppt/.dps/.et` 尽力提取可读文字（提取不到再提示另存，原件始终保留）；
  图片 `.png/.jpg/...` 支持可选 OCR（安装 `Pillow + pytesseract + Tesseract` 才启用，`HANDOFF_OCR_LANG` 可设语言）。
- **完成提醒**：后台任务结束且主窗口不在前台时响铃并写日志（`gui_state.json` 里 `"notify": false` 可关闭）。
- **并发测试与 CI**：新增多线程抢同一任务、并行写事件、并发收件箱测试；`.github/workflows/ci.yml` 在
  windows-latest 上跑全量测试 + CLI 冒烟。
- **OpenAI 兼容接口直连 runner（`type: "openai"`）**：纯标准库 `urllib` 调 `/chat/completions`
  （默认 DeepSeek：`base_url=https://api.deepseek.com`、`model=deepseek-chat`）；Key 只从环境变量读
  （`api_key_env` 只存变量名，`save_runner` 拒绝任何明文密钥字段，错误信息脱敏），缺 Key/401/429/
  连接失败/非 JSON 都有中文提示；`doctor --runners` 只做本地校验不联网；GUI 添加工具新增 `openai` 类型
  与「DeepSeek 直连」预设（接口地址 / 模型 / Key 环境变量三栏）；`estimate_for_run` 对它不启用空闲超时。
- **附件按目标工具能力分流投喂**：`AttachmentBatch` 的 item/done 事件新增结构化 `attachments`
  （`name/path/text/truncated/ok`）与 `path/text/truncated`；GUI 附件卡片保存原件绝对路径与提取文字，
  `run_task(..., files=...)` / `run --file PATH` 传递附件；`workbuddy` 提示词只给「附件清单 + 绝对路径」
  （不塞正文，让它直接读原件），`command`/`openai` 仍给提取出的正文（`【附件：名】／原件路径／内容`）；
  附件不再拼进任务说明文字，支持预置 `text` 与总字数截断、缺原件提示。
- **多工具自动串联（`run --with A --with B`）**：整条链只认领一次、共用一个 token/租约；每棒完成即
  `append_thread_turn`，下一棒自动读到上一棒产出并附接力说明；最后一棒结论写 `result`，返回结构新增
  `runners`/`rounds`；任一棒失败/超时/手动停止立即 release + note 且后续不跑；每棒超时取各自配置
  （显式 `--timeout` 则统一），默认 `--ttl` 覆盖各棒超时之和 + 120。

### 改进
- **估时改为纯本地规则＋历史校准，取消 AI 估时**：不再每点一次执行就为主控单独开一个 DSH/WorkBuddy 会话要 JSON。
  规则：基数 300 + 工具启动（DSH 60 / WorkBuddy 30）+ 说明字数（×1.5，封顶 600）+ 附件大小（每 500 字 30、每文件 30）
  + 动作词（命中 +120），下限 300、上限 1800，按 30 秒向上取整。真实耗时记入 `.handoff/estimate_history.json`
  （按 工具+任务+说明特征，重启保留），下次取 `max(规则值, 上次实际耗时×1.5)`，连续超时自动放宽。
  主控 AI 设置只保留不参与估时，`estimate_task()` 仅留作库 API。
- **空闲超时 + 执行中自动续租**：命令型工具 120 秒没有任何 stdout/stderr 输出即判定卡死并终止
  （`run --idle-timeout 秒` 可调，0=关闭）；DSH 不流式输出，自动不启用空闲超时，靠总超时兜底。
  `run` 执行期间后台按 `max(30, min(300, 租约/3))` 秒自动发 heartbeat，长任务不会因 900 秒租约过期被抢。
  超时失败提示会说明“下次按上次实际耗时×1.5 自动放宽”。
- **拖入附件改成 WorkBuddy 式附件卡片**：输入框上方显示 `▤ 文件名 ×` 小卡片，不再把整篇文档正文倒进输入框；
  提取出的正文在后台保留，点「认领并执行」/追加提问时才随任务拼进提示词（支持队列追加时同样携带），
  发完自动清空卡片；点 `×` 只移出本条输入（原件仍在 `attachments\`），切换任务自动清空旧卡片；
  「附件管理…」按钮同步改为「引用到本条输入」。
- **旧 DSH 配置自动兼容**：`runners.json` 里若 DSH 的 `argv` 只有 `dsh.cmd`（没有 `headless` / `--profile`），
  运行时自动补 `headless -`（`prompt_via=arg` 补 `headless`），修复新版 DSH 报 `--profile <name> is required`；
  `doctor --runners` 会提示此配置已自动补全，已有显式参数的配置不受影响。

### 阶段 4：协作入口（MCP / HTTP / CLI / 会话续聊）
- `handoff mcp --as <身份>`：MCP stdio 服务（11 个工具：status / task / inbox / claim / heartbeat / result /
  release / note / veto / await / search）。
- `handoff serve [--port 8765]`：本地 HTTP 接口，只允许监听 127.0.0.1 / localhost（拒绝对外网开放）。
- `handoff await [任务] --as <身份> [--timeout 300] [--claim]`：等待新事件或等任务可认领，支持阻塞轮询与超时退出码 1。
- `handoff attach --as <身份> [--runner X] [--task X] [--write 文件]`：生成标准接入模板（规则 + 命令 + 当前状态）。
- `handoff doctor --runners`：逐个检查 runners.json 里工具配置/程序是否存在/DSH 提示。
- WorkBuddy 会话续聊：runners.json 里 workbuddy 工具可设 `"keep_session": true`（GUI「添加工具」对话框有开关），
  同任务下一轮自动 `session/load` 续聊并把会话 id 记在 `.handoff/taskmeta/<任务>.json`；默认仍不留会话文件。

### 阶段 3：锁与状态
- 事件日志锁：Windows 用 `msvcrt.locking` 系统字节锁（进程崩溃自动释放），回退模式带 owner token/PID 校验。
- 任务元数据（产物文件夹位置、会话 id）放进工作目录 `.handoff/taskmeta/`，旧 `gui_state.json.out_dirs` 自动迁移；
  `gui_state.json` 只保留本机偏好，读写加锁并原子替换。
- 彻底删除改为**标记删除**：追加 `purge` 标记，原事件行保留在日志里不再显示，token 计数不回退，产物文件删除。

### 阶段 2：文件处理
- 拖入/选择附件后台复制与解析，带进度条与取消；解压总大小 / 单成员 / PDF 页数上限与异常隔离。
- 任务附件管理界面：查看、打开文件/文件夹、添加到说明、删除。

### 阶段 1：安全与可控
- 停止任务按钮（终止进程树并释放租约）、关窗确认、权限确认弹窗显示将改文件清单并在改动前自动备份。
- WorkBuddy 默认权限恢复 `default`。

## 0.1.0
- 初始版本：事件日志 + 租约令牌 + 自动压缩 + WorkBuddy/命令调度 + 图形界面。
