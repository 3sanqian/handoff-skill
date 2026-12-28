# -*- coding: utf-8 -*-
"""等待/唤醒（轮询认领模式）：让别的工具不必一直问，而是等“有活可接”或“有新事件”再动。

纯文件轮询，不需要守护进程：
  - 不给 task：等别人的新事件（按游标判断）；consume=True 时顺便推进游标（等同已读 inbox）
  - 给 task：等该任务变成 actor 可认领（任务不存在/open/released/expired，或本来就是 actor 自己的有效租约）；
    加 claim=True 时等到就直接认领并返回 token
  - timeout<=0：只检查一次立刻返回（适合外层自己定时轮询）
"""
from __future__ import annotations

import time

from . import service
from .derive import fold
from .events import HandoffError, Store, check_actor, load_all

CLAIMABLE_STATUSES = ("open", "released", "expired")


def is_claimable(st, actor: str) -> bool:
    """该任务现在能不能被 actor 认领（不存在 = 没人做过，也算可认领）。"""
    if not st:
        return True
    status = st.get("status")
    if status in CLAIMABLE_STATUSES:
        return True
    lease = st.get("lease") or {}
    # 自己正持有租约：不用抢，直接沿用（claim 会换发新 token）
    return bool(status == "active" and lease.get("actor") == actor)


def await_events_or_task(store: Store, actor: str, *, task: str | None = None, timeout: float = 300.0,
                         interval: float = 1.0, claim: bool = False, ttl: int = 900,
                         text: str | None = None, out_dir: str | None = None,
                         consume: bool = True) -> dict:
    """阻塞等待（最多 timeout 秒，每 interval 秒查一次）。返回 dict：
    {ok, code, woken, reason, message, ...}
    reason: "events"（有新事件）/ "claimable"（任务可认领）/ "claimed"（已自动认领）/ "timeout"
    """
    try:
        actor = check_actor(actor)
    except HandoffError as ex:
        return {"ok": False, "code": service.ERR, "woken": False, "reason": "error", "message": str(ex)}
    timeout_f = max(0.0, float(timeout if timeout is not None else 300.0))
    interval_f = max(0.05, float(interval or 1.0))
    deadline = time.monotonic() + timeout_f
    task = str(task or "").strip() or None
    while True:
        if task:
            state = fold(load_all(store))
            st = state["tasks"].get(task)
            if is_claimable(st, actor):
                if claim:
                    res = service.claim(store, task, actor, ttl=ttl, text=text, out_dir=out_dir)
                    res["woken"] = bool(res.get("ok"))
                    res["reason"] = "claimed" if res.get("ok") else "claim_failed"
                    if res.get("ok"):
                        res["state"] = fold(load_all(store))
                    else:
                        res["state"] = state
                    return res
                status = (st or {}).get("status", "open")
                return {
                    "ok": True, "code": service.OK, "woken": True, "reason": "claimable",
                    "task": task, "status": status, "state": state,
                    "message": f"任务 {task} 现在可以被 {actor} 认领（状态: {status}）",
                }
        else:
            res = service.inbox(store, actor, advance=consume)
            if not res.get("ok"):
                return {"ok": False, "code": res.get("code", service.ERR), "woken": False,
                        "reason": "error", "message": res.get("message", "")}
            if res["new"]:
                return {
                    "ok": True, "code": service.OK, "woken": True, "reason": "events",
                    "events": res["events"], "new_count": res["new_count"], "text": res["text"],
                    "state": res["state"],
                    "message": f"有 {res['new_count']} 条新事件",
                }
        now = time.monotonic()
        if timeout_f <= 0 or now >= deadline:
            state = fold(load_all(store))
            if task:
                msg = f"等待超时（{timeout_f:g} 秒）：任务 {task} 暂时还不能被 {actor} 认领"
            else:
                msg = f"等待超时（{timeout_f:g} 秒）：没有新事件"
            return {
                "ok": True, "code": service.OK, "woken": False, "reason": "timeout",
                "task": task, "state": state, "message": msg,
            }
        time.sleep(min(interval_f, max(0.01, deadline - now)))
