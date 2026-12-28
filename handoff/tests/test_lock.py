# -*- coding: utf-8 -*-
"""锁加固测试：系统字节锁互斥/超时/持有者信息；回退文件锁（O_EXCL）的 token 校验与死进程回收。"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from handoff import events
from handoff.events import HandoffError, Store, read_lock_owner


class LockTest(unittest.TestCase):
    def test_lock_is_exclusive_reports_owner_and_ignores_legacy_leftover(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.init_layout()
            # 旧版锁升级：残留的旧文本锁文件（O_EXCL 时代留下的）不挡新锁，直接就能拿到
            store.lockfile.write_text("12345 1700000000.000", encoding="utf-8")
            info = {}
            ready = threading.Event()

            def holder():
                with store.lock(timeout=5.0) as lk:
                    info["token"] = lk.token
                    info["kind"] = lk.kind
                    info["owner"] = read_lock_owner(store.lockfile)
                    ready.set()
                    time.sleep(0.3)

            t = threading.Thread(target=holder)
            t.start()
            self.assertTrue(ready.wait(3), "应能立刻拿到锁（不被旧格式残留挡住）")
            self.assertEqual(info["kind"], "os")
            self.assertEqual(info["owner"].get("pid"), os.getpid())
            self.assertEqual(info["owner"].get("token"), info["token"])
            self.assertIn("time", info["owner"])
            # 被占用时其它线程拿不到：超时报「拿不到锁」并带持有者 pid/token 提示
            with self.assertRaises(HandoffError) as cm:
                with store.lock(timeout=0.1):
                    pass
            msg = str(cm.exception)
            self.assertIn("拿不到锁", msg)
            self.assertIn(f"pid={os.getpid()}", msg)
            self.assertIn(info["token"][:8], msg)
            t.join(3)
            # 释放后能正常拿到，且上一次的持有者信息已清掉
            self.assertNotIn("token", read_lock_owner(store.lockfile))
            with store.lock(timeout=1.0) as lk2:
                self.assertEqual(read_lock_owner(store.lockfile).get("token"), lk2.token)

    def test_lock_serializes_read_modify_write_across_threads(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.init_layout()
            counter = Path(tmp) / "counter.txt"
            counter.write_text("0", encoding="utf-8")
            active = {"now": 0, "max": 0}
            guard = threading.Lock()
            errors = []

            def worker():
                try:
                    for _ in range(8):
                        with store.lock(timeout=10.0):
                            with guard:
                                active["now"] += 1
                                active["max"] = max(active["max"], active["now"])
                            n = int(counter.read_text(encoding="utf-8"))
                            time.sleep(0.005)
                            counter.write_text(str(n + 1), encoding="utf-8")
                            with guard:
                                active["now"] -= 1
                except Exception as ex:  # pragma: no cover
                    errors.append(repr(ex))

            ts = [threading.Thread(target=worker) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(15)
            self.assertEqual(errors, [])
            self.assertEqual(active["max"], 1, "同一时刻只能有一个线程持有锁")
            self.assertEqual(int(counter.read_text(encoding="utf-8")), 16)

    def test_fallback_file_lock_dead_pid_token_and_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.init_layout()
            lockfile = store.lockfile
            # 1) 死进程留下的锁：查 PID 已不在，马上回收（不用等 stale）
            dead = {"pid": 99999999, "time": time.time(), "token": "deadbeef"}
            lockfile.write_text(json.dumps(dead), encoding="utf-8")
            with mock.patch.object(events, "msvcrt", None):
                with store.lock(timeout=2.0) as lk:
                    self.assertEqual(lk.kind, "file")
                    self.assertEqual(read_lock_owner(lockfile).get("token"), lk.token)
                self.assertFalse(lockfile.exists(), "回退锁释放后应删掉自己的锁文件")
            # 2) 活进程（本进程 pid）持有：没超过 stale 不抢，超时报错且不动别人的锁
            alive = {"pid": os.getpid(), "time": time.time(), "token": "alive-token"}
            lockfile.write_text(json.dumps(alive), encoding="utf-8")
            with mock.patch.object(events, "msvcrt", None):
                with self.assertRaises(HandoffError) as cm:
                    with store.lock(timeout=0.15, stale=30.0):
                        pass
                self.assertIn("拿不到锁", str(cm.exception))
                self.assertIn("alive-to", str(cm.exception))
                self.assertEqual(read_lock_owner(lockfile).get("token"), "alive-token")
                self.assertTrue(lockfile.exists())
                # 超过 stale 才回收（token 仍是同一个才删）
                old = time.time() - 60
                os.utime(lockfile, (old, old))
                with store.lock(timeout=1.0, stale=30.0) as lk2:
                    self.assertEqual(read_lock_owner(lockfile).get("token"), lk2.token)
                self.assertFalse(lockfile.exists())
            # 3) 释放时锁已经被别人换成新 token：不能删别人的锁
            with mock.patch.object(events, "msvcrt", None):
                lk3 = store.lock(timeout=1.0)
                lk3.__enter__()
                other = {"pid": os.getpid(), "time": time.time(), "token": "stolen-by-other"}
                lockfile.write_text(json.dumps(other), encoding="utf-8")
                lk3.__exit__(None, None, None)
                self.assertTrue(lockfile.exists(), "token 不是自己的就不该删锁文件")
                self.assertEqual(read_lock_owner(lockfile).get("token"), "stolen-by-other")
            # 4) 回退模式也照常能拿/放（无残留）
            lockfile.unlink()
            with mock.patch.object(events, "msvcrt", None):
                with store.lock(timeout=1.0) as lk4:
                    self.assertEqual(read_lock_owner(lockfile).get("token"), lk4.token)
                self.assertFalse(lockfile.exists())

    def test_lock_temp_files_cleanup_and_owner_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.init_layout()
            for _ in range(5):
                with store.lock(timeout=2.0):
                    pass
            self.assertEqual(read_lock_owner(store.lockfile), {})
            # 系统锁文件允许保留（下次继续用），但不能留下乱七八糟的临时文件
            leftovers = [p.name for p in store.base.iterdir() if p.name not in (".lock", "events", "cursors", "views", "archive")]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
