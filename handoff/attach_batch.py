# -*- coding: utf-8 -*-
"""附件处理队列：把“保存原件 + 提取文字 + 生成附件块”放到后台线程里做，GUI 主线程轮询进度。

每个文件一步：
  save_attachment（原样复制到 <任务文件夹>/attachments/，可取消、可直接复用）
  → extract_document_text（带取消回调，压缩包/PDF 有上限）
  → 按总字数预算生成【附件：...】块（已有内容 + 新块不超过 max_total；GUI 只显示附件卡片，
    不把正文倒进输入框，发送任务时才拼进提示词）
单文件异常隔离：每个文件单独 try/except，一个失败不影响其它文件。
取消：cancel() 后当前复制/解析尽快中止（复制删掉半成品，解析返回已取消），
已处理完的文件保留在结果里，没轮到的跳过。
处理中还能继续 add_paths 往队列里追加文件（总数随之增加）。

事件（events 队列按顺序产出，GUI 主线程消费）：
  ("begin", {"index": i, "total": n, "name": name})
  ("item",  {"index": i, "total": n, "name": name, "block": str|None,
             "path": str|None, "text": str|None, "truncated": bool,
             "log": [str, ...], "error": str|None, "cancelled": bool})
  ("done",  {"task": str, "task_dir": str, "total": n, "processed": m, "added": a,
             "errors": [str, ...], "cancelled": bool, "remaining": k,
             "attachments": [{"name", "path", "text", "truncated", "ok"}, ...]})
"""
from __future__ import annotations

import queue
import threading
from collections import deque
from pathlib import Path

from .attachments import attachments_dir, save_attachment
from .doc_extract import MAX_DOC_CHARS, MAX_TOTAL_DOC_CHARS, extract_document_text


class AttachmentBatch:
    """一次“把若干文件加进任务附件和说明”的后台批处理。"""

    def __init__(self, task: str, task_dir, paths, desc_text: str = "", *,
                 max_doc_chars: int = MAX_DOC_CHARS, max_total: int = MAX_TOTAL_DOC_CHARS):
        self.task = str(task or "")
        self.task_dir = Path(str(task_dir))
        self.max_doc_chars = int(max_doc_chars)
        self.max_total = int(max_total)
        self.events: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._paths = deque(str(p) for p in (paths or []) if str(p).strip())
        self._total = len(self._paths)
        self._index = 0
        self._processed = 0
        self._added = 0
        self._errors: list[str] = []
        self._attachments: list[dict] = []
        self._cancel = threading.Event()
        self._done = False
        self._thread: threading.Thread | None = None
        cur = str(desc_text or "").strip()
        self._parts: list[str] = [cur] if cur else []
        self._used = len(cur)

    # ---- 控制 ----
    def start(self) -> "AttachmentBatch":
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, daemon=True, name=f"handoff-attach-{self.task or 'task'}"
            )
            self._thread.start()
        return self

    def add_paths(self, paths) -> int:
        """处理中追加文件到队列尾部；已结束/已取消返回 0。"""
        new = [str(p) for p in (paths or []) if str(p).strip()]
        if not new:
            return 0
        with self._lock:
            if self._done or self._cancel.is_set():
                return 0
            self._paths.extend(new)
            self._total += len(new)
        return len(new)

    def cancel(self):
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def is_done(self) -> bool:
        return self._done

    def alive(self) -> bool:
        t = self._thread
        return bool(t is not None and t.is_alive())

    # ---- 内部 ----
    def _emit(self, kind: str, payload: dict):
        self.events.put((kind, payload))

    def _process_one(self, path: str) -> dict:
        item: dict = {"name": Path(path).name or path, "block": None, "path": None,
                      "text": None, "truncated": False, "log": [], "error": None, "cancelled": False}
        log: list[str] = item["log"]
        name = item["name"]
        folder = attachments_dir(self.task_dir)
        saved = save_attachment(self.task_dir, path, cancel=self._cancel.is_set)
        if saved.get("cancelled"):
            item["cancelled"] = True
            log.append(f"已取消「{name}」（未复制原件）。")
            return item
        if not saved.get("ok"):
            item["error"] = f"{name}：{saved.get('error') or '保存原件失败'}"
            return item
        dest_path = str(saved.get("path") or "")
        dest_name = str(saved.get("name") or name)
        item["path"] = dest_path
        if saved.get("copied"):
            log.append(f"已保存原件「{dest_name}」到 {folder}（{saved.get('size', 0)} 字节）。")
        elif saved.get("reused"):
            log.append(f"原件「{dest_name}」已在 {folder}，直接复用。")
        if self._cancel.is_set():
            item["cancelled"] = True
            log.append(f"已取消处理「{dest_name}」：原件已保存到 {dest_path}，未加入待发送附件。")
            return item
        header = f"【附件：{dest_name}】\n原件路径：{dest_path}\n"
        # 给正文预留的额度（已有内容 + 分隔空行 + 标题/原件路径行）
        remain = self.max_total - self._used - (2 if self._parts else 0) - len(header)
        if remain <= 20:
            item["error"] = (
                f"{dest_name}：附件内容已达 {self.max_total} 字上限，原件已存到 {dest_path}，但没加入待发送附件"
            )
            return item
        res = extract_document_text(
            dest_path, max_chars=min(self.max_doc_chars, max(200, remain - 40)), cancel=self._cancel.is_set
        )
        if res.get("cancelled") or self._cancel.is_set():
            item["cancelled"] = True
            log.append(f"已取消提取「{dest_name}」的文字（原件已保存到 {dest_path}）。")
            return item
        if res.get("ok"):
            text = str(res.get("text") or "").strip()
            body = "内容：\n" + text
            note = f"\n…（附件总字数已达 {self.max_total} 字上限，后面内容已省略）"
            truncated = bool(res.get("truncated"))
            if len(body) > remain:
                keep = max(0, remain - len(note))
                body = (body[:keep].rstrip() + note)[:remain]
                truncated = True
            extra = "，原文较长已截断" if res.get("truncated") else ""
            if len(text) > len(body):
                extra += "，附件总字数达上限已截断"
                truncated = True
            block = header + body
            self._parts.append(block)
            self._used += (2 if len(self._parts) > 1 else 0) + len(block)
            item["block"] = block
            item["text"] = text
            item["truncated"] = truncated
            log.append(
                f"已把文档「{dest_name}」内容加入待发送附件：{len(text)} 字"
                f"（原文 {res.get('total_chars', len(text))} 字{extra}）。"
            )
        else:
            reason = str(res.get("error") or "无法提取文字").strip()
            note = f"说明：{reason}；原件已原样保存，可让工具直接读取上面的原件路径。"
            block = header + note[:remain]
            self._parts.append(block)
            self._used += (2 if len(self._parts) > 1 else 0) + len(block)
            item["block"] = block
            log.append(
                f"已保存原件「{dest_name}」（{saved.get('size', 0)} 字节），暂未提取文字：{reason}；"
                "附件里已带上原件路径。"
            )
        return item

    def _run(self):
        cancelled = False
        try:
            while not self._cancel.is_set():
                with self._lock:
                    if not self._paths:
                        break
                    path = self._paths.popleft()
                    self._index += 1
                    idx = self._index
                    total = self._total
                name = Path(path).name or path
                self._emit("begin", {"index": idx, "total": total, "name": name})
                try:
                    item = self._process_one(path)
                except Exception as ex:  # 单个文件的意外异常不影响后面的文件
                    item = {
                        "name": name, "block": None, "log": [],
                        "error": f"{name}：处理失败（{type(ex).__name__}: {ex}）", "cancelled": False,
                    }
                self._processed += 1
                if item.get("block"):
                    self._added += 1
                if item.get("error"):
                    self._errors.append(str(item["error"]))
                item.update({"index": idx, "total": total})
                if item.get("path"):
                    with self._lock:
                        self._attachments.append({
                            "name": item.get("name") or Path(str(item["path"])).name,
                            "path": str(item.get("path")),
                            "text": item.get("text"),
                            "truncated": bool(item.get("truncated")),
                            "ok": bool(item.get("block")),
                        })
                self._emit("item", item)
                if item.get("cancelled"):
                    break
        except Exception as ex:
            self._errors.append(f"附件处理意外中断：{type(ex).__name__}: {ex}")
        finally:
            cancelled = self._cancel.is_set()
            with self._lock:
                remaining = len(self._paths)
                self._paths.clear()
                self._done = True
            self._emit("done", {
                "task": self.task, "task_dir": str(self.task_dir), "total": self._total,
                "processed": self._processed, "added": self._added,
                "errors": list(self._errors), "cancelled": cancelled, "remaining": remaining,
                "attachments": list(self._attachments),
            })
