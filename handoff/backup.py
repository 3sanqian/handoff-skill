# -*- coding: utf-8 -*-
"""改动前自动备份：权限确认里用户“允许”工具写/改文件之前，把将被改动的已有文件
复制到 `<工作目录>/.handoff/backups/<时间>-<任务>/` 下，事后可以找回原内容。

- 只备份仍然存在的普通文件（新建文件没有原内容可备）；
- 单个文件超过 MAX_BACKUP_FILE_BYTES 跳过并说明，复制失败也跳过，不影响其它文件，
  更不会阻止工具继续执行；
- 工作目录内的文件保持相对目录结构；工作目录外的文件放到 `_outside/<盘符或路径>/` 下。
"""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

BACKUP_DIR_NAME = "backups"
MAX_BACKUP_FILE_BYTES = 100 * 1024 * 1024  # 单文件超过 100MB 不自动备份（避免卡住界面）


def _safe_part(s, fallback: str = "task") -> str:
    t = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(s or "")).strip("._")
    return t[:60] or fallback


def backup_root(store_root) -> Path:
    return Path(store_root) / ".handoff" / BACKUP_DIR_NAME


def backup_dir(store_root, task: str, stamp: str | None = None) -> Path:
    """本次备份目录：<工作目录>/.handoff/backups/<YYYYMMDD-HHMMSS>-<任务>/"""
    ts = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    return backup_root(store_root) / f"{ts}-{_safe_part(task, 'task')}"


def _rel_dest(root: Path, src: Path) -> Path:
    """目标文件在备份目录里的相对路径：目录内保持结构，目录外放 _outside/ 下。"""
    try:
        return src.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        pass
    parts = [p for p in re.split(r"[\\/:]+", str(src.resolve())) if p and p not in (".", "..")]
    return Path("_outside").joinpath(*[_safe_part(p, "_") for p in parts]) if parts else Path("_outside") / "file"


def backup_files(store_root, task: str, files, *, stamp: str | None = None,
                 max_bytes: int = MAX_BACKUP_FILE_BYTES) -> dict:
    """备份将被改动的已有文件。返回：
    {"dir": Path | None, "backed": [(src: Path, dest: Path)], "skipped": [(src: str, reason: str)]}
    没有可备份文件时不创建目录（dir 为 None）。"""
    root = Path(store_root)
    out_dir = backup_dir(root, task, stamp=stamp)
    backed: list[tuple[Path, Path]] = []
    skipped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in files or []:
        raw = str(item or "").strip().strip('"')
        if not raw:
            continue
        try:
            src = Path(raw)
            if not src.is_absolute():
                src = root / src
            src = src.resolve()
        except OSError:
            skipped.append((raw, "路径无效"))
            continue
        key = str(src).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if not src.exists():
                skipped.append((raw, "不存在（新建文件无需备份）"))
                continue
            if not src.is_file():
                skipped.append((raw, "不是普通文件"))
                continue
            size = src.stat().st_size
        except OSError as ex:
            skipped.append((raw, f"读取失败：{ex}"))
            continue
        if size > max_bytes:
            skipped.append((raw, f"文件太大（{size} 字节，超过 {max_bytes} 字节上限）"))
            continue
        dest = out_dir / _rel_dest(root, src)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            backed.append((src, dest))
        except OSError as ex:
            skipped.append((raw, f"复制失败：{ex}"))
    return {"dir": (out_dir if backed else None), "backed": backed, "skipped": skipped}
