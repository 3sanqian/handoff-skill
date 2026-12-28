"""状态推导：纯函数，事件流进、状态出。AI 不算状态，都走这里。"""
from __future__ import annotations

from datetime import timedelta

from .events import now_dt, now_iso, parse_ts

LEASE_TYPES = ("claim", "heartbeat", "result", "release")


def fold(by_actor: dict, now=None) -> dict:
    now = now or now_dt()
    allev = []
    for evs in by_actor.values():
        for e in evs:
            if isinstance(e, dict) and e.get("ts") and e.get("type"):
                allev.append(e)

    def sort_key(e):
        try:
            t = parse_ts(e["ts"]).timestamp()
        except Exception:
            t = 0.0
        try:
            s = int(e.get("seq", 0) or 0)
        except Exception:
            s = 0
        return (t, str(e.get("actor", "")), s)

    allev.sort(key=sort_key)

    tasks: dict = {}
    vetoes: list = []
    actors: dict = {}

    for e in allev:
        a = str(e.get("actor", ""))
        ts = str(e["ts"])
        typ = e.get("type")
        task = e.get("task")

        info = actors.setdefault(a, {"last_ts": ts, "last_seq": 0})
        info["last_seq"] = max(info["last_seq"], int(e.get("seq", 0) or 0))
        info["last_ts"] = ts  # 已按时间排序，最后写的即最新

        if typ == "veto":
            vetoes.append({"actor": a, "text": str(e.get("text", "")), "ts": ts})
            continue
        if typ == "checkpoint" or not task:
            continue

        st = tasks.setdefault(
            task,
            {
                "token_max": 0,
                "lease": None,
                "result": None,
                "status": "open",
                "updated": ts,
                "pinned": False,
                "archived": False,
                "deleted": False,
                "purged": False,
            },
        )
        st["updated"] = ts

        if typ == "purge":
            # 标记删除：事件行保留，但任务从状态里消失；之后同名再 claim 会重新建立
            st["purged"] = True
            st["lease"] = None
            st["result"] = None
            st["status"] = "purged"
            st["deleted"] = True
            st["archived"] = False
            st["pinned"] = False
            continue

        if typ == "meta":
            # 只影响任务列表的展示方式，不动任务生命周期
            act = str(e.get("action") or "")
            if act == "pin":
                st["pinned"] = True
            elif act == "unpin":
                st["pinned"] = False
            elif act == "archive":
                st["archived"] = True
            elif act == "unarchive":
                st["archived"] = False
            elif act == "delete":
                st["deleted"] = True
            elif act == "restore":
                st["deleted"] = False
            continue

        if typ == "claim":
            try:
                tok = int(e.get("token", 0))
            except Exception:
                tok = 0
            ttl = int(e.get("ttl", 900) or 900)
            try:
                exp = (parse_ts(ts) + timedelta(seconds=ttl)).isoformat(timespec="seconds")
            except Exception:
                exp = ts
            st["token_max"] = max(st["token_max"], tok)
            st["lease"] = {"actor": a, "token": tok, "ttl": ttl, "expires_at": exp}
            st["result"] = None
            st["status"] = "active"
            # 被隐藏/归档的任务重新认领后自动回到列表
            st["deleted"] = False
            st["archived"] = False
            st["purged"] = False
        elif typ in LEASE_TYPES:
            L = st.get("lease")
            tok = e.get("token")
            # 旧令牌或非持有者：忽略（这正是防“两个工具同时接手后互相覆盖”的闸门）
            if not L or tok != L["token"] or a != L["actor"]:
                continue
            if typ == "heartbeat":
                ttl = int(e.get("ttl", L.get("ttl", 900)) or 900)
                L["ttl"] = ttl
                L["expires_at"] = (parse_ts(ts) + timedelta(seconds=ttl)).isoformat(timespec="seconds")
            elif typ == "result":
                st["result"] = {
                    "actor": a,
                    "text": str(e.get("text", "")),
                    "artifact": e.get("artifact"),
                    "ts": ts,
                }
                st["status"] = "done"
                st["lease"] = None
            elif typ == "release":
                st["status"] = "released" if st.get("result") is None else "done"
                st["lease"] = None

    # 标记删除的任务不出现在状态里（事件行仍在日志里，token 计数不回退）
    tasks = {name: st for name, st in tasks.items() if not st.get("purged")}

    for name, st in tasks.items():
        L = st.get("lease")
        if st["status"] == "active" and L:
            try:
                rem = (parse_ts(L["expires_at"]) - now).total_seconds()
            except Exception:
                rem = 0
            st["expires_in"] = max(0, int(rem))
            if rem <= 0:
                st["status"] = "expired"
        else:
            st["expires_in"] = 0

    return {
        "generated_at": now_iso(now),
        "tasks": tasks,
        "vetoes": vetoes,
        "actors": actors,
    }
