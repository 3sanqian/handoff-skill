"""事件存储层：单写者追加日志、文件锁、游标、令牌计数。"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

try:  # Windows 系统级字节锁；没有 msvcrt 的环境退回独占创建锁文件
    import msvcrt
except Exception:  # pragma: no cover - 非 Windows
    msvcrt = None

from .redact import redact_secrets

ACTOR_RE = re.compile(r"^[A-Za-z0-9_\-.]{1,40}$")
TYPES = ("claim", "heartbeat", "result", "release", "note", "veto", "meta", "checkpoint", "purge")


class HandoffError(Exception):
    pass


def now_dt() -> datetime:
    return datetime.now().astimezone()


def now_iso(dt: datetime | None = None) -> str:
    # 微秒精度：同一秒内多个工具交错写事件时，排序必须能分出先后
    return (dt or now_dt()).isoformat(timespec="microseconds")


def parse_ts(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt


def short_ts(s) -> str:
    s = str(s)
    try:
        return s[5:16].replace("T", " ")
    except Exception:
        return s


def check_actor(actor: str) -> str:
    if not isinstance(actor, str) or not ACTOR_RE.match(actor or ""):
        raise HandoffError("actor 名不合法：只允许字母数字和 _ - .，长度 1-40")
    return actor


_LOCK_INFO_OFFSET = 8  # 锁文件：前 8 字节留给系统锁区/填充，持有者信息（JSON）从第 8 字节起
_O_BINARY = getattr(os, "O_BINARY", 0)  # Windows 上 os.open 默认文本模式会把 \n 变 \r\n、偏移错位，必须二进制


def _pid_alive(pid) -> bool:
    """PID 对应的进程是否还活着（Windows 用 OpenProcess/GetExitCodeProcess，不用 os.kill 以免误杀）。"""
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                # 5 = 拒绝访问（进程存在但查不了）；87 等 = 没有这个进程
                return int(ctypes.get_last_error()) == 5
            try:
                code = ctypes.c_ulong()
                ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
                return bool(ok) and int(code.value) == 259  # STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def read_lock_owner(path) -> dict:
    """读锁文件里的持有者信息 {pid, time, token}；读不到/被系统锁挡住返回 {}。"""
    p = Path(path)
    for off in (_LOCK_INFO_OFFSET, 0):
        try:
            fd = os.open(str(p), os.O_RDONLY | _O_BINARY)
        except OSError:
            return {}
        try:
            os.lseek(fd, off, os.SEEK_SET)
            raw = os.read(fd, 4096)
        except OSError:
            raw = b""
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        raw = raw.strip(b"\x00 \t\r\n")
        if not raw:
            continue
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("token"):
            return data
    return {}


class _Lock:
    """跨进程互斥锁，带持有者信息（pid/time/token）。

    - 首选系统字节锁（Windows msvcrt.locking 锁第 0 字节）：进程崩溃/被杀时由系统自动释放，不会留死锁；
      持有者信息写在锁文件第 8 字节之后的未锁区，方便看谁占着；释放时只解自己持有的句柄，不会误删别人的锁。
    - 没有 msvcrt 时退回独占创建锁文件（O_CREAT|O_EXCL）：写入 {pid,time,token}，释放前核对 token
      还是自己的才删；超时回收只有在原持有进程已不在（同机查 PID）或超过 stale 且 token 没变时才做。
    """

    def __init__(self, path: Path, timeout: float, stale: float):
        self.path = Path(path)
        self.timeout = float(timeout)
        self.stale = float(stale)
        self.fd = None
        self.kind = None  # "os" = 系统字节锁；"file" = O_EXCL 锁文件
        self.token = uuid.uuid4().hex

    # ---- 内部 ----
    def _write_owner(self, fd):
        info = {"pid": os.getpid(), "time": round(time.time(), 3), "token": self.token}
        data = json.dumps(info, separators=(",", ":")).encode("utf-8")
        try:
            os.lseek(fd, _LOCK_INFO_OFFSET, os.SEEK_SET)
            os.write(fd, data)
            os.ftruncate(fd, _LOCK_INFO_OFFSET + len(data))
            os.fsync(fd)
        except OSError:
            pass
        return info

    def _timeout_error(self) -> HandoffError:
        owner = read_lock_owner(self.path)
        hint = ""
        if owner:
            hint = f"；当前持有者 pid={owner.get('pid')} token={str(owner.get('token'))[:8]}…"
        if msvcrt is not None and self.kind is None:
            tail = "；系统锁会随占锁进程退出自动释放，一直拿不到就结束那个旧进程"
        else:
            tail = f"；确实卡死可手动删除该锁文件"
        return HandoffError(f"拿不到锁 {self.path}（等 {self.timeout:g}s 仍被占用{hint}{tail}）")

    def _close_fd(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + max(0.0, self.timeout)
        if msvcrt is not None:
            last_ex = None
            while True:
                try:
                    fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT | _O_BINARY, 0o666)
                    break
                except OSError as ex:
                    # 另一个进程刚好在截断/解锁的瞬间，Windows 可能短暂拒绝打开：重试
                    last_ex = ex
                    if time.monotonic() >= deadline:
                        raise HandoffError(f"打不开锁文件 {self.path}：{last_ex}")
                    time.sleep(0.02)
            self.fd = fd
            try:
                if os.fstat(fd).st_size < 1:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        os.write(fd, b"\n")
                    except OSError:
                        pass
            except OSError:
                pass
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    self.kind = "os"
                    self._write_owner(fd)
                    return self
                except OSError:
                    if time.monotonic() >= deadline:
                        err = self._timeout_error()
                        self._close_fd()
                        raise err
                    time.sleep(0.02)
        # ---- 回退：O_EXCL 锁文件 ----
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_RDWR | _O_BINARY, 0o666)
                self.fd = fd
                self.kind = "file"
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, b"\n" * _LOCK_INFO_OFFSET)
                except OSError:
                    pass
                self._write_owner(fd)
                return self
            except FileExistsError:
                pass
            except OSError:
                if time.monotonic() >= deadline:
                    raise self._timeout_error()
                time.sleep(0.02)
                continue
            owner = read_lock_owner(self.path)
            try:
                age = time.time() - self.path.stat().st_mtime
            except FileNotFoundError:
                continue
            except OSError:
                age = 0.0
            dead = bool(owner) and not _pid_alive(owner.get("pid"))
            if dead or age > self.stale:
                cur = read_lock_owner(self.path)
                if owner and cur.get("token") != owner.get("token"):
                    time.sleep(0.01)
                    continue  # 已经被别人换了新锁，重新判断
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                raise self._timeout_error()
            time.sleep(0.03)

    def __exit__(self, *exc):
        fd = self.fd
        self.fd = None
        kind, self.kind = self.kind, None
        if fd is None:
            return False
        if kind == "os" and msvcrt is not None:
            try:
                try:  # 先清掉自己的持有者信息（在解系统锁之前，避免清到下一个持有者的）
                    os.lseek(fd, _LOCK_INFO_OFFSET, os.SEEK_SET)
                    os.ftruncate(fd, _LOCK_INFO_OFFSET)
                except OSError:
                    pass
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False
        # 回退锁：先关自己的句柄（Windows 下打开着的文件删不掉），token 还是自己的才删，不误删别人的锁
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            cur = read_lock_owner(self.path)
            if cur.get("token") == self.token:
                try:
                    self.path.unlink()
                except OSError:
                    pass
        except Exception:
            pass
        return False


FileLock = _Lock  # 对外名字（GUI 保存本机偏好等也可以复用同一把锁）


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.base = self.root / ".handoff"
        self.events = self.base / "events"
        self.cursors = self.base / "cursors"
        self.views = self.base / "views"
        self.archive = self.base / "archive"
        self.lockfile = self.base / ".lock"

    def initialized(self) -> bool:
        return self.base.is_dir()

    def require(self):
        if not self.initialized():
            raise HandoffError(f"{self.root} 还没初始化，先运行: python -m handoff init")

    def init_layout(self):
        for d in (self.base, self.events, self.cursors, self.views, self.archive):
            d.mkdir(parents=True, exist_ok=True)
        (self.root / "artifacts").mkdir(exist_ok=True)

    def event_file(self, actor: str) -> Path:
        return self.events / f"{actor}.jsonl"

    def archive_file(self, actor: str) -> Path:
        return self.archive / f"{actor}.jsonl"

    def cursor_file(self, actor: str) -> Path:
        return self.cursors / f"{actor}.json"

    def lock(self, timeout: float = 5.0, stale: float = 30.0) -> _Lock:
        return _Lock(self.lockfile, timeout, stale)


def scan_jsonl(path) -> tuple[list, int]:
    """返回 (事件列表, 无法解析的行数)。坏行跳过，不抛异常。"""
    events, bad = [], 0
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return events, bad
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except Exception:
            bad += 1
            continue
        if not isinstance(e, dict) or "seq" not in e or "type" not in e or "ts" not in e:
            bad += 1
            continue
        events.append(e)
    return events, bad


def read_jsonl(path) -> list:
    return scan_jsonl(path)[0]


def write_jsonl_atomic(path, events):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def append_event(store: Store, actor: str, type_: str, **fields) -> dict:
    """给 actor 自己的文件追加一条事件（seq 自增）。调用方须持锁。"""
    if type_ not in TYPES:
        raise HandoffError(f"未知事件类型 {type_}")
    evs = read_jsonl(store.event_file(actor))
    seq = max((int(e.get("seq", 0)) for e in evs), default=0) + 1
    ev = {"v": 1, "seq": seq, "ts": now_iso(), "actor": actor, "type": type_}
    for k, v in fields.items():
        if isinstance(v, str) and k in ("text", "summary"):
            v = redact_secrets(v)  # 落盘前脱敏：不让密钥/令牌进事件日志
        if v is not None:
            ev[k] = v
    line = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
    with open(store.event_file(actor), "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())
    return ev


def load_all(store: Store, include_archive: bool = False) -> dict:
    """读全部写入者的事件：{actor: [按 seq 升序的事件]}。"""
    files = sorted(store.events.glob("*.jsonl"))
    if include_archive:
        files += sorted(store.archive.glob("*.jsonl"))
    by: dict[str, dict[int, dict]] = {}
    for p in files:
        for e in read_jsonl(p):
            actor = str(e.get("actor") or p.stem)
            by.setdefault(actor, {})[int(e.get("seq", 0))] = e
    return {a: [m[k] for k in sorted(m)] for a, m in by.items()}


def token_max(store: Store, task: str) -> int:
    """某任务历史上发放过的最大 token（含归档，压缩不丢令牌计数）。"""
    m = 0
    for p in list(store.events.glob("*.jsonl")) + list(store.archive.glob("*.jsonl")):
        for e in read_jsonl(p):
            if e.get("type") == "claim" and e.get("task") == task:
                try:
                    m = max(m, int(e.get("token", 0)))
                except Exception:
                    pass
    return m


def load_cursor(store: Store, actor: str) -> dict:
    try:
        data = json.loads(store.cursor_file(actor).read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in (data.get("cursors") or {}).items()}
    except Exception:
        return {}


def save_cursor(store: Store, actor: str, cursors: dict):
    p = store.cursor_file(actor)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    payload = {"actor": actor, "cursors": {k: int(v) for k, v in cursors.items()}}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
