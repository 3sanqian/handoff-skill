# -*- coding: utf-8 -*-
"""等待/唤醒（waiter + CLI await）：等新事件、等任务可认领、--claim 自动认领、超时退出码。"""
import io
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout

from handoff import service, waiter
from handoff.cli import main
from handoff.events import Store


class WaiterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.store = Store(self.root)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--dir", self.root, *argv])
        return code, buf.getvalue()

    def test_events_wake_and_consume_flag(self):
        service.note(self.store, "a", "新消息一条")
        r = waiter.await_events_or_task(self.store, "b", timeout=0)
        self.assertTrue(r["ok"])
        self.assertTrue(r["woken"])
        self.assertEqual(r["reason"], "events")
        self.assertEqual(r["new_count"], 1)
        self.assertIn("新消息一条", r["text"])
        # 已推进游标：再等只有超时
        r2 = waiter.await_events_or_task(self.store, "b", timeout=0)
        self.assertTrue(r2["ok"])
        self.assertFalse(r2["woken"])
        self.assertEqual(r2["reason"], "timeout")
        self.assertIn("等待超时", r2["message"])
        # consume=False 只探不看（不推进游标）
        r3 = waiter.await_events_or_task(self.store, "c", timeout=0, consume=False)
        self.assertEqual(r3["reason"], "events")
        r4 = waiter.await_events_or_task(self.store, "c", timeout=0, consume=False)
        self.assertEqual(r4["reason"], "events")
        self.assertEqual(waiter.await_events_or_task(self.store, "bad actor", timeout=0)["reason"], "error")

    def test_task_claimable_and_auto_claim(self):
        # 不存在的任务 = 没人做过，可认领
        r = waiter.await_events_or_task(self.store, "b", task="t-new", timeout=0)
        self.assertEqual(r["reason"], "claimable")
        self.assertTrue(r["woken"])
        self.assertIn("可以被 b 认领", r["message"])
        r = waiter.await_events_or_task(
            self.store, "b", task="t-new", timeout=0, claim=True, ttl=600, text="我来做"
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["reason"], "claimed")
        self.assertEqual(r["token"], 1)
        self.assertEqual(r["ttl"], 600)
        self.assertIn("t-new", r["state"]["tasks"])

        # 被别人占着：等不到（超时）
        r2 = waiter.await_events_or_task(self.store, "c", task="t-new", timeout=0, claim=True)
        self.assertFalse(r2["woken"])
        self.assertEqual(r2["reason"], "timeout")
        self.assertIn("暂时还不能被 c 认领", r2["message"])

        # 自己持有的任务：直接算可认领（claim 会换发新 token）
        r3 = waiter.await_events_or_task(self.store, "b", task="t-new", timeout=0, claim=True)
        self.assertEqual(r3["reason"], "claimed")
        self.assertEqual(r3["token"], 2)

        # 释放后别人可认领；claim_failed 由服务层冲突返回
        service.release(self.store, "t-new", "b", 2)
        r4 = waiter.await_events_or_task(self.store, "c", task="t-new", timeout=0)
        self.assertEqual(r4["reason"], "claimable")
        r5 = waiter.await_events_or_task(self.store, "c", task="t-new", timeout=0, claim=True)
        self.assertEqual(r5["reason"], "claimed")
        self.assertEqual(r5["token"], 3)

        service.result(self.store, "t-new", "c", 3, "做完了")
        # 已完成的任务不算“等活可接”（不需要再认领）
        self.assertEqual(
            waiter.await_events_or_task(self.store, "d", task="t-new", timeout=0)["reason"], "timeout"
        )

    def test_thread_wakes_on_new_event_and_on_release(self):
        out = {}

        def worker():
            out["ev"] = waiter.await_events_or_task(self.store, "b", timeout=5, interval=0.05)

        th = threading.Thread(target=worker)
        th.start()
        time.sleep(0.2)
        service.note(self.store, "a", "来了")
        th.join(timeout=5)
        self.assertFalse(th.is_alive())
        self.assertEqual(out["ev"]["reason"], "events")

        # 任务被占：等对方释放就被唤醒
        service.claim(self.store, "t-wait", "a")
        out2 = {}

        def worker2():
            out2["r"] = waiter.await_events_or_task(
                self.store, "b", task="t-wait", timeout=5, interval=0.05, claim=True
            )

        th2 = threading.Thread(target=worker2)
        th2.start()
        time.sleep(0.2)
        self.assertTrue(th2.is_alive(), "任务还被占着时应继续等")
        service.release(self.store, "t-wait", "a", 1)
        th2.join(timeout=5)
        self.assertFalse(th2.is_alive())
        self.assertEqual(out2["r"]["reason"], "claimed")
        self.assertEqual(out2["r"]["token"], 2)

    def test_cli_await_outputs_and_exit_codes(self):
        # 没有新事件：超时退出码 1
        code, out = self.run_cli("await", "--as", "b", "--timeout", "0")
        self.assertEqual(code, 1, out)
        self.assertIn("等待超时", out)

        # 有新事件：退出码 0
        service.note(self.store, "a", "hello")
        code, out = self.run_cli("await", "--as", "b", "--timeout", "0")
        self.assertEqual(code, 0, out)
        self.assertIn("唤醒", out)
        self.assertIn("hello", out)

        # 等任务可认领（任务不存在）
        code, out = self.run_cli("await", "t-cli", "--as", "b", "--timeout", "0")
        self.assertEqual(code, 0, out)
        self.assertIn("现在可以被 b 认领", out)

        # --claim 直接认领拿到 token
        code, out = self.run_cli("await", "t-cli", "--as", "b", "--timeout", "0", "--claim", "--ttl", "600", "--text", "开工")
        self.assertEqual(code, 0, out)
        self.assertIn("token=1", out)
        self.assertEqual(service.task_state(self.store, "t-cli")["lease"]["actor"], "b")

        # 被别人占着且超时：退出码 1
        code, out = self.run_cli("await", "t-cli", "--as", "c", "--timeout", "0", "--claim")
        self.assertEqual(code, 1, out)
        self.assertIn("等待超时", out)

    def test_cli_await_task_with_custom_out_dir(self):
        from handoff import taskmeta

        custom = self.root + "/自定义成果"
        code, out = self.run_cli("await", "t-out", "--as", "b", "--timeout", "0", "--claim",
                                 "--out-dir", custom)
        self.assertEqual(code, 0, out)
        self.assertIn("token=1", out)
        self.assertEqual(taskmeta.get_out_dir(self.store, "t-out"), str(__import__("pathlib").Path(custom)))


if __name__ == "__main__":
    unittest.main()
