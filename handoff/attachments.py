# -*- coding: utf-8 -*-
"""附件原件保存：拖入/选择的文件原样复制到任务文件夹下的 attachments/ 目录。

- 文件名、扩展名、内容原样保留（copy2，保留修改时间）
- 同名不同内容自动改名 “name (2).ext”，不覆盖已有附件
- 同名同内容直接复用，不重复复制
- 已是目标目录里的文件直接复用
- 可传 cancel 回调：复制大文件时按 1MB 分块检查，取消后删掉没拷完的半成品
- 附件管理：list_attachments 列出附件、remove_attachment 删除附件（只允许删附件目录里的普通文件）
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ATTACH_DIR_NAME = "attachments"
MAX_ATTACH_BYTES = 500 * 1024 * 1024  # 单个原件复制上限 500 MB（提取文字另受 doc_extract 的 30 MB 限制）
_COPY_CHUNK = 1 << 20


def _cancelled(cancel) -> bool:
    if cancel is None:
        return False
    try:
        return bool(cancel())
    except Exception:
        return False


class _CopyCancelled(Exception):
    pass


def _copy_cancellable(src: Path, dst: Path, cancel):
    """分块复制（1MB）并检查取消；复制完保留修改时间等元数据。"""
    try:
        with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
            while True:
                if _cancelled(cancel):
                    raise _CopyCancelled()
                chunk = fsrc.read(_COPY_CHUNK)
                if not chunk:
                    break
                fdst.write(chunk)
        if _cancelled(cancel):
            raise _CopyCancelled()
        shutil.copystat(src, dst)
    except _CopyCancelled:
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def attachments_dir(task_dir) -> Path:
    return Path(str(task_dir)) / ATTACH_DIR_NAME


def _same_content(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x = fa.read(1 << 20)
                y = fb.read(1 << 20)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def _clean_name(name: str) -> str:
    raw = str(name or "").strip()
    # 只取文件名部分，去掉路径分隔符和 Windows 非法结尾
    base = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = base.rstrip(" .")
    if not base or base in (".", ".."):
        base = "file"
    return base


def _unique_dest(folder: Path, name: str) -> Path:
    base = _clean_name(name)
    dst = folder / base
    if not dst.exists():
        return dst
    p = Path(base)
    stem, suffix = p.stem, p.suffix
    i = 2
    while True:
        cand = folder / f"{stem} ({i}){suffix}"
        if not cand.exists():
            return cand
        i += 1


def save_attachment(task_dir, src_path, *, max_bytes: int = MAX_ATTACH_BYTES, cancel=None) -> dict:
    """把 src_path 的原件复制到 <task_dir>/attachments/ 下。返回 dict：
    {ok, path, name, source, copied, reused, size, cancelled, error}
    cancel：可选回调（返回 True 时中断复制并删除半成品，返回 cancelled=True）。
    """
    src = Path(str(src_path))
    out = {
        "ok": False, "path": "", "name": src.name if src.name else str(src_path),
        "source": str(src_path), "copied": False, "reused": False, "size": 0,
        "cancelled": False, "error": "",
    }
    try:
        if _cancelled(cancel):
            out["cancelled"] = True
            out["error"] = "已取消"
            return out
        if not src.exists():
            out["error"] = "文件不存在"
            return out
        if not src.is_file():
            out["error"] = "不是文件（可能是文件夹）"
            return out
        try:
            size = src.stat().st_size
        except OSError as ex:
            out["error"] = f"读不到文件信息：{ex}"
            return out
        out["size"] = int(size)
        if size > int(max_bytes):
            out["error"] = f"文件太大（{size // (1024 * 1024)} MB，上限 {int(max_bytes) // (1024 * 1024)} MB），未复制原件"
            return out
        folder = attachments_dir(task_dir)
        folder.mkdir(parents=True, exist_ok=True)
        folder_res = folder.resolve()
        try:
            src_res = src.resolve()
        except OSError:
            src_res = src
        if src_res.parent == folder_res:
            # 拖进来的就是附件目录里的文件：直接复用
            out.update(ok=True, path=str(src_res), name=src_res.name, reused=True)
            return out
        dst = folder / _clean_name(src.name)
        if dst.exists():
            try:
                same = os.path.normcase(str(dst.resolve())) == os.path.normcase(str(src_res))
            except OSError:
                same = False
            if same or _same_content(src, dst):
                out.update(ok=True, path=str(dst), name=dst.name, reused=True)
                return out
            dst = _unique_dest(folder, src.name)
        if cancel is None:
            shutil.copy2(src, dst)
        else:
            _copy_cancellable(src, dst, cancel)
        if not dst.exists():
            out["error"] = "复制后找不到目标文件"
            return out
        out.update(ok=True, path=str(dst), name=dst.name, copied=True)
        return out
    except _CopyCancelled:
        out["cancelled"] = True
        out["error"] = "已取消"
        return out
    except Exception as ex:
        if out.get("cancelled"):
            out["error"] = "已取消"
        else:
            out["error"] = f"保存原件失败：{type(ex).__name__}: {ex}"
        return out


def list_attachments(task_dir) -> list[dict]:
    """列出 <task_dir>/attachments/ 下的附件（按文件名不区分大小写排序，只含普通文件）。
    返回 [{name, path, size, mtime}, ...]；目录不存在返回 []。"""
    folder = attachments_dir(task_dir)
    out: list[dict] = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return out
    for p in entries:
        try:
            if not p.is_file():
                continue
            st = p.stat()
            out.append({"name": p.name, "path": str(p), "size": int(st.st_size), "mtime": float(st.st_mtime)})
        except OSError:
            continue
    out.sort(key=lambda x: x["name"].lower())
    return out


def remove_attachment(task_dir, target) -> dict:
    """删除任务附件目录里的一个附件文件（target 可以是文件名或路径，但必须落在 attachments/ 里）。
    返回 {ok, name, path, error}。"""
    folder = attachments_dir(task_dir)
    out = {"ok": False, "name": str(target), "path": "", "error": ""}
    try:
        folder_res = folder.resolve()
    except OSError:
        folder_res = folder
    cand = Path(str(target))
    if not cand.is_absolute():
        cand = folder / cand
    try:
        res = cand.resolve()
    except OSError as ex:
        out["error"] = f"路径无效：{ex}"
        return out
    out["name"] = res.name
    out["path"] = str(res)
    prefix = os.path.normcase(str(folder_res)) + os.sep
    if not os.path.normcase(str(res)).startswith(prefix):
        out["error"] = "只能删除任务附件文件夹（attachments）里的文件"
        return out
    if not res.exists():
        out["error"] = "附件不存在（可能已被删除）"
        return out
    if not res.is_file():
        out["error"] = "不是文件，不能删除"
        return out
    try:
        res.unlink()
        out["ok"] = True
        return out
    except OSError as ex:
        out["error"] = f"删除失败：{ex}"
        return out
