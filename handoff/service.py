# -*- coding: utf-8 -*-
"""统一服务层：把核心操作封装成返回结构化 dict 的函数（不直接 print），
供 MCP 服务、本地 HTTP 接口、await/attach 等复用。返回里的 code 与 CLI 退出码一致：
0 成功 / 2 一般错误 / 3 任务被占 / 4 令牌无效或身份不允许。
"""
from __future__ import annotations

from .derive import fold
from .events import (
    HandoffError,
    Store,
    append_event,
    check_actor,
    load_all,
    load_cursor,
    parse_ts,
    save_cursor,
    token_max,
)
from .runners import ensure_out_dir
from .views import fmt_remaining

OK, ERR, CONFLICT, LEASE = 0, 2, 3, 4

META_ACTIONS = {
    "pin": "已置顶",
    "unpin": "已取消置顶",
    "archive": "已归档（收进“已归档”，右键可取消归档）",
    "unarchive": "已取消归档",
    "delete": "已删除（从列表隐藏；事件记录和产物文件仍保留）",
    "restore": "已恢复显示",
}


def _err(code, message, **extra):
    out = {"ok": False, "code": int(code), "message": str(message)}
    out.update(extra)
    return out


def _actor_or_err(actor):
    try:
        return check_actor(actor), None
    except HandoffError as ex:
        return None, _err(ERR, str(ex))


def status(store: Store) -> dict:
    """当前全部任务状态（已 purged 的任务不会出现）。"""
    return fold(load_all(store))


def task_state(store: Store, task: str):
    return fold(load_all(store))["tasks"].get(str(task))


def _lease_error(state: dict, task: str, actor: str, token: int, action: str):
    st = state["tasks"].get(task)
    if not st:
        return f"拒绝：任务 {task} 不存在（还没人 claim），不能 {action}"
    L = st.get("lease")
    if not L:
        return f"拒绝：任务 {task} 当前没有租约（状态: {st['status']}），不能 {action}"
    if int(L["token"]) != int(token):
        return (
            f"拒绝：token 不对。{task} 当前租约属于 {L['actor']}，token={L['token']}；"
            f"你给的是 {token}（旧令牌已失效）"
        )
    if L["actor"] != actor:
        return f"拒绝：{task} 的租约由 {L['actor']} 持有，不是 {actor}"
    return None


def claim(store: Store, task: str, actor: str, ttl: int = 900, text: str | None = None,
          out_dir: str | None = None) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    task = str(task or "").strip()
    if not task:
        return _err(ERR, "任务名不能为空")
    try:
        ttl = int(ttl if ttl is not None else 900)
    except (TypeError, ValueError):
        return _err(ERR, "ttl 需要是数字（秒）")
    if not 30 <= ttl <= 86400:
        return _err(ERR, "ttl 必须在 30 到 86400 秒之间")
    with store.lock():
        state = fold(load_all(store))
        st = state["tasks"].get(task)
        if st and st["status"] == "active" and st.get("lease") and st["lease"]["actor"] != actor:
            L = st["lease"]
            return _err(
                CONFLICT,
                f"拒绝：{task} 正由 {L['actor']} 持有（token {L['token']}，"
                f"租约剩 {fmt_remaining(st.get('expires_in', 0))}）。等它完成或租约过期再抢。",
                task=task, actor=actor,
            )
        tok = token_max(store, task) + 1
        ev = append_event(store, actor, "claim", task=task, token=tok, ttl=ttl, text=text)
    try:
        out_path = ensure_out_dir(store, task, out_dir)
    except OSError as ex:
        return {
            "ok": False, "code": ERR, "task": task, "actor": actor, "token": tok, "seq": ev["seq"],
            "message": f"已认领 {task}（token={tok}），但创建产物文件夹失败：{ex}",
        }
    return {
        "ok": True, "code": OK, "task": task, "actor": actor, "token": tok, "ttl": ttl,
        "seq": ev["seq"], "out_dir": str(out_path),
        "message": f"已认领 {task}：token={tok}，租约 {ttl} 秒，seq={ev['seq']}；产物目录 {out_path}",
    }


def heartbeat(store: Store, task: str, actor: str, token: int, ttl: int = 900) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    try:
        token = int(token)
    except (TypeError, ValueError):
        return _err(ERR, "token 需要是整数", task=task, actor=actor)
    with store.lock():
        state = fold(load_all(store))
        err = _lease_error(state, task, actor, token, "heartbeat")
        if err:
            return _err(LEASE, err, task=task, actor=actor)
        ev = append_event(store, actor, "heartbeat", task=task, token=token, ttl=ttl)
    return {
        "ok": True, "code": OK, "task": task, "actor": actor, "token": token, "seq": ev["seq"],
        "message": f"已续租 {task}，新租约 {ttl} 秒",
    }


def result(store: Store, task: str, actor: str, token: int, text: str, artifact: str | None = None) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    try:
        token = int(token)
    except (TypeError, ValueError):
        return _err(ERR, "token 需要是整数", task=task, actor=actor)
    if not str(text or "").strip():
        return _err(ERR, "结论 --text 不能为空", task=task, actor=actor)
    with store.lock():
        state = fold(load_all(store))
        err = _lease_error(state, task, actor, token, "result")
        if err:
            return _err(LEASE, err, task=task, actor=actor)
        ev = append_event(
            store, actor, "result", task=task, token=token, text=text, artifact=artifact
        )
    return {
        "ok": True, "code": OK, "task": task, "actor": actor, "token": token, "seq": ev["seq"],
        "message": f"已交结果 {task}：{text}",
    }


def release(store: Store, task: str, actor: str, token: int) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    try:
        token = int(token)
    except (TypeError, ValueError):
        return _err(ERR, "token 需要是整数", task=task, actor=actor)
    with store.lock():
        state = fold(load_all(store))
        err = _lease_error(state, task, actor, token, "release")
        if err:
            return _err(LEASE, err, task=task, actor=actor)
        ev = append_event(store, actor, "release", task=task, token=token)
    return {
        "ok": True, "code": OK, "task": task, "actor": actor, "seq": ev["seq"],
        "message": f"已释放 {task}",
    }


def note(store: Store, actor: str, text: str, task: str | None = None) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    with store.lock():
        ev = append_event(store, actor, "note", task=task, text=text)
    return {
        "ok": True, "code": OK, "actor": actor, "seq": ev["seq"],
        "message": f"已记 note（seq={ev['seq']}）",
    }


def veto(store: Store, actor: str, text: str) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    with store.lock():
        ev = append_event(store, actor, "veto", text=text)
    return {
        "ok": True, "code": OK, "actor": actor, "seq": ev["seq"],
        "message": f"已记 veto（seq={ev['seq']}）",
    }


def _participants(by: dict, task: str) -> list:
    acts = set()
    for a, evs in by.items():
        if any(e.get("task") == task for e in evs):
            acts.add(a)
    return sorted(acts)


def _organizer_guard(by: dict, task: str, actor: str, force: bool, what: str):
    if force:
        return None
    parts = _participants(by, task)
    if actor in parts:
        return None
    return (
        f"拒绝：{what} {task} 只能由参与过该任务的身份操作（{'、'.join(parts) or '无'}）；"
        f"当前身份是 {actor}。确实要操作请加 --force（GUI 的确认弹窗会自动带）"
    )


def meta(store: Store, task: str, action: str, actor: str, force: bool = False) -> dict:
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    action = str(action or "")
    if action not in META_ACTIONS:
        return _err(ERR, f"未知的整理动作：{action}")
    task = str(task or "").strip()
    with store.lock():
        by = load_all(store)
        state = fold(by)
        if task not in state["tasks"]:
            return _err(ERR, f"任务 {task} 不存在", task=task)
        err = _organizer_guard(by, task, actor, bool(force), "整理")
        if err:
            return _err(LEASE, err, task=task)
        ev = append_event(store, actor, "meta", task=task, action=action)
    return {
        "ok": True, "code": OK, "task": task, "actor": actor, "seq": ev["seq"],
        "message": f"{META_ACTIONS[action]}：{task}",
    }


def _event_sort_key(e):
    try:
        ts = parse_ts(str(e.get("ts", ""))).timestamp()
    except Exception:
        ts = 0.0
    try:
        seq = int(e.get("seq", 0) or 0)
    except Exception:
        seq = 0
    return (ts, str(e.get("actor", "")), seq)


def inbox(store: Store, actor: str, advance: bool = True) -> dict:
    """看别人（和自己）的新事件 + 当前状态；advance=True 时推进游标（与 CLI inbox 一致）。"""
    actor, bad = _actor_or_err(actor)
    if bad:
        return bad
    from .cli import format_event  # 延迟导入，保持与命令行输出格式一致

    cursors = load_cursor(store, actor)
    by = load_all(store)
    new = []
    for writer, evs in by.items():
        cur = cursors.get(writer, 0)
        for e in evs:
            if int(e.get("seq", 0)) > cur:
                new.append(e)
    new.sort(key=_event_sort_key)
    lines = [format_event(e) for e in new]
    state = fold(by)
    if advance:
        for writer, evs in by.items():
            if evs:
                cursors[writer] = max(cursors.get(writer, 0), max(int(e.get("seq", 0)) for e in evs))
        save_cursor(store, actor, cursors)
    return {
        "ok": True, "code": OK, "actor": actor,
        "new": new, "new_count": len(new), "events": lines,
        "text": "\n".join(lines) if lines else "（没有新事件）",
        "state": state,
    }


def purge(store: Store, task: str, actor: str, force: bool = False) -> dict:
    """彻底删除（标记删除）：直接复用 CLI 的实现，返回它的文字输出。"""
    import io
    from contextlib import redirect_stdout
    from types import SimpleNamespace

    from . import cli

    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.cmd_purge(store, SimpleNamespace(task=task, as_=actor, force=bool(force)))
    out = buf.getvalue().strip()
    return {"ok": code == OK, "code": int(code), "message": out, "task": task}
