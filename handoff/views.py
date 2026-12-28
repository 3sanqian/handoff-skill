"""输出渲染：状态文本、daily digest。"""
from __future__ import annotations

from .events import short_ts

STATUS_CN = {
    "open": "未开始",
    "active": "进行中",
    "expired": "租约过期",
    "done": "已完成",
    "released": "已放弃",
}


def fmt_remaining(sec) -> str:
    try:
        sec = int(sec)
    except Exception:
        sec = 0
    if sec <= 0:
        return "已过期"
    if sec < 60:
        return f"{sec}秒"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m}分{s:02d}秒"
    h, m = divmod(m, 60)
    return f"{h}小时{m:02d}分"


def render_status(state: dict) -> str:
    lines = []
    tasks = state.get("tasks", {})
    names = [n for n in sorted(tasks) if not tasks[n].get("deleted")]
    if not names:
        lines.append("（暂无任务）")
    for name in names:
        st = tasks[name]
        head = f"- {name}: {STATUS_CN.get(st['status'], st['status'])}"
        if st.get("archived"):
            head += "（已归档）"
        L = st.get("lease")
        if L and st["status"] in ("active", "expired"):
            head += (
                f" | 持有者 {L['actor']} (token {L['token']}, "
                f"租约剩 {fmt_remaining(st.get('expires_in', 0))})"
            )
        lines.append(head)
        r = st.get("result")
        if r:
            art = f" | 产物: {r['artifact']}" if r.get("artifact") else ""
            lines.append(f"    结论[{r['actor']}]: {r['text']}{art}")
    vetoes = state.get("vetoes", [])
    if vetoes:
        lines.append("禁区 / 否决:")
        for v in vetoes:
            lines.append(f"- [{v['actor']}] {v['text']}")
    actors = state.get("actors", {})
    if actors:
        lines.append(
            "活跃工具: " + ", ".join(f"{a}({short_ts(i['last_ts'])})" for a, i in sorted(actors.items()))
        )
    return "\n".join(lines)


def render_digest(state: dict) -> str:
    return (
        "# 任务状态（自动生成，别手改）\n\n"
        f"更新时间: {state.get('generated_at', '')}\n\n"
        f"{render_status(state)}\n"
    )
