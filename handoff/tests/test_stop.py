# -*- coding: utf-8 -*-
"""停止任务 / 超时终止进程树（runners 的 active 登记与 stop_active_task）测试。"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from handoff import runners
from handoff.cli import main
from handoff.derive import fold
from handoff.events import Store, load_all
from handoff.runners import RunnerError, begin_active_task, call_command, run_task, stop_active_task


def _pid_alive(pid: int) -> bool:
    pid = int(pid)
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        SYNCHRONIZE = 0x00100000
        WAIT_TIMEOUT = 0x102
        k = ctypes.windll.kernel32
        h = k.OpenProcess(SYNCHRONIZE, False, pid)
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class StopTaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        with redirect_stdout(StringIO()):
            main(["--dir", str(self.root), "init"])
        self.pidfile = self.root / "child.pid"
        self.script = self.root / "sleeper.py"
        # 假工具：先起一个孙进程（模拟工具再拉子进程），写 pid 文件后一直睡
        self.script.write_text(
            "import subprocess, sys, time\n"
            "from pathlib import Path\n"
            "pidf = Path(sys.argv[1])\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "pidf.write_text(str(child.pid), encoding='utf-8')\n"
            "time.sleep(60)\n",
            encoding="utf-8",
        )
        p = self.root / "runners.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["runners"]["sleeper"] = {
            "type": "command",
            "argv": [sys.executable, "-u", str(self.script), str(self.pidfile)],
            "prompt_via": "stdin",
            "timeout": 60,
        }
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.store = Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _wait(self, cond, timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if cond():
                    return True
            except Exception:
                pass
            time.sleep(0.05)
        return False

    def test_stop_task_kills_process_tree_and_releases_lease(self):
        box = {}

        def worker():
            try:
                box["info"] = run_task(
                    self.store, "t-stop", "sleeper", desc="长任务，等我来停", timeout=30,
                    actor="sleeper", log=lambda *a: None,
                )
            except Exception as ex:
                box["err"] = ex

        th = threading.Thread(target=worker, daemon=True)
        th.start()
        self.assertTrue(self._wait(lambda: "t-stop" in runners.active_task_names() and self.pidfile.is_file()
                                   and self.pidfile.read_text(encoding="utf-8").strip()), "假工具应已启动并写出子进程 pid")
        child_pid = int(self.pidfile.read_text(encoding="utf-8").strip())
        self.assertTrue(_pid_alive(child_pid), "孙进程应在运行")

        self.assertTrue(stop_active_task("t-stop"))
        th.join(timeout=10)
        self.assertFalse(th.is_alive(), "停止后 run_task 应尽快返回")
        self.assertNotIn("info", box)
        self.assertIsInstance(box.get("err"), RunnerError)
        self.assertIn("已手动停止", str(box.get("err")))
        self.assertTrue(self._wait(lambda: not _pid_alive(child_pid), 5.0), "整个进程树（含孙进程）都应被终止")

        state = fold(load_all(self.store))
        st = state["tasks"].get("t-stop") or {}
        self.assertNotEqual(st.get("status"), "active", "停止后租约应已释放")
        events = [e for lst in load_all(self.store).values() for e in lst if e.get("task") == "t-stop"]
        types = [e.get("type") for e in events]
        self.assertIn("claim", types)
        self.assertIn("release", types)
        self.assertTrue(any(e.get("type") == "note" and "已手动停止" in str(e.get("text")) for e in events))

        # 停止后别的工具 / 重新派发可以接着用这个任务名（token 递增）
        self.assertNotIn("t-stop", runners.active_task_names())

    def test_preregistered_task_stop_aborts_before_claim(self):
        task = "t-pre"
        begin_active_task(task)
        self.assertTrue(stop_active_task(task))
        with self.assertRaises(RunnerError) as ctx:
            run_task(self.store, task, "sleeper", desc="还没开始就停", timeout=10, log=lambda *a: None)
        self.assertIn("已手动停止", str(ctx.exception))
        events = [e for lst in load_all(self.store).values() for e in lst if e.get("task") == task]
        self.assertFalse(any(e.get("type") == "claim" for e in events), "尚未开始的停止不应占用租约")
        self.assertNotIn(task, runners.active_task_names())

    def test_stop_unknown_task_returns_false(self):
        self.assertFalse(stop_active_task(""))
        self.assertFalse(stop_active_task("没有这个任务"))

    def test_call_command_timeout_kills_and_reports(self):
        cfg = {
            "type": "command",
            "argv": [sys.executable, "-c", "import time; time.sleep(30)"],
            "prompt_via": "stdin",
        }
        t0 = time.monotonic()
        with self.assertRaises(RunnerError) as ctx:
            call_command(cfg, "", self.root, 1.0)
        self.assertIn("命令超时", str(ctx.exception))
        self.assertLess(time.monotonic() - t0, 12.0)


if __name__ == "__main__":
    unittest.main()
