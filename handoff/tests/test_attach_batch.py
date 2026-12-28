# -*- coding: utf-8 -*-
"""后台附件批处理队列（复制 + 提取文字 + 生成附件块、预算、取消、追加、单文件隔离）测试。"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from handoff import attach_batch
from handoff.attach_batch import AttachmentBatch
from handoff.attachments import attachments_dir, list_attachments


class AttachmentBatchTest(unittest.TestCase):
    @staticmethod
    def _drain(batch, timeout=10.0):
        events = []
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                kind, payload = batch.events.get(timeout=0.1)
            except Exception:
                if batch.is_done():
                    break
                continue
            events.append((kind, payload))
            if kind == "done":
                break
        return events

    def test_batch_saves_extracts_and_builds_desc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_dir = root / "t1"
            a = root / "a.txt"
            b = root / "b.md"
            a.write_text("甲文件的内容", encoding="utf-8")
            b.write_text("# 乙文件标题\n\n乙的正文", encoding="utf-8")
            batch = AttachmentBatch("t1", task_dir, [str(a), str(b)], desc_text="已有说明")
            events = self._drain(batch.start())
            kinds = [k for k, _ in events]
            self.assertEqual(kinds, ["begin", "item", "begin", "item", "done"])
            done = events[-1][1]
            self.assertEqual(done["total"], 2)
            self.assertEqual(done["processed"], 2)
            self.assertEqual(done["added"], 2)
            self.assertEqual(done["errors"], [])
            self.assertFalse(done["cancelled"])
            self.assertEqual(done["remaining"], 0)
            self.assertTrue(batch.is_done())
            self.assertFalse(batch.alive())
            # 原件都复制到任务文件夹 attachments 下
            names = sorted(it["name"] for it in list_attachments(task_dir))
            self.assertEqual(names, ["a.txt", "b.md"])
            self.assertEqual((attachments_dir(task_dir) / "a.txt").read_text(encoding="utf-8"), "甲文件的内容")
            # 说明块含原件路径与提取文字
            item1 = events[1][1]
            item2 = events[3][1]
            self.assertIsNone(item1["error"])
            self.assertIn("【附件：a.txt】", item1["block"])
            self.assertIn("甲文件的内容", item1["block"])
            self.assertIn(str(attachments_dir(task_dir) / "a.txt"), item1["block"])
            self.assertTrue(any("已保存原件" in s for s in item1["log"]))
            self.assertTrue(any("加入待发送附件" in s for s in item1["log"]))
            self.assertIn("乙的正文", item2["block"])
            self.assertTrue(item2["block"].startswith("【附件：b.md】"))

    def test_batch_isolates_bad_file_and_keeps_going(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_dir = root / "t2"
            good = root / "好文件.txt"
            good.write_text("可用内容", encoding="utf-8")
            missing = root / "不存在.txt"
            folder = root / "文件夹"
            folder.mkdir()
            batch = AttachmentBatch("t2", task_dir, [str(missing), str(folder), str(good)])
            events = self._drain(batch.start())
            done = events[-1][1]
            self.assertEqual(done["total"], 3)
            self.assertEqual(done["processed"], 3)
            self.assertEqual(done["added"], 1)
            self.assertEqual(len(done["errors"]), 2)
            self.assertTrue(any("不存在.txt" in e and "文件不存在" in e for e in done["errors"]))
            self.assertTrue(any("文件夹" in e for e in done["errors"]))
            items = [p for k, p in events if k == "item"]
            self.assertEqual([it["name"] for it in items], ["不存在.txt", "文件夹", "好文件.txt"])
            self.assertIsNone(items[0]["block"])
            self.assertIsNotNone(items[1]["error"])
            self.assertIn("可用内容", items[2]["block"])
            names = [it["name"] for it in list_attachments(task_dir)]
            self.assertEqual(names, ["好文件.txt"])

    def test_batch_total_budget_truncates_then_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_dir = root / "t3"
            long_file = root / "长文.txt"
            long_file.write_text("长" * 600, encoding="utf-8")
            other = root / "第二个.txt"
            other.write_text("第二个文件内容", encoding="utf-8")
            dest = attachments_dir(task_dir) / "长文.txt"
            header_len = len(f"【附件：长文.txt】\n原件路径：{dest}\n")
            max_total = header_len + 80
            batch = AttachmentBatch("t3", task_dir, [str(long_file), str(other)], desc_text="",
                                    max_total=max_total)
            events = self._drain(batch.start())
            items = [p for k, p in events if k == "item"]
            done = events[-1][1]
            # 第一个文件：截断后不超过预算，并标注达到上限
            self.assertIsNone(items[0]["error"])
            self.assertIn("附件总字数已达", items[0]["block"])
            self.assertLessEqual(len(items[0]["block"]), max_total)
            self.assertGreater(len(items[0]["block"]), max_total - 5, "应尽量用满预算再截断")
            self.assertTrue(any("附件总字数达上限已截断" in s for s in items[0]["log"]))
            # 第二个文件：预算已满，原件保存但写不进附件，报错且不影响批处理结束
            self.assertIsNone(items[1]["block"])
            self.assertIn("附件内容已达", items[1]["error"] or "")
            self.assertIn("字上限", items[1]["error"] or "")
            self.assertEqual(done["added"], 1)
            self.assertEqual(done["processed"], 2)
            self.assertEqual(len(done["errors"]), 1)
            self.assertIn("附件内容已达", done["errors"][0])
            # 原件都还在
            self.assertEqual(sorted(it["name"] for it in list_attachments(task_dir)), ["第二个.txt", "长文.txt"])

    def test_batch_cancel_before_start_and_mid_way(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = []
            for i in range(3):
                p = root / f"f{i}.txt"
                p.write_text(f"内容{i}", encoding="utf-8")
                files.append(str(p))
            # 1) 启动前就取消：一个文件也不处理
            b1 = AttachmentBatch("t4", root / "t4", files)
            b1.cancel()
            ev1 = self._drain(b1.start())
            self.assertEqual([k for k, _ in ev1], ["done"])
            d1 = ev1[0][1]
            self.assertTrue(d1["cancelled"])
            self.assertEqual(d1["processed"], 0)
            self.assertEqual(d1["added"], 0)
            self.assertEqual(d1["remaining"], 3)
            self.assertEqual(d1["total"], 3)
            self.assertFalse(list_attachments(root / "t4"))
            # 已取消/已结束后再追加返回 0
            self.assertEqual(b1.add_paths([str(root / "f0.txt")]), 0)

            # 2) 处理到第一个文件提取文字时取消：保留原件，当前文件未加入附件，其余跳过
            b2 = AttachmentBatch("t5", root / "t5", files)
            calls = []

            def fake_extract(path, max_chars=None, cancel=None, **kw):
                calls.append(path)
                b2.cancel()
                return {"ok": False, "text": "", "cancelled": True, "error": "已取消", "total_chars": 0}

            with mock.patch.object(attach_batch, "extract_document_text", side_effect=fake_extract):
                ev2 = self._drain(b2.start())
            d2 = ev2[-1][1]
            self.assertTrue(d2["cancelled"])
            self.assertEqual(d2["processed"], 1)
            self.assertEqual(d2["added"], 0)
            self.assertEqual(d2["remaining"], 2)
            self.assertEqual(len(calls), 1)
            item = [p for k, p in ev2 if k == "item"][0]
            self.assertTrue(item["cancelled"])
            self.assertIsNone(item["block"])
            self.assertTrue(any("已取消提取" in s for s in item["log"]))
            # 已保存的原件保留
            self.assertEqual([it["name"] for it in list_attachments(root / "t5")], ["f0.txt"])

    def test_add_paths_while_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_dir = root / "t6"
            f1 = root / "one.txt"
            f2 = root / "two.txt"
            f1.write_text("第一个", encoding="utf-8")
            f2.write_text("第二个", encoding="utf-8")
            started = threading.Event()
            release = threading.Event()
            real_extract = attach_batch.extract_document_text

            def slow_extract(path, *a, **kw):
                if not started.is_set():
                    started.set()
                    release.wait(5.0)
                return real_extract(path, *a, **kw)

            batch = AttachmentBatch("t6", task_dir, [str(f1)])
            with mock.patch.object(attach_batch, "extract_document_text", side_effect=slow_extract):
                batch.start()
                self.assertTrue(started.wait(5.0), "后台线程应开始处理第一个文件")
                self.assertFalse(batch.is_done())
                self.assertEqual(batch.add_paths([str(f2)]), 1)
                release.set()
                events = self._drain(batch)
            items = [p for k, p in events if k == "item"]
            done = events[-1][1]
            self.assertEqual(done["total"], 2)
            self.assertEqual(done["processed"], 2)
            self.assertEqual(done["added"], 2)
            self.assertEqual(done["errors"], [])
            self.assertEqual([it["name"] for it in items], ["one.txt", "two.txt"])
            self.assertEqual(items[1]["index"], 2)
            self.assertEqual(items[1]["total"], 2)
            self.assertIn("第二个", items[1]["block"])
            # 处理完成后追加无效
            self.assertEqual(batch.add_paths([str(f1)]), 0)


if __name__ == "__main__":
    unittest.main()
