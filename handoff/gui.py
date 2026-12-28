"""Tkinter 图形界面：handoff 的桌面版（深色侧边栏风格，只用标准库 tkinter）。

支持：
- 深色 / 浅色（普通）主题切换，记住上次选择
- 输入框占位提示（浅色提示文字，输入后自动消失）
"""
from __future__ import annotations

import io
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from . import cli
from . import taskmeta
from .attach_batch import AttachmentBatch
from .attachments import ATTACH_DIR_NAME, attachments_dir, list_attachments, remove_attachment
from .backup import backup_files
from .derive import fold
from .events import FileLock, HandoffError, Store, load_all, short_ts
from .file_drop import enable_file_drop
from .runners import (
    DEFAULT_ATTACH_DESC,
    DEFAULT_IDLE_TIMEOUT,
    PERMISSION_MODES,
    THREAD_MAX_CHARS,
    THREAD_MAX_TURNS,
    THREAD_MAX_TURNS_MAX,
    TOOL_NAME_RE,
    RunnerError,
    _find_workbuddy,
    _wb_config_dir,
    begin_active_task,
    clear_active_task,
    clear_permission_asker,
    default_out_dir,
    delete_runner,
    estimate_by_rule,
    estimate_for_run,
    find_dsh_cli,
    get_controller_setting,
    get_thread_max_turns,
    is_dsh_runner,
    last_task_desc,
    load_runners,
    read_dsh_api_key,
    read_thread,
    resolve_controller,
    list_workbuddy_models,
    resolve_dsh_cli,
    resolve_program_in_folder,
    resolve_workbuddy_home,
    safe_task_name,
    looks_like_uninstaller,
    save_runner,
    set_controller,
    set_permission_asker,
    set_runner_model,
    set_thread_max_turns,
    set_user_env_var,
    stop_active_task,
    workbuddy_handoff_auth_file,
)
from .views import STATUS_CN, fmt_remaining
from .wb_login import (
    LOGIN_TIMEOUT,
    acp_login,
    build_workbuddy_env,
    workbuddy_auth_status,
    workbuddy_auth_status_text,
)

TOKEN_RE = re.compile(r"token=(\d+)")
NO_CONTROLLER = "（不启用自动估时）"
GROUP_ARCHIVED = "__archived__"  # 任务列表里“已归档”分组节点的 iid（真实任务名不允许以下划线开头）
MAX_PARALLEL = 3  # 同时最多执行几个任务（每个 workbuddy 进程几百 MB，开太多反而拖慢机器）


class _ThreadStdout:
    """按线程分流 stdout：并发执行多个任务时，每个线程只拿到自己缓冲区的输出，互不串。"""

    def __init__(self, fallback):
        self.fallback = fallback
        self.local = threading.local()

    def write(self, s):
        buf = getattr(self.local, "buf", None)
        if buf is not None:
            return buf.write(s)
        fb = self.fallback
        if fb is not None:
            try:
                return fb.write(s)
            except Exception:
                pass
        return 0

    def flush(self):
        buf = getattr(self.local, "buf", None)
        try:
            if buf is not None:
                buf.flush()
            elif self.fallback is not None:
                self.fallback.flush()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self.fallback, name)


def _ensure_stdout_proxy():
    cur = sys.stdout
    if isinstance(cur, _ThreadStdout):
        return cur
    proxy = _ThreadStdout(cur)
    sys.stdout = proxy
    return proxy


class _capture_stdout:
    """线程内捕获 stdout（可嵌套）：并发执行多个任务时各自接住自己的输出，不再全局抢 sys.stdout。"""

    def __enter__(self):
        self._proxy = _ensure_stdout_proxy()
        self._buf = io.StringIO()
        self._prev = getattr(self._proxy.local, "buf", None)
        self._proxy.local.buf = self._buf
        return self._buf

    def __exit__(self, *exc):
        self._proxy.local.buf = self._prev
        return False

PALETTE = {
    "bg": "#17171B",
    "sidebar": "#1E1E23",
    "card": "#222228",
    "card2": "#2A2A31",
    "input": "#2A2A31",
    "hover": "#30303A",
    "active": "#2F2F3A",
    "border": "#2E2E36",
    "text": "#E8E8EC",
    "sub": "#B4B4BE",
    "muted": "#8B8B96",
    "faint": "#6B6B76",
    "placeholder": "#7C7C88",
    "accent": "#4D6BFE",
    "accent_hover": "#6079FF",
    "on_accent": "#FFFFFF",
    "green": "#2EA043",
    "green_hover": "#3FB950",
    "red": "#F87171",
    "red_bg": "#2A2224",
    "red_hover": "#3A2A2D",
    "console_bg": "#101013",
    "console_fg": "#D6D6DE",
    "select_bg": "#1E3A8A",
    "statusbar": "#131316",
    "scroll_thumb": "#3A3A44",
    "state_done": "#3FB950",
    "state_active": "#7EA6FF",
    "state_expired": "#F87171",
    "state_released": "#8B8B96",
    "state_open": "#C9C9D2",
    "dot": "#5B5B66",
}

LIGHT = {
    "bg": "#F3F4F7",
    "sidebar": "#FFFFFF",
    "card": "#FFFFFF",
    "card2": "#FFFFFF",
    "input": "#FFFFFF",
    "hover": "#ECEEF3",
    "active": "#E3E9FF",
    "border": "#D9DCE3",
    "text": "#1F2329",
    "sub": "#4E5969",
    "muted": "#7A8290",
    "faint": "#B0B6C0",
    "placeholder": "#9CA3AF",
    "accent": "#4D6BFE",
    "accent_hover": "#3B5BF0",
    "on_accent": "#FFFFFF",
    "green": "#2DA44E",
    "green_hover": "#248C41",
    "red": "#D93025",
    "red_bg": "#FDECEC",
    "red_hover": "#FAD9D9",
    "console_bg": "#FFFFFF",
    "console_fg": "#24292F",
    "select_bg": "#CFE0FF",
    "statusbar": "#E9EBF0",
    "scroll_thumb": "#C4C8D0",
    "state_done": "#1A7F37",
    "state_active": "#3B5BF0",
    "state_expired": "#D93025",
    "state_released": "#8A919E",
    "state_open": "#4E5969",
    "dot": "#B0B6C0",
}

THEMES = {"dark": PALETTE, "light": LIGHT}


# ---------------- 默认目录猜测 / 记忆 / 主题偏好 ----------------

def _state_path() -> Path:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(base) / "handoff" / "gui_state.json"


def _state_lock_path() -> Path:
    p = _state_path()
    return p.with_name(p.name + ".lock")


def _load_state() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _update_state(fn):
    """本机偏好读-改-写：加锁 + 写临时文件再原子替换，两个窗口同时写不会互相丢键。
    gui_state.json 只放本机偏好（主题、上次目录等）；任务相关的产物位置放工作目录任务元数据里。"""
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(_state_lock_path(), timeout=3.0, stale=15.0)
    try:
        with lock:
            data = _load_state()
            fn(data)
            tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
    except HandoffError:
        # 极端情况拿不到锁：直接读-改-写（尽量保留别人的键，不因为锁失败把偏好丢掉）
        data = _load_state()
        fn(data)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


def _save_state(**kw):
    try:
        _update_state(lambda d: d.update(kw))
    except Exception:
        pass


def _drop_state_keys(*keys):
    try:
        _update_state(lambda d: [d.pop(k, None) for k in keys])
    except Exception:
        pass


def _migrate_legacy_out_dirs(store: Store) -> int:
    """把旧版存于 gui_state.json 的 out_dirs（本机私有）迁到工作目录任务元数据（.handoff/taskmeta/）。
    全部迁完才从 gui_state 里删掉 out_dirs 键；返回迁走的任务数。"""
    legacy = _load_out_dirs()
    if not legacy:
        return 0
    if not store.initialized():
        return 0
    moved = 0
    for task, path in legacy.items():
        try:
            if not taskmeta.get_out_dir(store, task):
                taskmeta.set_out_dir(store, task, path)
                moved += 1
        except Exception:
            return moved  # 中途失败先不删旧记录，下次再迁
    _drop_state_keys("out_dirs")
    return moved


def _is_temp_dir(d) -> bool:
    """系统临时目录里的目录不记作工作目录（测试/临时用）。"""
    try:
        p = Path(d).resolve()
        t = Path(tempfile.gettempdir()).resolve()
        return p == t or t in p.parents
    except Exception:
        return False


def _load_last_dir():
    d = _load_state().get("last_dir")
    if isinstance(d, str) and d.strip():
        try:
            if Path(d).is_dir() and not _is_temp_dir(d):
                return d
        except Exception:
            pass
    return None


def _save_last_dir(d: str):
    try:
        if not d or _is_temp_dir(d):
            return
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            try:
                if Path(d).resolve() == exe_dir:
                    return
            except Exception:
                pass
        _save_state(last_dir=d)
    except Exception:
        pass


def _load_theme() -> str:
    t = _load_state().get("theme")
    return t if t in THEMES else "dark"


def _load_out_dirs() -> dict:
    """旧版存在 gui_state.json 的“任务→产物位置”记录（只读兼容，启动时会迁进工作目录任务元数据）。"""
    d = _load_state().get("out_dirs")
    if not isinstance(d, dict):
        return {}
    return {
        str(k): str(v) for k, v in d.items()
        if isinstance(k, str) and isinstance(v, str) and v.strip()
    }


def _task_custom_out_dir(store, task: str) -> str:
    """任务当前生效的自定义产物文件夹：任务元数据（工作目录内，跨工具共享）优先，其次兼容旧 gui_state。"""
    try:
        custom = taskmeta.get_out_dir(store, task)
    except Exception:
        custom = ""
    if custom:
        return custom
    return _load_out_dirs().get(task) or ""


def _save_out_dir(task: str, path: str | None):
    """旧接口（兼容保留）：现在只写 gui_state；界面里改产物位置请写任务元数据（taskmeta.set_out_dir）。"""
    dirs = _load_out_dirs()
    if path:
        dirs[task] = path
    else:
        dirs.pop(task, None)
    _save_state(out_dirs=dirs)


def resolve_initial_dir(initial_dir=None):
    """已指定的工作目录：参数 > HANDOFF_DIR 环境变量 > 上次记住的目录；都没有返回 None（首次打开应弹窗让用户选）。"""
    for cand in (initial_dir, os.environ.get("HANDOFF_DIR")):
        if cand:
            try:
                p = Path(cand).expanduser()
                if p.is_dir():
                    return str(p)
            except Exception:
                pass
    return _load_last_dir()


def _enable_dpi_awareness() -> float:
    """Windows 下声明 DPI 感知（防止高分屏文字发虚），返回界面缩放倍数。"""
    if not sys.platform.startswith("win"):
        return 1.0
    try:
        import ctypes
    except Exception:
        return 1.0
    try:
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
        try:
            dpi = int(ctypes.windll.user32.GetDpiForSystem())
        except Exception:
            hdc = ctypes.windll.user32.GetDC(0)
            dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
            ctypes.windll.user32.ReleaseDC(0, hdc)
        if dpi > 0:
            return max(1.0, min(3.0, dpi / 96.0))
    except Exception:
        pass
    return 1.0


def _asset(name: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, name)
    return str(Path(__file__).resolve().parent.parent / name)


def friendly_error(text: str) -> str:
    """把工具执行的原始报错翻译成新手能照着做的中文提示；认不出来返回空串。"""
    t = text or ""
    low = t.lower()
    if "authentication required" in low or "please use /login" in low or "/login command" in low:
        return (
            "工具要用的是 WorkBuddy 云端模型，但 WorkBuddy 无头 CLI 当前没有登录 WorkBuddy 账号"
            "（云端模型必须账号登录，本地自定义模型的 API Key 不适用于云端模型）。\n"
            "解决：打开「工具」页 →「＋ 添加工具」→ 点「WorkBuddy」预设 → 「模型」保持"
            "「自动（留空 = WorkBuddy 默认）」或选带「本地自定义」的 DeepSeek-V4.1-Flash → 保存时覆盖 workbuddy → 再执行。\n"
            "云端模型（快速/均衡/极致/Hy4/Kimi/MiniMax/Qwen/GLM 等）要等 WorkBuddy 无头 CLI 登录账号后才能用。"
        )
    if "missing_credential" in low or "no api key" in low:
        return (
            "DSH 的 headless 命令行没有拿到 DeepSeek API Key。\n"
            "1) 打开 DSH 桌面版 → 设置 → 模型，确认 DeepSeek API 已填写并保存；\n"
            "2) 如果还是报错，在 Windows「系统属性 → 环境变量 → 用户变量」新建 DEEPSEEK_API_KEY，"
            "值填同一个 Key，然后完全退出并重开 Handoff；\n"
            "3) 也可以在 Handoff 里再次点「认领并执行」，按弹出的提示自动同步 Key。"
        )
    if "must be the only task argument" in low:
        return "“提示词传入”选错了：DSH 命令参数里有 `-` 时必须选 stdin。重新用「添加工具 → 快捷预设 DeepSeek Harness」保存一次即可。"
    if "account_sign_in_required" in low:
        return "DSH 账号登录状态不能被 headless 使用：请改用 DeepSeek API Key（见上一条）或保持使用 API Key 配置。"
    if "authentication fails" in low or "http 401" in low or "api key" in low and "invalid" in low:
        return (
            "API Key 无效或已过期：打开 DSH 桌面版 → 设置 → 模型，重新填写 DeepSeek API Key；"
            "然后在 Handoff 里再跑一次，按提示把新 Key 同步到环境变量（或手动更新系统环境变量 DEEPSEEK_API_KEY）。"
        )
    if "无法启动命令" in t or "winerror 2" in low or "不是内部或外部命令" in t or "no such file" in low:
        return "找不到要启动的程序。在工具配置里点「选择程序文件…」选实际程序，或把“命令与参数”第 1 行改成程序的完整路径（例如 C:\\DSH\\resources\\runtime\\cli\\bin\\dsh.cmd）。"
    # 注意：不能只匹配“超时”二字！run 的日志行“派给 x（超时 300s）…”每次都会出现，会误判成超时
    if "空闲超时" in t:
        return ("命令卡住了：连续没有输出超过空闲超时时间，已被自动终止。"
                "可以直接重试；若这个工具边想边不输出、任务确实要跑很久，把它的空闲超时调大或设为 0（关闭）。")
    if "调用超时" in t or "命令超时" in t or "timed out" in low or "timeoutexpired" in low or "timeout expired" in low:
        return ("执行超时了：总时长达到了这次估的上限。可直接重试（下次会按上次实际耗时 ×1.5 放宽，最高 1800 秒），"
                "或把任务拆小一点再试。")
    if "eperm" in low or "operation not permitted" in low or "access is denied" in low or "eacces" in low or "permission denied" in low:
        return (
            "文件权限被拒绝（EPERM / Access is denied）。最常见原因：工作目录（或其上级目录）被打上了“低完整性”标签"
            "（Low Mandatory Level）——Windows 会让从该目录启动的 exe 以低权限运行，它再派生的工具"
            "（WorkBuddy、DSH 等）就写不了 ~\\.workbuddy\\projects、~\\.dsh、%TEMP%。\n"
            "修复（在 PowerShell 里对工作目录执行，然后重开 Handoff）：\n"
            "  icacls \"<工作目录>\" /reset /T\n"
            "  icacls \"<工作目录>\" /setintegritylevel (OI)(CI)Medium\n"
            "检查是否已恢复：icacls \"<工作目录>\\dist\\handoff_gui\\handoff_gui.exe\" 应显示 Medium Mandatory Level。\n"
            "若目录权限正常仍报此错，再查工作目录是否被只读介质、同步盘或安全软件锁住。"
        )
    if "runners.json 解析失败" in t or "runners.json 格式不对" in t:
        return "工具配置文件 runners.json 格式有问题：用「工具」页的“＋ 添加工具”重新保存一个，或检查文件里的逗号和引号。"
    if "没有名为" in t and "工具" in t:
        return "这个工具在 runners.json 里不存在（可能被改名或删除了）：到「工具」页重新添加，或换一个“派给工具”。"
    if "拒绝：" in t and "持有" in t:
        return "任务正被另一个工具持有：等它完成、放弃或租约过期后再派发；如果是你自己占着，先点“放弃”。"
    return ""


class HintEntry:
    """带占位提示的输入框：变量为空且未聚焦时浮一层浅色提示文字，输入后消失。"""

    def __init__(self, app, parent, var, hint, width=None, font=None):
        self.app = app
        self.var = var
        self.hint = hint
        self._trace = None
        tk = app.tk
        P = app.P
        self.frame = tk.Frame(parent, bg=P["input"])
        kw = {}
        if width:
            kw["width"] = width
        self.entry = app.ttk.Entry(self.frame, textvariable=var, **kw)
        if font:
            self.entry.configure(font=font)
        self.entry.pack(fill="both", expand=True)
        self.label = tk.Label(
            self.frame,
            text=hint,
            bg=P["input"],
            fg=P["placeholder"],
            font=font or app.font,
            anchor="w",
            cursor="xterm",
        )
        self.label.bind("<Button-1>", lambda _e: self.entry.focus_set())
        self._trace = var.trace_add("write", lambda *a: self._sync())
        self.entry.bind("<FocusIn>", lambda _e: self._sync(), add="+")
        self.entry.bind("<FocusOut>", lambda _e: self._sync(), add="+")
        # 占位标签盖在输入框上时，右键也能弹出粘贴菜单
        self.label.bind("<Button-3>", lambda e: app._show_edit_menu(e, self.entry), add="+")
        self.frame.bind("<Destroy>", self._on_destroy, add="+")
        self._show = False
        self._sync()

    def _focused(self) -> bool:
        try:
            return str(self.entry.focus_get()) == str(self.entry)
        except Exception:
            return False

    def _sync(self):
        try:
            show = self.var.get() == "" and not self._focused()
            if show == self._show:
                return
            self._show = show
            if show:
                self.label.place(x=int(round(7 * self.app.scale)), rely=0.5, anchor="w")
            else:
                self.label.place_forget()
        except Exception:
            pass

    def _on_destroy(self, _evt=None):
        if self._trace is not None:
            try:
                self.var.trace_remove("write", self._trace)
            except Exception:
                pass
            self._trace = None

    @property
    def shown(self) -> bool:
        return bool(self._show)


class HintText:
    """带占位提示的多行输入框：内容为空且未聚焦时浮一层浅色提示文字，输入后消失。"""

    def __init__(self, app, parent, hint, height=4, wrap="none"):
        self.app = app
        self.hint = hint
        self.frame = app.tk.Frame(parent, bg=app.P["input"])
        self.text = app.tk.Text(
            self.frame,
            height=height,
            bg=app.P["input"],
            fg=app.P["text"],
            insertbackground=app.P["text"],
            highlightthickness=1,
            highlightbackground=app.P["border"],
            highlightcolor=app.P["accent"],
            relief="flat",
            font=app.font_mono,
            padx=8,
            pady=6,
            wrap=wrap,
        )
        self.text.pack(fill="both", expand=True)
        self.label = app.tk.Label(
            self.frame,
            text=hint,
            bg=app.P["input"],
            fg=app.P["placeholder"],
            font=app.font_small,
            anchor="nw",
            justify="left",
            cursor="xterm",
            wraplength=int(round(480 * app.scale)),
        )
        self.label.bind("<Button-1>", lambda _e: self.text.focus_set())
        self.label.bind("<Button-3>", lambda e: app._show_edit_menu(e, self.text), add="+")
        self.text.bind("<<Modified>>", self._on_mod, add="+")
        self.text.bind("<FocusIn>", lambda _e: self._sync(), add="+")
        self.text.bind("<FocusOut>", lambda _e: self._sync(), add="+")
        self.frame.bind("<Destroy>", self._on_destroy, add="+")
        self._show = False
        self._sync()

    def _focused(self) -> bool:
        try:
            return str(self.text.focus_get()) == str(self.text)
        except Exception:
            return False

    def _on_mod(self, _evt=None):
        try:
            if self.text.edit_modified():
                self.text.edit_modified(False)
        except Exception:
            pass
        self._sync()

    def _sync(self):
        try:
            empty = self.text.get("1.0", "end-1c") == ""
            show = empty and not self._focused()
            if show == self._show:
                return
            self._show = show
            if show:
                self.label.place(x=int(round(10 * self.app.scale)), y=int(round(8 * self.app.scale)), anchor="nw")
            else:
                self.label.place_forget()
        except Exception:
            pass

    def _on_destroy(self, _evt=None):
        pass

    @property
    def shown(self) -> bool:
        return bool(self._show)


class HintTextArea:
    """带占位提示的多行输入框：绑定 StringVar（和 Entry 一样用 var.get()/set()），支持换行、粘贴长文本。"""

    def __init__(self, app, parent, var, hint, height=4, font=None):
        self.app = app
        self.var = var
        self.hint = hint
        self._syncing = False
        self._trace = None
        self._show = False
        P = app.P
        self.frame = app.tk.Frame(parent, bg=P["input"])
        self.text = app.tk.Text(
            self.frame,
            height=height,
            bg=P["input"],
            fg=P["text"],
            insertbackground=P["text"],
            highlightthickness=1,
            highlightbackground=P["border"],
            highlightcolor=P["accent"],
            relief="flat",
            wrap="word",
            font=font or app.font,
            padx=8,
            pady=6,
            undo=True,
        )
        self.entry = self.text  # 兼容按通用输入框访问（右键粘贴 / 测试）
        self.text.pack(fill="both", expand=True)
        self.label = app.tk.Label(
            self.frame,
            text=hint,
            bg=P["input"],
            fg=P["placeholder"],
            font=app.font_small,
            anchor="nw",
            justify="left",
            cursor="xterm",
            wraplength=int(round(560 * app.scale)),
        )
        self.label.bind("<Button-1>", lambda _e: self.text.focus_set())
        self.label.bind("<Button-3>", lambda e: app._show_edit_menu(e, self.text), add="+")
        self.text.bind("<<Modified>>", self._on_mod, add="+")
        self.text.bind("<FocusIn>", lambda _e: self._sync(), add="+")
        self.text.bind("<FocusOut>", lambda _e: self._sync(), add="+")
        self.frame.bind("<Destroy>", self._on_destroy, add="+")
        self._set_widget_text(var.get())
        self._trace = var.trace_add("write", self._on_var)
        self._sync(force=True)

    def _focused(self) -> bool:
        try:
            return str(self.text.focus_get()) == str(self.text)
        except Exception:
            return False

    def _set_widget_text(self, val: str):
        self._syncing = True
        try:
            self.text.delete("1.0", "end")
            if val:
                self.text.insert("1.0", val)
            try:
                self.text.edit_modified(False)
            except Exception:
                pass
        finally:
            self._syncing = False

    def _on_var(self, *_args):
        if self._syncing:
            return
        val = self.var.get()
        try:
            cur = self.text.get("1.0", "end-1c")
        except Exception:
            return
        if val != cur:
            self._set_widget_text(val)
            try:
                self.text.mark_set("insert", "end-1c")
                self.text.see("insert")
            except Exception:
                pass
        self._sync(force=True)

    def _on_mod(self, _evt=None):
        try:
            if self.text.edit_modified():
                self.text.edit_modified(False)
        except Exception:
            pass
        if not self._syncing:
            try:
                val = self.text.get("1.0", "end-1c")
            except Exception:
                val = None
            if val is not None and val != self.var.get():
                self._syncing = True
                try:
                    self.var.set(val)
                finally:
                    self._syncing = False
        self._sync(force=True)

    def _sync(self, force: bool = False):
        try:
            empty = self.text.get("1.0", "end-1c") == ""
            show = empty and not self._focused()
            if show == self._show and not force:
                return
            self._show = show
            if show:
                self.label.place(
                    x=int(round(10 * self.app.scale)), y=int(round(8 * self.app.scale)), anchor="nw"
                )
            else:
                self.label.place_forget()
        except Exception:
            pass

    def _on_destroy(self, _evt=None):
        if self._trace is not None:
            try:
                self.var.trace_remove("write", self._trace)
            except Exception:
                pass
            self._trace = None

    @property
    def shown(self) -> bool:
        return bool(self._show)


def workbuddy_model_choices() -> list[tuple[str, str]]:
    """WorkBuddy 可切换的模型条目 [(显示文字, 模型 id)]。

    第一项留空 = 自动（读 models.json 第一个，通常是本地自定义 DeepSeek-V4.1-Flash）；
    后面是 ~/.workbuddy/models.json 的本地自定义模型，再加 WorkBuddy 缓存里的云端模型（带倍率）。
    """
    items = [("自动（留空 = WorkBuddy 默认）", "")]
    try:
        models = list_workbuddy_models()
    except Exception:
        models = []
    for m in models:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        mid = str(m["id"])
        name = str(m.get("name") or mid)
        credits = str(m.get("credits") or "").strip()
        tags = []
        if credits:
            tags.append(credits)
        if m.get("local"):
            tags.append("本地自定义")
        else:
            tags.append("云端·需登录")
        label = name + (("（" + "，".join(tags) + "）") if tags else "")
        if items and items[-1][1] == mid:
            continue
        items.append((label, mid))
    return items


def workbuddy_model_label(mid: str) -> str:
    """模型 id → 按钮上的短名字（空 = 自动）。"""
    mid = str(mid or "").strip()
    if not mid:
        return "自动（默认）"
    try:
        for label, m in workbuddy_model_choices()[1:]:
            if m == mid:
                name = label.split("（")[0].strip() or mid
                return name + ("（本地）" if mid.startswith("custom-local:") else "")
    except Exception:
        pass
    return mid


class AddToolDialog:
    """“添加工具”窗口：填表写 runners.json，不用手改 JSON。"""

    def __init__(self, app, parent):
        self.app = app
        self.tk = app.tk
        self.ttk = app.ttk
        self.P = P = app.P
        self.top = self.tk.Toplevel(parent)
        self.top.title("添加工具")
        self.top.configure(bg=P["bg"])
        self.top.transient(parent)
        self.top.resizable(False, False)

        body = self.tk.Frame(self.top, bg=P["bg"])
        body.pack(fill="both", expand=True, padx=20, pady=16)

        self.tk.Label(
            body,
            text="带 * 为必填；保存后直接写入 runners.json，不用手改 JSON。",
            bg=P["bg"], fg=P["muted"], font=app.font_small, anchor="w",
        ).pack(fill="x", pady=(0, 4))

        # 快捷预设（防呆：点一下自动填好常用工具）
        pr = self.tk.Frame(body, bg=P["bg"])
        pr.pack(fill="x", pady=(0, 6))
        self.tk.Label(pr, text="快捷预设", bg=P["bg"], fg=P["muted"], font=app.font_small).pack(side="left")
        app._flat_btn(pr, "WorkBuddy", lambda: self.apply_preset("workbuddy"), padx=10, pady=4, font=app.font_small).pack(
            side="left", padx=(8, 0)
        )
        app._flat_btn(
            pr, "DeepSeek Harness (DSH)", lambda: self.apply_preset("dsh"), kind="accent", padx=10, pady=4, font=app.font_small
        ).pack(side="left", padx=(6, 0))
        app._flat_btn(
            pr, "DeepSeek 直连", lambda: self.apply_preset("openai"), padx=10, pady=4, font=app.font_small
        ).pack(side="left", padx=(6, 0))
        app._flat_btn(pr, "清空重填", self.clear_form, padx=10, pady=4, font=app.font_small).pack(side="left", padx=(6, 0))

        def label(parent, text):
            return self.tk.Label(parent, text=text, bg=P["bg"], fg=P["muted"], font=app.font_small)

        def hint(parent, text):
            return self.tk.Label(parent, text=text, bg=P["bg"], fg=P["placeholder"], font=app.font_small, anchor="w", justify="left")

        def row():
            r = self.tk.Frame(body, bg=P["bg"])
            r.pack(fill="x", pady=5)
            return r

        # 公共字段
        self.name_var = tk_var(self.tk)
        r = row()
        label(r, "工具名 *").pack(side="left")
        HintEntry(app, r, self.name_var, "英文名，如 claude / workbuddy-fast", width=30).frame.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )

        self.display_var = tk_var(self.tk)
        r = row()
        label(r, "显示名").pack(side="left")
        HintEntry(app, r, self.display_var, "下拉框里显示的名字（可空）", width=30).frame.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )

        self.type_var = tk_var(self.tk, "command")
        r = row()
        label(r, "类型 *").pack(side="left")
        self.type_box = self.ttk.Combobox(r, textvariable=self.type_var, values=("command", "workbuddy", "openai"), state="readonly", width=14)
        self.type_box.pack(side="left", padx=(8, 8))
        label(r, "command = 任意命令行工具；workbuddy = 本机 WorkBuddy 无头 CLI；openai = OpenAI 兼容接口直连（如 DeepSeek）").pack(side="left")
        self.type_box.bind("<<ComboboxSelected>>", lambda _e: self._on_type())

        self.timeout_var = tk_var(self.tk, "300")
        r = row()
        label(r, "超时(秒)").pack(side="left")
        self.ttk.Spinbox(r, from_=1, to=3600, increment=30, textvariable=self.timeout_var, width=8).pack(
            side="left", padx=(8, 8)
        )
        label(r, "1~3600 秒，默认 300").pack(side="left")

        # 类型区域
        self.type_area = self.tk.Frame(body, bg=P["bg"])
        self.type_area.pack(fill="x", pady=(4, 0))

        # ---- command 类型 ----
        self.cmd_frame = self.tk.Frame(self.type_area, bg=P["bg"])
        argv_head = self.tk.Frame(self.cmd_frame, bg=P["bg"])
        argv_head.pack(fill="x")
        label(argv_head, "命令与参数 *（每行填一个）").pack(side="left")
        app._flat_btn(
            argv_head, "选择程序文件…", self.on_pick_program, padx=8, pady=2, font=app.font_small
        ).pack(side="right")
        app._flat_btn(
            argv_head, "从文件夹自动找…", self.on_pick_program_folder, padx=8, pady=2, font=app.font_small
        ).pack(side="right", padx=(0, 6))
        self.argv_hint = HintText(
            app, self.cmd_frame,
            "填启动这个工具的命令，每行一个参数，第 1 行是程序名。\n"
            "可以点右上「选择程序文件…」选程序指定文件，或点「从文件夹自动找…」选个大文件夹让程序自动找\n"
            "（会自动识别 dsh.cmd / claude / codex 等）；也可以手填，例如：claude / -p。\n"
            "（提示词会按下面的“提示词传入”方式追加或写到标准输入）",
            height=4,
        )
        self.argv_hint.frame.pack(fill="x", pady=(3, 2))
        self.argv_text = self.argv_hint.text
        self.cmd_info_var = tk_var(self.tk, "")
        self.tk.Label(
            self.cmd_frame, textvariable=self.cmd_info_var, bg=P["bg"], fg=P["accent"],
            font=app.font_small, anchor="w", justify="left", wraplength=int(round(470 * app.scale)),
        ).pack(fill="x")

        r = self.tk.Frame(self.cmd_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "提示词传入 *").pack(side="left")
        self.prompt_var = tk_var(self.tk, "arg")
        self.ttk.Combobox(r, textvariable=self.prompt_var, values=("arg", "stdin"), state="readonly", width=8).pack(
            side="left", padx=(8, 8)
        )
        label(r, "arg = 追加到命令末尾；stdin = 写进标准输入").pack(side="left")

        label(self.cmd_frame, "环境变量（可空）").pack(anchor="w", pady=(4, 0))
        self.env_hint = HintText(
            app, self.cmd_frame,
            "可空。每行填一个环境变量，格式：KEY=VALUE\n"
            "例如：HTTP_PROXY=http://127.0.0.1:7890\n"
            "不要把 API Key / 密码写在这里，让工具自己读系统环境变量",
            height=2,
        )
        self.env_hint.frame.pack(fill="x", pady=(3, 2))
        self.env_text = self.env_hint.text

        # ---- workbuddy 类型 ----
        self.wb_frame = self.tk.Frame(self.type_area, bg=P["bg"])
        self.home_var = tk_var(self.tk)
        r = self.tk.Frame(self.wb_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "安装目录").pack(side="left")
        HintEntry(app, r, self.home_var, "可空自动找；或点「浏览…」选大文件夹自动找程序", width=30).frame.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        app._flat_btn(r, "浏览…", self.on_pick_home, padx=8, pady=2, font=app.font_small).pack(
            side="left", padx=(6, 0)
        )
        self.home_info_var = tk_var(self.tk, "")
        self.home_info = self.tk.Label(
            self.wb_frame, textvariable=self.home_info_var, bg=P["bg"], fg=P["accent"],
            font=app.font_small, anchor="w", justify="left", wraplength=int(round(470 * app.scale)),
        )
        self.home_info.pack(fill="x")
        self.home_var.trace_add("write", lambda *_a: self.home_info_var.set(""))
        self.perm_var = tk_var(self.tk, "default")
        r = self.tk.Frame(self.wb_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "权限模式").pack(side="left")
        self.ttk.Combobox(r, textvariable=self.perm_var, values=PERMISSION_MODES, state="readonly", width=18).pack(
            side="left", padx=(8, 8)
        )
        label(r, "default 只读；要它改文件用 acceptEdits").pack(side="left")
        self.model_var = tk_var(self.tk)          # 实际保存的模型 id（空=自动）
        self.model_display_var = tk_var(self.tk)  # 界面显示名
        r = self.tk.Frame(self.wb_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "模型").pack(side="left")
        self.model_entry = self.ttk.Entry(r, textvariable=self.model_display_var, width=26, state="readonly")
        self.model_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.model_entry.bind("<Button-1>", lambda _e: self.on_pick_model())
        app._flat_btn(r, "选择模型…", self.on_pick_model, padx=8, pady=2, font=app.font_small).pack(
            side="left", padx=(6, 0)
        )
        self.model_display_var.set("自动（留空 = WorkBuddy 默认）")
        self.model_info_var = tk_var(self.tk, "")
        self.model_info_label = self.tk.Label(
            self.wb_frame, textvariable=self.model_info_var, bg=P["bg"], fg=P["muted"],
            font=app.font_small, anchor="w", justify="left", wraplength=int(round(470 * app.scale)),
        )
        self.model_info_label.pack(fill="x")
        self.max_turns_var = tk_var(self.tk)
        r = self.tk.Frame(self.wb_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "最大轮数").pack(side="left")
        HintEntry(app, r, self.max_turns_var, "可空，正整数", width=12).frame.pack(side="left", padx=(8, 0))
        self.keep_session_var = tk_var(self.tk, "")
        r = self.tk.Frame(self.wb_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        self.keep_session_btn = app._flat_btn(
            r, self._keep_text(), self.on_toggle_keep_session, padx=10, pady=3, font=app.font_small
        )
        self.keep_session_btn.pack(side="left")
        label(r, "开启后保留会话并让同任务下一轮续聊（默认关闭，不留会话文件）").pack(side="left", padx=(8, 0))
        # ---- openai 类型（OpenAI 兼容接口直连，如 DeepSeek） ----
        self.oa_frame = self.tk.Frame(self.type_area, bg=P["bg"])
        self.oa_base_var = tk_var(self.tk, "")
        r = self.tk.Frame(self.oa_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "接口地址 *").pack(side="left")
        HintEntry(app, r, self.oa_base_var, "如 https://api.deepseek.com", width=30).frame.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        self.oa_model_var = tk_var(self.tk, "")
        r = self.tk.Frame(self.oa_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "模型 *").pack(side="left")
        HintEntry(app, r, self.oa_model_var, "如 deepseek-chat / deepseek-reasoner", width=30).frame.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        self.oa_keyenv_var = tk_var(self.tk, "DEEPSEEK_API_KEY")
        r = self.tk.Frame(self.oa_frame, bg=P["bg"])
        r.pack(fill="x", pady=5)
        label(r, "Key 环境变量").pack(side="left")
        HintEntry(app, r, self.oa_keyenv_var, "DEEPSEEK_API_KEY", width=30).frame.pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        label(self.oa_frame, "这里只填环境变量的名字（如 DEEPSEEK_API_KEY）；API Key 本身只从系统环境变量读取，不会写进 runners.json。").pack(anchor="w")
        # 错误提示
        self.error_var = tk_var(self.tk, "")
        self.tk.Label(
            body, textvariable=self.error_var, bg=P["bg"], fg=P["red"], font=app.font_small,
            anchor="w", justify="left", wraplength=int(round(540 * app.scale)),
        ).pack(fill="x", pady=(6, 0))

        # 按钮
        btns = self.tk.Frame(body, bg=P["bg"])
        btns.pack(fill="x", pady=(10, 0))
        app._flat_btn(btns, "保存", self.on_save, kind="accent", padx=16, pady=6).pack(side="right")
        app._flat_btn(btns, "取消", self.close, padx=14, pady=6).pack(side="right", padx=(0, 8))

        self._on_type()
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top.bind("<Escape>", lambda _e: self.close())
        self.top.update_idletasks()
        sw, sh = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
        w = min(max(self.top.winfo_reqwidth(), int(round(520 * app.scale))), sw - 20)
        h = min(self.top.winfo_reqheight(), sh - 80)
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 3)
        except Exception:
            x = y = 80
        x = max(10, min(x, sw - w - 10))
        y = max(10, min(y, sh - h - 60))
        self.top.geometry(f"{w}x{h}+{x}+{y}")
        # 不抢全局输入（不用 grab_set）：主窗口不会被“卡死”，对话框开着也能点主界面
        try:
            self.top.lift()
            self.top.focus_set()
        except Exception:
            pass

    def _err(self, msg: str):
        self.error_var.set(msg)

    def on_pick_home(self):
        """点「浏览…」只需要选个大概的文件夹，程序会在里面自动找 WorkBuddy 安装位置（含 versions\\<版本>\\WorkBuddy-app.exe）。"""
        cur = (self.home_var.get() or "").strip()
        init = cur if cur and os.path.isdir(cur) else os.path.expanduser("~")
        d = self.app.filedialog.askdirectory(
            parent=self.top,
            initialdir=init,
            title="选择 WorkBuddy 所在的大文件夹（程序会自动在里面找 WorkBuddy 安装位置）",
        )
        if not d:
            return
        self._err("")
        chosen = os.path.normpath(d)
        found = resolve_workbuddy_home(chosen)
        if found:
            home = os.path.normpath(str(found))
            self.home_var.set(home)
            if os.path.normcase(home) == os.path.normcase(chosen):
                self.home_info_var.set(f"已确认是 WorkBuddy 安装目录：{home}")
            else:
                self.home_info_var.set(f"已自动找到 WorkBuddy 安装目录：{home}")
        else:
            self.home_var.set(chosen)
            self.home_info_var.set("")
            self._err(
                "在所选文件夹（及子文件夹）里没找到 WorkBuddy 安装：需要 versions\\<版本>\\WorkBuddy-app.exe 和 resources\\app.asar。\n"
                "可以选更靠近 WorkBuddy 的文件夹重试，或清空本栏让程序自动探测常见位置。"
            )

    def _current_program_line(self) -> str:
        try:
            lines0 = self.argv_text.get("1.0", "end").splitlines()
            return next((ln.strip().strip('"') for ln in lines0 if ln.strip()), "")
        except Exception:
            return ""

    def _replace_program_line(self, path: str):
        """把“命令与参数”第 1 个非空行换成 path，保留后面的参数行。"""
        lines = self.argv_text.get("1.0", "end").splitlines()
        while lines and not lines[0].strip():
            lines.pop(0)
        rest = lines[1:] if lines else []
        while rest and not rest[-1].strip():
            rest.pop()
        self.argv_text.delete("1.0", "end")
        self.argv_text.insert("1.0", "\n".join([path] + rest) + "\n")

    def _model_choices(self) -> list[tuple[str, str]]:
        """返回 (显示文字, 模型 id) 列表：留空自动 + 本机自定义模型 + WorkBuddy 缓存的云端模型。"""
        return workbuddy_model_choices()

    def _set_model_choice(self, mid: str, label: str = ""):
        mid = (mid or "").strip()
        self.model_var.set(mid)
        if not mid:
            self.model_display_var.set("自动（留空 = WorkBuddy 默认）")
            self.model_info_var.set(
                "留空：自动按 WorkBuddy 默认取（优先本机 models.json 第一个，否则 custom-local:deepseek-flash）"
            )
        else:
            self.model_display_var.set(label or mid)
            if ":" in mid:
                self.model_info_var.set(f"模型 id：{mid}（本地自定义；保存到 runners.json 的 model）")
            else:
                self.model_info_var.set(
                    f"模型 id：{mid}（WorkBuddy 云端模型·需账号登录；"
                    "无头 CLI 现在没登录，执行会报 Authentication required，报错就改回「自动」或本地自定义模型）"
                )

    def _ask_custom_model(self):
        try:
            from tkinter import simpledialog
        except Exception:
            return
        cur = self.model_var.get().strip()
        val = simpledialog.askstring(
            "自定义模型 id",
            "填 CLI 能识别的模型 id（如 custom-local:deepseek-flash 或 hy4.1-flash）：",
            initialvalue=cur, parent=self.top,
        )
        if val is not None and val.strip():
            v = val.strip()
            self._set_model_choice(v, v)

    def on_pick_model(self):
        """点「选择模型…」或点模型框：弹出可选模型菜单（来自本机 models.json 与 WorkBuddy 模型缓存）。"""
        choices = self._model_choices()
        cur = self.model_var.get().strip()
        menu = self.tk.Menu(self.top, tearoff=0)
        for label, mid in choices:
            text = ("✓ " if mid == cur else "") + label
            menu.add_command(label=text, command=lambda m=mid, l=label: self._set_model_choice(m, l))
        menu.add_separator()
        menu.add_command(label="自定义模型 id…", command=self._ask_custom_model)
        try:
            x = self.model_entry.winfo_rootx()
            y = self.model_entry.winfo_rooty() + self.model_entry.winfo_height()
            menu.tk_popup(x, y)
        except Exception:
            pass
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def on_pick_program(self):
        """点「选择程序文件…」从本地选程序（exe/cmd/bat 等），替换“命令与参数”第 1 行，保留其余参数行。"""
        cur = self._current_program_line()
        initdir = os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else os.path.expanduser("~")
        path = self.app.filedialog.askopenfilename(
            parent=self.top,
            title="选择要调用的程序（如 dsh.cmd / claude.exe）",
            initialdir=initdir,
            filetypes=[
                ("程序", "*.exe *.cmd *.bat *.com *.ps1"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        path = os.path.normpath(path)
        if looks_like_uninstaller(path):
            self.cmd_info_var.set("")
            self._err(f"选中的是卸载/修复/更新类程序，不能当成可调用工具：{os.path.basename(path)}\n请选真正干活的程序（如 dsh.cmd、claude.exe）。")
            return
        self._replace_program_line(path)
        self.cmd_info_var.set(f"已选择程序：{path}")
        self._err("")

    def on_pick_program_folder(self):
        """点「从文件夹自动找…」只选个大概的文件夹，程序自动在里面找 dsh.cmd / claude / codex 等可调用程序。"""
        cur = self._current_program_line()
        hint = os.path.basename(cur) if cur else ""
        initdir = os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else os.path.expanduser("~")
        d = self.app.filedialog.askdirectory(
            parent=self.top,
            initialdir=initdir,
            title="选择程序所在的大文件夹（程序会自动在里面找 dsh.cmd / claude / codex 等）",
        )
        if not d:
            return
        self._err("")
        self.cmd_info_var.set("")
        chosen = os.path.normpath(d)
        found = None
        try:
            low_hint = hint.lower()
            if low_hint.startswith("dsh"):
                found = resolve_dsh_cli(chosen)
            if not found:
                found = resolve_program_in_folder(chosen, hint_name=hint or None)
            if not found and resolve_workbuddy_home(chosen):
                self._err(
                    "这是 WorkBuddy 的安装目录。WorkBuddy 请把「类型」改成 workbuddy 用内置适配，"
                    "不需要在命令里选 exe。"
                )
                return
        except Exception as ex:
            self._err(f"自动查找程序出错：{ex}")
            return
        if not found:
            self._err(
                f"在 {chosen} 里没找到可调用的程序（会自动找 dsh.cmd / claude / codex 等；卸载/修复类会被跳过）。\n"
                "可以选更靠近程序的文件夹，或点「选择程序文件…」直接指定文件。"
            )
            return
        path = os.path.normpath(found)
        self._replace_program_line(path)
        self.cmd_info_var.set(f"已自动找到程序：{path}")

    def _unique_name(self, base: str, existing: dict) -> str:
        if base not in existing:
            return base
        for i in range(2, 100):
            n = f"{base}{i}"
            if n not in existing:
                return n
        return base + "_new"

    def _keep_on(self) -> bool:
        return str(self.keep_session_var.get()).strip().lower() in ("1", "true", "yes", "on")

    def _keep_text(self) -> str:
        return "会话续聊：开（点击关闭）" if self._keep_on() else "会话续聊：关（点击开启）"

    def on_toggle_keep_session(self):
        self.keep_session_var.set("" if self._keep_on() else "1")
        try:
            self.keep_session_btn.config(text=self._keep_text())
        except Exception:
            pass

    def _clear_texts(self):
        for attr in ("argv_text", "env_text"):
            try:
                getattr(self, attr).delete("1.0", "end")
            except Exception:
                pass

    def apply_preset(self, kind: str):
        """一键填入常用工具的正确配置，新手不用懂命令行也能用。"""
        self._err("")
        self.cmd_info_var.set("")
        existing = {}
        try:
            existing = load_runners(self.app._store())["runners"]
        except Exception:
            pass
        self._clear_texts()
        if kind == "openai":
            self.name_var.set(self._unique_name("deepseek", existing))
            self.display_var.set("DeepSeek 直连")
            self.type_var.set("openai")
            self.timeout_var.set("600")
            self.oa_base_var.set("https://api.deepseek.com")
            self.oa_model_var.set("deepseek-chat")
            self.oa_keyenv_var.set("DEEPSEEK_API_KEY")
            self._on_type()
            return
        if kind == "workbuddy":
            self.name_var.set(self._unique_name("workbuddy", existing))
            self.display_var.set("WorkBuddy")
            self.type_var.set("workbuddy")
            self.timeout_var.set("300")
            self.home_var.set("")
            self.perm_var.set("default")
            self.model_var.set("")
            self.model_display_var.set("自动（留空 = WorkBuddy 默认）")
            self.model_info_var.set("")
            self.max_turns_var.set("")
            self.keep_session_var.set("")
            try:
                self.keep_session_btn.config(text=self._keep_text())
            except Exception:
                pass
            self._on_type()
            return
        # DeepSeek Harness (DSH)
        self.name_var.set(self._unique_name("dsh", existing))
        self.display_var.set("DeepSeek Harness")
        self.type_var.set("command")
        self.timeout_var.set("600")
        cmd = find_dsh_cli()
        if cmd:
            self.argv_text.insert("1.0", f"{cmd}\nheadless\n-\n")
        else:
            guess = r"C:\DSH\resources\runtime\cli\bin\dsh.cmd"
            self.argv_text.insert("1.0", f"{guess}\nheadless\n-\n")
            self._err("没有自动找到 dsh.cmd：请点右上角「从文件夹自动找…」选 DeepSeek Harness 所在的大文件夹（如 D:\\DSH）让程序自动找，或点「选择程序文件…」直接选 dsh.cmd（也可改“命令与参数”第 1 行）。")
        self.prompt_var.set("stdin")
        self.env_text.delete("1.0", "end")
        self._on_type()

    def clear_form(self):
        self._err("")
        self.cmd_info_var.set("")
        self.name_var.set("")
        self.display_var.set("")
        self.type_var.set("command")
        self.timeout_var.set("300")
        self.home_var.set("")
        self.perm_var.set("default")
        self.model_var.set("")
        self.model_display_var.set("自动（留空 = WorkBuddy 默认）")
        self.model_info_var.set("")
        self.max_turns_var.set("")
        self.keep_session_var.set("")
        self.oa_base_var.set("")
        self.oa_model_var.set("")
        self.oa_keyenv_var.set("DEEPSEEK_API_KEY")
        try:
            self.keep_session_btn.config(text=self._keep_text())
        except Exception:
            pass
        self.prompt_var.set("arg")
        self._clear_texts()
        self._on_type()

    def _on_type(self):
        for f in (self.cmd_frame, self.wb_frame, self.oa_frame):
            f.pack_forget()
        typ = self.type_var.get()
        if typ == "workbuddy":
            self.wb_frame.pack(fill="x")
        elif typ == "openai":
            self.oa_frame.pack(fill="x")
        else:
            self.cmd_frame.pack(fill="x")
        try:
            self.top.update_idletasks()
            sw, sh = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
            w = min(max(self.top.winfo_reqwidth(), int(round(520 * self.app.scale))), sw - 20)
            h = min(self.top.winfo_reqheight(), sh - 80)
            x, y = self.top.winfo_x(), self.top.winfo_y()
            self.top.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

    def on_save(self):
        name = self.name_var.get().strip()
        typ = self.type_var.get()
        if not TOOL_NAME_RE.match(name):
            self._err("工具名只能用英文字母、数字、_ - .，长度 1~40，不能有中文、空格")
            return
        try:
            timeout = int(str(self.timeout_var.get()).strip())
        except (TypeError, ValueError):
            self._err("超时(秒) 需要是整数（1~3600）")
            return
        cfg: dict = {"type": typ, "timeout": timeout}
        disp = self.display_var.get().strip()
        if disp:
            cfg["name"] = disp

        if typ == "command":
            argv = [ln.strip() for ln in self.argv_text.get("1.0", "end").splitlines() if ln.strip()]
            if not argv:
                self._err("命令与参数至少填一行（第 1 行是程序名）")
                return
            # 防呆：命令里有单独的 `-`（表示从标准输入读任务）时，提示词必须走 stdin
            if "-" in argv and self.prompt_var.get() != "stdin":
                self.prompt_var.set("stdin")
            cmd0 = argv[0]
            if looks_like_uninstaller(cmd0):
                self._err(f"“命令与参数”第 1 行像是卸载/修复/更新程序：{os.path.basename(cmd0)}\n不能当成可调用工具，请换成真正干活的程序（dsh.cmd、claude.exe 等）。")
                return
            if not (os.path.exists(cmd0) or shutil.which(cmd0)):
                if not self.app.messagebox.askyesno(
                    "找不到程序",
                    f"找不到程序：{cmd0}\n\n"
                    "“命令与参数”第 1 行要填程序的完整路径，或确认它已加入系统 PATH。\n仍要保存吗？",
                    parent=self.top,
                ):
                    return
            env = {}
            for i, ln in enumerate(self.env_text.get("1.0", "end").splitlines(), 1):
                ln = ln.strip()
                if not ln:
                    continue
                if "=" not in ln:
                    self._err(f"环境变量第 {i} 行格式应为 KEY=VALUE")
                    return
                k, v = ln.split("=", 1)
                k = k.strip()
                if not k:
                    self._err(f"环境变量第 {i} 行缺少变量名")
                    return
                env[k] = v.strip()
            cfg.update(argv=argv, prompt_via=self.prompt_var.get() or "stdin")
            if env:
                cfg["env"] = env
        elif typ == "openai":
            base = self.oa_base_var.get().strip()
            model = self.oa_model_var.get().strip()
            keyenv = self.oa_keyenv_var.get().strip() or "DEEPSEEK_API_KEY"
            if not base or not base.lower().startswith(("http://", "https://")) or any(ch.isspace() for ch in base):
                self._err("接口地址要以 http:// 或 https:// 开头，且不能含空格（如 https://api.deepseek.com）")
                return
            if not model:
                self._err("模型不能为空（如 deepseek-chat）")
                return
            import re as _re
            if not _re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", keyenv):
                self._err("Key 环境变量名不合法：只能是英文字母、数字、下划线，且不能以数字开头（如 DEEPSEEK_API_KEY）")
                return
            cfg.update(base_url=base, model=model, api_key_env=keyenv)
        elif typ == "workbuddy":
            mt_raw = self.max_turns_var.get().strip()
            mt = None
            if mt_raw:
                try:
                    mt = int(mt_raw)
                except ValueError:
                    self._err("最大轮数需要是正整数或留空")
                    return
                if mt <= 0:
                    self._err("最大轮数需要是正整数或留空")
                    return
            raw_home = self.home_var.get().strip()
            home = raw_home
            if raw_home:
                resolved = resolve_workbuddy_home(raw_home)
                if resolved:
                    home = os.path.normpath(str(resolved))
                    if os.path.normcase(home) != os.path.normcase(os.path.normpath(raw_home)):
                        try:
                            self.app.append_log(f"安装目录自动定位：{raw_home} → {home}")
                        except Exception:
                            pass
                else:
                    self._err(
                        f"在 {raw_home} 里没找到 WorkBuddy 安装（需要 versions\\<版本>\\WorkBuddy-app.exe 和 resources\\app.asar）。\n"
                        "请点「浏览…」重选大文件夹，或清空「安装目录」让程序自动探测。"
                    )
                    return
            cfg.update(
                home=home,
                permission_mode=self.perm_var.get() or "default",
                model=self.model_var.get().strip(),
                max_turns=mt,
                keep_session=self._keep_on(),
            )

        store = self.app._store()
        try:
            existing = load_runners(store)["runners"]
        except RunnerError as ex:
            self._err(str(ex))
            return
        overwrite = False
        if name in existing:
            if not self.app.messagebox.askyesno(
                "覆盖工具", f"工具 {name} 已存在，要覆盖它的配置吗？", parent=self.top
            ):
                return
            overwrite = True
        try:
            saved = save_runner(store, name, cfg, overwrite=overwrite)
        except RunnerError as ex:
            self._err(str(ex))
            return
        except Exception as ex:
            self._err(f"保存失败：{ex}")
            return

        self.close()
        self.app.tool_dialog = None
        self.app.append_log(f"已添加工具 {name}：{json.dumps(saved, ensure_ascii=False)}")
        self.app.refresh()
        self.app.show_view("tools")
        if is_dsh_runner(saved):
            self.app.ensure_dsh_env()

    def close(self):
        try:
            self.top.destroy()
        except Exception:
            pass
        if getattr(self.app, "tool_dialog", None) is self:
            self.app.tool_dialog = None
        try:
            self.app.root.deiconify()
            self.app.root.lift()
        except Exception:
            pass


class DeleteToolDialog:
    """“删除工具”窗口：列出 runners.json 里的工具，选中后确认删除。"""

    def __init__(self, app, parent):
        self.app = app
        self.tk = app.tk
        self.ttk = app.ttk
        self.P = P = app.P
        self.top = self.tk.Toplevel(parent)
        self.top.title("删除工具")
        self.top.configure(bg=P["bg"])
        self.top.transient(parent)
        self.top.resizable(False, False)

        body = self.tk.Frame(self.top, bg=P["bg"])
        body.pack(fill="both", expand=True, padx=20, pady=16)
        self.tk.Label(
            body,
            text="选一个工具后点“删除选中”（或双击它）。只改 runners.json，不影响已经跑过的任务和产物。",
            bg=P["bg"], fg=P["muted"], font=app.font_small, anchor="w", justify="left",
            wraplength=int(520 * app.scale),
        ).pack(fill="x", pady=(0, 8))

        wrap = self.tk.Frame(body, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        wrap.pack(fill="both", expand=True)
        self.listbox = self.tk.Listbox(
            wrap,
            bg=P["card"],
            fg=P["text"],
            selectbackground=P["accent"],
            selectforeground=P["on_accent"],
            relief="flat",
            highlightthickness=0,
            font=app.font,
            activestyle="none",
            height=8,
            width=58,
            exportselection=False,
        )
        self.listbox.pack(fill="both", expand=True, padx=6, pady=6)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.on_delete())
        self.listbox.bind("<Return>", lambda _e: self.on_delete())
        self.top.bind("<Escape>", lambda _e: self.close())

        self.msg_var = self.tk.StringVar(master=self.top, value="")
        self.msg_label = self.tk.Label(
            body,
            textvariable=self.msg_var,
            bg=P["bg"],
            fg=P["red"],
            font=app.font_small,
            anchor="w",
            justify="left",
            wraplength=int(520 * app.scale),
        )
        self.msg_label.pack(fill="x", pady=(6, 0))

        btns = self.tk.Frame(body, bg=P["bg"])
        btns.pack(fill="x", pady=(10, 0))
        self.delete_btn = app._flat_btn(btns, "删除选中", self.on_delete, kind="red", padx=14, pady=6)
        self.delete_btn.pack(side="left")
        app._flat_btn(btns, "刷新列表", self.reload, padx=12, pady=6).pack(side="left", padx=(8, 0))
        app._flat_btn(btns, "关闭", self.close, padx=12, pady=6).pack(side="right")

        self._names = []
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.reload()

    def _msg(self, text: str, error: bool = False):
        self.msg_var.set(text)
        self.msg_label.configure(fg=self.P["red"] if error else self.P["muted"])

    def reload(self):
        self._msg("")
        self.listbox.delete(0, "end")
        self._names = []
        try:
            runners = load_runners(self.app._store())["runners"]
        except Exception as ex:
            self._msg(f"读取 runners.json 失败：{ex}", error=True)
            self.delete_btn.configure(state="disabled")
            return
        for name, cfg in runners.items():
            self._names.append(name)
            if isinstance(cfg, dict):
                display = str(cfg.get("name") or "").strip()
                extra = f"  （{display}）" if display and display != name else ""
                self.listbox.insert(
                    "end",
                    f" {name}    [{cfg.get('type') or '?'}]    超时 {cfg.get('timeout', 300)} 秒{extra}",
                )
            else:
                self.listbox.insert("end", f" {name}    [配置异常，可删除]")
        if not self._names:
            self.listbox.insert("end", "  （runners.json 里没有工具可删）")
            self.delete_btn.configure(state="disabled")
        else:
            self.delete_btn.configure(state="normal")
            self.listbox.selection_set(0)

    def on_delete(self):
        if not self._names:
            return
        sel = self.listbox.curselection()
        if not sel or sel[0] >= len(self._names):
            self._msg("先在列表里选一个要删除的工具。", error=True)
            return
        name = self._names[sel[0]]
        if not self.app.messagebox.askyesno(
            "删除工具",
            f"确定从 runners.json 删除工具「{name}」吗？\n\n"
            "删除后“派给工具”下拉里不再有它；已经跑过的任务、产物和日志不受影响。",
            parent=self.top,
        ):
            return
        try:
            removed = delete_runner(self.app._store(), name)
        except RunnerError as ex:
            self._msg(str(ex), error=True)
            self.reload()
            return
        except Exception as ex:
            self._msg(f"删除失败：{ex}", error=True)
            return
        self.app.append_log(f"已删除工具 {name}：{json.dumps(removed, ensure_ascii=False)}")
        self.app.refresh()
        self.app.show_view("tools")
        self.reload()
        if not self._names:
            self._msg("全部工具都删掉了；需要时点右上角“＋ 添加工具”重新加。")
        else:
            self._msg(f"已删除工具 {name}。")

    def close(self):
        try:
            self.top.destroy()
        except Exception:
            pass
        if getattr(self.app, "delete_dialog", None) is self:
            self.app.delete_dialog = None
        try:
            self.app.root.deiconify()
            self.app.root.lift()
        except Exception:
            pass


class AttachmentDialog:
    """「附件管理」窗口：查看某任务的附件（名称/大小/时间），可打开文件、打开文件夹、
    把选中附件引用到本条输入（显示成附件卡片）、删除附件（只删 attachments 里的文件）。"""

    def __init__(self, app, parent, task: str):
        self.app = app
        self.task = str(task)
        self.tk = app.tk
        self.P = P = app.P
        self.top = self.tk.Toplevel(parent)
        self.top.title(f"附件管理 · {self.task}")
        self.top.configure(bg=P["bg"])
        self.top.transient(parent)
        self.top.resizable(True, True)
        wrap = int(600 * app.scale)
        try:
            self.task_dir = Path(app._task_outdir(self.task) or str(default_out_dir(app._store(), self.task)))
        except Exception:
            self.task_dir = Path(str(default_out_dir(app._store(), self.task)))
        self.folder = attachments_dir(self.task_dir)

        body = self.tk.Frame(self.top, bg=P["bg"])
        body.pack(fill="both", expand=True, padx=20, pady=16)
        self.tk.Label(
            body, text=f"附件原件都存在：{self.folder}",
            bg=P["bg"], fg=P["muted"], font=app.font_small, anchor="w", justify="left", wraplength=wrap,
        ).pack(fill="x", pady=(0, 4))
        self.tk.Label(
            body,
            text="双击打开文件；「引用到本条输入」会把选中附件作为待发送附件（显示成输入框上方的小卡片，原件已在附件夹里，不会重复复制）；"
            "「删除所选」只删附件文件本身，不会改输入框文字和已选附件。",
            bg=P["bg"], fg=P["muted"], font=app.font_small, anchor="w", justify="left", wraplength=wrap,
        ).pack(fill="x", pady=(0, 8))

        wrapf = self.tk.Frame(body, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        wrapf.pack(fill="both", expand=True)
        self.listbox = self.tk.Listbox(
            wrapf, bg=P["card"], fg=P["text"], selectbackground=P["accent"], selectforeground=P["on_accent"],
            relief="flat", highlightthickness=0, font=app.font_mono, activestyle="none",
            height=10, width=72, exportselection=False, selectmode="extended",
        )
        self.listbox.pack(fill="both", expand=True, padx=6, pady=6)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.on_open_file())
        self.top.bind("<Escape>", lambda _e: self.close())

        self.msg_var = self.tk.StringVar(master=self.top, value="")
        self.msg_label = self.tk.Label(
            body, textvariable=self.msg_var, bg=P["bg"], fg=P["red"], font=app.font_small,
            anchor="w", justify="left", wraplength=wrap,
        )
        self.msg_label.pack(fill="x", pady=(6, 0))

        btns = self.tk.Frame(body, bg=P["bg"])
        btns.pack(fill="x", pady=(10, 0))
        self.open_file_btn = app._flat_btn(btns, "打开文件", self.on_open_file, padx=10, pady=6)
        self.open_file_btn.pack(side="left")
        self.open_dir_btn = app._flat_btn(btns, "打开文件夹", self.on_open_folder, padx=10, pady=6)
        self.open_dir_btn.pack(side="left", padx=(8, 0))
        self.add_desc_btn = app._flat_btn(btns, "引用到本条输入", self.on_add_to_desc, kind="accent", padx=10, pady=6)
        self.add_desc_btn.pack(side="left", padx=(8, 0))
        self.delete_btn = app._flat_btn(btns, "删除所选", self.on_delete, kind="red", padx=10, pady=6)
        self.delete_btn.pack(side="left", padx=(8, 0))
        app._flat_btn(btns, "刷新", self.reload, padx=10, pady=6).pack(side="left", padx=(8, 0))
        app._flat_btn(btns, "关闭", self.close, padx=12, pady=6).pack(side="right")

        self._items: list[dict] = []
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.reload()

    def _msg(self, text: str, error: bool = False):
        self.msg_var.set(text)
        try:
            self.msg_label.configure(fg=self.P["red"] if error else self.P["muted"])
        except Exception:
            pass

    @staticmethod
    def _fmt_size(n: int) -> str:
        try:
            n = int(n)
        except (TypeError, ValueError):
            return "?"
        if n < 1024:
            return f"{n} B"
        if n < 1024 * 1024:
            return f"{n / 1024:.1f} KB"
        return f"{n / (1024 * 1024):.2f} MB"

    def _set_actions(self, state: str):
        for b in (getattr(self, "open_file_btn", None), getattr(self, "add_desc_btn", None),
                  getattr(self, "delete_btn", None)):
            if b is not None:
                try:
                    b.configure(state=state)
                except Exception:
                    pass

    def reload(self):
        self._msg("")
        try:
            self.listbox.delete(0, "end")
        except Exception:
            return
        self._items = list_attachments(self.task_dir)
        try:
            exists = self.folder.is_dir()
        except Exception:
            exists = False
        try:
            self.open_dir_btn.configure(state="normal" if exists else "disabled")
        except Exception:
            pass
        if not self._items:
            self.listbox.insert("end", "  （这个任务还没有附件：可把文件拖进主窗口或点「添加文件/文档…」）")
            self._set_actions("disabled")
            self.delete_btn.configure(state="disabled")
            return
        import time as _time
        total = 0
        for it in self._items:
            total += int(it.get("size") or 0)
            try:
                mt = _time.strftime("%Y-%m-%d %H:%M", _time.localtime(it.get("mtime") or 0))
            except Exception:
                mt = ""
            self.listbox.insert(
                "end", f" {it['name']}    {self._fmt_size(it.get('size', 0))}    {mt}"
            )
        self._set_actions("normal")
        self.delete_btn.configure(state="normal")
        self.listbox.selection_set(0)
        self._msg(f"共 {len(self._items)} 个附件，合计 {self._fmt_size(total)}。")

    def _selected(self) -> list[dict]:
        try:
            idxs = list(self.listbox.curselection())
        except Exception:
            idxs = []
        return [self._items[i] for i in idxs if 0 <= i < len(self._items)]

    def on_open_file(self):
        sel = self._selected()
        if not sel:
            self._msg("先在列表里选一个附件。", error=True)
            return
        it = sel[0]
        p = Path(str(it.get("path") or ""))
        if not p.is_file():
            self._msg("文件不存在（可能已被删除），列表已刷新。", error=True)
            self.reload()
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(p))
            else:
                import subprocess
                subprocess.Popen(["xdg-open", str(p)])
            self.app.append_log(f"【附件】已打开任务 {self.task} 的附件「{it.get('name')}」。")
        except Exception as ex:
            self._msg(f"打开失败：{ex}", error=True)

    def on_open_folder(self):
        try:
            if not self.folder.is_dir():
                self._msg("这个任务还没有附件文件夹（还没有附件）。", error=True)
                return
            if hasattr(os, "startfile"):
                os.startfile(str(self.folder))
            else:
                import subprocess
                subprocess.Popen(["xdg-open", str(self.folder)])
            self.app.append_log(f"【附件】已打开任务 {self.task} 的附件文件夹：{self.folder}")
        except Exception as ex:
            self._msg(f"打开文件夹失败：{ex}", error=True)

    def on_add_to_desc(self):
        sel = self._selected()
        if not sel:
            self._msg("先在列表里选要引用的附件（可按住 Ctrl/Shift 多选）。", error=True)
            return
        paths = [str(it.get("path") or "") for it in sel if it.get("path")]
        self.app.task_var.set(self.task)
        self.app._on_files_dropped(paths)
        self._msg(f"已把选中的 {len(paths)} 个附件作为待发送附件排进后台（会显示在输入框上方，进度见主窗口）。")

    def on_delete(self):
        sel = self._selected()
        if not sel:
            self._msg("先在列表里选要删除的附件。", error=True)
            return
        names = "、".join(str(it.get("name")) for it in sel[:8])
        if len(sel) > 8:
            names += f" 等共 {len(sel)} 个"
        if not self.app.messagebox.askyesno(
            "删除附件",
            f"确定从任务 {self.task} 的 attachments 文件夹里删除：\n{names}\n\n"
            "只删附件文件本身，不会改输入框文字和已选附件，也不会动任务的其它产物。"
            "删错了可以重新把原件拖进来（或手动从回收站/原位置找回）。",
            parent=self.top,
        ):
            return
        ok_n, errs = 0, []
        for it in sel:
            r = remove_attachment(self.task_dir, it.get("path") or it.get("name") or "")
            if r.get("ok"):
                ok_n += 1
                self.app.append_log(f"【附件】已删除任务 {self.task} 的附件「{r.get('name')}」。")
            else:
                errs.append(f"{it.get('name')}：{r.get('error') or '删除失败'}")
        self.reload()
        if errs:
            self._msg("有附件没删掉：" + "；".join(errs), error=True)
            try:
                self.app.messagebox.showinfo("删除附件", "\n".join(errs), parent=self.top)
            except Exception:
                pass
        elif ok_n:
            self._msg(f"已删除 {ok_n} 个附件。")

    def close(self):
        try:
            self.top.destroy()
        except Exception:
            pass
        if getattr(self.app, "attach_dialog", None) is self:
            self.app.attach_dialog = None
        try:
            self.app.root.deiconify()
            self.app.root.lift()
        except Exception:
            pass


class WorkBuddyLoginDialog:
    """「登录 WorkBuddy」窗口：显示登录状态与浏览器授权链接，后台等待 ACP 登录结果。"""

    def __init__(self, app, parent, runner, cfg):
        import queue as _queue

        self.app = app
        self.tk = app.tk
        self.P = P = app.P
        self.runner = runner
        self.cfg = dict(cfg)
        self._queue = _queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._poll_id = None
        self._closed = False
        self._url = ""
        self._logged_in = False
        self._exe = ""
        self._script = ""
        self._cfg_dir = None
        self._auth_file = None
        self._init_error = ""
        self._login_nick = ""
        self._close_after = None
        self.AUTO_CLOSE_MS = 600  # 登录成功后停留一下再自动关窗并弹出成功提示

        self.top = self.tk.Toplevel(parent)
        self.top.title("登录 WorkBuddy")
        self.top.configure(bg=P["bg"])
        self.top.transient(parent)
        self.top.resizable(False, False)

        wrap = int(560 * app.scale)
        body = self.tk.Frame(self.top, bg=P["bg"])
        body.pack(fill="both", expand=True, padx=20, pady=16)
        self.tk.Label(
            body,
            text=(
                "用 WorkBuddy 账号登录后，选云端模型（均衡 / 极致 / Hy4.1 flash / Kimi 等）"
                "就能在 Handoff 的无头调用里使用。\n"
                "凭据保存在 Handoff 自己的文件里，不会改动桌面端 WorkBuddy 的登录；"
                "登录一次可用约 30 天，期间不用重复登录。"
            ),
            bg=P["bg"], fg=P["muted"], font=app.font_small, anchor="w", justify="left",
            wraplength=wrap,
        ).pack(fill="x", pady=(0, 10))

        # 当前登录状态
        self.status_var = self.tk.StringVar(master=self.top, value="")
        self.status_label = self.tk.Label(
            body, textvariable=self.status_var, bg=P["bg"], fg=P["text"], font=app.font,
            anchor="w", justify="left", wraplength=wrap,
        )
        self.status_label.pack(fill="x", pady=(0, 10))

        # 登录链接
        self.tk.Label(
            body, text="登录链接（点「开始登录」后生成）", bg=P["bg"], fg=P["muted"],
            font=app.font_small, anchor="w",
        ).pack(fill="x")
        url_row = self.tk.Frame(body, bg=P["bg"])
        url_row.pack(fill="x", pady=(4, 0))
        self.url_var = self.tk.StringVar(master=self.top, value="")
        self.url_entry = self.tk.Entry(
            url_row, textvariable=self.url_var, state="readonly", bg=P["card"], fg=P["text"],
            readonlybackground=P["card"], insertbackground=P["text"], relief="flat",
            highlightthickness=1, highlightbackground=P["border"], highlightcolor=P["accent"],
            font=app.font_small,
        )
        self.url_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.copy_btn = app._flat_btn(url_row, "复制链接", self.on_copy_url, padx=8, pady=5)
        self.copy_btn.pack(side="left", padx=(6, 0))
        self.open_btn = app._flat_btn(url_row, "打开浏览器", self.on_open_browser, padx=8, pady=5)
        self.open_btn.pack(side="left", padx=(6, 0))

        self.hint_var = self.tk.StringVar(master=self.top, value="")
        self.hint_label = self.tk.Label(
            body, textvariable=self.hint_var, bg=P["bg"], fg=P["muted"], font=app.font_small,
            anchor="w", justify="left", wraplength=wrap,
        )
        self.hint_label.pack(fill="x", pady=(8, 0))

        btns = self.tk.Frame(body, bg=P["bg"])
        btns.pack(fill="x", pady=(14, 0))
        self.login_btn = app._flat_btn(btns, "开始登录", self.start_login, kind="accent", padx=14, pady=6)
        self.login_btn.pack(side="left")
        app._flat_btn(btns, "关闭", self.close, padx=12, pady=6).pack(side="right")

        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top.bind("<Escape>", lambda _e: self.close())
        self._prepare_targets()
        self._refresh_status()
        self._update_url_buttons()

    # ---- 状态 ----
    def _prepare_targets(self):
        try:
            self._exe, self._script = _find_workbuddy(str(self.cfg.get("home") or ""))
        except Exception as ex:
            self._init_error = str(ex)
            return
        try:
            self._cfg_dir = _wb_config_dir()
        except Exception as ex:
            self._init_error = str(ex)
            return
        self._auth_file = workbuddy_handoff_auth_file(self._cfg_dir)

    def _set_status(self, text: str, error: bool = False):
        try:
            self.status_var.set(text)
            self.status_label.configure(fg=self.P["red"] if error else self.P["text"])
        except Exception:
            pass

    def _refresh_status(self):
        if self._init_error:
            self._set_status("当前状态：无法登录（%s）" % self._init_error, error=True)
            self._logged_in = False
            return False
        st = workbuddy_auth_status(self._auth_file)
        self._logged_in = bool(st.get("logged_in"))
        self._set_status("当前状态：" + workbuddy_auth_status_text(st), error=bool(st.get("expired")))
        return self._logged_in

    def _update_url_buttons(self):
        state = "normal" if self._url else "disabled"
        for btn in (getattr(self, "copy_btn", None), getattr(self, "open_btn", None)):
            if btn is not None:
                try:
                    btn.configure(state=state)
                except Exception:
                    pass

    # ---- 登录 ----
    def start_login(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if self._init_error:
            self._set_status("无法登录：%s" % self._init_error, error=True)
            return
        self._stop.clear()
        self._url = ""
        self.url_var.set("")
        self._update_url_buttons()
        self.hint_var.set("")
        self.login_btn.configure(state="disabled", text="正在启动…")
        self._set_status("正在启动 WorkBuddy 登录流程…", error=False)
        env = build_workbuddy_env(self._cfg_dir, self._auth_file)
        self._thread = threading.Thread(
            target=self._run_login, args=(env,), daemon=True, name="wb-login"
        )
        self._thread.start()
        self._schedule_poll()

    def _run_login(self, env):
        try:
            import tempfile

            res = acp_login(
                self._exe, self._script, env, cwd=tempfile.gettempdir(),
                on_url=lambda u: self._queue.put(("url", str(u))),
                stop_event=self._stop,
                timeout=LOGIN_TIMEOUT,
            )
            self._queue.put(("ok", res))
        except Exception as ex:
            self._queue.put(("err", str(ex)))

    def _schedule_poll(self):
        if self._closed:
            return
        try:
            self._poll_id = self.top.after(120, self._poll)
        except Exception:
            self._poll_id = None

    def _poll(self):
        self._poll_id = None
        if self._closed:
            return
        keep = True
        while True:
            try:
                kind, payload = self._queue.get_nowait()
            except Exception:
                break
            if kind == "url":
                self._show_url(str(payload))
            elif kind == "ok":
                self._on_login_ok(payload)
                keep = False
            elif kind == "err":
                self._on_login_err(str(payload))
                keep = False
        if not keep:
            return
        if self._thread is not None and self._thread.is_alive():
            self._schedule_poll()
        else:
            self._on_login_err("登录线程已结束但没有返回结果")

    def _show_url(self, url: str):
        self._url = url
        self.url_var.set(url)
        self._update_url_buttons()
        self.login_btn.configure(text="等待登录…")
        self._set_status("请在浏览器中打开上面的链接，用 WorkBuddy 账号登录并确认授权。", error=False)
        self.hint_var.set("登录成功后会自动更新状态；网页提示“登录成功”即可关闭浏览器，回到这里等待几秒。")

    def _on_login_ok(self, res):
        info = (res or {}).get("userinfo") if isinstance(res, dict) else {}
        nick = ""
        if isinstance(info, dict):
            nick = str(info.get("nickname") or info.get("userName") or info.get("userId") or "").strip()
        self._login_nick = nick
        try:
            self.login_btn.configure(state="disabled", text="登录成功")
        except Exception:
            pass
        self._refresh_status()
        if not self._logged_in and nick:
            self._set_status("已登录：" + nick, error=False)
        self.hint_var.set("登录成功，窗口即将自动关闭…")
        try:
            self.app.append_log(
                "WorkBuddy 已登录%s；凭据已保存到 %s（有效期约 30 天，云端模型可直接使用）"
                % (("：" + nick) if nick else "", self._auth_file or "")
            )
        except Exception:
            pass
        try:
            self.app._update_login_button()
        except Exception:
            pass
        self._queue_result = res
        # 停留片刻让用户看到「登录成功」，随后自动关闭小窗口并弹出成功提示
        try:
            self._close_after = self.top.after(self.AUTO_CLOSE_MS, self._finish_login_success)
        except Exception:
            self._finish_login_success()

    def _finish_login_success(self):
        self._close_after = None
        if self._closed:
            return
        nick = self._login_nick
        auth_path = self._auth_file
        self.close()
        try:
            self.app.messagebox.showinfo(
                "登录成功",
                "WorkBuddy 登录成功%s\n\n凭据已保存到：\n%s\n\n现在可以在「模型」里选择云端模型（均衡 / 极致 / Hy4.1 flash / Kimi 等）；约 30 天内不用再登录。"
                % (("：" + nick) if nick else "", auth_path or ""),
                parent=self.app.root,
            )
        except Exception:
            pass

    def _on_login_err(self, msg: str):
        try:
            self.login_btn.configure(state="normal", text="重试登录")
        except Exception:
            pass
        self._set_status("登录失败：" + msg, error=True)
        self.hint_var.set("可点「重试登录」重新生成登录链接。")
        try:
            self.app.append_log("WorkBuddy 登录未完成：" + msg)
        except Exception:
            pass

    # ---- 链接操作 ----
    def on_copy_url(self):
        if not self._url:
            return
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(self._url)
            self.top.update_idletasks()
            self.hint_var.set("链接已复制到剪贴板，粘贴到浏览器打开即可。")
        except Exception as ex:
            self.hint_var.set(f"复制失败：{ex}")

    def on_open_browser(self):
        if not self._url:
            return
        try:
            import webbrowser

            ok = webbrowser.open(self._url)
            self.hint_var.set(
                "已尝试打开浏览器；没弹出就用「复制链接」手动打开。"
                if ok else "打开浏览器失败，请用「复制链接」手动打开。"
            )
        except Exception as ex:
            self.hint_var.set(f"打开浏览器失败：{ex}")

    def close(self):
        self._closed = True
        self._stop.set()
        if self._close_after is not None:
            try:
                self.top.after_cancel(self._close_after)
            except Exception:
                pass
            self._close_after = None
        if self._poll_id is not None:
            try:
                self.top.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        try:
            self.top.destroy()
        except Exception:
            pass
        if getattr(self.app, "login_dialog", None) is self:
            self.app.login_dialog = None
        try:
            self.app._update_login_button()
        except Exception:
            pass


def tk_var(tkmod, value=""):
    return tkmod.StringVar(value=value)


class App:
    REFRESH_MS = 2000
    PERM_POLL_MS = 120  # 权限确认请求轮询间隔：后台执行线程放进队列，这里转到主线程弹窗
    ATTACH_POLL_MS = 80  # 附件后台处理进度轮询间隔（复制/提取在后台线程，主线程只刷新进度和说明）

    def __init__(self, tkmod, initial_dir=None):
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.state = None
        self._suppress_select = False
        self._running = {}  # 正在后台执行的任务：task -> {"slot": None|(code, out), "runner": str, "started": ts}
        self._turns_task = None  # 当前详情区显示的是哪个任务的历史轮次
        self._turns_n = 0
        self._perm_queue = queue.Queue()  # 工具权限确认请求（后台线程 put，主线程 _poll_permissions 弹窗）
        self._perm_top = None  # 正在显示的权限确认弹窗
        self._closed = False
        self._perm_asker = None
        self.view = "tasks"
        self.nav_btns = {}
        self.hints = {}
        self._btn_colors = {}
        self.tool_dialog = None
        self.delete_dialog = None
        self.attach_dialog = None
        self.login_dialog = None
        self._attach_batch = None  # 后台附件处理批（AttachmentBatch）：复制原件 + 提取文字
        self._pending_attach = []  # 本条输入待发送的附件（像 WorkBuddy 的附件小卡片，不把正文倒进输入框）：[{name,path,text,truncated,task,block,chars}]
        self._controller_sync_key = None
        self._compress_sync_key = None
        self._thread_key = None
        self._task_tree_sig = None
        self._task_menu = None
        self._perm_menu = None
        self.theme = _load_theme()
        self.P = THEMES[self.theme]
        self.scale = _enable_dpi_awareness()

        self.root = tk.Tk()
        try:
            ico = _asset("app.ico")
            if os.path.exists(ico):
                self.root.iconbitmap(ico)
        except Exception:
            pass
        self.root.title("Handoff · 多工具任务协作台")
        self.root.geometry(f"{int(round(1260 * self.scale))}x{int(round(820 * self.scale))}")
        self.root.minsize(int(round(1040 * self.scale)), int(round(660 * self.scale)))
        self.root.configure(bg=self.P["bg"])

        self.aborted = False
        d = resolve_initial_dir(initial_dir)
        if not d:
            # 首次打开（或上次目录已失效）：操作前先让用户指定工作目录，选了才继续
            d = self._prompt_directory()
            if not d:
                self.aborted = True
                try:
                    self.root.destroy()
                except Exception:
                    pass
                return
            _save_last_dir(d)

        self._setup_style()
        self._build(d)
        # 旧版把产物位置记在 gui_state.json（本机私有）：启动时迁进工作目录任务元数据，之后 gui_state 只留本机偏好
        try:
            _store0 = Store(d)
            if _store0.initialized():
                _migrate_legacy_out_dirs(_store0)
        except Exception:
            pass
        self._install_edit_bindings()
        self.show_view("tasks")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Destroy>", self._on_root_destroy, add="+")
        self._perm_asker = self._on_permission_request
        set_permission_asker(self._perm_asker)
        self.root.after(self.PERM_POLL_MS, self._poll_permissions)
        self.root.after(10, self._apply_titlebar)
        self.root.after(120, self._enable_drop_target)
        self.root.after(100, self._tick)

    def _apply_titlebar(self):
        """Windows 下让系统标题栏跟随深色/浅色主题（DWM 沉浸式深色标题栏）。"""
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            val = ctypes.c_int(1 if self.theme == "dark" else 0)
            for attr in (20, 19):
                try:
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
                except Exception:
                    pass
        except Exception:
            pass

    def _prompt_directory(self):
        """首次使用弹窗选工作目录；取消则确认是否退出。返回目录或 None。"""
        start = str(Path.home())
        while True:
            d = self.filedialog.askdirectory(
                parent=self.root,
                title="首次使用：请选择 Handoff 工作目录（多个 AI 工具共享的协作项目文件夹）",
                mustexist=True,
                initialdir=start,
            )
            if d:
                return str(Path(d))
            if not self.messagebox.askyesno(
                "需要指定工作目录",
                "必须先指定一个工作目录才能开始协作，之后会自动沿用这个目录。\n要重新选择吗？",
                parent=self.root,
            ):
                return None

    # ---------------- 主题 ----------------
    def _setup_style(self):
        tk, ttk = self.tk, self.ttk
        import tkinter.font as tkfont

        P = self.P
        family = "Microsoft YaHei UI" if sys.platform.startswith("win") else "Sans"
        try:
            families = set(tkfont.families())
            if family not in families:
                family = tkfont.nametofont("TkDefaultFont").actual().get("family", "TkDefaultFont")
        except Exception:
            family = "TkDefaultFont"
        try:
            tkfont.nametofont("TkDefaultFont").configure(family=family, size=10)
            tkfont.nametofont("TkTextFont").configure(family=family, size=10)
            tkfont.nametofont("TkHeadingFont").configure(family=family, size=10, weight="bold")
        except Exception:
            pass
        self.font = (family, 10)
        self.font_small = (family, 9)
        self.font_bold = (family, 10, "bold")
        self.font_logo = (family, 15, "bold")
        self.font_title = (family, 20, "bold")
        self.font_section = (family, 10, "bold")
        mono = "Consolas" if sys.platform.startswith("win") else "monospace"
        self.font_mono = (mono, 10)

        self.root.option_add("*TCombobox*Listbox.background", P["card"])
        self.root.option_add("*TCombobox*Listbox.foreground", P["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", P["accent"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", P["on_accent"])
        self.root.option_add("*TCombobox*Listbox.font", self.font)

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(".", font=self.font, background=P["bg"], foreground=P["text"])

        for name in ("TEntry", "TCombobox", "TSpinbox"):
            style.configure(
                name,
                fieldbackground=P["input"],
                background=P["card2"],
                foreground=P["text"],
                bordercolor=P["border"],
                lightcolor=P["border"],
                darkcolor=P["border"],
                insertcolor=P["text"],
                padding=int(round(7 * self.scale)),
                arrowcolor=P["muted"],
            )
            style.map(
                name,
                bordercolor=[("focus", P["accent"])],
                lightcolor=[("focus", P["accent"])],
                fieldbackground=[("readonly", P["input"]), ("disabled", P["bg"])],
                foreground=[("readonly", P["text"]), ("disabled", P["muted"])],
                arrowcolor=[("disabled", P["faint"])],
            )
        style.map(
            "TCombobox",
            selectbackground=[("readonly", P["input"])],
            selectforeground=[("readonly", P["text"])],
            fieldbackground=[("readonly", P["input"])],
            arrowcolor=[("readonly", P["muted"])],
        )

        style.configure(
            "Side.Treeview",
            background=P["sidebar"],
            fieldbackground=P["sidebar"],
            foreground=P["sub"],
            rowheight=int(round(34 * self.scale)),
            borderwidth=0,
            relief="flat",
            font=self.font,
        )
        style.map(
            "Side.Treeview",
            background=[("selected", P["active"])],
            foreground=[("selected", P["text"])],
        )
        style.configure(
            "Vertical.TScrollbar",
            background=P["scroll_thumb"],
            troughcolor=P["console_bg"],
            bordercolor=P["console_bg"],
            arrowcolor=P["muted"],
        )

    # ---------------- 小部件工厂 ----------------
    def _flat_btn(self, parent, text, command, kind="ghost", font=None, padx=12, pady=6, **kw):
        P = self.P
        kinds = {
            "accent": (P["accent"], P["on_accent"], P["accent_hover"]),
            "green": (P["green"], P["on_accent"], P["green_hover"]),
            "ghost": (P["card2"], P["text"], P["hover"]),
            "sidebar": (P["sidebar"], P["sub"], P["hover"]),
            "red": (P["red_bg"], P["red"], P["red_hover"]),
        }
        bg, fg, hover = kinds.get(kind, kinds["ghost"])
        sc = self.scale
        b = self.tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=hover,
            activeforeground=fg,
            disabledforeground=P["faint"],
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            padx=int(round(padx * sc)),
            pady=int(round(pady * sc)),
            font=font or self.font,
            **kw,
        )
        self._btn_colors[b] = [bg, hover]

        def on_enter(_e, w=b):
            try:
                if str(w["state"]) != "disabled":
                    w.configure(bg=self._btn_colors[w][1])
            except Exception:
                pass

        def on_leave(_e, w=b):
            try:
                w.configure(bg=self._btn_colors[w][0])
            except Exception:
                pass

        b.bind("<Enter>", on_enter)
        b.bind("<Leave>", on_leave)
        return b

    def _hint_entry(self, key, parent, var, hint, width=None, font=None) -> HintEntry:
        h = HintEntry(self, parent, var, hint, width=width, font=font)
        self.hints[key] = h
        # 回车直接触发对应操作（不用鼠标点按钮）
        if key in self._ENTER_ACTIONS:
            h.entry.bind("<Return>", lambda _e, k=key: self._enter_submit(k), add="+")
            h.entry.bind("<KP_Enter>", lambda _e, k=key: self._enter_submit(k), add="+")
        return h

    def _hint_textarea(self, key, parent, var, hint, height=4, font=None) -> HintTextArea:
        """多行说明框：Enter 触发对应操作，Shift+Enter 插入换行。"""
        h = HintTextArea(self, parent, var, hint, height=height, font=font)
        self.hints[key] = h
        if key in self._ENTER_ACTIONS:
            h.text.bind("<Return>", lambda e, k=key: self._textarea_enter(e, k), add="+")
            h.text.bind("<KP_Enter>", lambda _e, k=key: self._enter_submit(k), add="+")
        return h

    def _textarea_enter(self, event, key: str):
        """多行输入框里的 Enter：普通 Enter = 执行；Shift+Enter = 换行（Ctrl+Enter 也执行）。"""
        try:
            state = int(getattr(event, "state", 0) or 0)
        except Exception:
            state = 0
        if state & 0x0001:  # Shift 按下
            try:
                w = getattr(event, "widget", None)
                if w is not None:
                    w.insert("insert", "\n")
                    w.see("insert")
            except Exception:
                pass
            return "break"
        return self._enter_submit(key)

    # 哪个输入框按回车触发什么（返回 "break" 阻止默认行为）
    _ENTER_ACTIONS = {
        "desc": "on_run_tool",
        "task": "on_run_tool",
        "result": "on_result",
        "note": "on_note",
        "notetask": "on_note",
        "veto": "on_veto",
        "outdir": "on_pick_outdir",
    }

    def _enter_submit(self, key: str):
        fn_name = self._ENTER_ACTIONS.get(key)
        fn = getattr(self, fn_name, None) if fn_name else None
        if fn is not None:
            try:
                fn()
            except Exception:
                self.append_log(traceback.format_exc())
        return "break"

    # ---------------- 鼠标右键粘贴 / 复制 / 剪切 ----------------
    def _install_edit_bindings(self):
        """给所有输入框（含后面弹出的对话框）装右键菜单：剪切 / 复制 / 粘贴 / 全选。"""
        self._edit_menu = None
        for cls in ("Entry", "TEntry", "TCombobox", "Text"):
            try:
                self.root.bind_class(cls, "<Button-3>", self._show_edit_menu, add="+")
            except Exception:
                pass

    def _edit_action(self, widget, action: str):
        tk = self.tk
        is_text = isinstance(widget, tk.Text)
        try:
            if action == "select_all":
                if is_text:
                    widget.tag_add("sel", "1.0", "end-1c")
                    widget.mark_set("insert", "1.0")
                else:
                    widget.select_range(0, "end")
                    widget.icursor("end")
                return
            if action in ("copy", "cut"):
                if is_text:
                    txt = widget.get("sel.first", "sel.last") if widget.tag_ranges("sel") else ""
                else:
                    txt = widget.selection_get() if widget.selection_present() else ""
                if not txt:
                    return
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(txt)
                except Exception:
                    return
                if action == "cut":
                    try:
                        if is_text:
                            if str(widget.cget("state")) == "normal":
                                widget.delete("sel.first", "sel.last")
                        else:
                            if str(widget.cget("state")) != "disabled":
                                widget.delete("sel.first", "sel.last")
                    except Exception:
                        pass
                return
            if action == "paste":
                try:
                    txt = self.root.clipboard_get()
                except Exception:
                    return
                if not txt:
                    return
                if is_text:
                    if str(widget.cget("state")) != "normal":
                        return
                    if widget.tag_ranges("sel"):
                        widget.delete("sel.first", "sel.last")
                    widget.insert("insert", txt)
                else:
                    if str(widget.cget("state")) == "disabled":
                        return
                    try:
                        if widget.selection_present():
                            widget.delete("sel.first", "sel.last")
                    except Exception:
                        pass
                    widget.insert("insert", txt)
                return
        except Exception:
            pass

    def _show_edit_menu(self, event, widget=None):
        w = widget or getattr(event, "widget", None)
        if w is None:
            return "break"
        tk = self.tk
        P = self.P
        menu = tk.Menu(
            self.root, tearoff=0, bg=P["card"], fg=P["text"],
            activebackground=P["accent"], activeforeground="#FFFFFF", bd=0,
        )
        menu.add_command(label="剪切", command=lambda: self._edit_action(w, "cut"))
        menu.add_command(label="复制", command=lambda: self._edit_action(w, "copy"))
        menu.add_command(label="粘贴", command=lambda: self._edit_action(w, "paste"))
        menu.add_separator()
        menu.add_command(label="全选", command=lambda: self._edit_action(w, "select_all"))
        self._edit_menu = menu
        try:
            w.focus_set()
        except Exception:
            pass
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass
        return "break"

    # ---------------- 构建界面 ----------------
    def _build(self, initial_dir):
        tk = self.tk
        P = self.P

        # 左侧栏
        self.sidebar = tk.Frame(self.root, bg=P["sidebar"], width=int(round(240 * self.scale)))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self._build_sidebar(initial_dir)

        # 右侧主区
        self.main = tk.Frame(self.root, bg=P["bg"])
        self.main.pack(side="left", fill="both", expand=True)
        self._build_main(initial_dir)

    def _build_sidebar(self, initial_dir):
        tk, ttk = self.tk, self.ttk
        P = self.P
        sb = self.sidebar

        # logo 行
        logo = tk.Frame(sb, bg=P["sidebar"])
        logo.pack(fill="x", padx=14, pady=(14, 2))
        tk.Label(logo, text="Handoff", bg=P["sidebar"], fg=P["text"], font=self.font_logo).pack(side="left")
        tk.Label(
            logo, text=" 协作台", bg=P["sidebar"], fg=P["muted"], font=self.font_small
        ).pack(side="left", pady=(5, 0))

        # 新任务 按钮（类似 DSH 的“新会话”）
        new_btn = tk.Button(
            sb,
            text=" ＋  新任务",
            anchor="w",
            command=self.new_task,
            bg=P["card2"],
            fg=P["text"],
            activebackground=P["hover"],
            activeforeground=P["text"],
            relief="flat",
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            padx=12,
            pady=8,
            font=self.font,
        )
        new_btn.pack(fill="x", padx=12, pady=(10, 8))

        # 导航
        for key, label in (("tasks", "任务"), ("log", "消息 / 收件箱"), ("notes", "备注 / 禁区"), ("tools", "工具")):
            b = self._flat_btn(sb, "   " + label, lambda k=key: self.show_view(k), kind="sidebar", anchor="w", padx=8, pady=6)
            b.pack(fill="x", padx=8, pady=1)
            self.nav_btns[key] = b

        tk.Frame(sb, bg=P["border"], height=1).pack(fill="x", padx=12, pady=10)

        # 任务列表
        head = tk.Frame(sb, bg=P["sidebar"])
        head.pack(fill="x", padx=14, pady=(0, 4))
        tk.Label(head, text="任务列表", bg=P["sidebar"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.task_count_var = tk.StringVar(value="0")
        tk.Label(head, textvariable=self.task_count_var, bg=P["sidebar"], fg=P["muted"], font=self.font_small).pack(
            side="right"
        )

        self.task_search_var = tk.StringVar()
        self.task_search = HintEntry(
            self, sb, self.task_search_var, "搜任务 / 结论 / 内容…", width=20, font=self.font_small
        )
        self.task_search.frame.pack(fill="x", padx=10, pady=(0, 4))
        self.task_search_var.trace_add("write", lambda *_a: self.on_task_search_changed())

        wrap = tk.Frame(sb, bg=P["sidebar"])
        wrap.pack(fill="both", expand=True, padx=6)
        self.task_tree = ttk.Treeview(wrap, style="Side.Treeview", show="tree", selectmode="browse", columns=())
        self.task_tree.column("#0", stretch=True, width=int(round(200 * self.scale)))
        for st, col in (
            ("done", P["state_done"]),
            ("active", P["state_active"]),
            ("expired", P["state_expired"]),
            ("released", P["state_released"]),
            ("open", P["state_open"]),
            ("group", P["muted"]),
            ("archived", P["muted"]),
        ):
            self.task_tree.tag_configure(st, foreground=col)
        self.task_tree.pack(fill="both", expand=True)
        self.task_tree.bind("<<TreeviewSelect>>", self.on_select_task)
        self.task_tree.bind("<Button-3>", self.on_task_menu)
        tk.Label(
            wrap,
            text="右键任务：置顶 / 归档 / 删除",
            bg=P["sidebar"],
            fg=P["muted"],
            font=self.font_small,
            anchor="w",
        ).pack(fill="x", padx=4, pady=(3, 0))

        # 底部身份区
        bottom = tk.Frame(sb, bg=P["sidebar"])
        bottom.pack(fill="x", padx=14, pady=(8, 12))
        tk.Frame(bottom, bg=P["border"], height=1).pack(fill="x", pady=(0, 10))
        tk.Label(bottom, text="我的身份", bg=P["sidebar"], fg=P["muted"], font=self.font_small).pack(anchor="w")
        self.actor_var = tk.StringVar(value=os.environ.get("HANDOFF_ACTOR", "me"))
        self._hint_entry("actor", bottom, self.actor_var, "身份，如 me / workbuddy", width=20).frame.pack(
            fill="x", pady=(4, 0)
        )

    def _build_main(self, initial_dir):
        tk, ttk = self.tk, self.ttk
        P = self.P
        main = self.main

        # 顶栏：工作目录 + 操作
        top = tk.Frame(main, bg=P["bg"])
        top.pack(fill="x", padx=20, pady=(12, 4))
        tk.Label(top, text="工作目录", bg=P["bg"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.dir_var = tk.StringVar(value=str(initial_dir or ""))
        self.dir_label = tk.Label(
            top, textvariable=self.dir_var, bg=P["bg"], fg=P["sub"], font=self.font_small, anchor="w"
        )
        self.dir_label.pack(side="left", padx=(8, 10), fill="x", expand=True)
        self.theme_btn = self._flat_btn(top, self._theme_btn_text(), self.on_toggle_theme, padx=10, pady=4, font=self.font_small)
        self.theme_btn.pack(side="right", padx=2)
        b_browse = self._flat_btn(top, "浏览…", self.on_browse, padx=10, pady=4, font=self.font_small)
        b_browse.pack(side="left", padx=2)
        b_init = self._flat_btn(top, "初始化", self.on_init, padx=10, pady=4, font=self.font_small)
        b_init.pack(side="left", padx=2)
        b_ref = self._flat_btn(top, "刷新", self.refresh, padx=10, pady=4, font=self.font_small)
        b_ref.pack(side="left", padx=2)

        # 视图容器
        self.views = tk.Frame(main, bg=P["bg"])
        self.views.pack(fill="both", expand=True)
        self.views.grid_rowconfigure(0, weight=1)
        self.views.grid_columnconfigure(0, weight=1)

        self.view_tasks = self._view_tasks(self.views)
        self.view_log = self._view_log(self.views)
        self.view_notes = self._view_notes(self.views)
        self.view_tools = self._view_tools(self.views)
        self.views_map = {
            "tasks": self.view_tasks,
            "log": self.view_log,
            "notes": self.view_notes,
            "tools": self.view_tools,
        }
        for v in self.views_map.values():
            v.grid(row=0, column=0, sticky="nsew")

        # 底部状态条
        sbar = tk.Frame(main, bg=P["statusbar"])
        sbar.pack(fill="x", side="bottom")
        self.status_var = tk.StringVar(value="就绪")
        tk.Label(sbar, textvariable=self.status_var, bg=P["statusbar"], fg=P["muted"], font=self.font_small, anchor="w").pack(
            fill="x", padx=16, pady=5
        )

    def _view_tasks(self, parent):
        tk = self.tk
        P = self.P
        frame = tk.Frame(parent, bg=P["bg"])

        # 详情区（可滚动高度）
        detail = tk.Frame(frame, bg=P["bg"])
        detail.pack(fill="both", expand=True, padx=24, pady=(8, 0))

        # 未选中任务时的空态
        self.detail_empty = tk.Frame(detail, bg=P["bg"])
        tk.Label(
            self.detail_empty, text="选一个任务，或直接下派", bg=P["bg"], fg=P["text"], font=self.font_title
        ).pack(pady=(70, 10))
        tk.Label(
            self.detail_empty,
            text="左侧任务列表点一个看详情；也可以在下面填好“任务 + 想让它做什么”直接点执行，交给工具去干。",
            bg=P["bg"],
            fg=P["muted"],
            font=self.font,
        ).pack()
        self.detail_empty.pack(fill="both", expand=True)

        # 选中任务时的详情
        self.detail_box = tk.Frame(detail, bg=P["bg"])
        self.detail_title_var = tk.StringVar(value="")
        self.detail_meta_var = tk.StringVar(value="")
        self.detail_concl_var = tk.StringVar(value="")
        self.detail_artifact_var = tk.StringVar(value="")

        tk.Label(
            self.detail_box, textvariable=self.detail_title_var, bg=P["bg"], fg=P["text"], font=self.font_title, anchor="w"
        ).pack(fill="x", pady=(16, 4))
        tk.Label(
            self.detail_box, textvariable=self.detail_meta_var, bg=P["bg"], fg=P["muted"], font=self.font, anchor="w"
        ).pack(fill="x", pady=(0, 10))

        concl_card = tk.Frame(self.detail_box, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        concl_card.pack(fill="x", pady=(0, 10))
        tk.Label(concl_card, text="结论", bg=P["card"], fg=P["muted"], font=self.font_small).pack(anchor="w", padx=14, pady=(10, 2))
        tk.Label(
            concl_card,
            textvariable=self.detail_concl_var,
            bg=P["card"],
            fg=P["text"],
            font=self.font,
            anchor="w",
            justify="left",
            wraplength=int(round(820 * self.scale)),
        ).pack(fill="x", padx=14, pady=(0, 12))

        art_card = tk.Frame(self.detail_box, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        art_card.pack(fill="x", pady=(0, 8))
        tk.Label(art_card, text="产物（共享上下文文件）", bg=P["card"], fg=P["muted"], font=self.font_small).pack(anchor="w", padx=14, pady=(10, 2))
        tk.Label(
            art_card, textvariable=self.detail_artifact_var, bg=P["card"], fg=P["sub"], font=self.font_mono, anchor="w"
        ).pack(fill="x", padx=14, pady=(0, 12))

        thread_card = tk.Frame(self.detail_box, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        thread_card.pack(fill="both", expand=True, pady=(0, 8))
        self.detail_thread_title_var = tk.StringVar(value="共享上下文（本任务所有工具共用 · 追加式）")
        tk.Label(
            thread_card, textvariable=self.detail_thread_title_var, bg=P["card"], fg=P["muted"], font=self.font_small
        ).pack(anchor="w", padx=14, pady=(10, 2))
        thread_wrap = tk.Frame(thread_card, bg=P["card"])
        thread_wrap.pack(fill="both", expand=True, padx=14, pady=(0, 10))
        self.detail_thread_text = tk.Text(
            thread_wrap,
            height=7,
            wrap="word",
            bg=P["card"],
            fg=P["sub"],
            relief="flat",
            borderwidth=0,
            padx=0,
            pady=0,
            font=self.font_small,
            state="disabled",
            cursor="arrow",
        )
        thread_sb = self.ttk.Scrollbar(thread_wrap, orient="vertical", command=self.detail_thread_text.yview)
        self.detail_thread_text.configure(yscrollcommand=thread_sb.set)
        thread_sb.pack(side="right", fill="y")
        self.detail_thread_text.pack(side="left", fill="both", expand=True)
        self.detail_thread_text.tag_configure("head", foreground=P["text"], font=self.font_bold, spacing1=4)
        self.detail_thread_text.tag_configure("meta", foreground=P["muted"], font=self.font_small)
        self.detail_thread_text.tag_configure("body", foreground=P["sub"], font=self.font_small)

        # 输入区（类似 DSH 输入框）
        composer = tk.Frame(frame, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        composer.pack(fill="x", padx=24, pady=(4, 12))

        comp = tk.Frame(composer, bg=P["card"])
        comp.pack(fill="x", padx=16, pady=10)

        # 第 1 行：说明输入（多行，支持直接粘贴长文本、拖入文件/文档、点按钮添加文档）
        self.desc_var = tk.StringVar()
        desc_entry = self._hint_textarea(
            "desc",
            comp,
            self.desc_var,
            "想让它做什么？写清任务说明，例如：把定价章节写成 300 字，给三个套餐\n也可以直接把 Word/PDF/Excel/txt/md 等文件拖进窗口，附件会显示成小卡片随任务一起发给工具",
            height=4,
            font=(self.font[0], 11),
        )
        self._desc_entry_frame = desc_entry.frame
        desc_entry.frame.pack(fill="x", pady=(0, 6))
        # 待发送附件小卡片栏（像 WorkBuddy：输入框上方显示附件卡片，正文不塞进输入框）
        self.pending_bar = tk.Frame(comp, bg=P["card"])
        desc_tools = tk.Frame(comp, bg=P["card"])
        desc_tools.pack(fill="x", pady=(0, 10))
        self.add_docs_btn = self._flat_btn(desc_tools, "添加文件/文档…", self.on_add_docs, padx=8, pady=4)
        self.add_docs_btn.pack(side="left")
        self.attach_mgr_btn = self._flat_btn(desc_tools, "附件管理…", self.on_open_attachments, padx=8, pady=4)
        self.attach_mgr_btn.pack(side="left", padx=(6, 0))
        tk.Label(
            desc_tools,
            text=f"可把任意文件拖进窗口：原件原样存到 任务文件夹\\{ATTACH_DIR_NAME}\\，能读的格式自动提取文字随任务发给工具（输入框只显示附件卡片）；Shift+Enter 换行，Enter 直接执行",
            bg=P["card"],
            fg=P["muted"],
            font=self.font_small,
        ).pack(side="left", padx=(8, 0))

        # 附件后台处理进度条（平时不显示，处理附件时插到说明工具栏与任务行之间）
        self.attach_bar = tk.Frame(comp, bg=P["card"])
        self.attach_status_var = tk.StringVar(value="")
        tk.Label(
            self.attach_bar, textvariable=self.attach_status_var, bg=P["card"], fg=P["accent"],
            font=self.font_small, anchor="w",
        ).pack(side="left")
        self.cancel_attach_btn = self._flat_btn(self.attach_bar, "取消附件处理", self.on_cancel_attach, kind="red", padx=8, pady=4)
        self.cancel_attach_btn.pack(side="right")

        # 第 2 行：任务名 / TTL / 派给工具 / 模型 / 登录（原来挤成一行的按钮拆成两行）
        row2 = tk.Frame(comp, bg=P["card"])
        row2.pack(fill="x", pady=(0, 8))
        self._row2 = row2
        tk.Label(row2, text="任务", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.task_var = tk.StringVar()
        self.task_var.trace_add("write", lambda *_: self._update_run_button())
        self._hint_entry("task", row2, self.task_var, "任务名，如 t-1", width=16).frame.pack(
            side="left", padx=(6, 14)
        )
        tk.Label(row2, text="租约TTL(秒)", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.ttl_var = tk.StringVar(value="900")
        self.ttk.Spinbox(row2, from_=30, to=7200, increment=30, textvariable=self.ttl_var, width=7).pack(
            side="left", padx=(6, 14)
        )
        tk.Label(row2, text="派给工具", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.runner_var = tk.StringVar()
        self.runner_box = self.ttk.Combobox(row2, textvariable=self.runner_var, width=14, state="readonly")
        self.runner_box.pack(side="left", padx=(6, 14))
        self.model_btn = self._flat_btn(row2, "模型：自动 ▾", self.on_pick_model_quick, padx=8, pady=6)
        self.model_btn.pack(side="left", padx=(0, 4))
        self.runner_box.bind("<<ComboboxSelected>>", self._on_runner_changed, add="+")

        # 第 3 行：权限 / 并行提示（左） + 登录 / 认领任务 / 认领并执行（右）
        row2b = tk.Frame(comp, bg=P["card"])
        row2b.pack(fill="x", pady=(0, 8))
        self.perm_btn = self._flat_btn(row2b, "权限：需确认 ▾", self.on_pick_permission, padx=8, pady=6)
        self.perm_btn.pack(side="left")
        tk.Label(
            row2b,
            text=f"最多同时执行 {MAX_PARALLEL} 个任务 · 同一任务不能并行",
            bg=P["card"], fg=P["muted"], font=self.font_small,
        ).pack(side="left", padx=(10, 8))
        self.run_btn = self._flat_btn(row2b, "认领并执行", self.on_run_tool, kind="accent", padx=16, pady=6)
        self.run_btn.pack(side="right")
        self.stop_btn = self._flat_btn(row2b, "停止任务", self.on_stop_tool, kind="red", padx=12, pady=6)
        self.stop_btn.pack(side="right", padx=(0, 8))
        self._flat_btn(row2b, "认领任务", self.on_claim, padx=12, pady=6).pack(side="right", padx=(0, 8))
        self.login_btn = self._flat_btn(row2b, "登录 WorkBuddy", self.on_workbuddy_login, padx=8, pady=6)
        self.login_btn.pack(side="right", padx=(0, 8))

        # 第 4 行：产物位置 / 手动交结果 / 续租 / 放弃
        row3 = tk.Frame(comp, bg=P["card"])
        row3.pack(fill="x")
        tk.Label(row3, text="产物位置", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.outdir_var = tk.StringVar()
        self._hint_entry(
            "outdir", row3, self.outdir_var, "默认：<工作目录>/<任务名>/（自动建）", width=24
        ).frame.pack(side="left", fill="x", expand=True, padx=(6, 6))
        self._flat_btn(row3, "选择文件夹…", self.on_pick_outdir, padx=8, pady=6).pack(
            side="left", padx=(0, 4)
        )
        self._flat_btn(row3, "默认位置", self.on_reset_outdir, padx=8, pady=6).pack(
            side="left", padx=(0, 8)
        )
        tk.Label(row3, text="结论", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.result_var = tk.StringVar()
        self._hint_entry("result", row3, self.result_var, "结论（一句话）").frame.pack(
            side="left", fill="x", expand=True, padx=(6, 8)
        )
        self._flat_btn(row3, "交结果", self.on_result, kind="green", padx=12, pady=6).pack(side="left")
        self._flat_btn(row3, "放弃", self.on_release, kind="red", padx=8, pady=6).pack(side="left", padx=(6, 0))
        self._flat_btn(row3, "续租", self.on_heartbeat, padx=8, pady=6).pack(side="left", padx=(6, 0))

        self._render_pending_attach()
        return frame

    def _view_log(self, parent):
        tk = self.tk
        P = self.P
        frame = tk.Frame(parent, bg=P["bg"])

        bar = tk.Frame(frame, bg=P["bg"])
        bar.pack(fill="x", padx=24, pady=(12, 8))
        self._flat_btn(bar, "收件箱（读新事件）", self.on_inbox, kind="accent", padx=14, pady=6).pack(side="left")
        self._flat_btn(bar, "刷新状态", self.on_show_status, padx=12, pady=6).pack(side="left", padx=(8, 0))
        self._flat_btn(bar, "自检 doctor", self.on_doctor, padx=12, pady=6).pack(side="left", padx=(8, 0))
        self._flat_btn(bar, "清空本页", self.on_clear_log, padx=12, pady=6).pack(side="right")

        wrap = tk.Frame(frame, bg=P["console_bg"], highlightbackground=P["border"], highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=24, pady=(0, 16))
        self.log = tk.Text(
            wrap,
            wrap="word",
            height=22,
            bg=P["console_bg"],
            fg=P["console_fg"],
            insertbackground=P["console_fg"],
            selectbackground=P["select_bg"],
            relief="flat",
            padx=12,
            pady=10,
            font=self.font_mono,
            state="disabled",
            borderwidth=0,
        )
        ysb = self.ttk.Scrollbar(wrap, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=ysb.set)
        self.log.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        return frame

    def _view_notes(self, parent):
        tk, ttk = self.tk, self.ttk
        P = self.P
        frame = tk.Frame(parent, bg=P["bg"])

        card1 = tk.Frame(frame, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        card1.pack(fill="x", padx=24, pady=(14, 8))
        c1 = tk.Frame(card1, bg=P["card"])
        c1.pack(fill="x", padx=14, pady=11)
        tk.Label(c1, text="备注", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.note_var = tk.StringVar()
        self._hint_entry("note", c1, self.note_var, "写一条备注，例如：已完成第 2 步").frame.pack(
            side="left", fill="x", expand=True, padx=(8, 10)
        )
        tk.Label(c1, text="关联任务(可空)", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.notetask_var = tk.StringVar()
        self._hint_entry("notetask", c1, self.notetask_var, "关联任务（可空）", width=16).frame.pack(
            side="left", padx=(6, 10)
        )
        self._flat_btn(c1, "添加备注", self.on_note, padx=12, pady=6).pack(side="left")

        card2 = tk.Frame(frame, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        card2.pack(fill="x", padx=24, pady=(0, 10))
        c2 = tk.Frame(card2, bg=P["card"])
        c2.pack(fill="x", padx=14, pady=11)
        tk.Label(c2, text="禁区 / 否决", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left")
        self.veto_var = tk.StringVar()
        self._hint_entry("veto", c2, self.veto_var, "写禁区/否决项，例如：不做直播").frame.pack(
            side="left", fill="x", expand=True, padx=(8, 10)
        )
        self._flat_btn(c2, "写禁区", self.on_veto, padx=12, pady=6).pack(side="left")

        head = tk.Frame(frame, bg=P["bg"])
        head.pack(fill="x", padx=26, pady=(4, 4))
        tk.Label(head, text="已登记的禁区", bg=P["bg"], fg=P["text"], font=self.font_section).pack(side="left")
        tk.Label(
            head, text="  所有人下次 inbox 都能看到，写进事件后不可撤回", bg=P["bg"], fg=P["muted"], font=self.font_small
        ).pack(side="left")

        wrap = tk.Frame(frame, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=24, pady=(0, 16))
        self.veto_list = tk.Listbox(
            wrap,
            height=10,
            bg=P["card"],
            fg=P["text"],
            selectbackground=P["active"],
            selectforeground=P["text"],
            relief="flat",
            highlightthickness=0,
            font=self.font,
            activestyle="none",
        )
        self.veto_list.pack(fill="both", expand=True, padx=8, pady=8)
        return frame

    def _view_tools(self, parent):
        tk = self.tk
        P = self.P
        frame = tk.Frame(parent, bg=P["bg"])
        head = tk.Frame(frame, bg=P["bg"])
        head.pack(fill="x", padx=24, pady=(16, 2))
        tk.Label(head, text="已配置的工具", bg=P["bg"], fg=P["text"], font=self.font_section, anchor="w").pack(side="left")
        self._flat_btn(head, "＋ 添加工具", self.open_add_tool_dialog, kind="accent", padx=12, pady=5).pack(side="right")
        self._flat_btn(head, "删除工具", self.open_delete_tool_dialog, kind="red", padx=12, pady=5).pack(
            side="right", padx=(0, 8)
        )

        ctrl_row = tk.Frame(frame, bg=P["bg"])
        ctrl_row.pack(fill="x", padx=24, pady=(2, 4))
        tk.Label(
            ctrl_row, text="主控 AI（仅保留设置项；估时已改为本地规则＋历史校准，不再为空转开会话）", bg=P["bg"], fg=P["sub"], font=self.font_small
        ).pack(side="left")
        self.controller_var = tk.StringVar(value="")
        self.controller_box = self.ttk.Combobox(
            ctrl_row, textvariable=self.controller_var, state="readonly", width=16
        )
        self.controller_box.pack(side="left", padx=(8, 6))
        self._flat_btn(ctrl_row, "设为/取消主控", self.on_set_controller, padx=10, pady=3, font=self.font_small).pack(
            side="left"
        )
        self.controller_hint_var = tk.StringVar(value="")
        tk.Label(
            ctrl_row, textvariable=self.controller_hint_var, bg=P["bg"], fg=P["placeholder"], font=self.font_small
        ).pack(side="left", padx=(10, 0))

        comp_row = tk.Frame(frame, bg=P["bg"])
        comp_row.pack(fill="x", padx=24, pady=(0, 4))
        tk.Label(
            comp_row, text="轮数压缩阈值", bg=P["bg"], fg=P["sub"], font=self.font_small
        ).pack(side="left")
        self.compress_turns_var = tk.StringVar(value=str(THREAD_MAX_TURNS))
        self.ttk.Spinbox(
            comp_row, from_=0, to=THREAD_MAX_TURNS_MAX, increment=1,
            textvariable=self.compress_turns_var, width=6,
        ).pack(side="left", padx=(8, 6))
        self._flat_btn(
            comp_row, "保存阈值", self.on_save_compress_turns, padx=10, pady=3, font=self.font_small
        ).pack(side="left")
        self.compress_turns_hint_var = tk.StringVar(value="")
        tk.Label(
            comp_row, textvariable=self.compress_turns_hint_var, bg=P["bg"], fg=P["placeholder"], font=self.font_small
        ).pack(side="left", padx=(10, 0))

        tk.Label(
            frame,
            text="清单在 工作目录\\runners.json（刷新后生效）。右上角“＋ 添加工具”填表添加、“删除工具”选一个删掉，不用手改 JSON。workbuddy 走本机 WorkBuddy 自带的无头 CLI，command 是通用外部命令。",
            bg=P["bg"],
            fg=P["muted"],
            font=self.font_small,
            anchor="w",
            justify="left",
        ).pack(fill="x", padx=24, pady=(0, 8))
        wrap = tk.Frame(frame, bg=P["card"], highlightbackground=P["border"], highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=24, pady=(0, 16))
        self.tools_text = tk.Text(
            wrap,
            bg=P["card"],
            fg=P["sub"],
            relief="flat",
            padx=14,
            pady=12,
            font=self.font_mono,
            height=14,
            state="disabled",
            borderwidth=0,
        )
        self.tools_text.pack(fill="both", expand=True)
        return frame

    # ---------------- 视图切换 / 主题切换 ----------------
    def ensure_dsh_env(self, parent=None) -> bool:
        """DSH 命令行需要 DEEPSEEK_API_KEY 环境变量；缺了就引导，或经用户同意从 DSH 已存配置同步。"""
        if os.environ.get("DEEPSEEK_API_KEY"):
            return True
        key = read_dsh_api_key()
        if not key:
            self.messagebox.showinfo(
                "DSH 还没有 API Key",
                "DSH 的命令行模式需要 API Key，但当前环境变量和 DSH 配置里都没找到。\n\n"
                "请先打开 DSH 桌面版 → 设置 → 模型，给“DeepSeek API”填好 Key 并保存，再回来重试；\n"
                "或者手动在 Windows 环境变量里新建 DEEPSEEK_API_KEY。",
                parent=parent or self.root,
            )
            return False
        if not self.messagebox.askyesno(
            "DSH 需要 API Key",
            "DSH 的命令行模式需要环境变量 DEEPSEEK_API_KEY。\n\n"
            "检测到 DSH 桌面版里已经配置了 API Key，是否自动同步到当前用户的环境变量？\n"
            "（只写入本机用户环境变量，不显示、不写进 runners.json；以后重启 Handoff 也不用再设）",
            parent=parent or self.root,
        ):
            return False
        if set_user_env_var("DEEPSEEK_API_KEY", key):
            self.append_log("已把 DSH 的 API Key 同步到用户环境变量 DEEPSEEK_API_KEY（内容不显示），本次立即生效。")
            return True
        self.messagebox.showinfo(
            "设置失败",
            "写入环境变量失败：请手动在 Windows「系统属性 → 环境变量 → 用户变量」里新建 DEEPSEEK_API_KEY 并重开 Handoff。",
            parent=parent or self.root,
        )
        return False

    def open_add_tool_dialog(self):
        dlg = self.tool_dialog
        if dlg is not None:
            try:
                if dlg.top.winfo_exists():
                    dlg.top.deiconify()
                    dlg.top.lift()
                    dlg.top.focus_set()
                    return
            except Exception:
                pass
        try:
            self.tool_dialog = AddToolDialog(self, self.root)
        except Exception:
            self.tool_dialog = None
            self.append_log(traceback.format_exc())
            self.messagebox.showerror("打开失败", "添加工具窗口打开失败，详情写进“消息 / 收件箱”日志了。")

    def open_delete_tool_dialog(self):
        dlg = self.delete_dialog
        if dlg is not None:
            try:
                if dlg.top.winfo_exists():
                    dlg.reload()
                    dlg.top.deiconify()
                    dlg.top.lift()
                    dlg.top.focus_set()
                    return
            except Exception:
                pass
        try:
            self.delete_dialog = DeleteToolDialog(self, self.root)
        except Exception:
            self.delete_dialog = None
            self.append_log(traceback.format_exc())
            self.messagebox.showerror("打开失败", "删除工具窗口打开失败，详情写进“消息 / 收件箱”日志了。")

    def _theme_btn_text(self) -> str:
        return "切到深色" if self.theme == "light" else "切到浅色"

    def show_view(self, key: str):
        P = self.P
        if key not in self.views_map:
            key = "tasks"
        self.view = key
        self.views_map[key].tkraise()
        for k, b in self.nav_btns.items():
            if k == key:
                if b in self._btn_colors:
                    self._btn_colors[b][0] = P["active"]
                b.configure(bg=P["active"], fg=P["text"])
            else:
                if b in self._btn_colors:
                    self._btn_colors[b][0] = P["sidebar"]
                b.configure(bg=P["sidebar"], fg=P["sub"])

    def on_toggle_theme(self):
        new = "light" if self.theme == "dark" else "dark"
        actor = self.actor_var.get()
        d = self.dir_var.get()
        cur_view = self.view
        sel = self.task_tree.selection()
        selected = sel[0] if sel else None
        desc = self.desc_var.get()
        task_val = self.task_var.get()

        if self.tool_dialog is not None:
            try:
                self.tool_dialog.close()
            except Exception:
                pass
            self.tool_dialog = None
        if self.delete_dialog is not None:
            try:
                self.delete_dialog.close()
            except Exception:
                pass
            self.delete_dialog = None
        if getattr(self, "attach_dialog", None) is not None:
            try:
                self.attach_dialog.close()
            except Exception:
                pass
            self.attach_dialog = None
        self.theme = new
        self.P = THEMES[new]
        _save_state(theme=new)
        self.root.configure(bg=self.P["bg"])
        self.sidebar.destroy()
        self.main.destroy()
        self.hints = {}
        self.nav_btns = {}
        self._btn_colors = {}
        self._suppress_select = False
        self._controller_sync_key = None
        self._compress_sync_key = None
        self._thread_key = None
        self._setup_style()
        self._build(d)
        self.actor_var.set(actor)
        self.desc_var.set(desc)
        self.task_var.set(task_val)
        self.show_view(cur_view)
        self.refresh()
        if selected:
            self._select_task(selected)
        self._update_run_button()
        if getattr(self, "_attach_batch", None) is not None:
            try:
                self._set_attach_bar(True)
                self.cancel_attach_btn.configure(state="normal", text="取消附件处理")
            except Exception:
                pass
        self.root.after(10, self._apply_titlebar)
        self.status_var.set(f"已切换到{'浅色' if new == 'light' else '深色'}模式    |    " + self.status_var.get())

    def new_task(self):
        self.task_var.set("")
        self.desc_var.set("")
        self.result_var.set("")
        self.outdir_var.set("")
        self.detail_title_var.set("")
        self.detail_meta_var.set("")
        self.detail_concl_var.set("")
        self.detail_artifact_var.set("")
        try:
            self.task_tree.selection_remove(self.task_tree.selection())
        except Exception:
            pass
        self.show_view("tasks")
        self._render_detail()

    # ---------------- 数据 ----------------
    def _task_outdir(self, task: str) -> str:
        """该任务当前生效的产物文件夹：任务元数据里记的自定义位置，否则默认 <工作目录>/<任务名>/。"""
        if not task:
            return ""
        store = self._store()
        custom = _task_custom_out_dir(store, task)
        if custom:
            return custom
        return str(default_out_dir(store, task))

    def _refresh_outdir_display(self, task: str):
        try:
            self.outdir_var.set(self._task_outdir(task) if task else "")
        except Exception:
            pass

    def _use_outdir(self, task: str):
        """取表单里的产物位置；与默认不同就记进任务元数据（工作目录内，跨工具共享），返回自定义路径或 None。"""
        store = self._store()
        default = str(default_out_dir(store, task))
        val = (self.outdir_var.get() or "").strip()
        if not val:
            return _task_custom_out_dir(store, task) or None
        try:
            same = os.path.normcase(os.path.abspath(val)) == os.path.normcase(os.path.abspath(default))
        except Exception:
            same = val == default
        if same:
            taskmeta.set_out_dir(store, task, None)
            return None
        taskmeta.set_out_dir(store, task, val)
        return val

    # ---------------- 文档/文件拖入与“添加文档…” ----------------
    def _enable_drop_target(self):
        """Windows 下让窗口接受从资源管理器拖进来的文件；失败就只用「添加文档…」按钮。"""
        if self._closed:
            return
        try:
            enable_file_drop(self.root, self._on_files_dropped)
        except Exception:
            pass

    def on_add_docs(self):
        """点「添加文件/文档…」：选一个或多个任意文件，原件存入任务附件夹并提取文字加到说明。"""
        try:
            paths = self.filedialog.askopenfilenames(
                parent=self.root,
                title="选择要加入任务的文件（可多选；原件会原样存到任务文件夹的 attachments 下）",
                filetypes=[
                    (
                        "支持提取文字的文件（全部）",
                        "*.pdf *.docx *.docm *.dotx *.pptx *.pptm *.ppsx *.xlsx *.xlsm *.xls *.odt *.ods *.odp "
                        "*.rtf *.epub *.eml *.mht *.mhtml *.ipynb *.html *.htm *.xhtml *.txt *.md *.csv *.tsv "
                        "*.json *.xml *.yaml *.yml *.log *.py *.js *.ts *.sql",
                    ),
                    ("PDF 文档 (.pdf)", "*.pdf"),
                    ("Word 文档 (.docx .docm .dotx)", "*.docx *.docm *.dotx"),
                    ("PowerPoint (.pptx .pptm .ppsx)", "*.pptx *.pptm *.ppsx"),
                    ("Excel 表格 (.xlsx .xlsm .xls)", "*.xlsx *.xlsm *.xls"),
                    ("OpenDocument (.odt .ods .odp)", "*.odt *.ods *.odp"),
                    ("富文本 / 电子书 / 邮件 (.rtf .epub .eml .mht)", "*.rtf *.epub *.eml *.mht *.mhtml"),
                    ("文本 / Markdown / 代码 / 网页", "*.txt *.md *.csv *.tsv *.json *.xml *.yaml *.yml *.log *.html *.htm *.py *.js *.ts *.sql *.ini *.toml"),
                    ("所有文件（均会保存原件）", "*.*"),
                ],
            )
        except Exception as ex:
            self.append_log(f"打开文件选择框失败：{ex}")
            return
        if not paths:
            return
        if isinstance(paths, str):
            paths = [paths]
        self._on_files_dropped(list(paths))

    def _doc_task_for_attachments(self) -> str:
        """拖入文件时确定归属任务：优先任务名；没填就自动起一个默认任务名并回填表单。"""
        task = self.task_var.get().strip()
        if task:
            return task
        from datetime import datetime as _dt
        base = "t-" + _dt.now().strftime("%Y%m%d-%H%M%S")
        task = base
        n = 2
        tasks = (self.state or {}).get("tasks", {}) or {}
        while task in tasks:
            task = f"{base}-{n}"
            n += 1
        self.task_var.set(task)
        self.append_log(f"未填任务名，已自动使用「{task}」作为任务名（附件会存到该任务文件夹的 {ATTACH_DIR_NAME}/ 下）。")
        return task

    # ---------------- 待发送附件小卡片（像 WorkBuddy：不把提取出的正文倒进输入框） ----------------
    def _pending_blocks_text(self) -> str:
        parts = [str(p.get("block") or "") for p in (self._pending_attach or []) if p.get("block")]
        return "\n\n".join(parts)

    def _pending_files(self) -> list[dict]:
        """待发送附件的结构化清单（绝对路径 + 可选已提取文字/截断标记），传给 run_task(files=...)。"""
        out: list[dict] = []
        for p in (self._pending_attach or []):
            path = str(p.get("path") or "").strip()
            if not path:
                continue
            item: dict = {"name": str(p.get("name") or Path(path).name or "附件"), "path": path,
                          "truncated": bool(p.get("truncated"))}
            if p.get("text") is not None:
                item["text"] = str(p.get("text"))
            out.append(item)
        return out

    def _compose_desc(self, visible: str) -> str:
        """发给工具的完整说明：输入框里写的 + 附件内容块（附件内容只在后台拼进提示词，不显示在输入框）。"""
        visible = (visible or "").strip()
        blocks = self._pending_blocks_text()
        if not blocks:
            return visible
        if visible:
            return visible + "\n\n" + blocks
        return "请阅读并处理下面的附件内容（附件原件也保存在任务文件夹的 attachments 下，可直接读取）。\n\n" + blocks

    def _compact_desc(self, visible: str) -> str:
        """给规则估时用的小段文字：输入框文字 + 附件名（附件大小另外单独按字数/个数加权，不重复塞正文）。"""
        visible = (visible or "").strip()
        names = [str(p.get("name") or "附件") for p in (self._pending_attach or [])]
        if not names:
            return visible
        label = "、".join(names[:5])
        if len(names) > 5:
            label += f" 等 {len(names)} 个"
        if visible:
            return visible + f"\n（附件：{label}）"
        return f"请阅读并处理附件：{label}"

    def _budget_text(self) -> str:
        """附件总字数预算的基数：输入框已有文字 + 待发送附件块（保持累计上限）。"""
        parts = [(self.desc_var.get() or "").strip(), self._pending_blocks_text()]
        return "\n\n".join(x for x in parts if x)

    @staticmethod
    def _short_attach_name(name: str, n: int = 26) -> str:
        s = str(name or "附件")
        return s if len(s) <= n else s[: n - 1] + "…"

    def _render_pending_attach(self):
        bar = getattr(self, "pending_bar", None)
        if bar is None:
            return
        try:
            for w in bar.winfo_children():
                w.destroy()
        except Exception:
            pass
        items = list(self._pending_attach or [])
        try:
            if not items:
                bar.pack_forget()
                return
            if not bar.winfo_manager():
                bar.pack(fill="x", pady=(0, 4), before=self._desc_entry_frame)
        except Exception:
            pass
        P = self.P
        tk = self.tk
        try:
            tk.Label(bar, text="附件", bg=P["card"], fg=P["muted"], font=self.font_small).pack(side="left", padx=(0, 6))
            for idx, it in enumerate(items[:6]):
                chip = tk.Frame(bar, bg=P["card2"], highlightbackground=P["border"], highlightthickness=1)
                chip.pack(side="left", padx=(0, 6), pady=2)
                name = self._short_attach_name(it.get("name") or "附件")
                tk.Label(
                    chip, text=f"▤ {name}", bg=P["card2"], fg=P["text"], font=self.font_small,
                ).pack(side="left", padx=(8, 2), pady=3)
                self._flat_btn(
                    chip, "×", lambda i=idx: self.on_remove_pending_attach(i), kind="ghost",
                    padx=4, pady=1, font=self.font_small,
                ).pack(side="left")
            if len(items) > 6:
                tk.Label(
                    bar, text=f"… 等共 {len(items)} 个附件", bg=P["card"], fg=P["muted"], font=self.font_small
                ).pack(side="left", padx=(0, 6))
            if len(items) > 1:
                self._flat_btn(
                    bar, "清空附件", self.on_clear_pending_attach, padx=8, pady=2, font=self.font_small
                ).pack(side="left")
        except Exception:
            pass

    def on_remove_pending_attach(self, index: int):
        try:
            it = self._pending_attach.pop(int(index))
        except Exception:
            return
        self._render_pending_attach()
        self.append_log(
            f"【附件】已从本条输入移出附件「{it.get('name')}」（原件仍保存在附件夹里，可在「附件管理…」里找回或重新引用）。"
        )

    def on_clear_pending_attach(self):
        n = len(self._pending_attach or [])
        if not n:
            return
        self._pending_attach = []
        self._render_pending_attach()
        self.append_log(f"【附件】已清空本条输入的 {n} 个附件（原件仍保存在附件夹里）。")

    def _clear_pending_attach(self):
        if not self._pending_attach:
            return
        self._pending_attach = []
        self._render_pending_attach()

    # ---------------- 附件后台处理（复制 + 解析在工作线程，主线程轮询进度） ----------------
    def _set_attach_bar(self, visible: bool):
        try:
            if visible:
                if not self.attach_bar.winfo_manager():
                    self.attach_bar.pack(fill="x", pady=(0, 6), before=self._row2)
            else:
                self.attach_bar.pack_forget()
        except Exception:
            pass

    def _on_files_dropped(self, paths):
        """拖入（或选择）的文件：交给后台线程复制原件到 <任务文件夹>/attachments/ 并提取文字追加到说明。
        主线程只负责收进度、更新说明和日志，不会卡住界面；处理过程中再拖入会排进同一个队列尾部。"""
        try:
            items = [str(p) for p in (paths or []) if str(p).strip()]
        except Exception:
            items = []
        if not items:
            return
        b = self._attach_batch
        if b is not None and not b.is_done():
            n = b.add_paths(items)
            if n:
                self.append_log(f"【附件】已把 {n} 个文件排进正在处理的队列（当前文件处理完后继续）。")
            return
        task = self._doc_task_for_attachments()
        # 待发送附件是按任务归属的：换了任务就把上一条没发出去的附件卡片清掉（原件仍在原任务附件夹里）
        if self._pending_attach and any(str(p.get("task") or "") not in ("", task) for p in self._pending_attach):
            self._pending_attach = []
            self._render_pending_attach()
            self.append_log("【附件】当前任务已切换，清空上一条未发送的附件卡片（原件仍保存在原任务的附件夹里）。")
        try:
            task_dir = Path(self._task_outdir(task) or str(default_out_dir(self._store(), task)))
        except Exception:
            task_dir = Path(str(default_out_dir(self._store(), task)))
        batch = AttachmentBatch(task, task_dir, items, desc_text=self._budget_text())
        self._attach_batch = batch
        try:
            self.attach_status_var.set(f"附件处理中 0/{len(items)}…（后台进行，可继续操作）")
            self.cancel_attach_btn.configure(state="normal", text="取消附件处理")
            self._set_attach_bar(True)
        except Exception:
            pass
        self.append_log(
            f"【附件】开始处理 {len(items)} 个文件（后台复制并提取文字，可继续操作；点「取消附件处理」可停止）："
            f"{task} → {attachments_dir(task_dir)}"
        )
        try:
            batch.start()
        except Exception:
            self._attach_batch = None
            self._set_attach_bar(False)
            self.append_log("【附件】启动后台处理失败：\n" + traceback.format_exc())
            return
        self._poll_attach_batch()

    def _poll_attach_batch(self):
        """主线程轮询后台附件队列：刷新进度文字、逐个把完成的附件块追加到说明并写日志。"""
        b = self._attach_batch
        if b is None or self._closed:
            return
        while True:
            try:
                kind, payload = b.events.get_nowait()
            except queue.Empty:
                break
            except Exception:
                break
            try:
                if kind == "begin":
                    self.attach_status_var.set(
                        f"附件处理中 {payload.get('index')}/{payload.get('total')}："
                        f"{payload.get('name')}（复制并提取文字…）"
                    )
                elif kind == "item":
                    self._on_attach_item(payload)
                elif kind == "done":
                    self._on_attach_done(payload)
                    return
            except Exception:
                self.append_log("【附件】处理进度时出错：\n" + traceback.format_exc())
        if self._attach_batch is None or self._closed:
            return
        try:
            self.root.after(self.ATTACH_POLL_MS, self._poll_attach_batch)
        except Exception:
            pass

    def _on_attach_item(self, item: dict):
        for line in item.get("log") or []:
            self.append_log(str(line))
        block = item.get("block")
        if block:
            name = str(item.get("name") or "附件")
            # 同名附件只保留一张卡片（同一文件重复拖入就地替换，保持原顺序），正文留在后台，发送时再拼进提示词
            entry = {
                "name": name,
                "task": str(getattr(self._attach_batch, "task", "") or ""),
                "block": block,
                "chars": len(block),
                "path": str(item.get("path") or ""),
                "text": item.get("text"),
                "truncated": bool(item.get("truncated")),
            }
            new_list = []
            replaced = False
            for p in self._pending_attach or []:
                if str(p.get("name") or "") == name:
                    new_list.append(entry)
                    replaced = True
                else:
                    new_list.append(p)
            if not replaced:
                new_list.append(entry)
            self._pending_attach = new_list
            self._render_pending_attach()
        if item.get("cancelled"):
            if not item.get("log"):
                self.append_log(f"【附件】已取消处理「{item.get('name')}」。")
            self.attach_status_var.set(f"附件处理已取消（已处理 {item.get('index')}/{item.get('total')}）")
        else:
            self.attach_status_var.set(
                f"附件处理中 {item.get('index')}/{item.get('total')}：已完成「{item.get('name')}」"
            )

    def _on_attach_done(self, payload: dict):
        self._attach_batch = None
        try:
            self._set_attach_bar(False)
            self.attach_status_var.set("")
        except Exception:
            pass
        added = int(payload.get("added") or 0)
        processed = int(payload.get("processed") or 0)
        total = int(payload.get("total") or 0)
        cancelled = bool(payload.get("cancelled"))
        remaining = int(payload.get("remaining") or 0)
        if cancelled:
            self.append_log(
                f"【附件】已取消：已处理 {processed}/{total} 个文件，{added} 个附件已就绪；"
                f"未处理的 {remaining} 个已跳过（已保存的原件和已就绪的附件保留）。"
            )
        else:
            self.append_log(
                f"【附件】处理完成：共 {total} 个文件，{added} 个附件已就绪（会随任务一起发给工具）。"
            )
        errors = list(payload.get("errors") or [])
        if errors:
            self.append_log("有文件没加成：" + "；".join(errors))
            try:
                self.messagebox.showinfo("部分文件没加成", "\n".join(errors), parent=self.root)
            except Exception:
                pass

    def on_cancel_attach(self):
        b = self._attach_batch
        if b is None:
            return
        try:
            b.cancel()
        except Exception:
            pass
        try:
            self.cancel_attach_btn.configure(state="disabled", text="正在取消…")
            msg = self.attach_status_var.get()
            if "正在取消" not in msg:
                self.attach_status_var.set((msg or "附件处理中") + "（正在取消，等当前文件停下…）")
        except Exception:
            pass
        self.append_log("【附件】正在取消：当前文件的复制/解析会尽快停下，已保存的原件和已就绪的附件保留。")

    def _cancel_attach_on_close(self, wait: float = 2.0):
        b = getattr(self, "_attach_batch", None)
        if b is None:
            return
        try:
            b.cancel()
        except Exception:
            pass
        deadline = time.monotonic() + max(0.0, float(wait))
        try:
            while b.alive() and time.monotonic() < deadline:
                time.sleep(0.03)
        except Exception:
            pass
        self._attach_batch = None
        try:
            self._set_attach_bar(False)
            self.attach_status_var.set("")
        except Exception:
            pass

    def on_open_attachments(self):
        """打开「附件管理」窗口（查看/打开/加进说明/删除当前任务的附件）。"""
        task = self._task()
        if not task:
            try:
                self.messagebox.showinfo("附件管理", "先在左边选一个任务（或在任务名里填任务名），再打开附件管理。")
            except Exception:
                pass
            return
        dlg = getattr(self, "attach_dialog", None)
        if dlg is not None:
            try:
                if getattr(dlg, "task", None) == task and dlg.top.winfo_exists():
                    dlg.reload()
                    dlg.top.lift()
                    return
            except Exception:
                pass
            try:
                dlg.close()
            except Exception:
                pass
            self.attach_dialog = None
        try:
            self.attach_dialog = AttachmentDialog(self, self.root, task)
        except Exception:
            self.attach_dialog = None
            self.append_log("【附件】打开附件管理窗口失败：\n" + traceback.format_exc())
            try:
                self.messagebox.showerror("打开失败", "附件管理窗口打开失败，详情写进日志了。")
            except Exception:
                pass

    def on_pick_outdir(self):
        task = self._task()
        if not task:
            return
        cur = (self.outdir_var.get() or "").strip()
        if not cur or not Path(cur).is_dir():
            cur = self.dir_var.get().strip() or os.getcwd()
        d = self.filedialog.askdirectory(initialdir=cur, title=f"选择「{task}」的产物文件夹")
        if not d:
            return
        d = str(Path(d))
        try:
            Path(d).mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            self.messagebox.showinfo("提示", f"这个文件夹建不了/不可写：{ex}")
            return
        taskmeta.set_out_dir(self._store(), task, d)
        self.outdir_var.set(d)
        self.append_log(f"产物位置已设为：{d}（「{task}」之后自动存到这里，记在工作目录任务元数据里，别的工具/窗口也能看到）")

    def on_reset_outdir(self):
        task = self._task()
        if not task:
            return
        taskmeta.set_out_dir(self._store(), task, None)
        d = default_out_dir(self._store(), task)
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.outdir_var.set(str(d))
        self.append_log(f"产物位置已恢复默认：{d}")

    def _store(self) -> Store:
        d = self.dir_var.get().strip()
        return Store(d or os.getcwd())

    def actor(self) -> str:
        return self.actor_var.get().strip() or "me"

    def _call(self, *argv):
        """通过命令行层执行，输出捕获后写进日志区。"""
        with _capture_stdout() as buf:
            try:
                code = cli.main(["--dir", self.dir_var.get().strip(), *argv])
            except SystemExit as ex:
                code = int(ex.code) if isinstance(ex.code, int) else 2
            except Exception:
                code = 2
                buf.write(traceback.format_exc())
        return code, buf.getvalue().rstrip()

    def append_log(self, s: str):
        if not s:
            return
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------------- 刷新 ----------------
    def _render_detail(self):
        state = self.state
        sel = self.task_tree.selection()
        task = sel[0] if sel else None
        if not state or not task or task not in state["tasks"]:
            self._turns_task = None
            self._turns_n = 0
            self.detail_box.pack_forget()
            self.detail_empty.pack(fill="both", expand=True)
            return
        st = state["tasks"][task]
        self.detail_empty.pack_forget()
        if not self.detail_box.winfo_manager():
            self.detail_box.pack(fill="both", expand=True)
        self.detail_title_var.set(task)
        cn = STATUS_CN.get(st["status"], st["status"])
        parts = [f"状态：{cn}"]
        if st.get("lease"):
            parts.append(f"持有者：{st['lease']['actor']}（token {st['lease']['token']}）")
        if st["status"] == "active":
            parts.append(f"租约剩 {fmt_remaining(st.get('expires_in', 0))}")
        elif st["status"] == "expired":
            parts.append("租约已过期，可被重新认领")
        r = st.get("result")
        if r:
            parts.append(f"结论来自 {r['actor']}")
        self.detail_meta_var.set("    ·    ".join(parts))
        self.detail_concl_var.set(r.get("text", "") if r else "（还没有结论）")
        self.detail_artifact_var.set((r.get("artifact") if r and r.get("artifact") else "（无产物）"))
        self._render_thread(task)

    def _render_thread(self, task):
        """共享上下文区：只在末尾追加新轮次，不整段重写（换任务或记录变短时才重画）。"""
        store = self._store()
        out_dir = _task_custom_out_dir(store, task)  # 手动指定过产物位置的任务：thread 在那个文件夹里，不在默认 <任务>/ 下
        try:
            turns = read_thread(store, task, out_dir)
        except Exception:
            turns = []
        n = len(turns)
        self._turns_task = task
        self._turns_n = n
        self.detail_thread_title_var.set(f"共享上下文（本任务所有工具共用 · 追加式 · 共 {n} 轮）")
        w = self.detail_thread_text
        key = f"{store.root}\n{out_dir or ''}"
        prev = self._thread_key
        prev_root, prev_task, prev_n = prev if prev else (None, None, 0)
        same = prev_root == key and prev_task == task
        if same and n == prev_n:
            return
        w.configure(state="normal")
        if not same or n < prev_n or (same and prev_n == 0):
            w.delete("1.0", "end")
            start = 0
        else:
            start = prev_n
        if n == 0:
            w.insert("end", "（还没有执行记录：本任务第一次执行后，完整答复会追加到这里，后续工具共用这份上下文。）\n", "meta")
        else:
            for t in turns[start:]:
                ts = str(t.get("ts") or "").replace("T", " ")
                short = ts[5:19] if len(ts) >= 19 else ts
                w.insert("end", f"── 第 {t.get('n', '?')} 轮 · {t.get('tool') or '?'} · {short} ──\n", "head")
                instr = " ".join(str(t.get("instruction") or "").split())
                w.insert("end", f"指令：{instr}\n", "meta")
                if t.get("ok", True):
                    w.insert("end", f"结论：{t.get('conclusion') or '（无结论）'}\n", "meta")
                    reply = str(t.get("reply") or "").strip()
                    if reply:
                        w.insert("end", "答复：\n", "meta")
                        w.insert("end", reply + "\n", "body")
                else:
                    w.insert("end", f"失败：{str(t.get('error') or '未知错误')}\n", "meta")
                w.insert("end", "\n")
        w.see("end")
        w.configure(state="disabled")
        self._thread_key = (key, task, n)

    def _refresh_tools_view(self):
        store = self._store()
        try:
            runners = load_runners(store)["runners"]
            lines = []
            for name, cfg in runners.items():
                if not isinstance(cfg, dict):
                    continue
                lines.append(f"[{name}]")
                lines.append(f"  type: {cfg.get('type')}")
                if cfg.get("name"):
                    lines.append(f"  name: {cfg.get('name')}")
                if cfg.get("type") == "workbuddy":
                    lines.append(f"  home: {cfg.get('home') or '(自动：WORKBUDDY_HOME 或默认安装目录)'}")
                    lines.append(f"  permission_mode: {cfg.get('permission_mode') or 'default'}")
                    lines.append(f"  model: {cfg.get('model') or '(用 WorkBuddy 自己的 models.json)'}")
                    lines.append(f"  max_turns: {cfg.get('max_turns')}")
                    lines.append(f"  keep_session: {bool(cfg.get('keep_session'))}")
                if cfg.get("type") == "command":
                    lines.append(f"  argv: {cfg.get('argv')}")
                    lines.append(f"  prompt_via: {cfg.get('prompt_via') or 'stdin'}")
                if cfg.get("type") == "openai":
                    lines.append(f"  base_url: {cfg.get('base_url')}")
                    lines.append(f"  model: {cfg.get('model')}")
                    lines.append(f"  api_key_env: {cfg.get('api_key_env') or 'DEEPSEEK_API_KEY'}（Key 只从环境变量读）")
                lines.append(f"  timeout: {cfg.get('timeout')}")
                lines.append("")
            text = "\n".join(lines) if lines else "（runners.json 里没有工具配置）"
        except Exception as ex:
            text = f"读取 runners.json 失败：{ex}\n路径：{store.root / 'runners.json'}"
        self.tools_text.configure(state="normal")
        self.tools_text.delete("1.0", "end")
        try:
            thr = get_thread_max_turns(store)
        except Exception:
            thr = THREAD_MAX_TURNS
        thr_line = f"轮数压缩阈值 thread_max_turns：{thr}（0 = 关闭按轮数压缩；默认 {THREAD_MAX_TURNS}）\n\n"
        self.tools_text.insert("end", f"{store.root / 'runners.json'}\n\n{thr_line}{text}")
        self.tools_text.configure(state="disabled")
        self._refresh_controller_row()
        self._refresh_compress_row()

    def _refresh_controller_row(self):
        """同步工具页“主控 AI”下拉框与当前生效提示。"""
        box = getattr(self, "controller_box", None)
        if box is None:
            return
        store = self._store()
        try:
            runners = load_runners(store)["runners"]
        except Exception:
            runners = {}
        names = [n for n, c in runners.items() if isinstance(c, dict)]
        values = names + [NO_CONTROLLER]
        if list(box["values"]) != values:
            box["values"] = values
        try:
            setting = get_controller_setting(store)
        except Exception:
            setting = ""
        if setting.lower() in ("off", "none"):
            cur = NO_CONTROLLER
            hint = "当前：已关闭（仅保留设置；估时用本地规则＋历史校准）"
        elif setting:
            cur = setting if setting in names else NO_CONTROLLER
            hint = f"当前主控：{setting}" + ("" if setting in names else "（已不存在）") + "（仅保留设置，估时不调用）"
        else:
            eff = resolve_controller(store)
            cur = ""
            hint = (f"当前：未指定，默认用 {eff}（仅保留设置，估时不调用）" if eff else "当前：没有可用工具（估时不受影响）")
        key = (tuple(names), setting)
        if self._controller_sync_key != key:
            self._controller_sync_key = key
            self.controller_var.set(cur)
        self.controller_hint_var.set("    " + hint)

    def _refresh_compress_row(self):
        """同步工具页“轮数压缩阈值”输入框与当前生效提示（值改了下一轮执行才触发）。"""
        var = getattr(self, "compress_turns_var", None)
        hint_var = getattr(self, "compress_turns_hint_var", None)
        if var is None or hint_var is None:
            return
        store = self._store()
        try:
            thr = get_thread_max_turns(store)
        except Exception:
            thr = THREAD_MAX_TURNS
        if self._compress_sync_key != thr:
            self._compress_sync_key = thr
            var.set(str(thr))
        if thr == 0:
            hint = f"当前：已关闭按轮数压缩（只按 {THREAD_MAX_CHARS} 字预算）；保存后下一轮执行生效"
        else:
            hint = f"当前：超过 {thr} 轮时较早轮次只留结论摘要，下一轮执行生效（0 = 关闭）"
        hint_var.set("    " + hint)

    _PERM_SHORT = {
        "default": "需确认",
        "acceptEdits": "自动修改·免确认",
        "bypassPermissions": "跳过确认",
        "plan": "仅规划",
        "dontAsk": "不问",
        "auto": "自动",
    }
    # 任务页快捷权限只暴露两种常用模式
    _PERM_CHOICES = (
        ("default", "需要确认", "改文件前先询问；无头模式下通常不会自动改文件"),
        ("acceptEdits", "自动修改（不需要确认）", "自动接受文件编辑，不再逐次确认"),
    )

    def _runner_cfg(self, name: str):
        try:
            cfg = load_runners(self._store())["runners"].get(name)
        except Exception:
            return None
        return cfg if isinstance(cfg, dict) else None

    def _on_runner_changed(self, _evt=None):
        self._update_perm_button()
        self._update_model_button()
        self._update_login_button()

    def _update_login_button(self):
        """主界面「登录 WorkBuddy」按钮：只有 workbuddy 类型可点。"""
        btn = getattr(self, "login_btn", None)
        if btn is None:
            return
        try:
            runner = self.runner_var.get().strip()
            cfg = self._runner_cfg(runner) if runner else None
            if not cfg or cfg.get("type") != "workbuddy":
                btn.configure(text="登录 WorkBuddy", state="disabled")
                return
            btn.configure(text="登录 WorkBuddy", state="normal")
        except Exception:
            pass

    def on_workbuddy_login(self):
        """打开 WorkBuddy 登录窗口（仅 workbuddy 类型工具可用）。"""
        runner = self.runner_var.get().strip()
        cfg = self._runner_cfg(runner) if runner else None
        if not cfg or cfg.get("type") != "workbuddy":
            self.messagebox.showinfo(
                "登录 WorkBuddy",
                f"工具「{runner or '（未选）'}」不是 WorkBuddy 类型，不需要登录 WorkBuddy 账号。",
            )
            return None
        dlg = getattr(self, "login_dialog", None)
        if dlg is not None:
            try:
                dlg.top.deiconify()
                dlg.top.lift()
                dlg.top.focus_set()
                return dlg
            except Exception:
                self.login_dialog = None
        try:
            dlg = WorkBuddyLoginDialog(self, self.root, runner, cfg)
        except Exception as ex:
            self.messagebox.showerror("登录 WorkBuddy", f"打开登录窗口失败：{ex}")
            self.login_dialog = None
            return None
        self.login_dialog = dlg
        return dlg

    def _update_model_button(self):
        """主界面「模型」按钮：只有 workbuddy 类型可点，显示当前配置的模型短名。"""
        btn = getattr(self, "model_btn", None)
        if btn is None:
            return
        try:
            runner = self.runner_var.get().strip()
            cfg = self._runner_cfg(runner) if runner else None
            if not cfg or cfg.get("type") != "workbuddy":
                btn.configure(text="模型：不适用", state="disabled")
                return
            label = workbuddy_model_label(str(cfg.get("model") or ""))
            btn.configure(text=f"模型：{label} ▾", state="normal")
        except Exception:
            pass

    def on_pick_model_quick(self):
        """主界面点「模型：…」弹出切换条目（手动选），选中即写回 runners.json。"""
        runner = self.runner_var.get().strip()
        cfg = self._runner_cfg(runner) if runner else None
        if not cfg or cfg.get("type") != "workbuddy":
            self.messagebox.showinfo(
                "模型", f"工具「{runner or '（未选）'}」不是 WorkBuddy 类型，没有模型可切换。"
            )
            return
        cur = str(cfg.get("model") or "")
        tk, P = self.tk, self.P
        menu = tk.Menu(
            self.root, tearoff=0, bg=P["card"], fg=P["text"],
            activebackground=P["accent"], activeforeground="#FFFFFF", bd=0,
        )
        for label, mid in workbuddy_model_choices():
            mark = "✓ " if mid == cur else "　 "
            menu.add_command(
                label=f"{mark}{label}",
                command=lambda m=mid: self.set_workbuddy_model(m),
            )
        self._model_menu = menu
        try:
            x = self.model_btn.winfo_rootx()
            y = self.model_btn.winfo_rooty() + self.model_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def set_workbuddy_model(self, mid: str, quiet: bool = False):
        """把当前选中的 WorkBuddy 工具的模型写回 runners.json（空 = 自动，取 models.json 第一个）。"""
        runner = self.runner_var.get().strip()
        if not runner:
            if not quiet:
                self.messagebox.showinfo("模型", "先选一个工具，再切换模型")
            return False
        store = self._store()
        old_cfg = self._runner_cfg(runner)
        if not old_cfg or old_cfg.get("type") != "workbuddy":
            if not quiet:
                self.messagebox.showinfo(
                    "模型切换", f"工具「{runner}」不是 WorkBuddy 类型，没有模型可切换。"
                )
            return False
        old = str(old_cfg.get("model") or "")
        try:
            saved = set_runner_model(store, runner, mid)
        except RunnerError as ex:
            if not quiet:
                self.messagebox.showinfo("模型切换", str(ex))
            return False
        except Exception as ex:
            if not quiet:
                self.messagebox.showerror("模型切换", f"保存失败：{ex}")
            return False
        if not quiet:
            self.append_log(
                f"已切换 {runner} 模型：{workbuddy_model_label(old)} → "
                f"{workbuddy_model_label(str(saved.get('model') or ''))}"
            )
        self._update_model_button()
        return True

    def _update_perm_button(self):
        btn = getattr(self, "perm_btn", None)
        if btn is None:
            return
        try:
            runner = self.runner_var.get().strip()
            cfg = self._runner_cfg(runner) if runner else None
            if not cfg or cfg.get("type") != "workbuddy":
                btn.configure(text="权限：不适用", state="disabled")
                return
            mode = str(cfg.get("permission_mode") or "default")
            short = self._PERM_SHORT.get(mode, mode)
            btn.configure(text=f"权限：{short} ▾", state="normal")
        except Exception:
            pass

    def on_pick_permission(self):
        """弹出权限菜单：需要确认（default）/ 自动修改不需要确认（acceptEdits）。"""
        runner = self.runner_var.get().strip()
        cfg = self._runner_cfg(runner) if runner else None
        if not cfg or cfg.get("type") != "workbuddy":
            self.messagebox.showinfo(
                "权限", f"工具「{runner or '（未选）'}」不是 WorkBuddy 类型，没有“需要确认 / 自动修改”权限可切换。"
            )
            return
        cur = str(cfg.get("permission_mode") or "default")
        tk, P = self.tk, self.P
        menu = tk.Menu(
            self.root, tearoff=0, bg=P["card"], fg=P["text"],
            activebackground=P["accent"], activeforeground="#FFFFFF", bd=0,
        )
        for mode, label, desc in self._PERM_CHOICES:
            mark = "✓ " if cur == mode else "　 "
            menu.add_command(
                label=f"{mark}{label}",
                command=lambda m=mode: self.set_permission_mode(m),
            )
            menu.add_command(label=f"      {desc}", state="disabled")
        self._perm_menu = menu
        try:
            x = self.perm_btn.winfo_rootx()
            y = self.perm_btn.winfo_rooty() + self.perm_btn.winfo_height()
            menu.tk_popup(x, y)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def set_permission_mode(self, new_mode: str, quiet: bool = False):
        """把当前选中的 WorkBuddy 工具的权限模式写回 runners.json 并刷新按钮文字。"""
        runner = self.runner_var.get().strip()
        if not runner:
            if not quiet:
                self.messagebox.showinfo("提示", "先选一个工具，再切换权限")
            return False
        store = self._store()
        try:
            runners = load_runners(store)["runners"]
        except RunnerError as ex:
            if not quiet:
                self.messagebox.showinfo("权限切换", str(ex))
            return False
        cfg = runners.get(runner)
        if not isinstance(cfg, dict) or cfg.get("type") != "workbuddy":
            if not quiet:
                self.messagebox.showinfo(
                    "权限切换", f"工具「{runner}」不是 WorkBuddy 类型，没有“需要确认 / 自动修改”权限可切换。"
                )
            return False
        old = str(cfg.get("permission_mode") or "default")
        cfg2 = dict(cfg)
        cfg2["permission_mode"] = str(new_mode)
        try:
            saved = save_runner(store, runner, cfg2, overwrite=True)
        except RunnerError as ex:
            if not quiet:
                self.messagebox.showinfo("权限切换", str(ex))
            return False
        except Exception as ex:
            if not quiet:
                self.messagebox.showerror("权限切换", f"保存失败：{ex}")
            return False
        final_mode = saved.get("permission_mode") or new_mode
        if not quiet:
            desc = (
                "改文件需要确认（无头模式一般只读，产物靠答复文本落盘）"
                if final_mode == "default"
                else "改文件会自动进行，不需要确认（acceptEdits）"
            )
            self.append_log(f"已切换 {runner} 权限：{old} → {final_mode}，{desc}")
        self._update_perm_button()
        return True

    def on_toggle_permission(self):
        """兼容旧快捷键：需确认(default) ↔ 自动修改免确认(acceptEdits) 直接来回切。"""
        runner = self.runner_var.get().strip()
        cfg = self._runner_cfg(runner) if runner else None
        if not cfg or cfg.get("type") != "workbuddy":
            self.messagebox.showinfo("权限切换", "当前工具不是 WorkBuddy 类型，没有权限可切换。")
            return
        old = str(cfg.get("permission_mode") or "default")
        self.set_permission_mode("acceptEdits" if old == "default" else "default")

    def on_set_controller(self):
        val = self.controller_var.get().strip()
        if not val:
            self.messagebox.showinfo("主控 AI", "先在下拉框里选一个工具，再点“设为/取消主控”。")
            return
        store = self._store()
        try:
            saved = set_controller(store, "" if val == NO_CONTROLLER else val)
        except RunnerError as ex:
            self.messagebox.showinfo("主控 AI", str(ex))
            return
        except Exception as ex:
            self.messagebox.showerror("主控 AI", f"保存主控设置失败：{ex}")
            return
        self._controller_sync_key = None
        if saved == "off":
            self.append_log("已关闭主控 AI 设置（估时已改为本地规则＋历史校准，不调用 AI；此设置仅保留不影响执行）。")
        else:
            self.append_log(f"已设置主控 AI：{saved}（注：估时已改为本地规则＋历史校准，不再调用主控 AI）。")
        self.refresh()
        self.show_view("tools")

    def on_save_compress_turns(self):
        """保存轮数压缩阈值到 runners.json；下一轮执行拼上下文时现读，所以下一轮对话就按新值触发。"""
        raw = self.compress_turns_var.get().strip()
        store = self._store()
        try:
            saved = set_thread_max_turns(store, raw)
        except RunnerError as ex:
            self.messagebox.showinfo("轮数压缩阈值", str(ex))
            return
        except Exception as ex:
            self.messagebox.showerror("轮数压缩阈值", f"保存轮数压缩阈值失败：{ex}")
            return
        self._compress_sync_key = saved
        try:
            self.compress_turns_var.set(str(saved))
        except Exception:
            pass
        if saved == 0:
            self.append_log(f"已关闭按轮数压缩：只按 {THREAD_MAX_CHARS} 字预算压缩/省略历史（下一轮执行开始生效）。")
        else:
            self.append_log(
                f"已把轮数压缩阈值设为 {saved} 轮：同一任务历史超过 {saved} 轮时，较早轮次只带结论摘要"
                "（下一轮执行开始生效）。"
            )
        self._refresh_tools_view()

    def on_task_search_changed(self):
        """任务列表搜索框内容变化：重画列表（按关键词过滤）。"""
        try:
            self._task_tree_sig = None
            self.refresh()
        except Exception:
            pass

    def refresh(self):
        P = self.P
        store = self._store()
        if not store.initialized():
            self.state = None
            self._task_tree_sig = None
            self.task_tree.delete(*self.task_tree.get_children())
            self.task_count_var.set("0")
            self.veto_list.delete(0, "end")
            self._render_detail()
            self.status_var.set(f"未初始化：{store.root}（点上方“初始化”）")
            return
        try:
            by = load_all(store)
            state = fold(by)
        except Exception:
            self.status_var.set("读取状态失败，看“消息 / 收件箱”页")
            self.append_log(traceback.format_exc())
            return
        self.state = state

        sel = self.task_tree.selection()
        keep = sel[0] if sel else None
        tasks = state["tasks"]
        visible, archived = [], []
        for name in sorted(tasks):
            st = tasks[name]
            if st.get("deleted"):
                continue
            (archived if st.get("archived") else visible).append(name)
        query = ""
        try:
            query = self.task_search_var.get().strip()
        except Exception:
            query = ""
        if query:
            try:
                from .summarize import search_tasks

                matched = {r["task"] for r in search_tasks(store, query, include_deleted=False, limit=10000)}
            except Exception:
                matched = set()
            visible = [n for n in visible if n in matched]
            archived = [n for n in archived if n in matched]
        # 置顶的排前面，其余按名字
        visible.sort(key=lambda n: (0 if tasks[n].get("pinned") else 1, n))

        def _label(name, pinned=False):
            st = tasks[name]
            cn = STATUS_CN.get(st["status"], st["status"])
            mark = "★ " if pinned else ""
            return f"  {mark}●  {name}   ·   {cn}"

        rows = [("", name, _label(name, bool(tasks[name].get("pinned"))), tasks[name]["status"]) for name in visible]
        if archived:
            rows.append(("", GROUP_ARCHIVED, f"  已归档（{len(archived)}）", "group"))
            for name in archived:
                rows.append((GROUP_ARCHIVED, name, _label(name), "archived"))
        sig = tuple(rows)
        if self._task_tree_sig != sig:
            # 只在列表真的变化时重建，避免每次刷新都触发选中事件（导致自动跳回任务页）
            self._suppress_select = True
            try:
                self.task_tree.delete(*self.task_tree.get_children())
                for parent, iid, text, tag in rows:
                    self.task_tree.insert(parent, "end", iid=iid, text=text, tags=(tag,))
                if archived and self.task_tree.exists(GROUP_ARCHIVED):
                    try:
                        self.task_tree.item(GROUP_ARCHIVED, open=True)
                    except Exception:
                        pass
                if keep and self.task_tree.exists(keep):
                    self.task_tree.selection_set(keep)
            finally:
                self.root.after_idle(self._clear_suppress)
            self._task_tree_sig = sig
        self.task_count_var.set(str(len(visible) + len(archived)))

        self.veto_list.delete(0, "end")
        for v in state["vetoes"]:
            self.veto_list.insert("end", f"  [{v['actor']}]  {v['text']}")

        try:
            runners = load_runners(store)["runners"]
        except Exception:
            runners = {}
        names_r = list(runners.keys())
        if list(self.runner_box["values"]) != names_r:
            self.runner_box["values"] = names_r
        if names_r and self.runner_var.get() not in names_r:
            self.runner_var.set(names_r[0])
        self._update_perm_button()
        self._update_model_button()
        self._update_login_button()

        self._render_detail()
        self._update_run_button()
        self._refresh_tools_view()

        n_events = sum(len(v) for v in by.values())
        self.status_var.set(
            f"{store.root}    |    刷新于 {short_ts(state['generated_at'])}    |    事件 {n_events} 条    |    任务 {len(state['tasks'])} 个    |    身份：{self.actor()}"
        )

    def _tick(self):
        if self._running:
            done_jobs = [(t, job) for t, job in list(self._running.items()) if job.get("slot") is not None]
            for t, job in done_jobs:
                if self._running.get(t) is not job:
                    continue
                self._running.pop(t, None)
                code, out = job["slot"]
                try:
                    self._run_done(code, out, t, job.get("runner") or "", job.get("display", job.get("desc")))
                except Exception:
                    self.append_log(traceback.format_exc())
                queue = job.get("queue") or []
                if queue:
                    nxt = queue.pop(0)
                    nxt_desc = str(nxt.get("desc") or "")
                    nxt_display = nxt.get("display")
                    if nxt_display is None:
                        nxt_display = nxt_desc
                    self.append_log(
                        f"【排队】任务 {t} 当前这轮已结束，自动开始队列下一条：「{nxt_display}」（后面还剩 {len(queue)} 条）"
                    )
                    try:
                        self._start_run_tool(
                            t, nxt.get("runner") or job.get("runner") or "", nxt_desc,
                            nxt.get("dir") or job.get("dir") or "", nxt.get("timeout"), nxt.get("ttl"),
                            display=nxt_display, idle_timeout=nxt.get("idle_timeout"),
                            files=nxt.get("files"),
                        )
                        if t in self._running and queue:
                            # 队列剩下的条目接到新 job 上，按钮文案也会带上队列条数
                            self._running[t]["queue"] = list(queue)
                            self._update_run_button()
                    except Exception:
                        self.append_log(traceback.format_exc())
                    if t not in self._running:
                        self.append_log(f"【排队】任务 {t} 的下一条没能自动开始（可能被占用或已取消），队列剩余 {len(queue)} 条已丢弃。")
            self._update_run_button()
        try:
            self.refresh()
        except Exception:
            pass
        try:
            self.root.after(self.REFRESH_MS, self._tick)
        except Exception:
            pass

    def _update_run_button(self):
        """执行按钮随当前任务状态变化：正在跑 → 「执行中…」禁用；有历史轮次 → 「追加提问（第 N+1 轮）」。"""
        btn = getattr(self, "run_btn", None)
        if btn is None:
            return
        try:
            task = self.task_var.get().strip()
        except Exception:
            task = ""
        try:
            if task and task in self._running:
                qn = len(self._running[task].get("queue") or [])
                stopping = bool(self._running[task].get("stopping"))
                if stopping:
                    btn.configure(state="disabled", text="停止中…")
                else:
                    btn.configure(state="disabled", text=(f"执行中…（队列 {qn}）" if qn else "执行中…"))
            else:
                n = self._turns_n if (task and task == self._turns_task) else 0
                label = f"追加提问（第 {n + 1} 轮）" if n > 0 else "认领并执行"
                btn.configure(state="normal", text=label)
        except Exception:
            pass
        stop_btn = getattr(self, "stop_btn", None)
        if stop_btn is not None:
            try:
                job = self._running.get(task) if task else None
                if job is not None:
                    stopping = bool(job.get("stopping"))
                    stop_btn.configure(state="disabled" if stopping else "normal", text="停止中…" if stopping else "停止任务")
                else:
                    stop_btn.configure(state="disabled", text="停止任务")
            except Exception:
                pass

    # ---------------- 工具权限确认（弹窗） ----------------
    def _on_permission_request(self, req: dict) -> str:
        """后台执行线程调用（WorkBuddy 要写/改文件或执行命令时）：投递到主线程弹窗，等用户选择。"""
        if self._closed:
            return "reject"
        item = {"req": dict(req or {}), "event": threading.Event(), "answer": "reject"}
        self._perm_queue.put(item)
        while not item["event"].wait(0.5):
            if self._closed:
                return "reject"
        return item["answer"]

    def _poll_permissions(self):
        """主线程轮询：有权限确认请求就逐个弹窗，把结果交回等待中的执行线程。"""
        if self._closed:
            return
        try:
            while not self._closed:
                try:
                    item = self._perm_queue.get_nowait()
                except queue.Empty:
                    break
                req = item.get("req") or {}
                self._update_run_button()
                try:
                    ans = self._ask_permission(req)
                except Exception:
                    self.append_log("【权限确认】弹窗出错，按拒绝处理：\n" + traceback.format_exc())
                    ans = "reject"
                if ans not in ("allow", "allow_always", "reject"):
                    ans = "reject"
                item["answer"] = ans
                item["event"].set()
                self._log_permission(req, ans)
        except Exception:
            pass
        if self._closed:
            return
        try:
            self.root.after(self.PERM_POLL_MS, self._poll_permissions)
        except Exception:
            pass

    def _log_permission(self, req: dict, ans: str):
        task = str(req.get("task") or "").strip() or "?"
        runner = str(req.get("runner") or "").strip() or "工具"
        tool = str(req.get("tool") or "").strip() or "未知操作"
        detail = " ".join(str(req.get("detail") or "").split())
        if len(detail) > 160:
            detail = detail[:160] + "…"
        verdict = {
            "allow": "已允许（仅这一次）",
            "allow_always": "已允许（本次会话始终允许）",
            "reject": "已拒绝",
        }.get(ans, "已拒绝")
        try:
            self.append_log(f"【权限确认】任务 {task} · {runner} 请求「{tool}」：{detail} → {verdict}")
        except Exception:
            pass

    MAX_PERM_FILES_SHOWN = 12  # 权限弹窗里最多直接列几个将改文件（更多的看下方详情/自动备份日志）

    @staticmethod
    def _permission_files(req: dict) -> list[str]:
        out: list[str] = []
        for f in (req or {}).get("files") or []:
            s = str(f or "").strip()
            if s and s not in out:
                out.append(s)
        return out

    @classmethod
    def _permission_file_block(cls, req: dict) -> str:
        """权限弹窗里“将改动的文件清单”文案；没有文件信息时返回空串。"""
        files = cls._permission_files(req)
        if not files:
            return ""
        n = len(files)
        lines = [f"将改动的文件（{n} 个）："]
        for f in files[:cls.MAX_PERM_FILES_SHOWN]:
            lines.append(f"  • {f}")
        if n > cls.MAX_PERM_FILES_SHOWN:
            lines.append(f"  … 还有 {n - cls.MAX_PERM_FILES_SHOWN} 个（完整清单见下方详情）")
        return "\n".join(lines)

    def _backup_for_permission(self, req: dict, task: str):
        """用户允许工具写/改文件之前，自动把将被改动的已有文件备份到 <工作目录>/.handoff/backups/。"""
        files = self._permission_files(req)
        if not files:
            return
        try:
            root = self._store().root
        except Exception:
            return
        try:
            res = backup_files(root, task if task and task != "?" else "task", files)
        except Exception:
            self.append_log("【自动备份】备份失败（不影响本次允许）：\n" + traceback.format_exc())
            return
        backed = res.get("backed") or []
        skipped = res.get("skipped") or []
        if backed:
            more = f"\n  … 还有 {len(backed) - 20} 个" if len(backed) > 20 else ""
            self.append_log(
                f"【自动备份】已备份 {len(backed)} 个将被改动的文件到 {res.get('dir')}"
                "（要还原就把备份文件复制回原路径）：\n"
                + "\n".join(f"  - {src}" for src, _dest in backed[:20]) + more
            )
        if skipped:
            not_found = [s for s in skipped if "不存在" in s[1]]
            if len(not_found) != len(skipped):
                self.append_log(
                    "【自动备份】这些文件没备份："
                    + "；".join(f"{src}（{why}）" for src, why in skipped[:10])
                )
            elif not backed:
                self.append_log(
                    f"【自动备份】没有已有文件需要备份（{len(not_found)} 个目标是新文件或不存在）：无需备份。"
                )

    def _ask_permission(self, req: dict) -> str:
        """主线程弹窗让用户确认工具操作。返回 "allow" / "allow_always" / "reject"；关窗口 = 拒绝。"""
        tk = self.tk
        P = self.P
        task = str(req.get("task") or "").strip() or "?"
        runner = str(req.get("runner") or "").strip() or "工具"
        tool = str(req.get("tool") or "").strip() or "未知操作"
        detail = str(req.get("detail") or "").strip() or "（没有更多细节）"
        file_block = self._permission_file_block(req)
        res = {"answer": "reject"}

        top = tk.Toplevel(self.root)
        self._perm_top = top
        top.withdraw()
        top.title("Handoff · 请求确认操作")
        top.configure(bg=P["bg"])
        top.transient(self.root)
        top.resizable(True, True)
        wrap = int(620 * self.scale)

        tk.Label(
            top, text=f"任务 {task} · {runner} 请求执行「{tool}」",
            bg=P["bg"], fg=P["text"], font=self.font_section, anchor="w", justify="left", wraplength=wrap,
        ).pack(fill="x", padx=18, pady=(16, 6))
        hint_text = "这个操作会写入 / 修改文件或执行命令。确认内容没问题再允许；不确定就拒绝（直接关窗口也算拒绝）。"
        if file_block:
            hint_text += (
                "\n允许前会自动备份上面仍存在的文件的原有内容到 <工作目录>\\.handoff\\backups\\ 下；"
                "要整体回滚，建议先用 git 提交当前状态（git status / git commit）做快照。"
            )
        tk.Label(
            top, text=hint_text,
            bg=P["bg"], fg=P["muted"], font=self.font_small, anchor="w", justify="left", wraplength=wrap,
        ).pack(fill="x", padx=18, pady=(0, 10))
        if file_block:
            tk.Label(
                top, text=file_block, bg=P["card2"], fg=P["text"], font=self.font_small,
                anchor="w", justify="left", wraplength=wrap, padx=10, pady=8,
            ).pack(fill="x", padx=18, pady=(0, 10))

        box = tk.Text(
            top, height=14, width=80, bg=P["console_bg"], fg=P["console_fg"], relief="flat",
            wrap="word", font=self.font_mono, padx=10, pady=8,
            highlightthickness=1, highlightbackground=P["border"],
        )
        box.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        box.insert("1.0", detail)
        box.configure(state="disabled")

        row = tk.Frame(top, bg=P["bg"])
        row.pack(fill="x", padx=18, pady=(0, 16))

        def choose(val: str):
            if res.get("chosen"):
                return
            res["chosen"] = True
            res["answer"] = val
            if val in ("allow", "allow_always"):
                # 在把“允许”回给工具之前先备份原文件，避免工具先写掉
                try:
                    self._backup_for_permission(req, task)
                except Exception:
                    self.append_log("【自动备份】出错（不影响本次允许）：\n" + traceback.format_exc())
            try:
                top.grab_release()
            except Exception:
                pass
            try:
                top.destroy()
            except Exception:
                pass

        self._flat_btn(row, "拒绝", lambda: choose("reject"), kind="ghost", padx=14, pady=7).pack(side="left")
        self._flat_btn(row, "本次会话始终允许", lambda: choose("allow_always"), kind="ghost", padx=14, pady=7).pack(side="left", padx=(8, 0))
        self._flat_btn(row, "允许一次", lambda: choose("allow"), kind="accent", padx=16, pady=7).pack(side="right")

        top.protocol("WM_DELETE_WINDOW", lambda: choose("reject"))
        top.bind("<Escape>", lambda _e: choose("reject"))

        def center():
            try:
                top.update_idletasks()
                w, h = max(1, top.winfo_width()), max(1, top.winfo_height())
                x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - w) // 2)
                y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - h) // 3)
                top.geometry(f"+{x}+{y}")
            except Exception:
                pass

        try:
            top.deiconify()
            top.after(0, center)
            top.lift()
            top.focus_force()
            top.grab_set()
            top.wait_window(top)
        except Exception:
            pass
        if self._perm_top is top:
            self._perm_top = None
        if self._closed:
            return "reject"
        return res["answer"]

    def _shutdown_permissions(self):
        """窗口关闭/销毁：取消回调注册，所有还在等确认的请求一律按拒绝放行，避免执行线程卡死。"""
        if self._closed:
            return
        self._closed = True
        b = getattr(self, "_attach_batch", None)
        if b is not None:
            try:
                b.cancel()  # 关窗/销毁时让后台附件复制/解析尽快停下
            except Exception:
                pass
        try:
            clear_permission_asker(self._perm_asker)
        except Exception:
            try:
                set_permission_asker(None)
            except Exception:
                pass
        if getattr(self, "_perm_top", None) is not None:
            try:
                self._perm_top.destroy()
            except Exception:
                pass
            self._perm_top = None
        q = getattr(self, "_perm_queue", None)
        if q is not None:
            while True:
                try:
                    item = q.get_nowait()
                except Exception:
                    break
                item["answer"] = "reject"
                try:
                    item["event"].set()
                except Exception:
                    pass

    def _on_root_destroy(self, event):
        if getattr(event, "widget", None) is self.root:
            self._shutdown_permissions()

    # ---------------- 停止任务 / 关闭窗口收尾 ----------------
    def on_stop_tool(self):
        task = self._task()
        if not task:
            return
        job = self._running.get(task)
        if job is None:
            self.messagebox.showinfo(
                "停止任务",
                f"当前选中的任务 {task} 没有在本窗口里执行。\n"
                "这里只能停止本窗口派出去的任务；命令行或其他窗口派的任务请到那边处理。",
            )
            return
        if job.get("stopping"):
            return
        if not self.messagebox.askyesno(
            "停止任务",
            f"确定停止任务 {task}（{job.get('runner') or '工具'}）？\n\n"
            "会强制结束它正在运行的工具进程（整个进程树），写入共享上下文并释放租约，之后可以重新派发。\n"
            "工具已经写下的文件不会回滚。",
        ):
            return
        self._stop_running_task(task)

    def _reject_pending_permissions(self, task=None) -> int:
        """把还在排队等弹窗确认的权限请求直接按拒绝放行（task=None 处理全部）。
        不这样做的话，停止/关闭时执行线程会一直卡在等用户点确认上。"""
        q = getattr(self, "_perm_queue", None)
        if q is None:
            return 0
        kept, rejected = [], 0
        while True:
            try:
                item = q.get_nowait()
            except Exception:
                break
            req = item.get("req") or {}
            if task is None or str(req.get("task") or "") == task:
                item["answer"] = "reject"
                try:
                    item["event"].set()
                except Exception:
                    pass
                rejected += 1
            else:
                kept.append(item)
        for item in kept:
            q.put(item)
        return rejected

    def _stop_running_task(self, task) -> bool:
        """停止本窗口正在跑的任务：终止子进程树 + 拒绝待确认权限；租约由执行线程的失败分支统一释放。"""
        job = self._running.get(task)
        if job is None:
            return False
        job["stopping"] = True
        self._update_run_button()
        self.append_log(f"【停止】正在停止任务 {task}（{job.get('runner') or '工具'}）：终止工具进程树并释放租约…")
        try:
            found = stop_active_task(task)
        except Exception:
            found = False
        n = self._reject_pending_permissions(task)
        if not found:
            self.append_log(f"【停止】任务 {task} 的执行线程还没登记（可能刚启动或已结束），已发出停止请求。")
        elif n:
            self.append_log(f"【停止】已把任务 {task} 还在等确认的 {n} 个权限请求按拒绝处理。")
        return True

    def _stop_all_running(self, wait: float = 6.0):
        """关窗口前停掉所有在跑的任务：终止进程树、等执行线程写好消息并释放租约；
        超时还没放掉的兜底直接 release（避免任务一直被死租约占着）。"""
        jobs = list(self._running.items())
        if not jobs:
            return
        leases: dict[str, int] = {}
        for t, job in jobs:
            st = (self.state or {}).get("tasks", {}).get(t) or {}
            lease = st.get("lease") or {}
            if lease.get("token") and str(lease.get("actor") or "") == str(job.get("runner") or ""):
                try:
                    leases[t] = int(lease["token"])
                except (TypeError, ValueError):
                    pass
        for t, _job in jobs:
            self._stop_running_task(t)
        deadline = time.monotonic() + max(0.0, float(wait))
        while time.monotonic() < deadline:
            if all(job.get("slot") is not None for _t, job in jobs):
                break
            time.sleep(0.05)
        if leases:
            try:
                state = fold(load_all(self._store()))
            except Exception:
                state = None
            for t, tok in leases.items():
                job = self._running.get(t) or {}
                runner = str(job.get("runner") or self.actor())
                lease = ((state or {}).get("tasks", {}).get(t) or {}).get("lease") if state else None
                if (
                    isinstance(lease, dict)
                    and int(lease.get("token") or 0) == tok
                    and str(lease.get("actor") or "") == runner
                ):
                    try:
                        code, out = self._call("release", t, "--as", runner, "--token", str(tok))
                        self.append_log(
                            f"【停止】已兜底释放任务 {t} 的租约（token {tok}）"
                            + ("" if code == 0 else f"：{out}")
                        )
                    except Exception:
                        self.append_log(f"【停止】兜底释放任务 {t} 租约失败：\n" + traceback.format_exc())
        self._running.clear()
        try:
            self._update_run_button()
        except Exception:
            pass

    # ---------------- 事件 ----------------
    def _on_close(self):
        self._cancel_attach_on_close()
        if self._running:
            names = "、".join(sorted(self._running))
            if not self.messagebox.askyesno(
                "任务还在执行",
                f"还有 {len(self._running)} 个任务在执行（{names}）。\n\n"
                "关闭窗口会强制结束它们的工具进程（整个进程树），并释放租约；"
                "工具已经写下的文件不会回滚。\n"
                "确定停止并关闭吗？",
                parent=self.root,
            ):
                return
            try:
                self._stop_all_running()
            except Exception:
                self.append_log("【停止】关闭前停止任务时出错：\n" + traceback.format_exc())
        self._shutdown_permissions()
        if self.tool_dialog is not None:
            try:
                self.tool_dialog.close()
            except Exception:
                pass
            self.tool_dialog = None
        if self.delete_dialog is not None:
            try:
                self.delete_dialog.close()
            except Exception:
                pass
            self.delete_dialog = None
        if getattr(self, "attach_dialog", None) is not None:
            try:
                self.attach_dialog.close()
            except Exception:
                pass
            self.attach_dialog = None
        if getattr(self, "login_dialog", None) is not None:
            try:
                self.login_dialog.close()
            except Exception:
                pass
            self.login_dialog = None
        d = self.dir_var.get().strip()
        if d and Path(d).is_dir():
            _save_last_dir(d)
        _save_state(theme=self.theme)
        self.root.destroy()

    def on_browse(self):
        d = self.filedialog.askdirectory(initialdir=self.dir_var.get() or os.getcwd())
        if d:
            self.dir_var.set(d)
            _save_last_dir(d)
            self.refresh()

    def on_init(self):
        code, out = self._call("init")
        self.append_log(out)
        d = self.dir_var.get().strip()
        if code == 0 and d and Path(d).is_dir():
            _save_last_dir(d)
        self.refresh()

    def _clear_suppress(self):
        self._suppress_select = False

    def _apply_selected_task(self):
        sel = self.task_tree.selection()
        if not sel:
            self._render_detail()
            return
        task = sel[0]
        prev_task = (self.task_var.get() or "").strip()
        self.task_var.set(task)
        if prev_task and prev_task != task and self._pending_attach:
            self._pending_attach = []
            self._render_pending_attach()
            self.append_log(f"【附件】已切换到任务 {task}，清空上一条未发送的附件卡片（原件仍保存在原任务的附件夹里）。")
        st = (self.state or {}).get("tasks", {}).get(task)
        if st and st.get("result"):
            self.result_var.set(st["result"].get("text", ""))
        self._refresh_outdir_display(task)
        if self.view != "tasks":
            self.show_view("tasks")
        self._render_detail()

    def _select_task(self, task: str):
        if self.task_tree.exists(task):
            self._suppress_select = True
            try:
                self.task_tree.selection_set(task)
                self.task_tree.see(task)
            finally:
                self.root.after_idle(self._clear_suppress)
            self._apply_selected_task()

    def on_select_task(self, _evt=None):
        # 程序化选中（自动刷新/派发后回选）不切换页签；只有用户自己点左侧任务行才切回“任务”
        if self._suppress_select:
            return
        self._apply_selected_task()

    def on_task_menu(self, event):
        """任务列表右键菜单：置顶 / 归档 / 删除。"""
        iid = self.task_tree.identify_row(event.y)
        if not iid or not self.state or iid not in self.state["tasks"]:
            return
        self._select_task(iid)
        st = self.state["tasks"][iid]
        pinned = bool(st.get("pinned"))
        archived = bool(st.get("archived"))
        menu = self.tk.Menu(self.task_tree, tearoff=0)
        menu.add_command(
            label="取消置顶" if pinned else "置顶",
            command=lambda: self.do_task_meta(iid, "unpin" if pinned else "pin"),
        )
        menu.add_command(
            label="取消归档" if archived else "归档",
            command=lambda: self.do_task_meta(iid, "unarchive" if archived else "archive"),
        )
        menu.add_separator()
        menu.add_command(label="删除任务…", command=lambda: self.do_task_meta(iid, "delete"))
        self._task_menu = menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def do_task_meta(self, task: str, action: str):
        """对任务执行置顶/归档/删除（写入 meta 事件，不动任务生命周期）。"""
        if action == "delete":
            st = (self.state or {}).get("tasks", {}).get(task) or {}
            extra = ""
            if st.get("status") == "active" and st.get("lease"):
                extra = (
                    f"\n注意：它正被 {st['lease']['actor']} 持有（租约剩 "
                    f"{fmt_remaining(st.get('expires_in', 0))}），不会取消它的租约。"
                )
            ans = self.messagebox.askyesnocancel(
                "删除任务",
                f"删除「{task}」？{extra}\n\n"
                f"【是】彻底删除（标记删除）：追加一条删除标记，任务从列表消失，并删除该任务独占的产物文件"
                f"（默认 {safe_task_name(task)}/ 文件夹或所选产物文件夹里的记录）；"
                f"事件日志行保留在 .handoff/events 里不再显示（不改写别的工具的事件文件）。\n"
                f"【否】只从列表隐藏：事件记录和产物文件都保留，之后可用 restore 找回。\n"
                f"【取消】什么都不做。",
                parent=self.root,
            )
            if ans is None:
                return
            action = "purge" if ans else "delete"
        # GUI 的删除弹窗已经做过确认，这里显式带 --force 让任意本机身份都能整理/删除任务
        code, out = self._call(action, task, "--as", self.actor(), "--force")
        if out:
            self.append_log(out)
        self.refresh()

    def _ttl(self) -> int:
        try:
            return max(30, int(self.ttl_var.get()))
        except Exception:
            return 900

    def _task(self) -> str:
        t = self.task_var.get().strip()
        if not t:
            self.messagebox.showinfo("提示", "先填任务名，或在左侧列表里选一行")
        return t

    def _token(self, task: str):
        st = (self.state or {}).get("tasks", {}).get(task)
        if not st or not st.get("lease"):
            self.append_log(f"任务 {task} 当前没有有效租约，拿不到 token")
            return None
        L = st["lease"]
        if L["actor"] != self.actor():
            self.append_log(f"拒绝：{task} 的租约由 {L['actor']} 持有（token {L['token']}），不是 {self.actor()}")
            return None
        return int(L["token"])

    def on_claim(self):
        task = self._task()
        if not task:
            return
        args = ["claim", task, "--as", self.actor(), "--ttl", str(self._ttl())]
        visible = (self.desc_var.get() or "").strip()
        claim_desc = self._compose_desc(visible) if (visible or self._pending_attach) else ""
        if claim_desc:
            args += ["--text", claim_desc]
        od = self._use_outdir(task)
        if od:
            args += ["--out-dir", od]
        code, out = self._call(*args)
        self.append_log(out)
        self.refresh()
        if code == 0:
            self.desc_var.set("")  # 认领成功后清空说明栏，方便直接写下一个任务
            self._clear_pending_attach()
            self._select_task(task)
            self._refresh_outdir_display(task)
            m = TOKEN_RE.search(out)
            if m:
                self.append_log(f"（记下：{task} 的 token={m.group(1)}，租约 {self._ttl()} 秒内要续租）")

    def on_heartbeat(self):
        task = self._task()
        if not task:
            return
        tok = self._token(task)
        if tok is None:
            return
        code, out = self._call("heartbeat", task, "--as", self.actor(), "--token", str(tok), "--ttl", str(self._ttl()))
        self.append_log(out)
        self.refresh()

    def on_result(self):
        task = self._task()
        if not task:
            return
        tok = self._token(task)
        if tok is None:
            return
        text = self.result_var.get().strip()
        if not text:
            self.messagebox.showinfo("提示", "填一下结论（一句话）")
            return
        # 把结果写进产物文件夹（默认 <工作目录>/<任务名>/<任务名>-result.md，或手动选的文件夹）
        out_dir = self._use_outdir(task) or str(default_out_dir(self._store(), task))
        from datetime import datetime as _dt
        try:
            fp = Path(out_dir) / f"{safe_task_name(task)}-result.md"
            fp.parent.mkdir(parents=True, exist_ok=True)
            ts = _dt.now().astimezone().isoformat(timespec="seconds")
            fp.write_text(
                f"# 任务 {task} · 手动交结果\n\n- 时间：{ts}\n- 提交人：{self.actor()}\n\n## 结论\n\n{text}\n",
                encoding="utf-8", newline="\n",
            )
            try:
                art = fp.resolve().relative_to(self._store().root.resolve()).as_posix()
            except ValueError:
                art = str(fp)
        except OSError as ex:
            self.messagebox.showinfo("提示", f"写产物文件失败：{ex}")
            return
        args = ["result", task, "--as", self.actor(), "--token", str(tok), "--text", text, "--artifact", art]
        code, out = self._call(*args)
        self.append_log(out)
        if code == 0:
            self.result_var.set("")
        self.refresh()

    def on_release(self):
        task = self._task()
        if not task:
            return
        tok = self._token(task)
        if tok is None:
            return
        code, out = self._call("release", task, "--as", self.actor(), "--token", str(tok))
        self.append_log(out)
        self.refresh()

    def on_run_tool(self):
        task = self._task()
        if not task:
            return
        visible = (self.desc_var.get() or "").strip()
        has_attach = bool(self._pending_attach)
        pending_files = self._pending_files()
        if task in self._running:
            # 同一任务正在跑：不弹框拒绝，直接把输入内容（含附件卡片）排进这个任务的队列，当前这轮结束后自动接着跑
            if not visible and not has_attach:
                self._queue_followup(task, "")
                return
            effective = visible or DEFAULT_ATTACH_DESC
            self._queue_followup(task, effective, display=visible, estimate_text=self._compact_desc(visible))
            return
        if len(self._running) >= MAX_PARALLEL:
            cur = "、".join(sorted(self._running))
            self.messagebox.showinfo(
                "并行已满",
                f"最多同时执行 {MAX_PARALLEL} 个任务（现在在跑：{cur}）。等一个结束再派新的。",
            )
            return
        runner = self.runner_var.get().strip()
        if not runner:
            self.messagebox.showinfo("提示", "没有可用工具：先看 runners.json 里有没有配置")
            return
        # 附件不再拼进输入框/说明文字：附件按路径走 files，由目标工具的能力决定「只给路径」还是「给提取文字」
        if visible or has_attach:
            desc = visible or DEFAULT_ATTACH_DESC
            est_desc = self._compact_desc(visible)
        else:
            desc = ""
            if task in (self.state or {}).get("tasks", {}):
                # 说明栏在认领成功后会自动清空；此时沿用该任务上次的说明（估时/执行都用它），栏里保持空
                desc = last_task_desc(self._store(), task) or ""
            est_desc = desc
        if not desc:
            self.messagebox.showinfo("提示", "先在输入框里写清这个任务要做什么（也可以直接拖入文件作为附件）")
            return

        # DSH 需要环境变量里的 API Key：缺了先引导/征得同意自动同步，避免白跑一趟
        try:
            cfg_map = load_runners(self._store())["runners"]
        except Exception:
            cfg_map = {}
        rcfg = cfg_map.get(runner)
        if isinstance(rcfg, dict) and is_dsh_runner(rcfg):
            if str(rcfg.get("prompt_via") or "stdin") != "stdin":
                self.messagebox.showinfo(
                    "DSH 配置不对",
                    "DSH 这个工具的“提示词传入”应该是 stdin（现在不是），跑起来一定会报错。\n\n"
                    "到「工具」页点“＋ 添加工具” → 点「DeepSeek Harness (DSH)」预设 → 保存，覆盖旧的 DSH 即可。",
                )
                return
            if not self.ensure_dsh_env():
                return

        # 纯本地规则 + 历史校准估时（不再调用主控 AI：不再每点一次执行就额外开一个主控会话）
        dir_value = self.dir_var.get().strip()
        est = self._estimate_run(task, runner, est_desc, rcfg)
        t_out, ttl, idle = int(est["timeout"]), int(est["ttl"]), int(est.get("idle_timeout") or 0)
        ttl_txt = f"空闲 {idle} 秒无输出才判死" if idle > 0 else "空闲超时不启用（该工具不流式输出）"
        self.append_log(
            f"【时长估算】{est['reason']}：工具总超时 {t_out} 秒（{ttl_txt}），租约 {ttl} 秒"
            f"（执行中自动续租）；开始执行 {task}。"
        )
        try:
            self.ttl_var.set(str(ttl))
        except Exception:
            pass
        self._launch_run(task, runner, desc, dir_value, t_out, ttl, visible, idle_timeout=idle,
                         files=pending_files)

    def _attachment_stats(self):
        """当前待发送附件卡片的总数与正文总字数（给规则估时加权用）。"""
        items = self._pending_attach or []
        return len(items), sum(int(p.get("chars") or 0) for p in items)

    def _estimate_run(self, task, runner, desc, runner_cfg=None):
        """规则 + 历史校准估时；返回 {timeout, ttl, reason, source, idle_timeout...}，绝不抛异常。"""
        n_att, att_chars = self._attachment_stats()
        try:
            return estimate_for_run(
                self._store(), task, runner, desc,
                runner_cfg=runner_cfg, attachments=n_att, attach_chars=att_chars,
            )
        except Exception:
            est = estimate_by_rule(
                desc, runner=runner, runner_cfg=runner_cfg, attachments=n_att, attach_chars=att_chars,
            )
            est["idle_timeout"] = DEFAULT_IDLE_TIMEOUT
            return est

    def _queue_followup(self, task, text, display=None, estimate_text=None):
        """任务正在执行时把追问（含待发送附件）排进队列；当前这轮结束后自动接着跑；输入框随即清空。"""
        job = self._running.get(task)
        if job is None:
            return
        text = (text or "").strip()
        if not text:
            self.messagebox.showinfo(
                "排队追加",
                f"任务 {task} 正在执行（{job.get('runner') or '工具'}）。\n"
                "在说明框里写下要追加的问题（也可以拖入文件作为附件），回车或点按钮就会排在当前这轮后面自动执行（输入框会自动清空）。",
            )
            return
        runner = job.get("runner") or self.runner_var.get().strip()
        dir_value = job.get("dir") or self.dir_var.get().strip()
        n_att = len(self._pending_attach or [])
        shown = (display or "").strip()
        label = shown if shown else f"{n_att} 个附件"
        if shown and n_att:
            label += f"（+{n_att} 个附件）"
        est_src = estimate_text if estimate_text is not None else text
        try:
            rcfg = load_runners(self._store())["runners"].get(runner)
        except Exception:
            rcfg = None
        est = self._estimate_run(task, runner, est_src, rcfg)
        t_out, ttl, idle = int(est["timeout"]), int(est["ttl"]), int(est.get("idle_timeout") or 0)
        q = job.setdefault("queue", [])
        q.append({
            "desc": text,
            "display": shown,
            "runner": runner,
            "dir": dir_value,
            "timeout": t_out,
            "ttl": ttl,
            "idle_timeout": idle,
            "files": self._pending_files(),
            "estimate_reason": est.get("reason") or "",
        })
        self.desc_var.set("")  # 排进队列后立刻清空输入栏，可以继续排下一条
        self._clear_pending_attach()
        self.append_log(
            f"【排队】任务 {task} 正在执行（{runner}）：已把「{label}」排到队列第 {len(q)} 条，"
            "当前这轮结束后自动接着跑（之后按回车还能继续排）。"
        )
        self._update_run_button()

    def _launch_run(self, task, runner, desc, dir_value, timeout_val, ttl_val, display=None,
                    idle_timeout=None, files=None):
        """发起执行；成功进入后台队列后清掉待发送附件卡片（已存原件仍在附件夹，可重新引用）。"""
        kw = {}
        if display is not None and display != desc:
            kw["display"] = display
        if idle_timeout is not None:
            kw["idle_timeout"] = idle_timeout
        if files:
            kw["files"] = files
        started = self._start_run_tool(task, runner, desc, dir_value, timeout_val, ttl_val, **kw)
        if started:
            self._clear_pending_attach()
        return started

    def _start_run_tool(self, task, runner, desc, dir_value, timeout_val, ttl_val, display=None,
                        idle_timeout=None, files=None):
        # 任务可能正被“我”自己或是别人持有：先处理掉再派，不然 run 会被租约挡住
        me = self.actor()
        st = (self.state or {}).get("tasks", {}).get(task)
        if st and st.get("status") == "active" and st.get("lease"):
            holder = st["lease"]["actor"]
            if holder == me and holder != runner:
                if not self.messagebox.askyesno(
                    "交给工具",
                    f"“{task}”现在由你（{me}）持有。\n派给 {runner} 之前要先放掉你的租约，继续吗？",
                ):
                    return False
                code, out = self._call("release", task, "--as", me, "--token", str(st["lease"]["token"]))
                self.append_log(out)
                self.refresh()
                if code != 0:
                    return False
            elif holder != runner:
                self.messagebox.showinfo(
                    "任务被占用",
                    f"“{task}”正由 {holder} 持有（token {st['lease']['token']}，"
                    f"租约剩 {fmt_remaining(st.get('expires_in', 0))}）。\n"
                    f"等它完成 / 放弃 / 租约过期后再派给 {runner}。",
                )
                return False

        if task in self._running:
            self.messagebox.showinfo("提示", "该任务正在执行，同一任务不能并行；等它结束或换个任务。")
            return False
        if len(self._running) >= MAX_PARALLEL:
            self.messagebox.showinfo(
                "并行已满",
                f"最多同时执行 {MAX_PARALLEL} 个任务（现在在跑：{'、'.join(sorted(self._running))}）。等一个结束再派新的。",
            )
            return False
        extra = ""
        if timeout_val is not None:
            extra += f"，超时 {timeout_val} 秒"
        if idle_timeout:
            extra += f"（空闲 {idle_timeout} 秒无输出判死）"
        if ttl_val is not None:
            extra += f"，租约 {ttl_val} 秒"
        cmd = ["--dir", dir_value, "run", task, "--with", runner]
        if desc:
            cmd += ["--text", desc]
        for f in (files or []):
            fp = str(f.get("path") or "").strip() if isinstance(f, dict) else str(f or "").strip()
            if fp:
                cmd += ["--file", fp]
        od = self._use_outdir(task)
        if od:
            cmd += ["--out-dir", od]
        if timeout_val is not None:
            cmd += ["--timeout", str(timeout_val)]
        if ttl_val is not None:
            cmd += ["--ttl", str(ttl_val)]
        if timeout_val is not None and idle_timeout is not None:
            cmd += ["--idle-timeout", str(idle_timeout)]

        job = {
            "task": task,
            "runner": runner,
            "desc": desc,
            "display": display if display is not None else desc,
            "dir": dir_value,
            "idle_timeout": idle_timeout,
            "slot": None,
            "queue": [],
            "stopping": False,
        }
        begin_active_task(task)  # 先登记：线程还没进 run_task 就点“停止任务”也能拦住
        self._running[task] = job
        self._update_run_button()
        self.status_var.set(
            f"正在派给 {runner} 执行 {task}…{extra}（后台运行，可继续派别的任务；并行 {len(self._running)}/{MAX_PARALLEL}）"
        )

        def worker():
            with _capture_stdout() as buf:
                try:
                    code = cli.main(cmd)
                except SystemExit as ex:
                    code = int(ex.code) if isinstance(ex.code, int) else 2
                    buf.write(f"命令行提前退出（code={code}）\n")
                except Exception:
                    code = 2
                    buf.write(traceback.format_exc())
            try:
                clear_active_task(task)  # 兜底：run_task 没走到（参数错误等）时清掉预登记
            except Exception:
                pass
            job["slot"] = (code, buf.getvalue().rstrip())

        threading.Thread(target=worker, daemon=True, name=f"handoff-run-{task}").start()
        return True

    def _run_done(self, code, out, task=None, runner=None, desc=None):
        head = f"[任务 {task}] " if task else ""
        self.append_log(head + (out or ("工具执行失败" if code else "工具执行完成")))
        if code != 0:
            hint = friendly_error(out)
            if hint:
                self.append_log("【怎么办】" + hint)
                try:
                    self.messagebox.showwarning("执行失败提示", hint, parent=self.root)
                except Exception:
                    pass
            else:
                lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
                err = ""
                for ln in lines:
                    if any(k in ln for k in ("执行失败", "调度失败", "退出码", "Traceback", "Error")):
                        err = ln
                if not err and lines:
                    err = lines[-1]
                self.append_log(
                    "【怎么办】没认出的报错：看上面的原始输出；如果是 EPERM / Access is denied 这类权限字样，"
                    "多半是安全软件拦截（把 Handoff 加入信任区）或目录不可写，也可以换一个工具重试。"
                )
                try:
                    self.messagebox.showwarning(
                        "执行失败", f"任务 {task or ''}：工具执行失败：\n\n" + (err or "未知错误")[:300],
                        parent=self.root,
                    )
                except Exception:
                    pass
        cur = self.task_var.get().strip()
        still_selected = bool(task) and cur == task
        # 只有“当前仍选中这个任务、说明框还是这次发出去的内容”才清空，别把别的任务的草稿清掉
        if code == 0 and still_selected and (desc is None or self.desc_var.get().strip() == str(desc).strip()):
            self.desc_var.set("")
        self.refresh()
        if code == 0 and still_selected:
            self._select_task(task)
        self._notify_done(task, code)

    def _notify_done(self, task, code):
        """后台任务结束且窗口不在前台时提醒（提示音 + 标题栏闪烁）；gui_state.json 里 "notify": false 可关闭。"""
        try:
            if _load_state().get("notify") is False:
                return
            try:
                focused = bool(self.root.focus_displayof())
            except Exception:
                focused = False
            if focused:
                return
            try:
                import winsound

                winsound.MessageBeep(winsound.MB_OK if code == 0 else winsound.MB_ICONHAND)
            except Exception:
                pass
            try:
                self.root.bell()
            except Exception:
                pass
            if code == 0:
                self.append_log(f"【提醒】任务 {task or ''} 已完成（窗口不在前台，已响铃）")
        except Exception:
            pass

    def on_inbox(self):
        code, out = self._call("inbox", "--as", self.actor())
        self.append_log(out)
        self.refresh()

    def on_show_status(self):
        code, out = self._call("status")
        self.append_log(out)

    def on_doctor(self):
        code, out = self._call("doctor")
        self.append_log(out)
        self.refresh()

    def on_clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def on_note(self):
        text = self.note_var.get().strip()
        if not text:
            self.messagebox.showinfo("提示", "先填备注内容")
            return
        args = ["note", "--as", self.actor(), "--text", text]
        if self.notetask_var.get().strip():
            args += ["--task", self.notetask_var.get().strip()]
        code, out = self._call(*args)
        self.append_log(out)
        if code == 0:
            self.note_var.set("")
        self.refresh()

    def on_veto(self):
        text = self.veto_var.get().strip()
        if not text:
            self.messagebox.showinfo("提示", "先填禁区/否决内容")
            return
        code, out = self._call("veto", "--as", self.actor(), "--text", text)
        self.append_log(out)
        if code == 0:
            self.veto_var.set("")
        self.refresh()


def run(selftest: bool = False, initial_dir: str | None = None) -> int:
    import tkinter as tk

    if selftest:
        # 自检顺带确认文档解析的内置依赖（pypdf / xlrd）在打包后也能加载
        try:
            from . import doc_extract as _de

            if _de._pypdf is None or _de._xlrd is None:
                return 2
        except Exception:
            return 2
    if selftest and not initial_dir and not resolve_initial_dir(None):
        # 自检不弹“选目录”对话框，直接用系统临时目录开窗验证后退出（不记忆）
        initial_dir = tempfile.gettempdir()
    app = App(tk, initial_dir=initial_dir)
    if getattr(app, "aborted", False):
        return 1
    if selftest:
        app.root.after(700, app._on_close)
    try:
        app.root.mainloop()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    sys.exit(run(selftest="--selftest" in argv, initial_dir=argv[0] if argv and argv[0] != "--selftest" else None))
