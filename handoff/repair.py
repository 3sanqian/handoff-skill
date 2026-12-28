"""中文乱码（mojibake）修复：还原被错误解码的文本，并一次性清洗已落盘的数据。

可精确还原的乱码形态：
1. UTF-8 字节被当成 latin-1 / cp1252 等单字节编码解码（如 æ£€æŸ¥... / æ£\\x80æ\\x9f¥...）；
2. UTF-8 字节被当成 GBK / GB18030 / Big5 解码且未丢字节。

含 U+FFFD（已经丢了字节）的乱码无法保证唯一还原：只报告，不自动改。

用法：python -m handoff.repair [--dir 工作目录] [--gui-state 路径] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

from .events import Store

REPAIR_FIELDS = ("task", "text")

# latin-1 单字节范围 + cp1252 在 0x80-0x9F 的“字母化”字符（€ “ ” 等）；
# 不含换行，避免把不同行粘在一起
_LATIN_CHARS = r"\x00-\x09\x0b\x0c\x0e-\xff\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013\u2014\u2018\u2019\u201a\u201c\u201d\u201e\u2020\u2021\u2022\u2026\u2030\u2039\u203a\u20ac\u2122"
_LATIN_RUN = re.compile("[" + _LATIN_CHARS + "]+")


def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF


def _is_level1(ch: str) -> bool:
    """GB2312 一级常用字（3755 个），用于候选打分。"""
    try:
        b = ch.encode("gb2312")
        return len(b) == 2 and 0xB0 <= b[0] <= 0xD7
    except Exception:
        return False


def _suspicious(ch: str) -> bool:
    o = ord(ch)
    return (
        ch == "\ufffd"
        or 0x80 <= o <= 0x9F
        or 0x00A0 <= o <= 0x024F  # 拉丁扩展：æ £ ¥ å · 之类乱码常见字符
        or 0x0370 <= o <= 0x04FF  # 希腊/西里尔
    )


def _score(text: str) -> int:
    score = 0
    for ch in text:
        if ch == "\ufffd":
            score -= 20
        elif _suspicious(ch):
            score -= 3
        elif _is_cjk(ch):
            score += 3 + (1 if _is_level1(ch) else 0)
        elif ch.isascii() and (ch.isalnum() or ch in " \t\r\n.,:;_-/()[]{}<>\"'"):
            score += 1
    return score


def _utf8_fix_from_bytes(raw: bytes) -> str | None:
    try:
        fixed = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\ufffd" in fixed:
        return None
    return fixed


def _candidates(s: str):
    """列出所有可逆还原出的候选原文。"""
    seen = set()

    # 1) UTF-8 字节被当成 latin-1 / cp1252（含 Windows 常见的 € 等映射）解码
    buf = bytearray()
    single_ok = True
    for ch in s:
        o = ord(ch)
        if o < 0x100:
            buf.append(o)
            continue
        try:
            enc = ch.encode("cp1252")
        except Exception:
            single_ok = False
            break
        if len(enc) == 1:
            buf.append(enc[0])
        else:
            single_ok = False
            break
    if single_ok:
        fixed = _utf8_fix_from_bytes(bytes(buf))
        if fixed is not None and fixed != s and fixed not in seen:
            seen.add(fixed)
            yield fixed

    # 2) UTF-8 字节被当成 GBK / GB18030 / Big5 解码（未丢字节）
    for enc in ("gb18030", "gbk", "big5", "cp950"):
        try:
            raw = s.encode(enc)
        except Exception:
            continue
        fixed = _utf8_fix_from_bytes(raw)
        if fixed is not None and fixed != s and fixed not in seen:
            seen.add(fixed)
            yield fixed


def _repair_whole(s: str) -> str:
    """整段都是乱码时的还原（能确定还原才改，否则原样返回）。"""
    if not isinstance(s, str) or not s or s.isascii():
        return s
    best, best_score = s, _score(s)
    for cand in _candidates(s):
        sc = _score(cand)
        if sc > best_score:
            best, best_score = cand, sc
    return best


def repair_mojibake(s: str) -> str:
    """能确定还原就返回原文，否则原样返回（绝不把好文本改坏）。

    支持整段乱码，也支持“正常中文 + 乱码片段”混在一起的文本（如 digest、任务名拼在路径里）。
    """
    if not isinstance(s, str) or not s or s.isascii():
        return s
    whole = _repair_whole(s)
    if whole != s:
        return whole
    if not any(_suspicious(ch) for ch in s):
        return s

    def _fix_run(m):
        seg = m.group(0)
        if seg.isascii():
            return seg
        return _repair_whole(seg)

    return _LATIN_RUN.sub(_fix_run, s)


def _has_problem(s: str) -> bool:
    return "\ufffd" in s


def _repair_events_text(text: str) -> tuple[str, int, int]:
    """修 JSONL 里 task / text 字段。返回 (新文本, 改动字段数, 仍无法还原的行数)。"""
    out, changed, unresolved = [], 0, 0
    # 只按 \n 切行：乱码里会有 \x85 等字符，str.splitlines() 会把一行从中间劈开
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except Exception:
            out.append(line)
            continue
        dirty = False
        for k in REPAIR_FIELDS:
            v = obj.get(k)
            if isinstance(v, str):
                nv = repair_mojibake(v)
                if nv != v:
                    obj[k] = nv
                    dirty = True
                    changed += 1
                if _has_problem(nv):
                    unresolved += 1
        out.append(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if dirty else line)
    return "\n".join(out) + ("\n" if out else ""), changed, unresolved


def _backup(backup_dir: Path, src: Path, rel: str):
    dst = backup_dir / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def repair_store(store: Store, gui_state_path=None, dry_run: bool = False) -> dict:
    """扫描并修复一个工作目录（事件 task/text、views/digest.md、gui_state.json）。

    返回 {"changed": [文件...], "unresolved": [文件...], "backup": 备份目录或 None}
    """
    report = {"changed": [], "unresolved": [], "backup": None}
    if not store.initialized():
        return report
    stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = store.base / "backups" / f"repair-{stamp}"

    def _save(src: Path, rel: str, new_text: str):
        report["changed"].append(rel)
        if dry_run:
            return
        _backup(backup_dir, src, rel)
        tmp = src.with_name(src.name + ".tmp")
        tmp.write_text(new_text, encoding="utf-8", newline="\n")
        os.replace(tmp, src)

    # 1) events/*.jsonl
    for p in sorted(store.events.glob("*.jsonl")):
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:
            report["unresolved"].append(str(p))
            continue
        new_text, changed, unresolved = _repair_events_text(text)
        if changed:
            _save(p, f"events/{p.name}", new_text)
        if unresolved:
            report["unresolved"].append(f".handoff/events/{p.name}")

    # 2) views/digest.md
    digest = store.views / "digest.md"
    if digest.is_file():
        try:
            text = digest.read_text(encoding="utf-8")
            new_text = repair_mojibake(text)
            if new_text != text:
                _save(digest, "views/digest.md", new_text)
            if _has_problem(new_text):
                report["unresolved"].append(".handoff/views/digest.md")
        except Exception:
            report["unresolved"].append(".handoff/views/digest.md")

    # 3) gui_state.json（%APPDATA%/handoff/gui_state.json）
    if gui_state_path is None:
        appdata = os.environ.get("APPDATA")
        if appdata:
            gui_state_path = Path(appdata) / "handoff" / "gui_state.json"
    gs = Path(gui_state_path) if gui_state_path else None
    if gs is not None and gs.is_file():
        try:
            text = gs.read_text(encoding="utf-8")
            new_text = repair_mojibake(text)
            if new_text != text:
                json.loads(new_text)  # 修完必须是合法 JSON
                report["changed"].append(str(gs))
                if not dry_run:
                    _backup(backup_dir, gs, "gui_state.json")
                    gs.write_text(new_text, encoding="utf-8")
            if _has_problem(new_text):
                report["unresolved"].append(str(gs))
        except Exception:
            report["unresolved"].append(str(gs))

    if not dry_run and backup_dir.exists():
        report["backup"] = str(backup_dir)
    return report


def main(argv=None) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="handoff.repair", description="修复中文乱码（先备份再改）")
    ap.add_argument("--dir", default=os.environ.get("HANDOFF_DIR") or os.getcwd())
    ap.add_argument("--gui-state", default=None, help="gui_state.json 路径，默认 %%APPDATA%%\\handoff\\gui_state.json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    store = Store(Path(args.dir).resolve())
    rep = repair_store(store, gui_state_path=args.gui_state, dry_run=args.dry_run)
    if not rep["changed"] and not rep["unresolved"]:
        print("repair: 没有发现乱码，未做任何修改")
        return 0
    for f in rep["changed"]:
        print(("（演练，未写盘）将修复: " if args.dry_run else "已修复: ") + f)
    for f in rep["unresolved"]:
        print("仍有无法自动还原的乱码（含 U+FFFD，需人工处理）: " + f)
    if rep["backup"]:
        print("备份目录: " + rep["backup"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
