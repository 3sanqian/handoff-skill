# -*- coding: utf-8 -*-
"""Windows 文件拖放回归测试：向真实的 Tk 窗口发送 WM_DROPFILES，确认不闪退、原件保存、显示附件卡片。

必须用独立子进程跑：旧实现里 WNDPROC 回调内调用 root.after_idle 会让 Python 直接
Fatal error 退出（不能影响整个测试进程），所以这里用子进程复现真实拖入路径。
"""
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_CHILD = textwrap.dedent(
    r"""
    import ctypes, json, struct, sys, threading, time
    from ctypes import wintypes as wt
    from pathlib import Path
    from unittest import mock

    project_root, work_dir, doc_path, result_path = sys.argv[1:5]
    sys.path.insert(0, project_root)
    import tkinter as tk
    from handoff import cli, gui

    tmp = work_dir
    cli.main(["--dir", tmp, "init"])
    result = {"ready": False}
    with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
        app = gui.App(tk, initial_dir=tmp)
        app.root.update()
        app._enable_drop_target()
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(app.root.winfo_id()) or app.root.winfo_id()

        def send():
            try:
                time.sleep(0.4)
                k = ctypes.windll.kernel32
                data = struct.pack("<IiiII", 20, 0, 0, 0, 1) + (doc_path + "\0\0").encode("utf-16-le")
                k.GlobalAlloc.restype = ctypes.c_void_p
                k.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
                k.GlobalLock.restype = ctypes.c_void_p
                k.GlobalLock.argtypes = [ctypes.c_void_p]
                k.GlobalUnlock.argtypes = [ctypes.c_void_p]
                h = k.GlobalAlloc(2, len(data))
                p = k.GlobalLock(h)
                ctypes.memmove(p, data, len(data))
                k.GlobalUnlock(h)
                user32.SendMessageW.restype = ctypes.c_ssize_t
                user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
                result["send_ret"] = int(user32.SendMessageW(wt.HWND(hwnd), 0x0233, wt.WPARAM(h), wt.LPARAM(0)))
            except Exception as ex:
                result["send_error"] = repr(ex)

        threading.Thread(target=send, daemon=True).start()

        def finish():
            result["desc"] = app.desc_var.get()
            result["log"] = app.log.get("1.0", "end")
            result["widget"] = app.hints["desc"].entry.get("1.0", "end-1c")
            result["pending"] = [p.get("name") for p in getattr(app, "_pending_attach", [])]
            result["task"] = app.task_var.get().strip()
            result["orig_exists"] = False
            if result["task"]:
                saved = Path(tmp) / result["task"] / "attachments" / "拖入资料.txt"
                result["orig_exists"] = saved.is_file()
                if saved.is_file():
                    result["orig_text"] = saved.read_text(encoding="utf-8")
            Path(result_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            app.root.destroy()

        app.root.after(2200, finish)
        app.root.mainloop()
    """
)


class FileDropWindowsTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("win"), "仅 Windows 文件拖放")
    def test_send_wm_dropfiles_to_gui_does_not_crash_and_appends_document(self):
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            doc = tmp_path / "拖入资料.txt"
            doc.write_text("拖入测试正文\n第二行", encoding="utf-8")
            child = tmp_path / "child_drop_test.py"
            child.write_text(_CHILD, encoding="utf-8")
            result_path = tmp_path / "result.json"
            with tempfile.TemporaryDirectory() as work:
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", str(child), str(ROOT), work, str(doc), str(result_path)],
                    capture_output=True,
                    text=True,
                    timeout=90,
                    encoding="utf-8",
                    errors="replace",
                )
            self.assertEqual(
                proc.returncode,
                0,
                f"拖入后子进程异常退出 rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertNotIn("Fatal Python error", (proc.stderr or "") + (proc.stdout or ""))
            self.assertTrue(result_path.exists(), f"子进程没写出结果：{proc.stderr}")
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result.get("send_ret"), 0)
            self.assertNotIn("send_error", result)
            desc = result.get("desc", "")
            self.assertEqual(desc, "", "附件正文不应倒进输入框（只显示附件卡片）")
            self.assertEqual(result.get("widget"), desc)
            self.assertEqual(result.get("pending"), ["拖入资料.txt"], "应显示附件卡片")
            self.assertIn("已把文档「拖入资料.txt」内容加入待发送附件", result.get("log", ""))
            self.assertIn("已保存原件「拖入资料.txt」", result.get("log", ""))
            self.assertTrue(result.get("task", "").startswith("t-"), result.get("task"))
            self.assertTrue(result.get("orig_exists"), result)
            self.assertEqual(result.get("orig_text"), "拖入测试正文\n第二行")


if __name__ == "__main__":
    unittest.main()
