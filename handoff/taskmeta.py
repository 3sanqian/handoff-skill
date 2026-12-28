# -*- coding: utf-8 -*-
"""任务元数据：放在工作目录里、跨工具/跨窗口共享的每个任务的信息。

存放位置：<工作目录>/.handoff/taskmeta/<安全任务名>.json
与本机界面偏好分开：gui_state.json（%APPDATA%）只留主题、上次目录这类本机偏好；
产物位置属于任务本身，记录在工作目录里——换窗口、换工具、把工作目录拷给别人都能读到。
内容：
- out_dir：手动指定的产物文件夹
- sessions：{工具名: 上次的会话 id}（仅当该工具配置 keep_session=true 时使用，下次执行续聊）
"""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

DIR_NAME = "taskmeta"


def _safe_name(task: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(task or "")).strip("._") or "task"
    return s[:60]


def meta_dir(store) -> Path:
    return Path(store.base) / DIR_NAME


def meta_path(store, task: str) -> Path:
    return meta_dir(store) / f"{_safe_name(task)}.json"


def load_meta(store, task: str) -> dict:
    try:
        data = json.loads(meta_path(store, task).read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    # 文件名是任务名转义后的（可能和别的任务撞名）：只认里面记着同一个任务名的
    if str(data.get("task") or "") != str(task):
        return {}
    return data


def save_meta(store, task: str, data: dict):
    """整份覆盖写（先写临时文件再 replace，避免半个文件）。空元数据就删掉文件。"""
    d = {k: v for k, v in dict(data or {}).items() if k != "task" and v is not None}
    p = meta_path(store, task)
    if not d:
        try:
            p.unlink()
        except OSError:
            pass
        return
    d["task"] = str(task)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def get_out_dir(store, task: str) -> str:
    """该任务手动指定的产物文件夹；没指定返回 ""。"""
    v = load_meta(store, task).get("out_dir")
    return v.strip() if isinstance(v, str) and v.strip() else ""


def set_out_dir(store, task: str, path: str | None):
    data = load_meta(store, task)
    if path and str(path).strip():
        data["out_dir"] = str(path).strip()
    else:
        data.pop("out_dir", None)
    save_meta(store, task, data)


def get_session(store, task: str, runner: str) -> str:
    """该任务上次留给某个工具的续聊会话 id（没有返回 ""）。"""
    ss = load_meta(store, task).get("sessions")
    if isinstance(ss, dict):
        v = ss.get(str(runner))
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def set_session(store, task: str, runner: str, session_id: str | None):
    data = load_meta(store, task)
    ss = data.get("sessions") if isinstance(data.get("sessions"), dict) else {}
    if session_id and str(session_id).strip():
        ss[str(runner)] = str(session_id).strip()
    else:
        ss.pop(str(runner), None)
    if ss:
        data["sessions"] = ss
    else:
        data.pop("sessions", None)
    save_meta(store, task, data)


def clear_sessions(store, task: str):
    data = load_meta(store, task)
    if data.pop("sessions", None) is not None:
        save_meta(store, task, data)


def update_meta(store, task: str, **fields):
    data = load_meta(store, task)
    for k, v in fields.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    save_meta(store, task, data)


def clear_meta(store, task: str):
    try:
        meta_path(store, task).unlink()
    except OSError:
        pass


def all_meta(store) -> dict:
    """{任务名: 元数据}（只读，用于搜索/展示）。"""
    out: dict = {}
    try:
        files = sorted(meta_dir(store).glob("*.json"))
    except OSError:
        return out
    for p in files:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("task"):
            out[str(data["task"])] = data
    return out
