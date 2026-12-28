# -*- coding: utf-8 -*-
"""MCP（Model Context Protocol）stdio 服务：让支持 MCP 的 AI 工具直接调用 handoff。

用法：`handoff --dir <工作目录> mcp --as <身份>`（默认身份 mcp）
传输：stdio 上的按行 JSON-RPC 2.0（每行一条消息，与 MCP stdio 约定一致）。
支持：initialize / notifications/initialized / ping / tools/list / tools/call
工具：handoff_status、handoff_inbox、handoff_task、handoff_claim、handoff_heartbeat、
      handoff_result、handoff_release、handoff_note、handoff_veto、handoff_await
"""
from __future__ import annotations

import json
import sys

from . import __version__, service, waiter
from .adapters import cmd_prefix
from .derive import fold
from .events import Store, load_all

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "handoff"

_ACTOR_PROP = {"type": "string", "description": "身份名（默认用服务启动时的 --as）"}


def _schema(props: dict | None = None, required: list | None = None) -> dict:
    s = {"type": "object", "properties": props or {}, "additionalProperties": False}
    if required:
        s["required"] = list(required)
    return s


def tool_defs() -> list[dict]:
    return [
        {
            "name": "handoff_status",
            "description": "看工作目录里所有任务的状态（持有者、租约剩余、结论、产物、归档/隐藏）。",
            "inputSchema": _schema(),
        },
        {
            "name": "handoff_task",
            "description": "看某一个任务的详情：状态、租约、结论、产物、共享上下文文件位置。",
            "inputSchema": _schema({"task": {"type": "string", "description": "任务名"}}, ["task"]),
        },
        {
            "name": "handoff_inbox",
            "description": "看别人（和自己）的新事件 + 当前状态，并推进自己的游标（下次不再重复给）。",
            "inputSchema": _schema({"actor": _ACTOR_PROP, "advance": {"type": "boolean", "default": True}}),
        },
        {
            "name": "handoff_claim",
            "description": "认领任务拿租约令牌（同一任务同一时刻只能一个持有者）。成功返回 token，后续都带 token。",
            "inputSchema": _schema({
                "task": {"type": "string", "description": "任务名"},
                "actor": _ACTOR_PROP,
                "ttl": {"type": "integer", "default": 900, "description": "租约秒数（30~86400）"},
                "text": {"type": "string", "description": "这一步要做什么（可选）"},
                "out_dir": {"type": "string", "description": "自定义产物文件夹（可选，会记进任务元数据）"},
            }, ["task"]),
        },
        {
            "name": "handoff_heartbeat",
            "description": "续租（需要任务名 + token）。",
            "inputSchema": _schema({
                "task": {"type": "string"}, "token": {"type": "integer"},
                "actor": _ACTOR_PROP, "ttl": {"type": "integer", "default": 900},
            }, ["task", "token"]),
        },
        {
            "name": "handoff_result",
            "description": "交结果（需要任务名 + token；text 是一句话结论，artifact 可写产物路径）。",
            "inputSchema": _schema({
                "task": {"type": "string"}, "token": {"type": "integer"},
                "text": {"type": "string"}, "artifact": {"type": "string", "description": "产物路径（可选）"},
                "actor": _ACTOR_PROP,
            }, ["task", "token", "text"]),
        },
        {
            "name": "handoff_release",
            "description": "放弃任务释放租约（需要任务名 + token），之后别的工具可接手。",
            "inputSchema": _schema({
                "task": {"type": "string"}, "token": {"type": "integer"}, "actor": _ACTOR_PROP,
            }, ["task", "token"]),
        },
        {
            "name": "handoff_note",
            "description": "追加备注（可关联任务）。",
            "inputSchema": _schema({
                "text": {"type": "string"}, "task": {"type": "string"}, "actor": _ACTOR_PROP,
            }, ["text"]),
        },
        {
            "name": "handoff_veto",
            "description": "登记禁区 / 已否决方向。",
            "inputSchema": _schema({"text": {"type": "string"}, "actor": _ACTOR_PROP}, ["text"]),
        },
        {
            "name": "handoff_search",
            "description": "搜索任务：按任务名 / 结论 / 产物 / 备注 / 共享上下文关键词搜索（多个词用空格分开，需全部命中）。",
            "inputSchema": _schema({
                "query": {"type": "string", "description": "关键词"},
                "include_deleted": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 50},
            }, ["query"]),
        },
        {
            "name": "handoff_await",
            "description": "等待并唤醒：不给 task 等别人新事件；给 task 等它变成可认领（claim=true 时等到就自动认领并返回 token）。",
            "inputSchema": _schema({
                "task": {"type": "string", "description": "要等的任务（可选）"},
                "timeout": {"type": "number", "default": 30, "description": "最多等多少秒（0 = 只查一次立刻返回）"},
                "interval": {"type": "number", "default": 1},
                "claim": {"type": "boolean", "default": False},
                "ttl": {"type": "integer", "default": 900},
                "text": {"type": "string"},
                "actor": _ACTOR_PROP,
            }),
        },
    ]


def _tool_usage(actor_default: str) -> str:
    c = cmd_prefix()
    return (
        f"身份：{actor_default}；命令行等价用法：\n"
        f"  {c} inbox --as {actor_default}\n"
        f"  {c} claim <task> --as {actor_default} --text \"…\"\n"
        f"  {c} result <task> --as <actor> --token <T> --text \"结论\"\n"
    )


def _render_task(store: Store, task: str) -> str:
    from .adapters import thread_path
    from .views import STATUS_CN

    state = fold(load_all(store))
    st = state["tasks"].get(task)
    if not st:
        return f"任务 {task} 不存在（还没人认领过，可直接 claim 创建）"
    out = [f"任务 {task}：{STATUS_CN.get(st['status'], st['status'])}"]
    if st.get("archived"):
        out.append("（已归档）")
    L = st.get("lease")
    if L:
        out.append(f"持有者 {L['actor']} token={L['token']} ttl={L.get('ttl')} 剩 {st.get('expires_in', 0)} 秒")
    r = st.get("result")
    if r:
        out.append(f"结论[{r.get('actor')}]：{r.get('text')}")
        if r.get("artifact"):
            out.append(f"产物：{r.get('artifact')}")
    try:
        tp = thread_path(store, task)
        out.append(f"共享上下文：{tp}{'（已存在）' if tp.is_file() else '（还没有执行记录）'}")
    except Exception:
        pass
    return "\n".join(out)


def _call_tool(name: str, args: dict, store: Store, default_actor: str) -> dict:
    """执行一个工具，返回 {"ok": bool, "text": str}。"""
    args = args if isinstance(args, dict) else {}
    actor = str(args.get("actor") or default_actor)

    if name == "handoff_status":
        from .views import render_status

        state = service.status(store)
        return {"ok": True, "text": render_status(state)}
    if name == "handoff_task":
        task = str(args.get("task") or "").strip()
        if not task:
            return {"ok": False, "text": "缺少 task"}
        return {"ok": True, "text": _render_task(store, task)}
    if name == "handoff_inbox":
        res = service.inbox(store, actor, advance=bool(args.get("advance", True)))
        if not res.get("ok"):
            return {"ok": False, "text": res.get("message", "")}
        from .views import render_status

        head = f"新增 {res['new_count']} 条" if res["new_count"] else "没有新事件"
        return {"ok": True, "text": f"{head}\n{res['text']}\n\n## 当前状态\n{render_status(res['state'])}"}
    if name == "handoff_claim":
        res = service.claim(store, args.get("task", ""), actor, ttl=args.get("ttl", 900),
                            text=args.get("text"), out_dir=args.get("out_dir"))
        return {"ok": bool(res.get("ok")), "text": res.get("message", ""), "result": res}
    if name == "handoff_heartbeat":
        if "token" not in args:
            return {"ok": False, "text": "缺少 token"}
        res = service.heartbeat(store, args.get("task", ""), actor, args.get("token"), ttl=args.get("ttl", 900))
        return {"ok": bool(res.get("ok")), "text": res.get("message", ""), "result": res}
    if name == "handoff_result":
        if "token" not in args:
            return {"ok": False, "text": "缺少 token"}
        res = service.result(store, args.get("task", ""), actor, args.get("token"),
                             args.get("text", ""), artifact=args.get("artifact"))
        return {"ok": bool(res.get("ok")), "text": res.get("message", ""), "result": res}
    if name == "handoff_release":
        if "token" not in args:
            return {"ok": False, "text": "缺少 token"}
        res = service.release(store, args.get("task", ""), actor, args.get("token"))
        return {"ok": bool(res.get("ok")), "text": res.get("message", ""), "result": res}
    if name == "handoff_note":
        res = service.note(store, actor, args.get("text", ""), task=args.get("task"))
        return {"ok": bool(res.get("ok")), "text": res.get("message", ""), "result": res}
    if name == "handoff_veto":
        res = service.veto(store, actor, args.get("text", ""))
        return {"ok": bool(res.get("ok")), "text": res.get("message", ""), "result": res}
    if name == "handoff_search":
        qtext = str(args.get("query") or "").strip()
        if not qtext:
            return {"ok": False, "text": "缺少 query"}
        from .summarize import search_tasks

        hits = search_tasks(
            store, qtext, include_deleted=bool(args.get("include_deleted", False)),
            limit=args.get("limit", 50) or 50,
        )
        if not hits:
            return {"ok": True, "text": f"没找到包含「{qtext}」的任务"}
        lines = [f"找到 {len(hits)} 个任务（关键词：{qtext}）："]
        for h in hits:
            lines.append(
                f"- {h['task']} [{h.get('status')}] 命中 {'/'.join(h.get('matched') or [])}：{h.get('snippet', '')}"
            )
        return {"ok": True, "text": "\n".join(lines)}
    if name == "handoff_await":
        res = waiter.await_events_or_task(
            store, actor, task=args.get("task"), timeout=args.get("timeout", 30),
            interval=args.get("interval", 1.0), claim=bool(args.get("claim", False)),
            ttl=args.get("ttl", 900), text=args.get("text"),
        )
        if res.get("reason") == "events":
            text = f"唤醒：{res['message']}\n{res.get('text', '')}"
        elif res.get("reason") in ("claim_failed", "error"):
            text = str(res.get("message", "失败"))
        elif res.get("woken"):
            text = str(res.get("message", ""))
            if res.get("token"):
                text += f"\ntoken={res['token']}（30~86400 秒有效，后续命令带上它）"
            st = res.get("state") or {}
            if res.get("task") and isinstance(st, dict) and st.get("tasks", {}).get(res["task"]):
                text += "\n" + _render_task(store, res["task"])
        else:
            text = str(res.get("message", "等待超时"))
        ok = bool(res.get("ok")) and res.get("reason") != "claim_failed" and res.get("reason") != "error"
        return {"ok": ok, "text": text, "result": res}
    return {"ok": False, "text": f"未知工具：{name}"}


def handle_message(msg, store: Store, default_actor: str = "mcp"):
    """处理一条 JSON-RPC 消息；通知（无 id）返回 None，否则返回响应 dict。"""
    if not isinstance(msg, dict):
        return None
    mid = msg.get("id")
    method = str(msg.get("method") or "")
    if method.startswith("notifications/") or (mid is None and method):
        return None
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    if method == "initialize":
        result = {
            "protocolVersion": str(params.get("protocolVersion") or PROTOCOL_VERSION),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": "多 AI 工具共享任务状态：先 handoff_inbox 看新事件，再 handoff_claim 拿 token，"
                            "完成后 handoff_result 交结果。工具身份（actor）默认是启动参数 --as。",
        }
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": tool_defs()}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            out = _call_tool(name, arguments, store, default_actor)
            content = [{"type": "text", "text": str(out.get("text") or "")}]
            result = {"content": content, "isError": not bool(out.get("ok"))}
        except Exception as ex:  # 工具内部异常不弄崩服务，作为工具错误返回
            result = {"content": [{"type": "text", "text": f"工具 {name} 执行出错：{type(ex).__name__}: {ex}"}],
                      "isError": True}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if mid is None:
        return None
    return {
        "jsonrpc": "2.0", "id": mid,
        "error": {"code": -32601, "message": f"未知方法：{method}"},
    }


def run(store: Store, actor: str = "mcp", stdin=None, stdout=None) -> int:
    """stdio 主循环：逐行读 JSON-RPC 请求、写响应；EOF 退出返回 0。"""
    from .events import HandoffError, check_actor

    try:
        actor = check_actor(actor)
    except HandoffError as ex:
        err = sys.stderr
        try:
            err.write(f"handoff mcp: {ex}\n")
        except Exception:
            pass
        return 2
    fin = stdin if stdin is not None else sys.stdin
    fout = stdout if stdout is not None else sys.stdout
    for raw in fin:
        line = (raw or "").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        try:
            resp = handle_message(msg, store, actor)
        except Exception as ex:  # 不让单条坏请求弄崩服务
            mid = msg.get("id") if isinstance(msg, dict) else None
            resp = ({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"内部错误：{ex}"}}
                    if mid is not None else None)
        if resp is not None:
            try:
                fout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                fout.flush()
            except Exception:
                break
    return 0
