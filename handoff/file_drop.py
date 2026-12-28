# -*- coding: utf-8 -*-
"""Windows 文件拖放支持（WM_DROPFILES）：把文件/文档拖到 Handoff 窗口时回调路径列表。

只用 ctypes 调 user32/shell32，不依赖第三方包；非 Windows 或设置失败时返回 False
（界面仍可通过“添加文档…”按钮选择文件）。

重要（踩过的坑）：WNDPROC 回调是在 Tk 的消息循环里被 Windows 调进来的，此时主线程的
Python/Tk 状态不适合重入。回调里绝对不能调用任何 tkinter 方法（包括 root.after_idle），
否则 Tk 继续跑事件循环时会直接 Fatal Python error 闪退。
所以：回调只做 DragQueryFileW 取路径 + 放进 queue；由主线程里注册的 root.after 定时
轮询 queue，再调用 on_files（和 GUI 里权限确认弹窗的队列思路一致）。
"""
from __future__ import annotations

import ctypes
import queue
import sys

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
POLL_MS = 100

_keep_alive: list = []  # 保持 WNDPROC 回调、旧窗口过程、队列与轮询闭包引用，防止被 GC 回收


def _deliver(on_files, paths):
    try:
        on_files(list(paths))
    except Exception:
        pass


def enable_file_drop(root, on_files, poll_ms: int = POLL_MS) -> bool:
    """让 Tk 窗口接受资源管理器拖入的文件；成功返回 True。"""
    if not sys.platform.startswith("win"):
        return False
    try:
        if getattr(root, "_handoff_file_drop_enabled", False):
            return True
        from ctypes import wintypes as wt

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        try:
            set_long = user32.SetWindowLongPtrW
        except AttributeError:
            set_long = user32.SetWindowLongW
        set_long.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
        set_long.restype = ctypes.c_void_p

        call_proc = user32.CallWindowProcW
        call_proc.argtypes = [ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        call_proc.restype = ctypes.c_ssize_t

        shell32.DragQueryFileW.argtypes = [wt.HANDLE, wt.UINT, wt.LPWSTR, wt.UINT]
        shell32.DragQueryFileW.restype = wt.UINT
        shell32.DragFinish.argtypes = [wt.HANDLE]
        shell32.DragFinish.restype = None
        shell32.DragAcceptFiles.argtypes = [wt.HWND, wt.BOOL]
        shell32.DragAcceptFiles.restype = None

        root.update_idletasks()
        win_id = wt.HWND(root.winfo_id())
        try:
            get_parent = user32.GetParent
            get_parent.argtypes = [wt.HWND]
            get_parent.restype = wt.HWND
            hwnd = get_parent(win_id) or win_id
        except Exception:
            hwnd = win_id

        inbox: "queue.Queue[list[str]]" = queue.Queue()
        holder = {"old": None, "proc": None}

        def handler(h, msg, wparam, lparam):
            if msg == WM_DROPFILES:
                paths: list[str] = []
                try:
                    count = int(shell32.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0))
                    for i in range(count):
                        buf = ctypes.create_unicode_buffer(32768)
                        if shell32.DragQueryFileW(wparam, i, buf, len(buf)) > 0:
                            paths.append(buf.value)
                except Exception:
                    paths = []
                finally:
                    try:
                        shell32.DragFinish(wparam)
                    except Exception:
                        pass
                if paths:
                    try:
                        inbox.put(paths)  # 只入队，不碰任何 Tk / Tcl 对象
                    except Exception:
                        pass
                return 0
            return call_proc(holder["old"], h, msg, wparam, lparam)

        proc = WNDPROC(handler)
        holder["proc"] = proc
        old = set_long(hwnd, GWLP_WNDPROC, ctypes.cast(proc, ctypes.c_void_p))
        if not old:
            return False
        holder["old"] = old
        shell32.DragAcceptFiles(hwnd, True)

        def poll():
            """主线程轮询：把 WNDPROC 放进队列的路径交给 on_files。"""
            try:
                if not root.winfo_exists():
                    return
            except Exception:
                return
            while True:
                try:
                    paths = inbox.get_nowait()
                except queue.Empty:
                    break
                _deliver(on_files, paths)
            try:
                root.after(poll_ms, poll)
            except Exception:
                pass

        # 轮询必须在主线程（正常 Tk 调用上下文）注册，不能从 WNDPROC 里调
        root.after(poll_ms, poll)
        try:
            setattr(root, "_handoff_file_drop_enabled", True)
        except Exception:
            pass
        _keep_alive.append((holder, proc, hwnd, old, inbox, poll, on_files))
        return True
    except Exception:
        return False
