# -*- coding: utf-8 -*-
"""WorkBuddy 内置 CLI 登录（ACP 方式，独立凭据，不动桌面端登录）。

背景：WorkBuddy 5.13.x 安装包里的 CLI 只带 headless 精简 bundle（没有 TUI），
交互模式下无法使用 `/login`；但 CLI 支持 `--serve --acp --acp-transport stdio`
的 ACP 协议登录：
    initialize -> authenticate(methodId=external)
    -> CLI 通知 `_codebuddy.ai/authUrl`（浏览器授权链接）
    -> 用户在浏览器里完成登录
    -> CLI 返回带 `codebuddy.ai/userinfo` 的结果，并把凭据写到 CODEBUDDY_AUTH_FILE_PATH。

凭据写到 Handoff 自己的文件（默认 ~/.workbuddy/auth/handoff-workbuddy.info），
不会覆盖桌面端的 workbuddy-desktop.info。登录一次后无头调用通过
CODEBUDDY_AUTH_FILE_PATH 复用这份凭据（access token 约 28 天、refresh 约 30 天，
CLI 会自动用 refreshToken 续期），过期前不需要重新登录。
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from .runners import (
    RunnerError,
    _hidden_window_kwargs,
    _kill_tree,
    _utf8_child_env,
    register_active_proc,
)


class WorkBuddyLoginError(RunnerError):
    """WorkBuddy 登录失败（启动失败 / 未返回链接 / 超时 / 被取消 / CLI 报错）。"""


LOGIN_TIMEOUT = 600  # 等待浏览器授权的最长秒数
INIT_TIMEOUT = 40  # initialize 响应超时
URL_TIMEOUT = 45  # authenticate 之后等待登录链接的超时

AUTH_METHOD = "external"


def build_workbuddy_env(cfg_dir, auth_file=None) -> dict:
    """无头 CLI / ACP 登录共用的环境变量：指定配置目录与（可选）独立凭据文件。"""
    env = os.environ.copy()
    env["ELECTRON_RUN_AS_NODE"] = "1"
    env["CODEBUDDY_FORCE_LITE_WB_BUNDLE"] = "1"
    env["WORKBUDDY_CONFIG_DIR"] = str(cfg_dir)
    env["CODEBUDDY_CONFIG_DIR"] = str(cfg_dir)
    if auth_file is not None:
        env["CODEBUDDY_AUTH_FILE_PATH"] = str(auth_file)
    else:
        env.pop("CODEBUDDY_AUTH_FILE_PATH", None)
    return env


def _to_ms(v):
    try:
        if v is None or v == "":
            return None
        n = int(float(v))
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    # 秒级时间戳转毫秒（WorkBuddy 凭据里通常是毫秒）
    if n < 10 ** 11:
        n *= 1000
    return n


def workbuddy_auth_status(auth_file) -> dict:
    """读取 Handoff 独立登录凭据文件的状态（绝不返回令牌本身）。

    返回字段：path / exists / logged_in / nickname / expires_at / refresh_expires_at / expired / error
    """
    p = Path(str(auth_file)) if auth_file else Path("")
    out = {
        "path": str(p),
        "exists": False,
        "logged_in": False,
        "nickname": "",
        "expires_at": None,
        "refresh_expires_at": None,
        "expired": False,
        "error": "",
    }
    if not auth_file or not p.is_file():
        return out
    out["exists"] = True
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as ex:
        out["error"] = f"凭据文件无法解析：{ex}"
        return out
    if not isinstance(data, dict):
        out["error"] = "凭据文件格式不对"
        return out
    auth = data.get("auth") if isinstance(data.get("auth"), dict) else {}
    account = data.get("account") if isinstance(data.get("account"), dict) else {}
    has_token = bool(
        str(auth.get("accessToken") or "").strip() or str(auth.get("refreshToken") or "").strip()
    )
    exp = _to_ms(auth.get("expiresAt"))
    refresh_exp = _to_ms(auth.get("refreshExpiresAt")) or exp
    now_ms = int(time.time() * 1000)
    expired = bool(refresh_exp is not None and refresh_exp <= now_ms)
    out["nickname"] = str(account.get("nickname") or "").strip()
    out["expires_at"] = exp
    out["refresh_expires_at"] = refresh_exp
    out["expired"] = expired
    out["logged_in"] = bool(has_token and not expired)
    if has_token and expired:
        out["error"] = "登录已过期，需要重新登录"
    return out


def workbuddy_auth_status_text(status: dict) -> str:
    """把 workbuddy_auth_status() 的结果转成一句中文状态。"""
    if not status:
        return "未登录"
    if status.get("logged_in"):
        nick = status.get("nickname") or "WorkBuddy 账号"
        exp = status.get("refresh_expires_at") or status.get("expires_at")
        if exp:
            until = time.strftime("%Y-%m-%d", time.localtime(exp / 1000))
            return f"已登录：{nick}（有效期至 {until}）"
        return f"已登录：{nick}"
    if status.get("expired"):
        return "登录已过期，请点“登录 WorkBuddy”重新登录"
    if status.get("error"):
        return "未登录（%s）" % status.get("error")
    return "未登录"


def _extract_userinfo(msg: dict):
    """从 ACP 返回的 JSON-RPC 消息里取登录成功的 userinfo；不是成功消息就返回 None。"""
    if not isinstance(msg, dict):
        return None
    res = msg.get("result")
    if isinstance(res, dict):
        meta = res.get("_meta")
        if isinstance(meta, dict):
            ui = meta.get("codebuddy.ai/userinfo")
            if isinstance(ui, dict) and ui:
                return ui
    method = str(msg.get("method") or "")
    if "authResult" in method or "auth_result" in method:
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        ui = params.get("userinfo")
        if isinstance(params.get("success"), bool) and not params.get("success"):
            return None
        return ui if isinstance(ui, dict) else (params if params else {"success": True})
    return None


def _error_text(err) -> str:
    if isinstance(err, dict):
        m = err.get("message") or err.get("msg")
        if m:
            data = err.get("data")
            if isinstance(data, dict) and data.get("message") and data.get("message") != m:
                return f"{m}（{data.get('message')}）"
            return str(m)
        return json.dumps(err, ensure_ascii=False)[:300]
    return str(err) if err else "未知错误"


class _AcpSession:
    """最小的 ACP stdio 会话：启动 CLI、按行读写 JSON-RPC、收集 stderr 尾部。"""

    def __init__(self, exe: str, script: str, env: dict, cwd, extra_args=None):
        env = _utf8_child_env(env)
        try:
            self.proc = subprocess.Popen(
                [str(exe), str(script), "--serve", "--acp", "--acp-transport", "stdio", *(extra_args or [])],
                cwd=str(cwd), env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                **_hidden_window_kwargs(),
            )
        except OSError as ex:
            raise WorkBuddyLoginError(f"启动 WorkBuddy CLI 失败：{ex}") from ex
        try:
            register_active_proc(self.proc)  # 让 GUI「停止任务」能终止整个 CLI 进程树（只有 run 时有当前任务）
        except Exception:
            pass
        self._lines: "queue.Queue" = queue.Queue()
        self._err_tail: list[str] = []
        self._err_lock = threading.Lock()
        threading.Thread(target=self._pump_out, daemon=True).start()
        threading.Thread(target=self._pump_err, daemon=True).start()

    def _pump_out(self):
        try:
            for line in self.proc.stdout:
                self._lines.put(line.rstrip("\r\n"))
        except Exception:
            pass
        finally:
            self._lines.put(None)  # EOF 哨兵

    def _pump_err(self):
        try:
            for line in self.proc.stderr:
                s = line.rstrip()
                if not s:
                    continue
                with self._err_lock:
                    self._err_tail.append(s)
                    if len(self._err_tail) > 40:
                        del self._err_tail[:-40]
        except Exception:
            pass

    def stderr_tail(self, n: int = 3) -> str:
        with self._err_lock:
            tail = list(self._err_tail)
        keep = [
            s for s in tail
            if "fetch config failed" not in s and not s.lstrip().startswith("at ")
        ][-n:]
        return " | ".join(s[:200] for s in keep)

    def send(self, obj: dict):
        try:
            self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except Exception as ex:
            raise WorkBuddyLoginError(f"向 WorkBuddy CLI 发送消息失败：{ex}") from ex

    def next_line(self, timeout: float):
        """返回下一行；超时返回 ""（空串），CLI 结束返回 None。"""
        try:
            return self._lines.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return ""

    def close(self):
        try:
            _kill_tree(self.proc)
        except Exception:
            pass
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass


def _script_exists(script: str) -> bool:
    """CLI 脚本在 app.asar 里（虚拟路径，如 ...\\resources\\app.asar\\cli\\bin\\codebuddy），
    普通文件系统看不到这个“文件”，所以带 app.asar 的路径改判 app.asar 本身是否存在。"""
    s = str(script or "").strip()
    if not s:
        return False
    try:
        if Path(s).is_file():
            return True
    except OSError:
        pass
    low = s.lower()
    idx = low.find("app.asar")
    if idx != -1:
        asar = Path(s[:idx] + "app.asar")
        try:
            return asar.is_file()
        except OSError:
            return False
    return False


def acp_login(exe: str, script: str, env: dict, cwd=".", on_url=None, stop_event=None,
              timeout: float = LOGIN_TIMEOUT, init_timeout: float = INIT_TIMEOUT,
              url_timeout: float = URL_TIMEOUT) -> dict:
    """跑一遍 WorkBuddy ACP 登录。

    on_url(url) 在拿到浏览器授权链接时回调（可能是后台线程里调用，GUI 需自行切回主线程）。
    stop_event（threading.Event）置位时尽快结束并杀进程。
    成功返回 {"userinfo": {...}, "auth_file": "<凭据文件路径>"}；失败抛 WorkBuddyLoginError。
    """
    if not exe or not str(exe).strip():
        raise WorkBuddyLoginError("未找到 WorkBuddy 程序（WorkBuddy-app.exe）")
    if not _script_exists(script):
        raise WorkBuddyLoginError(f"未找到 WorkBuddy 内置 CLI 脚本：{script}")
    if not Path(str(exe)).is_file():
        raise WorkBuddyLoginError(f"未找到 WorkBuddy 程序：{exe}")

    sess = _AcpSession(exe, script, env, cwd)
    try:
        sess.send({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            },
        })
        now = time.time()
        deadline = now + float(timeout)
        init_deadline = now + float(init_timeout)
        got_init = False
        auth_sent_at = 0.0
        url_sent = False

        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                raise WorkBuddyLoginError("已取消登录")
            if not got_init and time.time() > init_deadline:
                raise WorkBuddyLoginError("WorkBuddy CLI 没有响应初始化（initialize 超时）" + _tail_suffix(sess))
            if got_init and not url_sent and auth_sent_at and time.time() - auth_sent_at > float(url_timeout):
                raise WorkBuddyLoginError("WorkBuddy CLI 没有返回登录链接" + _tail_suffix(sess))

            line = sess.next_line(0.25)
            if line == "":
                continue
            if line is None:
                raise WorkBuddyLoginError(
                    "WorkBuddy CLI 提前退出（退出码 %s）%s" % (sess.proc.poll(), _tail_suffix(sess))
                )
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue

            # 错误响应
            if msg.get("error") is not None and ("id" in msg or "method" not in msg):
                raise WorkBuddyLoginError("WorkBuddy 登录失败：" + _error_text(msg.get("error")))

            # initialize 响应
            if not got_init and "method" not in msg and "result" in msg and str(msg.get("id")) == "1":
                got_init = True
                auth_sent_at = time.time()
                sess.send({"jsonrpc": "2.0", "id": 2, "method": "authenticate",
                           "params": {"methodId": AUTH_METHOD}})
                continue

            # 登录链接通知（_codebuddy.ai/authUrl）
            method = str(msg.get("method") or "")
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            if "authUrl" in method or "authUrl" in params or "auth_url" in method:
                url = str(params.get("authUrl") or params.get("auth_url") or params.get("url") or "").strip()
                if url:
                    url_sent = True
                    if on_url is not None:
                        try:
                            on_url(url)
                        except Exception:
                            pass
                continue

            # 登录成功结果（可能带 id，也可能是通知）
            userinfo = _extract_userinfo(msg)
            if userinfo is not None:
                return {"userinfo": userinfo, "auth_file": str(env.get("CODEBUDDY_AUTH_FILE_PATH") or "")}

        raise WorkBuddyLoginError("等待 WorkBuddy 登录超时（%d 秒）" % int(timeout))
    finally:
        sess.close()


def _tail_suffix(sess: _AcpSession) -> str:
    tail = sess.stderr_tail()
    return ("：" + tail) if tail else ""
