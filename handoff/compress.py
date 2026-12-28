"""自动压缩：把自己的事件文件折叠成 checkpoint + 少量保留事件，原文进 archive。"""
from __future__ import annotations

import os
from pathlib import Path

from .derive import fold
from .events import (
    Store,
    load_all,
    now_dt,
    now_iso,
    scan_jsonl,
    write_jsonl_atomic,
)
from .views import render_status

MAX_BYTES = 200_000
MAX_LINES = 400
KEEP_TYPES = ("claim", "heartbeat", "result", "release")


def over_threshold(path: Path, max_bytes: int = MAX_BYTES, max_lines: int = MAX_LINES) -> bool:
    try:
        size = Path(path).stat().st_size
        with open(path, "r", encoding="utf-8") as f:
            n = sum(1 for _ in f)
    except FileNotFoundError:
        return False
    return size > max_bytes or n > max_lines


def compress_actor(
    store: Store,
    actor: str,
    max_bytes: int = MAX_BYTES,
    max_lines: int = MAX_LINES,
    force: bool = False,
):
    """把自己文件折叠压缩。返回信息 dict；没到阈值且未 force 返回 None。"""
    path = store.event_file(actor)
    with store.lock():
        events, bad = scan_jsonl(path)
        if not events:
            return None
        if not force and not over_threshold(path, max_bytes, max_lines):
            return None

        max_seq = max(int(e["seq"]) for e in events)

        # 保留：所有 veto、整理类 meta（置顶/归档/删除/恢复）和 purge 标记——这些是状态，不能随原文进归档丢掉
        keep = []
        last_by = {}
        for e in events:
            typ = e.get("type")
            task = e.get("task")
            if typ in ("veto", "meta", "purge"):
                keep.append(e)
            elif typ == "checkpoint":
                continue
            elif task and typ in KEEP_TYPES:
                last_by[(task, typ)] = e
        keep.extend(last_by.values())
        keep.sort(key=lambda e: int(e["seq"]))

        state = fold(load_all(store), now=now_dt())
        summary = render_status(state)
        if len(summary) > 1500:
            summary = summary[:1500] + "\n…(截断，详见 archive)"

        # 归档原文（append，不删）
        store.archive.mkdir(parents=True, exist_ok=True)
        text = path.read_text(encoding="utf-8")
        if text and not text.endswith("\n"):
            text += "\n"
        with open(store.archive_file(actor), "a", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())

        cp = {
            "v": 1,
            "seq": max_seq + 1,
            "ts": now_iso(),
            "actor": actor,
            "type": "checkpoint",
            "covers": {"actor": actor, "upto": max_seq},
            "summary": summary,
            "archived": f"archive/{actor}.jsonl",
        }
        write_jsonl_atomic(path, keep + [cp])
        return {"archived_events": len(events), "kept": len(keep), "seq": cp["seq"]}


def auto_compress(store: Store, actor: str, **kw):
    try:
        return compress_actor(store, actor, **kw)
    except Exception:
        return None
