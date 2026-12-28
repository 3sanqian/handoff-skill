# -*- coding: utf-8 -*-
"""WorkBuddy 内置 CLI 的 ACP 会话执行（带权限确认回调）。

为什么不用 `-p` 无头模式：`-p` 在 `permission_mode=default` 下没人应答权限询问，
Bash/PowerShell/Write/Edit 会被直接拒绝（工具只能文字回复）。改走
`--serve --acp --acp-transport stdio` 的 ACP 会话后，CLI 在要写文件/改文件/执行命令时
会发 `session/request_permission` 请求，由这里交给回调去决定（界面弹窗确认）：
    initialize -> session/new -> session/prompt
    <- session/update（agent_message_chunk 累积答复文本、tool_call 进度）
    <- session/request_permission（含 options：allow_always / allow_once / reject_once）
    -> 回 {"outcome": {"outcome": "selected", "optionId": ...}} 或 cancelled

回调 `on_permission(req)` 收到 {"tool", "detail", "raw"}，返回 "allow" / "allow_always" / "reject"；
没有回调时一律按拒绝处理（和以前无界面时的行为一致）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .runners import RunnerError, stop_requested
from .wb_login import WorkBuddyLoginError, _AcpSession, _error_text, _script_exists, _tail_suffix

INIT_TIMEOUT = 40
SESSION_TIMEOUT = 60


class WorkBuddyAcpError(RunnerError):
    """WorkBuddy ACP 会话执行失败。"""


def _permission_text(params: dict) -> tuple[str, str]:
    """从 session/request_permission 的 params 里整理出（工具名, 人类可读的操作说明）。"""
    params = params if isinstance(params, dict) else {}
    tc = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    meta = tc.get("_meta") if isinstance(tc.get("_meta"), dict) else {}
    tool = str(meta.get("codebuddy.ai/toolName") or tc.get("title") or "工具")
    raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
    parts = []
    fp = raw.get("file_path") or raw.get("path") or raw.get("notebook_path")
    if fp:
        parts.append(f"文件：{fp}")
    cmd = raw.get("command")
    if cmd:
        parts.append("命令：" + (cmd if isinstance(cmd, str) else json.dumps(cmd, ensure_ascii=False))[:800])
    if raw.get("url"):
        parts.append("地址：" + str(raw.get("url")))
    if isinstance(raw.get("content"), str):
        c = raw["content"]
        parts.append(f"写入内容（{len(c)} 字）：\n" + c[:400] + ("…" if len(c) > 400 else ""))
    if "old_string" in raw:
        o = str(raw.get("old_string") or "")
        n = str(raw.get("new_string") or "")
        parts.append("原内容：" + o[:200] + ("…" if len(o) > 200 else ""))
        parts.append("新内容：" + n[:200] + ("…" if len(n) > 200 else ""))
    if not parts:
        s = json.dumps(raw, ensure_ascii=False) if raw else "（无参数）"
        parts.append(s[:600] + ("…" if len(s) > 600 else ""))
    return tool, "\n".join(parts)


FILE_KEYS = ("file_path", "path", "notebook_path", "target_file", "file")


def _permission_files(params: dict) -> list[str]:
    """从 session/request_permission 的 params 里提取“将要改动的文件”清单（去重、保序）。
    权限弹窗用它显示将改文件清单，允许前也会据此自动备份原文件。"""
    params = params if isinstance(params, dict) else {}
    tc = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
    files: list[str] = []

    def add(v):
        if isinstance(v, str):
            s = v.strip()
            if s and s not in files:
                files.append(s)

    for k in FILE_KEYS:
        add(raw.get(k))
    for k in ("files", "paths", "file_paths"):
        v = raw.get(k)
        if isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    for kk in FILE_KEYS:
                        add(x.get(kk))
                else:
                    add(x)
    for e in raw.get("edits") or []:
        if isinstance(e, dict):
            for kk in FILE_KEYS:
                add(e.get(kk))
    locs = tc.get("locations")
    if isinstance(locs, list):
        for loc in locs:
            if isinstance(loc, dict):
                add(loc.get("path") or loc.get("file_path"))
    return files


def _pick_option(options, decision: str):
    """按回调的决定在 CLI 给的 options 里挑 optionId；找不到返回 None（回 cancelled）。"""
    opts = [o for o in (options or []) if isinstance(o, dict)]
    if not opts:
        return None
    d = str(decision or "reject")
    want = {
        "allow": ("allow_once", "allow", "allow_always"),
        "allow_always": ("allow_always", "allow_once", "allow"),
        "reject": ("reject_once", "reject", "reject_always"),
    }.get(d, ("reject_once", "reject", "reject_always"))
    for kind in want:
        for o in opts:
            if str(o.get("kind") or "") == kind and o.get("optionId"):
                return o.get("optionId")
    # 兜底：按前缀找（CLI 以后改 kind 名字也能用）
    prefix = "allow" if d in ("allow", "allow_always") else "reject"
    for o in opts:
        if str(o.get("kind") or "").startswith(prefix) and o.get("optionId"):
            return o.get("optionId")
    return None


def _load_msg(line: str):
    try:
        msg = json.loads(line)
    except Exception:
        return None  # CLI 会往 stdout 打横幅/日志（CodeBuddy Code HTTP Server 等），忽略
    return msg if isinstance(msg, dict) else None


def _exit_code(sess):
    """子进程退出码：stdout 先到 EOF 时进程可能还没被回收，稍等片刻拿到真实退出码。"""
    rc = sess.proc.poll()
    if rc is None:
        try:
            rc = sess.proc.wait(timeout=1.0)
        except Exception:
            rc = None
    return rc


def acp_run(exe: str, script: str, env: dict, cwd, prompt_text: str, *, model: str = "",
            permission_mode: str = "default", timeout: float = 300, on_permission=None,
            extra_args=None, keep_session: bool = False, session_id: str | None = None,
            on_session=None) -> str:
    """在 ACP 会话里跑一轮 prompt，返回最终答复文本。

    on_permission(req) -> "allow" | "allow_always" | "reject"；为 None 时一律拒绝。
    等待用户确认的时间不计入 timeout。
    keep_session=True：不传 --no-session-persistence（让 WorkBuddy 持久化会话），
    有 session_id 时先尝试 session/load 续聊（加载失败自动新建会话），拿到会话 id 后回传 on_session(id)。
    """
    if not _script_exists(script):
        raise WorkBuddyAcpError(f"未找到 WorkBuddy 内置 CLI 脚本：{script}")
    args = [] if keep_session else ["--no-session-persistence"]
    if model:
        args += ["--model", str(model)]
    if permission_mode:
        args += ["--permission-mode", str(permission_mode)]
    if extra_args:
        args += [str(a) for a in extra_args]
    cwd_s = str(cwd or ".")
    try:
        sess = _AcpSession(exe, script, env, cwd_s, extra_args=args)
    except WorkBuddyLoginError as ex:
        raise WorkBuddyAcpError(str(ex)) from ex

    def _read(kind: str, deadline: float, on_line=None):
        """读到满足条件的消息；超时抛对应超时错，CLI 提前退出抛退出错。"""
        while True:
            if stop_requested():
                raise WorkBuddyAcpError("已手动停止")
            remain = deadline - time.monotonic()
            if remain <= 0:
                if kind == "init":
                    raise WorkBuddyAcpError(f"WorkBuddy 初始化超时（{INIT_TIMEOUT} 秒）{_tail_suffix(sess)}")
                if kind == "new":
                    raise WorkBuddyAcpError(f"WorkBuddy 创建会话超时（{SESSION_TIMEOUT} 秒）{_tail_suffix(sess)}")
                raise WorkBuddyAcpError(f"WorkBuddy 调用超时（{timeout:g} 秒）")
            line = sess.next_line(min(1.0, remain))
            if line is None:
                if stop_requested():
                    raise WorkBuddyAcpError("已手动停止")
                raise WorkBuddyAcpError(
                    f"WorkBuddy CLI 提前退出（退出码 {_exit_code(sess)}），未收到回复{_tail_suffix(sess)}"
                )
            if not line:
                continue
            msg = _load_msg(line)
            if msg is None:
                continue
            out = on_line(msg) if on_line else None
            if out is not None:
                return out

    try:
        sess.send({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            },
        })

        def init_filter(msg):
            if str(msg.get("id")) == "1":
                if isinstance(msg.get("error"), (dict, str)):
                    raise WorkBuddyAcpError("WorkBuddy 初始化失败：" + _error_text(msg.get("error")))
                return msg
            return None

        _read("init", time.monotonic() + INIT_TIMEOUT, init_filter)

        def _start_new():
            sess.send({
                "jsonrpc": "2.0", "id": 2, "method": "session/new",
                "params": {"cwd": cwd_s, "workingDirectory": cwd_s, "mcpServers": []},
            })

            def new_filter(msg):
                if str(msg.get("id")) == "2":
                    if isinstance(msg.get("error"), (dict, str)):
                        raise WorkBuddyAcpError("WorkBuddy 创建会话失败：" + _error_text(msg.get("error")))
                    res = msg.get("result")
                    if not isinstance(res, dict) or not res.get("sessionId"):
                        raise WorkBuddyAcpError("WorkBuddy 创建会话失败：没有返回 sessionId")
                    return res
                return None

            res = _read("new", time.monotonic() + SESSION_TIMEOUT, new_filter)
            return str(res.get("sessionId"))

        session_id_cur = None
        if keep_session and session_id:
            # 续聊：先尝试加载上次的会话；CLI 说加载不了就退回新建会话
            sess.send({
                "jsonrpc": "2.0", "id": 2, "method": "session/load",
                "params": {"sessionId": str(session_id), "cwd": cwd_s, "workingDirectory": cwd_s, "mcpServers": []},
            })

            def load_filter(msg):
                if str(msg.get("id")) == "2":
                    if isinstance(msg.get("error"), (dict, str)):
                        return {"__load_failed__": True}
                    res = msg.get("result")
                    return res if isinstance(res, dict) else {"__load_failed__": True}
                return None

            loaded = _read("new", time.monotonic() + SESSION_TIMEOUT, load_filter)
            if not loaded.get("__load_failed__"):
                session_id_cur = str(loaded.get("sessionId") or session_id)
        if not session_id_cur:
            session_id_cur = _start_new()
        session_id = session_id_cur
        if keep_session and on_session is not None:
            try:
                on_session(session_id)
            except Exception:
                pass

        sess.send({
            "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
            "params": {"sessionId": session_id, "prompt": [{"type": "text", "text": str(prompt_text)}]},
        })

        chunks: list[str] = []
        deadline = time.monotonic() + float(timeout)
        while True:
            if stop_requested():
                raise WorkBuddyAcpError("已手动停止")
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise WorkBuddyAcpError(f"WorkBuddy 调用超时（{timeout:g} 秒）")
            line = sess.next_line(min(1.0, remain))
            if line is None:
                if stop_requested():
                    raise WorkBuddyAcpError("已手动停止")
                raise WorkBuddyAcpError(
                    f"WorkBuddy CLI 提前退出（退出码 {_exit_code(sess)}），未收到回复{_tail_suffix(sess)}"
                )
            if not line:
                continue
            msg = _load_msg(line)
            if msg is None:
                continue
            method = str(msg.get("method") or "")
            if method == "session/request_permission":
                req_id = msg.get("id")
                params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                decision = "reject"
                t0 = time.monotonic()
                if on_permission is not None:
                    try:
                        tool, detail = _permission_text(params)
                        ans = on_permission({
                            "tool": tool, "detail": detail,
                            "files": _permission_files(params), "raw": params,
                        })
                        if ans in ("allow", "allow_always", "reject"):
                            decision = ans
                    except Exception:
                        decision = "reject"
                deadline += time.monotonic() - t0  # 人想多久不算进工具超时
                if stop_requested():
                    raise WorkBuddyAcpError("已手动停止")
                option_id = _pick_option(params.get("options"), decision)
                if option_id is None:
                    resp = {"outcome": {"outcome": "cancelled"}}
                else:
                    resp = {"outcome": {"outcome": "selected", "optionId": option_id}}
                sess.send({"jsonrpc": "2.0", "id": req_id, "result": resp})
                continue
            if method == "session/update":
                params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                upd = params.get("update") if isinstance(params.get("update"), dict) else {}
                if upd.get("sessionUpdate") == "agent_message_chunk":
                    content = upd.get("content") if isinstance(upd.get("content"), dict) else {}
                    if content.get("type") == "text" and isinstance(content.get("text"), str):
                        chunks.append(content["text"])
                continue
            if str(msg.get("id")) == "3":
                if isinstance(msg.get("error"), (dict, str)):
                    raise WorkBuddyAcpError("WorkBuddy 报告错误：" + _error_text(msg.get("error")))
                res = msg.get("result") if isinstance(msg.get("result"), dict) else {}
                stop = str(res.get("stopReason") or "")
                reply = "".join(chunks).strip()
                if reply:
                    return reply
                meta = res.get("_meta") if isinstance(res.get("_meta"), dict) else {}
                err_msg = str(meta.get("codebuddy.ai/errorMessage") or "").strip()
                if err_msg:
                    raise WorkBuddyAcpError("WorkBuddy 报告错误：" + err_msg[:1200])
                raise WorkBuddyAcpError(f"WorkBuddy 未返回答复（stopReason={stop or '未知'}）")
    except WorkBuddyLoginError as ex:
        raise WorkBuddyAcpError(str(ex)) from ex
    finally:
        sess.close()
