# -*- coding: utf-8 -*-
"""本地 HTTP 接口（默认只监听 127.0.0.1，拒绝绑定其它地址，避免把工作目录暴露给局域网）。

用法：`handoff --dir <工作目录> serve --port 8765`
接口：
  GET  /health                                  健康检查
  GET  /state                                   全部任务状态（含 text 文本版）
  GET  /task?task=<任务>                         单个任务详情
  GET  /search?q=<关键词>[&include_deleted=1&limit=50]  搜索任务（任务名/结论/产物/备注/共享上下文）
  GET  /inbox?as=<身份>[&advance=0]              收件箱（默认推进游标）
  GET  /await?as=<身份>[&task=&timeout=30&interval=1&claim=1&ttl=900&text=&peek=1]  等待唤醒
  POST /claim     {task, actor, ttl?, text?, out_dir?}
  POST /heartbeat {task, actor, token, ttl?}
  POST /result    {task, actor, token, text, artifact?}
  POST /release   {task, actor, token}
  POST /note      {text, actor, task?}
  POST /veto      {text, actor}
  POST /meta      {task, action, actor, force?}     action: pin/unpin/archive/unarchive/delete/restore
返回 JSON；HTTP 状态码：200 成功，400 参数错，403 令牌/身份不对，404 任务不存在，409 任务被占，500 内部错。
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__, service, waiter
from .events import Store
from .views import render_status

MAX_BODY = 1 << 20
CODE_TO_HTTP = {0: 200, 2: 400, 3: 409, 4: 403}


def _q(q: dict, key: str, default=None):
    v = (q.get(key) or [default])[0]
    return default if v is None else v


def _bool(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _int(v, name="参数"):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 需要是整数")


def _req(data: dict, *keys):
    missing = [k for k in keys if data.get(k) in (None, "")]
    if missing:
        raise ValueError("缺少参数：" + "、".join(missing))


def _dispatch_post(path: str, data: dict, store: Store) -> dict:
    if path == "/claim":
        _req(data, "task", "actor")
        return service.claim(store, data.get("task"), data.get("actor"), ttl=data.get("ttl", 900),
                             text=data.get("text"), out_dir=data.get("out_dir"))
    if path == "/heartbeat":
        _req(data, "task", "actor", "token")
        return service.heartbeat(store, data.get("task"), data.get("actor"), _int(data.get("token"), "token"),
                                 ttl=_int(data.get("ttl", 900), "ttl"))
    if path == "/result":
        _req(data, "task", "actor", "token", "text")
        return service.result(store, data.get("task"), data.get("actor"), _int(data.get("token"), "token"),
                              data.get("text"), artifact=data.get("artifact"))
    if path == "/release":
        _req(data, "task", "actor", "token")
        return service.release(store, data.get("task"), data.get("actor"), _int(data.get("token"), "token"))
    if path == "/note":
        _req(data, "actor", "text")
        return service.note(store, data.get("actor"), data.get("text"), task=data.get("task"))
    if path == "/veto":
        _req(data, "actor", "text")
        return service.veto(store, data.get("actor"), data.get("text"))
    if path == "/meta":
        _req(data, "task", "action", "actor")
        return service.meta(store, data.get("task"), data.get("action"), data.get("actor"),
                            force=_bool(data.get("force", False)))
    return {"ok": False, "code": 2, "message": f"未知路径：{path}"}


def make_handler(store: Store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HandoffHTTP/" + __version__

        def log_message(self, fmt, *args):  # 不往 stderr 刷访问日志
            return

        def _send(self, status: int, obj: dict):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def _read_json(self) -> dict:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                n = 0
            if n <= 0:
                return {}
            if n > MAX_BODY:
                raise ValueError("请求体太大")
            raw = self.rfile.read(n)
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                raise ValueError("请求体不是合法 JSON")
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return data

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path == "/health":
                    return self._send(200, {"ok": True, "service": "handoff", "version": __version__,
                                            "root": str(store.root)})
                if u.path == "/state":
                    st = service.status(store)
                    return self._send(200, {"ok": True, "state": st, "text": render_status(st)})
                if u.path == "/task":
                    task = str(_q(q, "task", "") or "").strip()
                    if not task:
                        return self._send(400, {"ok": False, "message": "缺少 task 参数"})
                    st = service.task_state(store, task)
                    if not st:
                        return self._send(404, {"ok": False, "message": f"任务 {task} 不存在"})
                    return self._send(200, {"ok": True, "task": task, "state": st})
                if u.path == "/search":
                    qtext = str(_q(q, "q", "") or "").strip()
                    if not qtext:
                        return self._send(400, {"ok": False, "message": "缺少 q 参数"})
                    from .summarize import search_tasks

                    hits = search_tasks(
                        store, qtext, include_deleted=_bool(_q(q, "include_deleted", "0")),
                        limit=_int(_q(q, "limit", "50") or 50, "limit"),
                    )
                    return self._send(200, {"ok": True, "query": qtext, "count": len(hits), "results": hits})
                if u.path == "/inbox":
                    actor = str(_q(q, "as", "") or "").strip()
                    if not actor:
                        return self._send(400, {"ok": False, "message": "缺少 as 参数"})
                    res = service.inbox(store, actor, advance=_bool(_q(q, "advance", "1")))
                    res.pop("new", None)
                    code = 200 if res.get("ok") else CODE_TO_HTTP.get(res.get("code", 2), 400)
                    return self._send(code, res)
                if u.path == "/await":
                    actor = str(_q(q, "as", "") or "").strip()
                    if not actor:
                        return self._send(400, {"ok": False, "message": "缺少 as 参数"})
                    res = waiter.await_events_or_task(
                        store, actor, task=_q(q, "task") or None,
                        timeout=float(_q(q, "timeout", "30") or 0),
                        interval=float(_q(q, "interval", "1") or 1),
                        claim=_bool(_q(q, "claim", "0")),
                        ttl=_int(_q(q, "ttl", "900") or 900, "ttl"),
                        text=_q(q, "text") or None,
                        consume=not _bool(_q(q, "peek", "0")),
                    )
                    st = 200 if res.get("ok") else CODE_TO_HTTP.get(res.get("code", 2), 400)
                    return self._send(st, res)
                return self._send(404, {"ok": False, "message": f"未知路径：{u.path}"})
            except (ValueError, TypeError) as ex:
                return self._send(400, {"ok": False, "message": f"参数错误：{ex}"})
            except Exception as ex:
                return self._send(500, {"ok": False, "message": f"内部错误：{type(ex).__name__}: {ex}"})

        def do_POST(self):
            u = urlparse(self.path)
            try:
                data = self._read_json()
                res = _dispatch_post(u.path, data, store)
                code = CODE_TO_HTTP.get(res.get("code", 2), 400)
                if res.get("ok"):
                    code = 200
                return self._send(code, res)
            except (ValueError, TypeError) as ex:
                return self._send(400, {"ok": False, "message": f"参数错误：{ex}"})
            except Exception as ex:
                return self._send(500, {"ok": False, "message": f"内部错误：{type(ex).__name__}: {ex}"})

    return Handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(store: Store, port: int = 8765, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """创建（不启动）本地 HTTP 服务；port=0 时由系统挑一个空闲端口（测试用，端口看 server_address[1]）。"""
    h = str(host or "127.0.0.1").strip().lower()
    if h in ("localhost",):
        h = "127.0.0.1"
    if h not in ("127.0.0.1", "::1"):
        raise ValueError("本地 HTTP 接口只允许监听 127.0.0.1 / localhost（不对外网或局域网开放）")
    return _Server((h, int(port)), make_handler(store))
