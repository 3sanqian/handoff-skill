# -*- coding: utf-8 -*-
"""并发测试：多线程同时抢同一任务只允许一个成功；并行写不同任务事件不丢不坏。"""
import json
import tempfile
import threading
import unittest
from pathlib import Path

from handoff import service
from handoff.derive import fold
from handoff.events import Store, load_all, scan_jsonl


class ConcurrencyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def test_concurrent_claim_same_task_only_one_wins(self):
        n = 12
        barrier = threading.Barrier(n)
        results = []
        lock = threading.Lock()

        def worker(i):
            barrier.wait()
            res = service.claim(self.store, "t-race", f"w{i}", ttl=600, text=f"w{i} 来抢")
            with lock:
                results.append(res)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertFalse(any(t.is_alive() for t in threads))
        oks = [r for r in results if r.get("ok")]
        self.assertEqual(len(oks), 1, [r.get("message") for r in results])
        self.assertEqual(len([r for r in results if r.get("code") == service.CONFLICT]), n - 1)
        st = service.task_state(self.store, "t-race")
        self.assertEqual(st["status"], "active")
        self.assertEqual(st["lease"]["actor"], oks[0]["actor"])
        self.assertEqual(st["lease"]["token"], 1)
        # 事件只有一条 claim
        claims = [e for evs in load_all(self.store).values() for e in evs if e.get("type") == "claim"]
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["actor"], oks[0]["actor"])

    def test_parallel_tasks_independent_and_event_files_valid(self):
        n = 8
        barrier = threading.Barrier(n)
        errors = []

        def worker(i):
            try:
                task = f"t-par-{i}"
                barrier.wait()
                r = service.claim(self.store, task, f"tool{i}", text=f"任务 {i}")
                assert r["ok"], r
                service.heartbeat(self.store, task, f"tool{i}", r["token"])
                for k in range(3):
                    assert service.note(self.store, f"tool{i}", f"进展 {i}-{k}", task=task)["ok"]
                assert service.result(self.store, task, f"tool{i}", r["token"], f"完成 {i}")["ok"]
            except Exception as ex:  # noqa
                errors.append(repr(ex))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [])
        state = fold(load_all(self.store))
        for i in range(n):
            st = state["tasks"][f"t-par-{i}"]
            self.assertEqual(st["status"], "done", f"t-par-{i}")
            self.assertEqual(st["result"]["text"], f"完成 {i}")
        # 每个事件文件都合法：seq 升序不重复、每行可解析
        by = load_all(self.store)
        self.assertEqual(len(by), n)
        for actor, evs in by.items():
            seqs = [int(e["seq"]) for e in evs]
            self.assertEqual(seqs, sorted(seqs), actor)
            self.assertEqual(len(seqs), len(set(seqs)), actor)
            for p in self.store.events.glob("*.jsonl"):
                evs_parsed, bad = scan_jsonl(p)
                self.assertEqual(bad, 0, p.name)
        # 总事件数 = n * (claim + heartbeat + result + 3 note)
        total = sum(len(v) for v in by.values())
        self.assertEqual(total, n * 6)

    def test_concurrent_notes_same_actor_no_lost_events(self):
        n_threads, n_notes = 6, 10
        barrier = threading.Barrier(n_threads)
        lock = threading.Lock()
        fails = []

        def worker(tid):
            barrier.wait()
            for k in range(n_notes):
                try:
                    r = service.note(self.store, f"actor{tid}", f"消息 {tid}-{k}")
                    if not r.get("ok"):
                        with lock:
                            fails.append(r)
                except Exception as ex:  # noqa
                    with lock:
                        fails.append(repr(ex))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(fails, [])
        by = load_all(self.store)
        total = sum(len(v) for v in by.values())
        self.assertEqual(total, n_threads * n_notes)
        for actor, evs in by.items():
            seqs = sorted(int(e["seq"]) for e in evs)
            self.assertEqual(seqs, list(range(1, n_notes + 1)), actor)
            for e in evs:
                self.assertTrue(e.get("text", "").startswith("消息 "))

    def test_inbox_cursor_is_per_actor_under_parallel_reads(self):
        for i in range(5):
            service.note(self.store, "a", f"广播 {i}")
        inboxes = {}

        def worker(actor):
            inboxes[actor] = service.inbox(self.store, actor)["new_count"]

        threads = [threading.Thread(target=worker, args=(f"r{i}",)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(set(inboxes.values()), {5})
        # 每个读者的游标独立保存
        for i in range(6):
            cur = self.store.cursors / f"r{i}.json"
            self.assertTrue(cur.is_file(), cur)
            data = json.loads(cur.read_text(encoding="utf-8"))
            self.assertEqual((data.get("cursors") or {}).get("a"), 5)


if __name__ == "__main__":
    unittest.main()
