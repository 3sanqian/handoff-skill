# -*- coding: utf-8 -*-
"""结构化摘要（决策 / 文件 / 待办）+ token 预算裁剪 + 任务搜索。

- estimate_tokens / trim_to_tokens：按近似 token 数裁剪长文本（中文 1 字≈1 token，其他约 4 字符 1 token），
  调度拼提示词、摘要投喂都先用它把内容压进预算，避免把整份历史塞给模型。
- summarize：从任务状态 + 任务元数据 + 共享上下文（thread）里提取结构化摘要。
- render_summary：把摘要渲染成可读文本（写进提示词 / 命令行 summary 输出）。
- search_tasks：按关键词搜索任务（任务名 / 结论 / 产物 / 备注 / 共享上下文），返回带摘要片段的命中列表。
"""
from __future__ import annotations

import re

from . import taskmeta
from .events import load_all
from .derive import fold
from .views import STATUS_CN, fmt_remaining

DEFAULT_TOKEN_BUDGET = 8000

_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")
_FILE_RE = re.compile(
    r"(?:[A-Za-z]:[\\/])?(?:[\w\u4e00-\u9fff.\-\\/]+)"
    r"\.(?:md|txt|docx?|xlsx?|pptx?|pdf|csv|tsv|json|jsonl|py|js|ts|tsx|html?|png|jpe?g|gif|zip|rar|7z|mp4|mp3|wav)\b",
    re.I,
)
_TODO_RE = re.compile(r"^\s*(?:[-*]|\d+[.、)])\s*(?:待办|TODO|下一步|接下来|还需|待处理)[:：]?\s*(.+)$", re.I)
_DECISION_RE = re.compile(r"(?:决定|决策|采用|选定|敲定)[:：]\s*(.+)")


def estimate_tokens(text) -> int:
    """近似 token 数：中日韩字符按 1 token，其余字符按 4 字符 1 token 向上取整。"""
    s = str(text or "")
    if not s:
        return 0
    cjk = len(_CJK_RE.findall(s))
    other = len(s) - cjk
    return cjk + (other + 3) // 4


def trim_to_tokens(text, max_tokens: int, marker: str = "\n…（内容过长，已按 token 预算截断）") -> str:
    """把文本裁到不超过 max_tokens（近似）；尽量在换行处截断并加上提示。"""
    s = str(text or "")
    try:
        max_tokens = int(max_tokens)
    except (TypeError, ValueError):
        return s
    if max_tokens <= 0:
        return ""
    if estimate_tokens(s) <= max_tokens:
        return s
    marker_tok = estimate_tokens(marker)
    if marker_tok >= max_tokens:
        return s[:max_tokens]
    budget = max_tokens - marker_tok
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(s[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    cut = s[:lo]
    nl = cut.rfind("\n")
    if nl > 0 and nl >= int(lo * 0.6):
        cut = cut[:nl]
    return cut.rstrip() + marker


def _short(text, n: int = 300) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def summarize(state: dict, store=None, task: str | None = None) -> dict:
    """从状态（可选带上工作目录 store 读任务元数据/共享上下文）生成结构化摘要 dict：
    {"decisions": [{task, kind, actor, text, ts}], "files": [{task, path, source}], "todos": [{task, text, source}]}
    """
    decisions: list = []
    files: list = []
    todos: list = []
    seen_dec: set = set()
    seen_file: set = set()
    seen_todo: set = set()

    def add_dec(task_name, kind, actor, text, ts=""):
        t = _short(text, 400)
        if not t:
            return
        key = (task_name, kind, t)
        if key in seen_dec:
            return
        seen_dec.add(key)
        decisions.append({"task": task_name, "kind": kind, "actor": actor, "text": t, "ts": ts})

    def add_file(task_name, path, source):
        p = str(path or "").strip()
        if not p:
            return
        key = (task_name, p)
        if key in seen_file:
            return
        seen_file.add(key)
        files.append({"task": task_name, "path": p, "source": source})

    def add_todo(task_name, text, source):
        t = _short(text, 300)
        if not t:
            return
        key = (task_name, t)
        if key in seen_todo:
            return
        seen_todo.add(key)
        todos.append({"task": task_name, "text": t, "source": source})

    tasks = state.get("tasks") or {}
    names = [task] if task else sorted(tasks)
    by_task_events: dict = {}
    if store is not None:
        try:
            for evs in load_all(store).values():
                for e in evs:
                    tname = e.get("task")
                    if tname:
                        by_task_events.setdefault(str(tname), []).append(e)
        except Exception:
            by_task_events = {}

    for name in names:
        st = tasks.get(name)
        if not st or st.get("deleted"):
            continue
        if st.get("result"):
            r = st["result"]
            add_dec(name, "结果", r.get("actor"), r.get("text"), r.get("ts") or "")
            if r.get("artifact"):
                add_file(name, r["artifact"], "result.artifact")
        status = st.get("status")
        if status in ("open", "released", "expired"):
            cn = STATUS_CN.get(status, status)
            add_todo(name, f"等待接棒（{cn}）", "状态")
        elif status == "active" and st.get("lease"):
            L = st["lease"]
            add_todo(name, f"{L.get('actor')} 进行中（租约剩 {fmt_remaining(st.get('expires_in', 0))}）", "租约")

        if store is not None:
            try:
                out_dir = taskmeta.get_out_dir(store, name)
            except Exception:
                out_dir = ""
            if out_dir:
                add_file(name, out_dir, "任务元数据")
            for e in by_task_events.get(name, []):
                typ = e.get("type")
                text = str(e.get("text") or "")
                if typ == "result" and text.strip():
                    # 历史结果也要留：同一任务被重新认领后当前 result 会清空，但之前交过的结论仍是决策记录
                    add_dec(name, "结果", e.get("actor"), text)
                    if e.get("artifact"):
                        add_file(name, e.get("artifact"), "result.artifact")
                if typ == "note" and text.strip() and not text.startswith("（调度）"):
                    m = _DECISION_RE.search(text)
                    if m:
                        add_dec(name, "备注", e.get("actor"), m.group(1))
                    for line in text.splitlines():
                        mt = _TODO_RE.match(line)
                        if mt:
                            add_todo(name, mt.group(1), "备注")
                    add_file_by_regex(files, seen_file, name, text, "备注")
            try:
                from .runners import read_thread

                turns = read_thread(store, name)
            except Exception:
                turns = []
            for t in turns:
                n = t.get("n", "?")
                tool = t.get("tool") or ""
                if t.get("ok", True):
                    concl = str(t.get("conclusion") or "").strip()
                    if concl and concl != "（无结论）":
                        add_dec(name, f"第 {n} 轮结论", tool, concl, t.get("ts") or "")
                else:
                    add_todo(name, f"第 {n} 轮失败（{_short(t.get('error') or '未知错误', 120)}），需重试或换工具", "thread")
                chunks = [str(t.get("instruction") or ""), str(t.get("reply") or ""), str(t.get("error") or "")]
                for chunk in chunks:
                    for line in chunk.splitlines():
                        mt = _TODO_RE.match(line)
                        if mt:
                            add_todo(name, mt.group(1), "thread")
                        md = _DECISION_RE.search(line)
                        if md:
                            add_dec(name, "thread", tool, md.group(1))
                    add_file_by_regex(files, seen_file, name, chunk, "thread")

    for v in state.get("vetoes") or []:
        add_dec(None, "禁区/否决", v.get("actor"), v.get("text"), v.get("ts") or "")
    return {"decisions": decisions, "files": files, "todos": todos}


def add_file_by_regex(files: list, seen_file: set, task_name, text, source):
    """把文本里出现的文件路径片段登记进 files（去重）。"""
    for fm in _FILE_RE.finditer(str(text or "")):
        p = fm.group(0).strip(".,;:，。；：")
        key = (task_name, p)
        if not p or key in seen_file:
            continue
        seen_file.add(key)
        files.append({"task": task_name, "path": p, "source": source})


def render_summary(summary: dict, title: str = "结构化摘要（决策 / 文件 / 待办）") -> str:
    """把 summarize() 的结果渲染成可读文本。"""
    s = summary if isinstance(summary, dict) else {}
    lines = [f"## {title}"]
    lines.append("### 决策")
    decs = s.get("decisions") or []
    if not decs:
        lines.append("- （无）")
    for d in decs:
        who = f"{d.get('task') or '全局'}·{d.get('kind') or '决策'}"
        if d.get("actor"):
            who += f"·{d.get('actor')}"
        lines.append(f"- [{who}] {d.get('text')}")
    lines.append("### 文件")
    fs = s.get("files") or []
    if not fs:
        lines.append("- （无）")
    for f in fs:
        lines.append(f"- [{f.get('task') or '全局'}] {f.get('path')}（{f.get('source')}）")
    lines.append("### 待办")
    ts = s.get("todos") or []
    if not ts:
        lines.append("- （无）")
    for t in ts:
        lines.append(f"- [{t.get('task') or '全局'}] {t.get('text')}（{t.get('source')}）")
    return "\n".join(lines)


def search_tasks(store, query: str, include_deleted: bool = False, limit: int = 50) -> list:
    """按关键词搜索任务（多个词用空格分开，需全部命中）。返回 [{task, score, status, snippet, matched}]。"""
    terms = [t for t in str(query or "").lower().split() if t]
    if not terms:
        return []
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 50
    by = load_all(store)
    state = fold(by)
    notes_by_task: dict = {}
    for evs in by.values():
        for e in evs:
            if e.get("type") == "note" and e.get("task"):
                tname = str(e["task"])
                notes_by_task.setdefault(tname, []).append(str(e.get("text") or ""))
    hits = []
    for name, st in (state.get("tasks") or {}).items():
        if st.get("deleted") and not include_deleted:
            continue
        fields: list = [("任务名", 5, name)]
        if st.get("result"):
            fields.append(("结论", 4, str(st["result"].get("text") or "")))
            if st["result"].get("artifact"):
                fields.append(("产物", 4, str(st["result"].get("artifact"))))
        if st.get("lease"):
            fields.append(("持有者", 1, str(st["lease"].get("actor") or "")))
        try:
            out_dir = taskmeta.get_out_dir(store, name)
        except Exception:
            out_dir = ""
        if out_dir:
            fields.append(("产物文件夹", 2, out_dir))
        for note in notes_by_task.get(name, []):
            fields.append(("备注", 2, note))
        try:
            from .runners import read_thread

            for t in read_thread(store, name):
                fields.append((f"第{t.get('n', '?')}轮", 1, " ".join(
                    str(x or "") for x in (t.get("instruction"), t.get("conclusion"), t.get("reply"), t.get("error"))
                )))
        except Exception:
            pass
        blob = "\n".join(txt for _f, _w, txt in fields).lower()
        if not all(term in blob for term in terms):
            continue
        score = 0
        matched = []
        snippet = ""
        for fname, weight, txt in fields:
            low = txt.lower()
            cnt = sum(low.count(term) for term in terms)
            if cnt:
                score += weight * cnt
                if fname not in matched:
                    matched.append(fname)
                if not snippet:
                    pos = min(low.find(term) for term in terms if term in low)
                    start = max(0, pos - 30)
                    raw = " ".join(txt.split())
                    snippet = raw[max(0, start - 10): start + 70]
        hits.append({
            "task": name, "score": score, "status": st.get("status"),
            "archived": bool(st.get("archived")), "deleted": bool(st.get("deleted")),
            "snippet": snippet, "matched": matched,
        })
    hits.sort(key=lambda h: (-h["score"], h["task"]))
    return hits[:limit]
