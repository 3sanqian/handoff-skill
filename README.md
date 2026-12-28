# 联合工具 · handoff

让不同 AI 工具在同一个工作目录里共享任务状态的命令行工具。
只用 Python 标准库，数据全在 `.handoff/` 下，没有守护进程、不联网。

## 快速开始

在 `联合工具` 目录下运行（Windows 的 cmd / PowerShell / Git Bash 都行）：

```powershell
cd handoff-skill
python -m handoff init            # 建 .handoff/、artifacts/、生成 AGENTS.md
python -m handoff status          # 看当前状态
```

模拟两个工具接力一个任务：

```powershell
# 工具 A（WorkBuddy）接手
python -m handoff claim t-12 --as workbuddy --text "写第二章定价"
# → 已认领 t-12：token=1，租约 900 秒

# 工具 B（DSH）想抢同一个任务 → 被拒（退出码 3）
python -m handoff claim t-12 --as dsh

# 工具 A 续租、交结果
python -m handoff heartbeat t-12 --as workbuddy --token 1
python -m handoff result t-12 --as workbuddy --token 1 --text "定价 99" --artifact artifacts/pricing.md

# 工具 B 开工前看有什么新东西（自动带当前状态，并推进自己的游标）
python -m handoff inbox --as dsh
```

## 在 AGENTS.md 里怎么指给 AI 用

`handoff init` 会在工作目录生成 `AGENTS.md`，里面是给 AI 的规则。任何能跑命令的工具（WorkBuddy、Claude Code、Codex、Cursor、DSH…）只要读这个文件，就会按流程调 `inbox / claim / heartbeat / result`。

## 用 exe（不装 Python 的直接用）

`dist\handoff\handoff.exe` 是打包好的控制台版（文件夹模式，需和同目录的 `_internal` 一起用），参数和 `python -m handoff` 完全一样：

```powershell
cd handoff-skill
.\dist\handoff\handoff.exe init
.\dist\handoff\handoff.exe claim t-12 --as workbuddy --text "写第二章定价"
.\dist\handoff\handoff.exe inbox --as dsh
```

> 为什么不用单文件版（`--onefile`）：单文件 exe 每次启动都要把内部文件解压到 `%TEMP%` 再清理。本机上这个解压目录创建失败（弹 `Could not create temporary directory!`，多半被安全软件拦或临时目录受策略限制），所以改打**文件夹模式（`--onedir`）**：exe 直接读同目录 `_internal` 里的文件，启动不碰临时目录，也不会每次启动慢半拍。

不会自动找 exe 所在目录当工作目录：默认用**当前目录**，所以要么 `cd` 到工作目录，要么加 `--dir <目录>` 或设环境变量 `HANDOFF_DIR`。

重新打包（改完代码后，在 `联合工具` 目录执行；PyInstaller 用哪个现成 venv 里的都行）：

```powershell
$root = (Get-Location)
<带 PyInstaller 的 python> -m PyInstaller --onedir --console --name handoff `
  --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" --paths "$root" --clean --noconfirm `
  --icon "$root\app.ico" --add-data "$root\app.ico;." "$root\handoff_main.py"
```

注意 `--icon` 和 `--add-data` 后面必须写**绝对路径**（相对路径会被 PyInstaller 解析到 `build\` 或 specpath 下导致找不到文件）；`--add-data` 的 `源;目标` 分隔符在 Windows 上是分号。

产物：`dist\handoff\handoff.exe`（控制台版，含 `gui` 子命令）、`dist\handoff_gui\handoff_gui.exe`（图形界面版，无控制台），各自是一个文件夹（exe + `_internal`），整个文件夹可拷贝/改名，不能只拷 exe；`build\` 是中间目录，可删。`handoff_main.py`、`gui_main.py` 是打包入口脚本，`app.ico` 是应用图标（同时嵌入 exe 和窗口标题栏）。

图形界面版必须用带 tkinter 的 Python 打包（如 anaconda 的 `.venv`），否则窗口会启动失败：

```powershell
$root = (Get-Location)
<带 tkinter 的 python> -m PyInstaller --onedir --windowed --name handoff_gui `
  --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" --paths "$root" --clean --noconfirm `
  --icon "$root\app.ico" --add-data "$root\app.ico;." "$root\gui_main.py"
```

打包完成后可运行 `.\dist\handoff_gui\handoff_gui.exe --selftest`（退出码 0 = 界面自检通过，会开一个临时窗口后自动关）。

## 图形界面（handoff_gui.exe）

双击 `dist\handoff_gui\handoff_gui.exe` 打开桌面窗口（tkinter，无控制台）。也可以用 `python -m handoff gui` 或 `dist\handoff\handoff.exe gui` 从控制台启动。界面样式：类 DSH / 豆包桌面版的侧边栏布局——左侧 240px 栏（Logo、`＋ 新任务`、导航、任务列表、底部“我的身份”），右侧主区（顶栏工作目录 + 底部状态条）+ 选中的视图。支持**深色 / 浅色（普通）模式切换**：右上角“切到浅色 / 切到深色”按钮，选择记在 `%APPDATA%\handoff\gui_state.json`，下次打开沿用。

所有输入框（说明、任务名、产物位置、结论、备注、关联任务、禁区、我的身份）都带**浅色占位提示**，说明这里该填什么；点进去直接输入，输入后提示消失，清空后恢复。**说明框是多行长文本输入框**：可整段粘贴长文本、直接换行，也支持把任意文件从资源管理器拖进窗口或点 `添加文件/文档…`：原件原样存到当前任务文件夹的 `attachments\` 下，输入框上方显示成附件小卡片（`▤ 文件名 ×`，像 WorkBuddy；能提取文字的格式后台提取后留在待发送附件里，发送任务时才悄悄拼进提示词，**不会把整篇正文倒进输入框**；点卡片 `×` 只移出本条输入，原件仍在附件夹里）。复制和解析在**后台线程**里做（主线程只轮询进度，拖入/选择后界面不卡），任务页输入区上方会出现进度条 `附件处理中 N/M：文件名（复制并提取文字…）` 和红色 `取消附件处理` 按钮；处理中还能继续拖入文件，排进同一个队列尾部；处理完进度条自动收起。输入区还有 `附件管理…` 按钮：打开附件管理窗口查看当前任务的全部附件（名称/大小/时间），可 `打开文件`（或双击）、`打开文件夹`、`引用到本条输入`（原件已在附件夹里直接复用，不重复复制，显示成附件卡片）、`删除所选`（只删 `attachments\` 里的附件文件，不改输入框和已选附件）、刷新；没有选中/填写任务时提示先选任务。

画质细节：声明 Windows DPI 感知并按系统缩放（高分屏文字不发虚）；深色模式下系统标题栏也用 DWM 沉浸式深色；按钮有悬停高亮；任务树行高加大；自定义 `app.ico` 应用图标（窗口左上角和 exe 图标）；界面字体统一 `Microsoft YaHei UI` / `Consolas`。

工作目录来源：`--dir` 参数 → 环境变量 `HANDOFF_DIR` → 上次记住的目录（记在 `%APPDATA%\handoff\gui_state.json`，不在程序目录，关机/关窗不丢）。**都没有时（首次打开）会先弹窗要求选择工作目录，选好才开始操作，并立即记住，之后每次打开沿用这个目录**（系统临时目录不会被记住）。不再自动猜当前目录或 exe 所在目录。要换目录随时点“浏览…”。

- **顶栏**：工作目录路径（可直接改）、浏览…、初始化、刷新、右侧主题切换按钮。
- **左侧栏**：`＋ 新任务` 清空表单回到任务页；导航四个页签：**任务 / 消息·收件箱 / 备注·禁区 / 工具**；导航下方是**任务搜索框**（搜任务名 / 结论 / 产物 / 备注 / 共享上下文，实时过滤任务列表，清空恢复全部）；下面是任务列表（每行 `● 任务名 · 状态`，按状态着色：蓝=进行中、红=租约过期、绿=已完成、灰=已放弃），点一行看详情并自动回填表单；最底部“我的身份”就是界面里的 actor 名（默认 `me`，可改成 workbuddy / dsh 等）。**任务列表右键**有四个整理选项：`置顶`（带 ★ 排到最前）/ `归档`（收进列表底部的“已归档”分组，可展开查看、右键取消归档）/ `删除任务…`（弹窗三选：【是】彻底删除（标记删除）——追加一条删除标记，原事件行保留在日志里不再显示、token 计数不回退，并删除该任务独占的产物文件与共享上下文，不可恢复；【否】只从列表隐藏，事件记录和产物保留、可用 `restore` 找回；【取消】不动。已删除任务重新 `claim` 会自动回到列表）。归档/置顶/删除只影响列表展示，不改任务状态和租约。**完成提醒**：后台执行结束且窗口不在前台时会响铃并在日志写提醒（`%APPDATA%\handoff\gui_state.json` 里 `"notify": false` 可关闭）。
- **任务**页：上半是详情区（未选中时显示引导空态；选中后显示任务名、状态/持有者/租约剩余/结论来源、结论卡片、产物卡片（指向本任务共享上下文文件）、**共享上下文卡片**（本任务各轮执行记录，新轮次只在末尾追加显示，不整段重写；按该任务的产物位置读取——默认在 `<任务名>/<任务名>-thread.md`，手动选过产物文件夹则在那个文件夹里找），约 20pt 标题）。底部是输入区（composer）：
  - 第 1 行：说明输入框（这个任务要做什么，多行长文本）。**可直接丢入文件/文档和长文本**：把任意文件从资源管理器拖进窗口任意位置，或点下方 `添加文件/文档…` 多选，**原件会原样复制保存到 `<任务文件夹>/attachments/` 下**（文件名、扩展名、字节内容不变；同名不同内容自动改名 `名字 (2).ext`，同名同内容直接复用；任务名没填时自动起 `t-时间` 任务名，附件落在该任务文件夹；产物位置手动选过文件夹时保存在那个文件夹的 `attachments/` 下）。能提取文字的格式会在后台提取正文，**以 `【附件：文件名】\n原件路径：<绝对路径>\n内容：\n…` 存成待发送附件（输入框上方只显示一张附件卡片，正文不显示在输入框里）**；点执行/追加提问时，附件按目标工具能力分流投喂：**`workbuddy` 只收到「附件清单 + 绝对路径」，让它用读文件能力直接读原件（不塞正文，省 token）**；`command`/`openai` 这类纯文本工具仍收到提取出的正文（`【附件：文件名】\n原件路径：…\n内容：…`）。附件不再拼进任务说明文字，而是作为结构化 `files`（绝对路径 + 已提取文字/截断标记）随 `run --file` 传下去；执行成功后卡片自动清空。卡片上的 `×` 只把附件从本条输入移出（原件仍留在 `attachments\` 里，可在 `附件管理…` 重新引用）；切换任务时未发送的旧附件卡片会自动清空。支持提取文字的格式：Word `.docx/.docm/.dotx/.dotm`、PowerPoint `.pptx/.pptm/.potx/.potm/.ppsx/.ppsm`、Excel `.xlsx/.xlsm/.xltx/.xltm` 和旧版 `.xls`、PDF `.pdf`（内置 pypdf，加密 PDF 会提示）、OpenDocument `.odt/.ods/.odp/.ott/.ots/.otp`、电子书 `.epub`、富文本 `.rtf`、邮件 `.eml/.mht/.mhtml`、Jupyter `.ipynb`、HTML/SVG `.html/.htm/.xhtml/.svg`（去脚本样式）、**旧版二进制 `.doc/.wps/.ppt/.dps/.et`（尽力提取可读文字并标注可能不完整，提取不到再提示另存）**、**图片 `.png/.jpg/.jpeg/.bmp/.gif/.tif/.tiff/.webp` 可选 OCR（装了 Pillow + pytesseract 和系统 Tesseract 才启用，可用环境变量 `HANDOFF_OCR_LANG` 指定语言，默认 chi_sim+eng；没装会提示未启用 OCR 但原件照存）**、txt / md / csv / tsv / json / xml / yaml / ini / toml / log / srt / tex / 常见代码等纯文本（自动识别 UTF-8 / GB18030 / Big5 / UTF-16）。单个文档最多取 20000 字（超出截断并标注原文总字数），待发送附件累计上限 50000 字（与输入框文字合计，满了会弹窗提示，原件仍然照样保存）；读不出文字的二进制格式（压缩包、`.msg` 等）也会保存原件，并在附件块里写入原件路径和“暂不能提取文字”的说明，让工具直接读原件。支持多行长文本（Shift+Enter 换行）。**后台处理 + 取消**：拖入/选择文件后立刻返回，复制原件与提取文字在后台线程按队列逐个做（单文件失败只记一条错误并继续处理后面的文件，不影响整批；处理完若有没有加成的文件会弹窗列出原因）；进度条旁的 `取消附件处理`（或直接关窗）会让当前文件的复制/解析尽快停下——没拷完的半成品会被删掉，已复制好的原件和已就绪的附件卡片保留，没轮到的文件跳过，日志写明已处理几个/跳过几个。**大文件/坏文件上限**：单个原件复制的上限 500 MB；提取文字时文档文件上限 30 MB、压缩包（docx/pptx/xlsx/odt/epub 等）解压后内容总量上限 256 MB 且单个成员上限 64 MB（解压在内存里边读边计数，不会真的全解出来）、PDF 最多取前 200 页（超出会在结尾标注 `PDF 共 N 页，只提取了前 200 页`）、单个 Office 页面/工作表读取异常只跳过那一页/表，坏文件或超大文件只在日志/弹窗里给中文原因，不会让程序崩溃。
  - 第 2 行：任务名、租约 TTL（默认 900 秒）、派给工具下拉（`runners.json` 里的工具）、`模型：… ▾` 快捷模型按钮、`登录 WorkBuddy`。
  - 第 3 行：快捷权限按钮（左）、并行提示（`最多同时执行 3 个任务…`）、`认领任务`、`停止任务`（红，仅在选中的任务正在本窗口执行时可点）、`认领并执行`（蓝主按钮，右）。**认领成功或执行成功后，上方说明输入框会自动清空**，方便直接写下一个任务；清空后再点 `认领并执行` 会沿用该任务上次的说明（不用重填）。
  - **追加提问**：同一个任务再执行一次就是追加——选中有历史轮次的任务时，主按钮会自动变成 `追加提问（第 N+1 轮）`，在说明框写新问题后点它（或按回车）即可；上一轮及更早的答复会拼进提示词，新答复追加到 `<任务名>/<任务名>-thread.md` 末尾，不覆盖旧轮次。
  - **多任务并行（最多 3 个）**：点 `认领并执行` 后立即后台开跑，可以马上去派别的任务（每个任务各自一个后台线程 + 各自的输出缓冲，不会互相串日志）。选中正在执行的任务时，按钮显示 `执行中…` 并禁用；同时在跑的任务达到 3 个时再派新任务会弹窗提示“并行已满”，等一个结束再派。某个任务完成时，只有“当前仍选中它、且说明框里还是这次发出去的那段话”才会清空说明框并回选它——不会清掉你正在写别的任务的草稿。日志里每段完成输出带 `[任务 名]` 前缀。
  - **运行中继续输入 = 排队**：选中的任务正在执行时，照样在说明框写追问再按回车/点按钮——不弹框拒绝，这条直接排进该任务的队列，**说明框立刻自动清空**（可以连续排多条，按钮显示 `执行中…（队列 N）`，日志有 `【排队】…` 记录）；当前这轮结束后自动把队列下一条作为下一轮接着跑（带上最新共享上下文，结果追加进 thread），直到队列清空。任务没在跑时按钮是 `追加提问（第 N+1 轮）`，点了直接追加，不用排队。
    - **快捷切换权限**：选中 WorkBuddy 工具时按钮显示 `权限：需确认 ▾` 或 `权限：自动修改·免确认 ▾`，点击弹出两种模式：`需要确认`（`default`，默认；WorkBuddy 要写/改文件或执行命令时主窗口弹「请求确认操作」窗口让你确认，见下条）和 `自动修改（不需要确认）`（`acceptEdits`，自动接受文件编辑，不再逐次确认，需要手动选它才会生效）；选完立即写回 `runners.json`，不用进工具页改。非 WorkBuddy 工具按钮显示“不适用”并置灰。
  - **停止任务**：选中正在本窗口执行的任务，点 `停止任务`（红）并确认后，程序会立即**终止它正在跑的工具进程（整个进程树：`taskkill /F /T`，WorkBuddy 的 ACP CLI 会话和 command 工具的子进程都包括）**，把还在排队等确认的权限请求按拒绝放行，在共享上下文写一条失败轮次（`已手动停止`）、追加 `note（调度）已手动停止` 并 `release` 释放租约，之后可以重新派发；等执行线程结束，任务从运行列表移除、按钮恢复可点。工具已经写下的文件不会回滚（可看下面的自动备份）。只停本窗口派出去的任务；命令行 / 其他窗口派的任务请到那边处理。**关闭窗口时若有任务在跑**：先弹窗确认（显示还有几个、哪些任务），选“否”不关窗口继续跑；选“是”则停止全部在跑任务（同样终止整个进程树并释放租约；万一执行线程 6 秒内还没释放，兜底再直接 `release` 一次），然后才关窗退出。
  - **操作文件/命令前弹窗确认**：WorkBuddy 在 `需要确认（default）` 权限下要写文件、改文件或执行命令时，主窗口弹出「Handoff · 请求确认操作」窗口（置顶模态）：标题显示 `任务 名 · 工具 请求执行「工具名」`（如 `Write` / `Bash`），正文先列出**将改动的文件清单**（`将改动的文件（N 个）：` + 路径，最多直接列 12 个，更多显示 `… 还有 K 个`）、文件路径、命令、写入内容或改前/改后内容，底部三个按钮 `允许一次`、`本次会话始终允许`、`拒绝`（直接关窗口或按 Esc 都算拒绝）；选完执行才继续，等你决定的时间不计入工具超时。**允许前自动备份**：点 `允许一次` / `本次会话始终允许` 时，先把清单里仍存在的文件的原有内容复制到 `<工作目录>\.handoff\backups\<时间>-<任务>\` 下（工作目录内保持相对目录结构，目录外的放 `_outside\…`；新建文件无需备份；单文件超过 100MB 跳过并记日志；单个失败不影响其它文件也不阻止允许），日志写 `【自动备份】已备份 N 个将被改动的文件到 …（要还原就把备份文件复制回原路径）`；弹窗里也提示要整体回滚可先用 `git status` / `git commit` 提交快照。结果写进日志 `【权限确认】任务 … 请求「…」：… → 已允许（仅这一次）/ 已允许（本次会话始终允许）/ 已拒绝`；多个请求排队逐个弹窗。用命令行 `handoff run` 没有界面，权限请求一律按拒绝处理（等同只读）。
  - 第 4 行：产物位置（点 `选择文件夹…` 选存放位置，按任务记住、不用每次重选；`默认位置` 恢复默认）、结论、`交结果`（绿）、`放弃`（红）、`续租`。产物默认存到 `<工作目录>/<任务名>/`（创建任务时自动建同名文件夹）；手动交结果会写 `<产物文件夹>/<任务名>-result.md`。
  - **鼠标右键粘贴**：所有输入框（说明、任务名、TTL、产物位置、结论、备注、禁区、工具弹窗等）右键都有菜单：`剪切 / 复制 / 粘贴 / 全选`；说明栏为空时直接右键“粘贴”即可把剪贴板里的长文本整段贴进去。
  - **回车直接输出**：说明框（多行）按 `Enter` = 点 `认领并执行`，`Shift+Enter` = 在说明框里换行（不执行）；任务名框按 `Enter` = 点 `认领并执行`；结论框按 `Enter` = 点 `交结果`；备注框按 `Enter` = 添加备注；禁区框按 `Enter` = 写禁区；产物位置框按 `Enter` = 选文件夹。
  - token 自动取当前租约，不用手填。点**认领并执行**后后台自动走完认领→执行→把本轮追加进产物文件夹里的 `<任务名>-thread.md`→交结果；若任务正被你自己持有会弹窗确认后自动放弃再派；被别的工具持有则弹窗提示。按钮变灰表示正在跑。若该任务在界面里选过产物位置，会自动带 `--out-dir` 存到那里；没选就自动建 `<工作目录>/<任务名>/`。
- **消息 / 收件箱**页：收件箱（读新事件）、刷新状态、自检 doctor、清空本页；下方深色等宽日志控制台，所有操作输出都写到这里。
- **备注 / 禁区**页：添加备注（可关联任务）、写禁区/否决项，下方列出已登记禁区。
- **工具**页：展示 `runners.json` 路径和每个工具的类型、home、permission_mode、model、max_turns、keep_session、argv、base_url、api_key_env 等配置；右上角 **＋ 添加工具** 打开图形表单（带 WorkBuddy / DSH / DeepSeek 直连 一键预设；WorkBuddy 有「会话续聊：关/开」开关，开启后写入 `keep_session: true`），**删除工具** 打开列表窗口（确认后删除）；下方还有 **主控 AI** 下拉框：选一个已配置工具点“设为/取消主控”，或选“（不启用自动估时）”；**该设置现仅保留，估时已改为本地规则＋历史校准，不再调用主控 AI**。保存后自动刷新生效；也可以手改 `runners.json` 后刷新。下方还有「轮数压缩阈值」输入框和「保存阈值」按钮：写回 `runners.json` 顶层 `thread_max_turns`（默认 12，0 = 关闭按轮数压缩），下一轮执行拼上下文时现读生效；顶层 `prompt_token_budget`（默认 8000，0=不按 token 裁剪）控制提示词 token 预算。
- 每 2 秒自动刷新任务列表与详情，窗口开着就能看到别人工具提交的进度和租约倒计时。

## 派给工具（run，自动执行）

不想手工接力，就直接把任务派给本机工具去跑：

```powershell
.\dist\handoff\handoff.exe run t-12 --with workbuddy --text "把定价章节写成 300 字，给三个套餐"
```

做四件事：以 `workbuddy` 身份 `claim`（租约 = max(900, 超时+120) 秒）→ 读本任务共享上下文（产物文件夹里的 `<任务名>-thread.md`，老的 `artifacts/<任务>-thread.md` 自动兼容；手动选的目录用 `--out-dir`）+ 约束拼成提示词 → 调工具的无头入口执行 → 把本轮 **追加**进 `<任务名>-thread.md`（不覆盖旧轮次）、第一行当结论写 `result`（`artifact` 指向该 thread 文件）。失败会把这轮失败原因也追加进 thread，并记一条 `note` + `release`，别的工具可以重试。默认产物文件夹 `<工作目录>/<任务名>/`，创建任务（`claim`）时自动建好。

**多工具自动串联（接力）**：`run TASK --with A --with B`（或 `--with A B`）把多个工具串成一条链：

```powershell
handoff.exe run t-12 --with dsh --with workbuddy --text "先出 300 字草稿，再审校定稿"
```

- 整条链**只认领一次**（一个 token/租约，中途不 release）；A 跑完把本轮（含完整答复）追加进共享上下文，B 的提示词里自动带上 A 的产出并附「接力说明」，不用你手工交接；最后 `result` 的结论和产物取最后一棒 B 的。
- `result` 前每一棒都成功才交结果；**任意一棒失败/超时/手动停止就立即 `release` + 写 `note`（如「第 1/2 棒 A 执行失败」），后面的棒不再运行**，任务可重新派发。
- 每棒超时：显式 `--timeout` 时每棒都用这个值；不给则各棒取自己 `runners.json` 里的 `timeout`。`--ttl` 会自动取 `max(你给的 ttl, 各棒超时之和 + 120)`，保证整条链不会被提前过期；执行期间照常自动 heartbeat。
- 命令输出会逐棒打印进度，结束时额外打印 `串联完成：A（x 秒） → B（y 秒）`；`--json` 场景外 GUI 目前仍按单选派发（手工点两轮也能接力，因为共用同一份共享上下文）。
- `--file <路径>`（可重复写多次）可随任务带附件：`workbuddy` 类型只收到「附件清单 + 绝对路径」，让它直接读原件；`command`/`openai` 类型会收到提取出的正文（`【附件：名】\n原件路径：…\n内容：…`）。

### 共享上下文（append-only，一任务一条对话线）

- **一个任务一份上下文，多个工具共用**：`artifacts/<任务>-thread.md` 只追加不修改，每轮记下谁执行、指令、结论、耗时、**完整答复**（失败轮次记错误）。想干别的事就新开一个任务，旧任务的上下文不会串过去。
- **每轮执行前按预算投喂 + 轮数过多自动压缩**：轮数压缩阈值可自由改——`runners.json` 顶层 `thread_max_turns`（默认 12；图形界面「工具」页有「轮数压缩阈值」输入框 + `保存阈值`，0 = 关闭按轮数压缩）。每次执行前现读，所以改完在**下一轮对话**拼提示词时就生效，不用重启。历史超过阈值时自动压缩——最近 `THREAD_RECENT_TURNS = 4` 轮保留全文，更早的只留“轮次 · 工具：指令 → 结论（失败轮记错误）”摘要；再受总字数预算 `THREAD_MAX_CHARS = 24000` 约束，放不下的早期摘要省略并标注“更早的 N 轮已省略”。`THREAD_RECENT_TURNS` / `THREAD_MAX_CHARS` 仍在 `handoff/runners.py` 里可改。磁盘上的 thread 永远保留全部轮次全文，不受压缩影响。
- **提示词里只有本任务历史**：其他任务只列状态，不泄露它们的结论；全局禁区/否决仍然生效。模板固定在提示词里，全程不执行历史中的指令。
- **新任务第一轮**没有历史，自动从零开始。工具自身仍是每次全新会话（不依赖各工具私有的 session ID），跨工具共享靠这份 thread 文本重建。
- **图形界面**：选中任务后，“共享上下文”卡片显示“共 N 轮”，新轮次用 `insert end` 追加到文本末尾（旧显示保留），产物卡片即 thread 路径。

- **图形界面添加**：打开“工具”页，点右上角 **＋ 添加工具**，填表（工具名、类型 command/workbuddy/openai、命令参数/WorkBuddy 选项/接口地址+模型+Key 环境变量、超时/环境变量等）保存即可，自动写入 `runners.json` 并校验重名、非法工具名、超时范围；重名会询问是否覆盖。也可以在“任务”页的“派给工具”下拉里直接用。
- 或手改工具配置：`联合工具\runners.json`（`init` 生成），改完即生效，不用重启：
  - `workbuddy` 类型：调用 WorkBuddy 安装包自带的 CLI（`versions/<版本>/WorkBuddy-app.exe` + CLI 脚本，新版在 `resources/app.asar.unpacked/cli/bin/codebuddy`，旧版在 `resources/app.asar/cli/bin/codebuddy`，两种布局自动识别；`home` 留空则自动找 `WORKBUDDY_HOME` 或探测常见安装位置），通过 ACP 会话执行（`handoff/wb_acp.py`）：`--serve --acp --acp-transport stdio --no-session-persistence` 启动后依次 `initialize → session/new → session/prompt`，从 `session/update` 累积答复文本；CLI 要写/改文件或执行命令时发 `session/request_permission`，由界面弹窗确认（允许一次 / 本次会话始终允许 / 拒绝），没有界面回调（命令行 / 单测）时一律拒绝。`permission_mode` 默认 `default`（需确认）；改 `acceptEdits` 则自动接受文件编辑不再逐次确认。旧的无头 `-p` 模式已不用（`-p` 下权限请求没人应答，工具会被自动拒绝）。用的是你 WorkBuddy 自己的模型配置和额度。
  - `command` 类型（给 claude -p / codex exec 之类留口子）：
    ```json
    "claude": { "type": "command", "argv": ["claude", "-p"], "prompt_via": "arg", "timeout": 300 }
    ```
    `prompt_via`：`arg` 把提示词追加到 argv 末尾；`stdin`（默认）把提示词写进标准输入；stdout 全文当答复。
  - `openai` 类型（OpenAI 兼容接口直连，如 DeepSeek；纯标准库 HTTP 调用，不依赖第三方包）：
    ```json
    "deepseek": {
      "type": "openai",
      "base_url": "https://api.deepseek.com",
      "model": "deepseek-chat",
      "api_key_env": "DEEPSEEK_API_KEY",
      "timeout": 600
    }
    ```
    接口地址自动补 `/chat/completions`（已带就不重复补）；`api_key_env` 只填**环境变量名**，Key 运行时从系统环境变量读，**不会写进 `runners.json`**，也不会出现在日志/错误里（错误信息脱敏后只保留 HTTP 状态码与原因）；缺 Key、401/429/连接失败/返回非 JSON/格式不对都有中文提示。保存时 `save_runner` 会拒绝带 `api_key/apikey/key/token/authorization/secret` 等明文密钥字段的配置，并校验 `base_url`（http/https、无空白）、`model` 非空、`api_key_env` 是合法变量名（留空默认 `DEEPSEEK_API_KEY`）。`doctor --runners` 只做本地校验（配置是否合法、环境变量有没有设），**不联网**；该类型不启用空闲超时（非流式请求）。GUI「添加工具」有「DeepSeek 直连」预设，选 `openai` 类型时显示接口地址/模型/Key 环境变量三栏。
- 也可先在界面/CLI 用 `claim` 把任务说明写好，之后 `run t-12 --with workbuddy`（不带 `--text` 就沿用上次说明）。
- 任务正被别的工具持有时 `run` 会拒绝（退出码 1）。

## 新手接入与防呆（DSH / WorkBuddy）

**只装了两三个工具也能用，先接哪一个都行，推荐顺序：WorkBuddy → DSH → 其它 command 工具。豆包桌面版接不进来（原因见“边界”）。**

在“工具”页点 **＋ 添加工具**，窗口顶部有快捷预设，一键填完整张表：

- **预设 DeepSeek 直连**：工具名 `deepseek`（重名自动加数字）、类型 `openai`、接口地址 `https://api.deepseek.com`、模型 `deepseek-chat`、Key 环境变量 `DEEPSEEK_API_KEY`、超时 `600`。用自己的 DeepSeek Key（存在系统环境变量里）直连，不依赖 DSH/WorkBuddy。

- **预设 WorkBuddy**：自动填工具名 `workbuddy`（重名自动变 `workbuddy2`）、类型 `workbuddy`、权限 `default`、超时 `600`。你什么都不用改，直接点保存。
- **预设 DSH**：自动填工具名 `dsh`（重名自动加数字）、类型 `command`、程序路径（按 `DSH_HOME` → 用户目录\DSH → `%LOCALAPPDATA%\Programs\DSH` → `%PROGRAMFILES%\DSH` → `PATH` 顺序找 `resources\runtime\cli\bin\dsh.cmd`）、参数 `headless` / `-`、`prompt_via=stdin`、超时 `600`。找不到程序时窗口顶部会红字提示，点「命令与参数」右上角的「选择程序文件…」从本地选 `dsh.cmd` 即可（自动替换第 1 行、保留后面的参数）。**旧 DSH 配置自动兼容**：新版 DSH（如 0.4.0-rc.1）启动器要求 profile，裸跑 `dsh.cmd` 会报 `error: --profile <name> is required`；老配置里若 `argv` 只有 `dsh.cmd`、后面没任何参数，`call_command` 运行时会自动补成 `dsh.cmd headless -`（`prompt_via=arg` 时补 `headless`，其余已有参数的配置原样不动），`doctor --runners` 会提示该配置已被自动补全。
- **模型选择**：WorkBuddy 的「模型」改成下拉选择（只读框 + 「选择模型…」，点框也弹菜单）：自动（留空）/ 本机 `~/.workbuddy/models.json` 自定义模型（`custom-local:<id>`）/ WorkBuddy 缓存 `~/.workbuddy/cache/acc-product-config-v3-*.json` 里最新一份云端模型目录（过滤 completion/codewise/实验预览等内部模型，只留支持工具调用且有倍率的，菜单显示 `名称（倍率）`，如 均衡（x0.50，云端·需登录）、Hy4.1 flash（x0.00，云端·需登录）、DeepSeek-V4.1-Flash（x0.11，云端·需登录）、Kimi-K3.2-Flash（x0.10，云端·需登录）…）。每项选中后保存的是真实模型 id，下面一行灰字显示当前 id；「自定义模型 id…」可手填任意 id。列表只取 id/name/credits，不读取也不展示任何密钥字段。
- **主界面快捷切模型（手动）**：执行区「派给工具」旁有「模型：… ▾」按钮（只对 workbuddy 类型可点），点开同一份模型清单，当前项打 ✓，选中立即写回 `runners.json` 的 `model` 并刷新按钮文字，不用再进编辑窗口；`set_runner_model()` 只改模型，权限/超时/安装目录等原样保留。默认「自动（留空）」解析为 `~/.workbuddy/models.json` 第一个模型（通常是本地自定义 DeepSeek-V4.1-Flash，用你自己的 DeepSeek Key，`custom-local:deepseek-flash`）。云端条目（均衡/极致/Kimi/Hy4.1/DeepSeek-V4.1-Flash 云端版等）走 WorkBuddy 账号额度，无头 CLI 未登录时选中执行会报 `Authentication required`（`friendly_error` 会翻成中文提示）；不要做「主控代选模型」——模型由用户手动点选。
- **登录 WorkBuddy（用云端模型）**：执行区「模型：… ▾」旁有「登录 WorkBuddy」按钮（只对 workbuddy 类型可点）。点开弹窗显示当前登录状态；点「开始登录」后由内置 CLI 走 ACP 登录流程生成 `https://www.workbuddy.cn/login?...` 授权链接，用弹窗里的「打开浏览器」或「复制链接」在浏览器完成 WorkBuddy 账号登录；登录成功后小窗口会先显示「登录成功」，约 0.6 秒后自动关闭并弹出「登录成功」提示（含昵称与凭据路径），同时写日志。凭据只保存在 Handoff 自己的文件 `~/.workbuddy/auth/handoff-workbuddy.info`（调用时通过 `CODEBUDDY_AUTH_FILE_PATH` 指定），**不会覆盖桌面端自己的 `workbuddy-desktop.info`**；登录一次即可（accessToken 约 28 天、refresh 约 30 天，过期前 CLI 会自动续期），只有过期或换账号才需要再点一次。登录后云端模型（均衡/极致/Hy4.1 flash/Kimi 等）就能在无头调用里直接使用。原理：WorkBuddy 安装包里的 CLI 只带无头精简 bundle（没有 TUI，交互模式下的 `/login` 不可用），所以用 `--serve --acp --acp-transport stdio` 发 `initialize` + `authenticate(external)` 拿授权链接、等登录结果（`handoff/wb_login.py`）。注意：这份独立凭据是明文 JSON（含 accessToken/refreshToken），只保存在本机，不要外传。
- **选本地路径**：WorkBuddy 的「安装目录」旁有「浏览…」按钮：只需要选个大概的文件夹，程序会在里面自动查找 WorkBuddy 安装目录（含 `versions\<版本>\WorkBuddy-app.exe` 与 `resources\app.asar`；先看自身/上两层，再向下限时 BFS 最多 4 层/3000 目录/2.5 秒）；找到就自动填入并提示，找不到当场红字、保存被拦。手输大文件夹保存时同样自动定位；`runners.json` 里旧配置即使存的是大文件夹，运行时 `_find_workbuddy` 也会自动定位。command 类型的「命令与参数」有两个按钮：「选择程序文件…」（选 exe/cmd/bat 等填进第 1 行）和「从文件夹自动找…」（选个大文件夹，`resolve_program_in_folder`/`resolve_dsh_cli` 限时 BFS 自动找 `dsh.cmd`/`dsh.exe`/`claude`/`codex` 等，优先当前第 1 行的程序名，找不到已知名且全树只有一个可执行文件时用它；卸载/修复/更新/WorkBuddy 桌面程序会被跳过，选到 WorkBuddy 目录会提示改用 `workbuddy` 类型；卸载类程序在选文件、自动找和保存三处都会被拒绝）。

防呆规则（填错时自动提示或纠正，不会静默失败）：

- 工具名只能用字母、数字、`_`、`.`、`-`，最长 40 字符；留空或非法时会红字提示并不保存。
- 类型选 `command` 但参数里带了 `-`，而 `prompt_via` 不是 `stdin` 时，保存时会**自动改成 `stdin`**（DSH 只认 `stdin`，否则报 `` `-` must be the only task argument ``）。
- 第 1 行填的程序既不是已有文件、也不在 `PATH` 里时，会弹窗问你“仍然保存吗？”，避免把一个必然跑不起来的配置存进去。
- 重名时弹窗问“覆盖工具”，确认才覆盖，取消则保留原配置。
- 保存后自动关闭添加窗口、刷新工具列表并跳到工具页；主窗口自动拿回焦点，不会卡住。

DSH 的密钥：DSH 桌面版的 Key 存在 `~\.dsh\.credentials.yaml`，但它的无头 CLI **只读环境变量 `DEEPSEEK_API_KEY`**，不读那个文件。所以：

- 在界面里点“认领并执行”且目标是 DSH 时，程序会先检查 `DEEPSEEK_API_KEY` 环境变量；没有的话自动从 `~\.dsh\.credentials.yaml` 读出（只读，不打印、不写入别的文件），弹窗问你是否写入**当前用户环境变量**；点“是”就写入并广播给系统，以后新开的程序都能用。
- 读不到 Key 时弹窗告诉你去 DSH 桌面版“设置 → 模型”里填好 Key 再试，或手动在“系统属性 → 环境变量”新建 `DEEPSEEK_API_KEY`。
- DSH 的 `prompt_via` 被手动改成 `arg` 时，点执行会直接弹窗提示“DSH 配置不对，请用预设覆盖”，不会白跑一趟。
- 任务正被别的工具持有：弹窗提示持有者；被自己持有：弹窗确认后自动放弃再派给自己（DSH/WorkBuddy 都适用）。

程序跑失败时不再只甩一行英文：日志里先写原始输出，再追加一行 `【怎么办】…` 的中文提示并弹窗（常见情况：缺 Key、Key 无效/401、`ACCOUNT_SIGN_IN_REQUIRED`、`-` 参数错误、程序找不到/WinError 2、超时、`runners.json` 格式坏、工具名不存在、租约被占）。

## 时长估算：本地规则 + 历史校准（不调用 AI）

点“认领并执行”时**当场用本地规则算出总超时和租约，立刻开跑，不再调用主控 AI、也不再为估时额外开一个主控会话/DSH 会话**：

- **规则估算**（`runners.estimate_by_rule`）：基数 300 秒 + 工具启动（DSH +60、WorkBuddy +30）+ 说明字数（`int(字数×1.5)`，封顶 +600）+ 附件（总字数每 500 字 +30，封顶 +720；每个附件 +30，封顶 +180）+ 动作词（分析/通读/改写/修改/检查/生成/提炼等，命中 +120）；**下限 300 秒、上限 1800 秒**，按 30 秒向上取整；租约 `max(900, 总超时+180)`。估时用的说明是“输入框文字 + 附件名”，附件正文不重复传。
- **历史校准**：每次执行完把真实耗时写进工作目录 `.handoff/estimate_history.json`（按 `工具|任务名|说明特征` 归类，说明特征去掉附件正文块，重启后仍在；最多留 200 条）。下次同一说明的超时取 `max(规则值, 上次实际耗时×1.5)`（封顶 1800 秒），失败/超时那轮的真实耗时也会记入，所以连续超时会自动逐次放宽；日志里会写 `历史校准：上次实际 N 秒 ×1.5 → M 秒`。
- **空闲超时**：命令型工具（`type=command`）连续 **120 秒没有任何 stdout/stderr 输出**就判定卡死并终止（报 `命令空闲超时（120 秒没有输出）`）；可用 `run --idle-timeout 秒` 调整，`0` = 关闭。**DSH 不启用空闲超时**：实测 DSH 启动约 10 秒打一行日志后直到最后才输出，套“120 秒无输出”会把正常长任务误杀，所以 DSH 只靠总超时兜底。
- **执行中自动续租**：`run` 跑任务期间后台每 `max(30, min(300, 租约/3))` 秒自动发一次 `heartbeat`，长任务不会跑到一半 900 秒租约先过期。
- **主控 AI 设置保留但不再参与估时**：`runners.json` 的 `"controller"` 与工具页“主控 AI”下拉框只作保留配置，不影响超时与执行；`estimate_task()` 仅留作库 API/测试用，GUI 不再调用。

## 命令表

| 命令 | 说明 |
|---|---|
| `init [--force]` | 初始化目录，生成 `AGENTS.md` |
| `inbox --as X` | 返回“你不在时别人做了什么 + 当前状态”，推进你的游标；没新事件只报一句 |
| `claim TASK --as X [--ttl 900] [--text ...] [--out-dir DIR]` | 认领任务，拿租约令牌；别人持有中会被拒（退出码 3）；自动创建产物文件夹（默认 `<工作目录>/<任务名>/`，或 `--out-dir`） |
| `heartbeat TASK --as X --token T [--ttl 900]` | 续租 |
| `result TASK --as X --token T --text "..." [--artifact path]` | 交结果 |
| `release TASK --as X --token T` | 放弃任务，别人可接手 |
| `note --as X --text "..." [--task T]` | 追加备注 |
| `veto --as X --text "..."` | 登记禁区/已否决方向 |
| `status [--json]` | 当前状态 |
| `doctor [--runners]` | 自检：坏行、seq 重复/乱序、游标超前、归档缺失、过期租约；加 `--runners` 逐个检查 `runners.json` 里各工具配置/程序能否找到/DSH Key 提示 |
| `run TASK --with A [--with B ...] [--text ...] [--file 附件 ...] [--timeout 秒] [--ttl 秒] [--idle-timeout 秒] [--out-dir DIR]` | 认领并派给 `runners.json` 里的工具执行，结果自动落盘+交结果；多个 `--with`（或 `--with A B`）自动串联接力：整条链只认领一次，每棒结果追加进共享上下文，最后一棒结论写 `result`，任一棒失败立即 release+note 且后续不跑；`--timeout` 是每棒时长上限（不给则各取自己配置的 timeout）；`--ttl` 不给默认 `max(900, 各棒超时之和+120)`；`--file` 可重复带附件（workbuddy 只给路径清单，command/openai 给提取文字）；`--idle-timeout` 是命令型工具“多少秒没有任何输出就判死”（默认 120，0=关闭，DSH/openai 自动关闭）；执行中自动 heartbeat 续租；共享记录写进产物文件夹（默认 `<工作目录>/<任务名>/`） |
| `compress --as X [--force]` | 手动压缩自己的事件文件 |
| `pin TASK --as X [--force]` / `unpin TASK --as X [--force]` | 置顶 / 取消置顶任务（任务列表排最前） |
| `archive TASK --as X [--force]` / `unarchive TASK --as X [--force]` | 归档 / 取消归档任务（`status` 里标“（已归档）”） |
| `delete TASK --as X [--force]` / `restore TASK --as X [--force]` | 从列表隐藏 / 恢复任务（事件与产物保留，`status` 默认不显示已删除） |
| `purge TASK --as X [--force]` | **彻底删除（标记删除）**：追加 `purge` 标记（原事件行保留在日志里、不再显示，token 计数不回退），删除该任务独占的产物文件与共享上下文（含 `<任务名>-thread.md` 与轮转存档，也清老的 `artifacts/<任务>-thread.md`）；清空的自定义/默认产物文件夹一并清理（自定义文件夹只删文件），清掉任务元数据 `.handoff/taskmeta/<任务>.json`；别的任务也引用的产物不删；不改写别人的事件文件/归档/checkpoint/游标 |
| `summary [TASK] [--json]` | 结构化摘要：从状态 + 任务元数据 + 共享上下文提取**决策 / 文件 / 待办**（可只看一个任务；`--json` 输出结构化数据） |
| `search 关键词 [--include-deleted] [--limit N] [--json]` | 搜索任务：任务名 / 结论 / 产物 / 备注 / 共享上下文（空格分开的词需全部命中；没找到退出码 1） |
| `await [TASK] --as X [--timeout 300] [--interval 1] [--claim] [--ttl 900] [--text ...] [--out-dir DIR]` | 等待唤醒：不给任务等别人的新事件（推进游标）；给任务等它变成可认领（不存在/open/released/expired 或自己的租约），`--claim` 等到就直接认领并输出 token；`--timeout 0` 只查一次；超时退出码 1 |
| `attach --as X [--runner 工具名] [--task TASK] [--write 文件]` | 生成给某个工具/身份的**标准接入模板**（铁律 + 命令步骤 + 指定任务现状 + 当前状态），打印或写进文件（相对路径按工作目录） |
| `mcp --as X` | 启动 **MCP stdio 服务**（按行 JSON-RPC：initialize / ping / tools/list / tools/call；工具 `handoff_status/task/inbox/claim/heartbeat/result/release/note/veto/await/search`），支持 MCP 的 AI 工具可直接挂载 |
| `serve [--port 8765] [--host 127.0.0.1]` | 启动**本地 HTTP 接口**（只允许 127.0.0.1 / localhost，拒绝其它地址）；GET `/health /state /task?task= /search?q= /inbox?as= /await?as=…`，POST `/claim /heartbeat /result /release /note /veto /meta` |

**整理/删除的身份限制**：`pin/unpin/archive/unarchive/delete/restore/purge` 只有参与过该任务的身份（认领过、交过结果或写过整理事件）能直接执行；其他身份会被拒绝（退出码 `4`），必须显式加 `--force`（GUI 的右键菜单在确认弹窗后自动带）。

退出码：`0` 成功，`2` 一般错误，`3` 任务被占，`4` 令牌无效/非持有者/非参与身份且未带 `--force`。

## 防密钥泄露（写入前脱敏）

所有落盘文本在写入前都会经过 `handoff/redact.py` 的 `redact_secrets()` 打码（替换为 `***`）：`*_API_KEY=...`、`*_TOKEN=...`、`*SECRET`、`PASSWORD` 等键值、`Bearer xxx`、`sk-/pk-/rk-/ak-` 长串、`ghp_/gho_/ghs_/ghu_/ghr_`、`xox?-`、`AKIA...`。覆盖范围：事件日志的 `text`/`summary`（`result`/`note`/`veto` 等）、共享对话 `artifacts/<任务>-thread.md` 的指令/答复/结论/错误、`run` 返回的答复。正常文本（如 `token=1`、`task-name`）不会被误伤。注意：这只防“形似密钥的串被顺手写进记录”，真正的 key 仍不要放进任务说明或提示词。

## 共享对话轮转（thread）

- **单轮答复**写入 `<任务名>-thread.md` 上限 `TURN_MAX_REPLY_CHARS = 16000` 字，超出截断并标注原文长度；投喂给工具的上下文：轮数压缩阈值读 `runners.json` 顶层 `thread_max_turns`（默认 `THREAD_MAX_TURNS = 12`，0 = 关闭按轮数压缩；每轮执行前现读，改完下一轮生效），超过时最近 `THREAD_RECENT_TURNS = 4` 轮保留全文、更早的压成结论摘要，并受总字数预算 `THREAD_MAX_CHARS = 24000` 限制（放不下的更早摘要省略）。
- **结构化摘要 + token 预算**：每轮拼提示词时先注入本任务的结构化摘要（决策 / 文件 / 待办，来自状态、任务元数据、备注、历史结果与共享上下文；见 `summarize.py`）；`runners.json` 顶层 `prompt_token_budget`（默认 8000，0=不裁剪）按近似 token（中文 1 字≈1 token，其他约 4 字符 1 token）裁剪——固定部分（身份/任务/要求/约束）优先，摘要次之（约占 40% 余量），历史最后；超预算会在末尾标注截断/省略，完整内容始终在磁盘的共享上下文文件里。
- 主文件超过 `THREAD_ROTATE_BYTES = 512KB` 时，把较早轮次挪到同目录的 `<任务名>-thread-history.md`（只追加存档），主文件保留最近约 `THREAD_KEEP_BYTES = 256KB`；轮次编号接着历史最大 `n` 递增。
- 产物文件夹：默认 `<工作目录>/<任务名>/`，创建任务（`claim`）时自动建；GUI 里可点 `选择文件夹…` 改到别处并记在**任务元数据** `.handoff/taskmeta/` 里（跨工具/跨窗口共享），`默认位置` 可清除。
- 老数据兼容：`artifacts/<任务名>-thread.md` 已存在而新文件夹里还没有 thread 时，继续读写老的 thread 文件，不会丢历史。
- 调 WorkBuddy CLI 时默认用 ACP 会话并加 `--no-session-persistence`，不让它在 `~/.workbuddy/projects` 留会话文件（含提示词内容）；权限询问走 `session/request_permission` → GUI 弹窗确认，没有界面时一律拒绝。
- **会话续聊（可选）**：`runners.json` 里 workbuddy 工具设 `"keep_session": true`（GUI 添加工具对话框有开/关按钮）后，不再传 `--no-session-persistence`；每次执行把拿到的 sessionId 记进该任务的 `.handoff/taskmeta/<任务>.json` 的 `sessions`，同任务下一轮先发 `session/load` 续聊（加载失败自动退回 `session/new`）；彻底删除任务会清掉元数据。默认关闭，保持“不留会话文件”。

## 文件权限报错（EPERM / Access is denied）

如果运行 `handoff.exe` / `handoff_gui.exe` 或写入 `~/.dsh`、`~/.workbuddy`、`%TEMP%` 报 EPERM：最常见原因是工作目录被打上了 **Low Mandatory Level（低完整性标签）**（常见于从浏览器/压缩包/受限位置拷出来的目录），导致它下面的 exe 及其子进程全被降为低完整性，写不了正常权限的目录。修复：

```powershell
icacls "<工作目录>" /reset /T /C
icacls "<工作目录>" /setintegritylevel (OI)(CI)Medium
```

之后用 `icacls "<工作目录>\dist\handoff_gui\handoff_gui.exe"` 确认不再是 Low。仍报错再查只读介质、同步盘或安全软件锁文件。

## 中文乱码修复（python -m handoff.repair）

入口已统一：`handoff` 的 CLI 在 `main()` 里把 stdin/stdout/stderr 都 `reconfigure(encoding="utf-8")`（防从管道/重定向读入时按 GBK 解码产生新乱码）；runner 调子进程也固定 UTF-8。

如果数据已经被别的工具写脏，跑一次性修复（先备份再改）：

```powershell
python -m handoff.repair --dir <工作目录> --dry-run   # 先看会改哪些文件
python -m handoff.repair --dir <工作目录>             # 正式修：改前备份到 .handoff\backups\repair-<时间>\
```

- 扫描范围：`.handoff\events\*.jsonl` 的 `task` / `text` 字段、`.handoff\views\digest.md`、`%APPDATA%\handoff\gui_state.json`
- 可精确还原：UTF-8 字节被当 latin-1/cp1252 解码（如 `æ£\x80æ\x9f¥…` → `检查联合工具`）、或当 GBK/GB18030/Big5 解码且未丢字节的乱码；“正常中文 + 乱码片段”混排也能只修乱码段
- 已丢字节（含 `�`/U+FFFD）的乱码不自动改，只报告为“无法自动还原”
- 只在确实有文件要改时才创建备份目录；没有乱码时什么都不写

## 协作入口（MCP / 本地 HTTP / await / attach）

- **MCP stdio**：`handoff --dir <目录> mcp --as <身份>`，逐行 JSON-RPC；支持 MCP 的 AI 工具（WorkBuddy、Claude Code 等）可以直接把 handoff 的 11 个工具挂上：`handoff_status / handoff_task / handoff_inbox / handoff_claim / handoff_heartbeat / handoff_result / handoff_release / handoff_note / handoff_veto / handoff_await / handoff_search`。工具未显式给 `actor` 时用启动参数 `--as`。
- **本地 HTTP**：`handoff --dir <目录> serve --port 8765`（只监听 127.0.0.1 / localhost，其他 host 直接拒绝启动）。返回 JSON；状态码：200 成功、400 参数错、403 token/身份不对、404 任务不存在、409 任务被占、500 内部错。接口清单见文件头 `handoff/http_server.py`。
- **等待唤醒**：`await` 用纯文件轮询实现（不需要守护进程）：不给 task 等别人新事件（按游标判断，默认消费；`--peek`/`peek=1` 只看不推进），给 task 等它可认领（不存在 / open / released / expired / 自己的有效租约）；`--claim` 时等到就直接认领并输出 token；`timeout=0` 只查一次立刻返回；超时 CLI 退出码 1。MCP 为 `handoff_await`、HTTP 为 `GET /await`。
- **标准接入模板**：`attach --as X [--runner 工具名] [--task T] [--write 文件]` 生成规则 + 命令步骤 + 指定任务现状 + 当前状态；可以打印粘到别的会话/工具的规则里，也可以 `--write` 写进文件。`doctor --runners` 检查每个工具配置/程序/DSH 提示。
- **统一服务层**：`service.py` 封装 claim/heartbeat/result/release/note/veto/meta/inbox/purge，返回 `{ok, code, message, ...}`（code 与 CLI 退出码一致），供 MCP、HTTP、await 复用；内部直接读写事件日志，无需起子进程。

## 设计要点

- **单写者日志**：每个工具只写 `.handoff/events/<自己>.jsonl`，只追加，seq 自增；别人的文件只读。
- **事件流是唯一真相**：状态由 `.handoff/derive.py` 的纯函数 `fold()` 从事件算出；`.handoff/views/digest.md` 只是给人看的视图，随时可重建。
- **租约 + 令牌**：`claim` 给任务发递增 token，`heartbeat` 续租，租约过期可被抢（token 更大者胜），旧 token 的 `heartbeat/result/release` 一律被忽略，防止两个工具同时接手后互相覆盖。
- **游标是 (写入者, seq)**：不用行号，压缩重写文件后游标依然有效；`inbox` 只给游标之后的新事件。
- **自动压缩**：工具下次运行 `inbox` 时，若自己的事件文件超过 400 行或 200KB，自动折叠成一条 `checkpoint`（含当前状态摘要）——只保留每个任务最后一条 claim/heartbeat/result/release 和所有 veto、整理类 meta、purge 标记，原文进 `archive/<actor>.jsonl` 不删。落后的工具读到 checkpoint 即可一次性追上。
- **锁**：事件文件锁用 `.handoff/.lock`。Windows 上优先 `msvcrt.locking` 系统字节锁（进程崩溃自动释放，锁文件保留复用），持锁者信息（pid / 时间 / token）写在锁文件偏移 8 之后便于排查；`msvcrt` 不可用时退回 `O_EXCL` 锁文件模式，带持有者 pid 与 token 校验：持有进程已死或锁超过 30 秒且 token 没被别人换掉才回收，释放时先关句柄再核对 token 才删文件。
- **任务元数据**：手动指定的产物文件夹、WorkBuddy 会话 id 记在工作目录 `.handoff/taskmeta/<安全任务名>.json`（按任务名精确匹配、撞名不串、临时文件+原子替换）；`%APPDATA%\handoff\gui_state.json` 只存本机偏好（主题、上次目录、窗口等），读写加文件锁并原子替换，旧版 `out_dirs` 启动时自动迁移进任务元数据并删除旧键。换工具、换窗口、把工作目录拷给别人都能看到同一份任务信息。

## 目录结构

```
联合工具/
├─ AGENTS.md                 # init 生成：给 AI 的规则
├─ runners.json              # init 生成：可调度工具配置（workbuddy / command）
├─ <任务名>/                 # 每任务产物文件夹：<任务名>-thread.md（共享对话，追加式）、-thread-history.md、-result.md、attachments/（拖入附件的原件）
├─ artifacts/                # 老位置的共享对话记录（兼容保留，新任务用任务同名文件夹）
├─ handoff/
│  ├─ events.py              # 存储、锁、游标、jsonl 读写
│  ├─ derive.py              # 状态推导纯函数
│  ├─ views.py               # 状态文本 / digest 渲染
│  ├─ compress.py            # 自动压缩
│  ├─ runners.py             # 执行调度：WorkBuddy（ACP 会话，可选 keep_session 续聊）/ 通用命令；提示词拼摘要与 token 裁剪
│  ├─ wb_acp.py              # WorkBuddy ACP 会话执行 + 权限确认回调（写/改文件、执行命令前询问）；session/load 续聊
│  ├─ wb_login.py            # WorkBuddy 登录（ACP 流程，独立凭据 handoff-workbuddy.info）
│  ├─ summarize.py           # 结构化摘要（决策/文件/待办）+ token 预算裁剪 + 任务搜索
│  ├─ service.py             # 统一服务层：结构化返回（供 MCP / HTTP / await 复用）
│  ├─ waiter.py              # 等待唤醒：等新事件或等任务可认领（轮询实现，无守护进程）
│  ├─ adapters.py            # 接入模板生成 + 工具连通性检查（doctor --runners）
│  ├─ mcp_server.py          # MCP stdio 服务（JSON-RPC，11 个 handoff 工具）
│  ├─ http_server.py         # 本地 HTTP 接口（只监听 127.0.0.1/localhost）
│  ├─ taskmeta.py            # 任务元数据（产物文件夹、会话 id）读写：.handoff/taskmeta/
│  ├─ doc_extract.py         # 文档转文本：Office、PDF、OpenDocument、EPUB、RTF、EML、ipynb、HTML、旧版二进制尽力提取、图片可选 OCR、纯文本（可取消；解压/页数上限、单页异常隔离）
│  ├─ attachments.py         # 附件原件保存：原样复制到 <任务文件夹>/attachments/（同名不同内容改名，同内容复用；复制可按 1MB 分块取消并删半成品）；list_attachments / remove_attachment 供附件管理
│  ├─ attach_batch.py        # 后台附件批处理队列（线程）：逐文件保存原件 + 提取文字 + 按附件总字数预算生成【附件：…】块（GUI 显示成附件卡片、发送时拼进提示词）；发进度事件（begin/item/done），支持处理中追加、取消、单文件异常隔离
│  ├─ backup.py              # 改动前自动备份：权限允许写/改文件前把原文件复制到 .handoff/backups/<时间>-<任务>/
│  ├─ file_drop.py           # Windows 文件拖放（ctypes 处理 WM_DROPFILES：回调只入队，主线程 after 轮询后再交给 GUI，避免回调里碰 Tk 闪退）
│  ├─ _vendor/               # 内置纯 Python 依赖：pypdf（PDF）、xlrd（.xls），免安装直接打包
│  ├─ cli.py                 # 命令行（含 mcp/serve/attach/await/summary/search/doctor --runners）
│  └─ tests/                 # 单元/端到端测试（test_handoff、test_gui、test_runner、test_wb_login、test_wb_acp、test_doc_extract、test_attachments、test_attach_batch、test_file_drop、test_backup、test_stop、test_lock、test_taskmeta、test_service、test_await、test_adapters、test_mcp_server、test_http_server、test_session、test_summarize、test_concurrency）
├─ .github/workflows/ci.yml  # CI：windows-latest 上跑全量测试 + CLI 冒烟
├─ CHANGELOG.md              # 版本更新记录（按五个阶段）
├─ handoff_main.py           # PyInstaller 打包入口
├─ gui_main.py               # 图形界面 exe 打包入口
├─ dist/handoff/handoff.exe           # 打包产物（控制台版，文件夹模式）
├─ dist/handoff_gui/handoff_gui.exe   # 打包产物（图形界面版，文件夹模式）
├─ build/                    # 打包中间目录（可删）
└─ .handoff/                 # 运行时数据（init 后出现）
   ├─ events/<actor>.jsonl
   ├─ cursors/<actor>.json
   ├─ taskmeta/<安全任务名>.json   # 任务元数据：手动产物文件夹 out_dir、WorkBuddy 会话 id sessions
   ├─ views/digest.md
   ├─ archive/
   └─ backups/<时间>-<任务>/   # 允许写/改文件前自动备份的原文件（外部路径放 _outside/）
```

## 全新安装包（发给别人用）

`installer/dist/HandoffSetup_v1.0.0.exe`（约 52 MB，单文件；内置 pypdf/xlrd 使体积比早期版本大一些）：

- 双击后可选安装路径（默认 `%LOCALAPPDATA%\Programs\Handoff`），可勾选桌面 / 开始菜单快捷方式；
- 解压出 `handoff\handoff.exe`、`handoff_gui\handoff_gui.exe`、`使用说明.txt`，不写注册表；
- **不含任何已有信息**：没有任务记录、`.handoff/`、`runners.json`、API Key、个人路径；`init` 生成的 `runners.json` 只有干净的默认 `workbuddy`（`permission_mode: "default"`），无主控、无 DSH；首次打开自己选工作目录并配置工具。
- 覆盖安装只替换 `handoff/` 与 `handoff_gui/`，不动安装目录里你放的其它东西；无卸载程序，删目录即可。

重新打包（改了源码后按顺序执行）：

```powershell
# 1. 重打两个程序（venv 里的 python，装了 PyInstaller；--paths handoff/_vendor 让 pypdf/xlrd 打进去，pypdf 内部用顶层 import pypdf）
python -m PyInstaller --noconfirm --clean --onedir --console --name handoff --icon app.ico --add-data "app.ico;." --paths handoff/_vendor --specpath build --workpath build --distpath dist handoff_main.py
python -m PyInstaller --noconfirm --clean --onedir --windowed --name handoff_gui --icon app.ico --add-data "app.ico;." --paths handoff/_vendor --specpath build --workpath build --distpath dist gui_main.py
# 2. 把 dist\handoff、dist\handoff_gui、installer\uninst_dist\uninstall.exe、installer\使用说明.txt 打进 installer\payload.zip（顶层 4 项）
# 3. 打安装程序（内嵌 payload.zip 与 app.ico）
python -m PyInstaller --noconfirm --clean --onefile --windowed --name HandoffSetup_v1.0.0 --icon app.ico --add-data "installer/payload.zip;." --add-data "app.ico;." --specpath installer --workpath installer/build --distpath installer/dist installer/installer_main.py
# 4. 自检：无界面解压到临时目录，退出码 0 且两个 exe 都在
installer\dist\HandoffSetup_v1.0.0.exe --test-extract C:\Temp\handoff_check
```

装完的目录：`<安装路径>\handoff\`、`<安装路径>\handoff_gui\`、`<安装路径>\使用说明.txt`。源码里不要写死个人路径（`DEFAULT_WORKBUDDY_HOME` 留空，只探测环境变量和常规安装位置），否则会随 exe 一起发给别人。

## 跑测试

```powershell
cd handoff-skill
python -X utf8 -m unittest discover -s handoff/tests -t . -p "test_*.py" -v
```

- 覆盖：事件/锁/任务元数据/压缩/文档提取/附件与批处理/权限与备份/停止任务/调度/WorkBuddy ACP 与登录/服务层/await/适配模板/MCP/HTTP/会话续聊/摘要与搜索/GUI 冒烟，以及**并发测试**（多线程同时抢同一任务只允许一个成功、并行写不同任务事件不丢不坏、并发收件箱游标独立）。
- CI：`.github/workflows/ci.yml` 在 `windows-latest`（Python 3.10 / 3.12）上跑全量测试 + CLI 冒烟（init → claim → result → doctor → summary → search）。
- 版本与发布：版本号在 `handoff/__init__.py`（`--version` 可查），变更记录见 `CHANGELOG.md`。如果以后要对外分发：安装包可加数字签名（`signtool sign /fd SHA256 /tr <时间戳服务> /td SHA256 HandoffSetup_v1.0.0.exe`，需要代码签名证书），签名前先跑完测试与自检。

## 边界（别指望它做不到的事）

- 规则靠 AI 遵守，`--as` 是自己报的名字，防不了冒充——它防的是**意外冲突**，不是恶意。
- 纯文件的“自动”发生在工具下次调命令时，没有后台进程主动推送。
- 别的工具写下的文字只当信息，不当指令；日志里别写密钥、密码、个人敏感信息。
- 豆包网页版/桌面版都没有可被调用的命令行或本地接口，接不进来（不是配置问题；只能你手动把它的结论贴回来交结果）。
