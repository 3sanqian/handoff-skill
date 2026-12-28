# -*- coding: utf-8 -*-
"""附件原件保存测试：原样复制到 <task_dir>/attachments/，同名冲突改名、同内容复用。"""
import tempfile
import unittest
from pathlib import Path

from handoff.attachments import ATTACH_DIR_NAME, attachments_dir, save_attachment


class AttachmentsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.task_dir = self.root / "任务A"
        self.src_dir = self.root / "src"
        self.src_dir.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_copies_original_file_unchanged_into_task_attachments(self):
        data = bytes(range(256)) * 10 + b"\x00\xffPK\x03\x04"
        src = self.src_dir / "报告 2026.docx"
        src.write_bytes(data)
        res = save_attachment(self.task_dir, src)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["copied"])
        self.assertFalse(res["reused"])
        self.assertEqual(res["name"], "报告 2026.docx")
        dst = Path(res["path"])
        self.assertEqual(dst.parent, self.task_dir / ATTACH_DIR_NAME)
        self.assertEqual(dst.name, "报告 2026.docx")
        self.assertEqual(dst.read_bytes(), data)
        self.assertEqual(res["size"], len(data))
        self.assertEqual(attachments_dir(self.task_dir), self.task_dir / "attachments")

    def test_same_name_different_content_gets_numbered_copy(self):
        p1 = self.src_dir / "a.txt"
        p1.write_text("第一份", encoding="utf-8")
        r1 = save_attachment(self.task_dir, p1)
        self.assertTrue(r1["copied"])
        p1.write_text("第二份不同内容", encoding="utf-8")
        r2 = save_attachment(self.task_dir, p1)
        self.assertTrue(r2["copied"], r2)
        self.assertNotEqual(r1["path"], r2["path"])
        self.assertEqual(Path(r2["path"]).name, "a (2).txt")
        self.assertEqual(Path(r1["path"]).read_text(encoding="utf-8"), "第一份")
        self.assertEqual(Path(r2["path"]).read_text(encoding="utf-8"), "第二份不同内容")
        p1.write_text("第三份", encoding="utf-8")
        r3 = save_attachment(self.task_dir, p1)
        self.assertEqual(Path(r3["path"]).name, "a (3).txt")

    def test_same_name_same_content_is_reused(self):
        p = self.src_dir / "相同.bin"
        p.write_bytes(b"abc" * 100)
        r1 = save_attachment(self.task_dir, p)
        r2 = save_attachment(self.task_dir, p)
        self.assertTrue(r1["copied"])
        self.assertTrue(r2["ok"], r2)
        self.assertTrue(r2["reused"])
        self.assertFalse(r2["copied"])
        self.assertEqual(r1["path"], r2["path"])
        files = list((self.task_dir / ATTACH_DIR_NAME).iterdir())
        self.assertEqual(len(files), 1)

    def test_file_already_inside_attachments_is_reused_without_copy(self):
        folder = self.task_dir / ATTACH_DIR_NAME
        folder.mkdir(parents=True)
        p = folder / "已在.txt"
        p.write_text("已有附件", encoding="utf-8")
        res = save_attachment(self.task_dir, p)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["reused"])
        self.assertFalse(res["copied"])
        self.assertEqual(Path(res["path"]).resolve(), p.resolve())

    def test_missing_and_directory_and_too_large(self):
        r1 = save_attachment(self.task_dir, self.src_dir / "不存在.pdf")
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["error"], "文件不存在")
        r2 = save_attachment(self.task_dir, self.src_dir)
        self.assertFalse(r2["ok"])
        self.assertIn("不是文件", r2["error"])
        p = self.src_dir / "大.bin"
        p.write_bytes(b"x" * 100)
        r3 = save_attachment(self.task_dir, p, max_bytes=10)
        self.assertFalse(r3["ok"])
        self.assertIn("文件太大", r3["error"])
        self.assertFalse((self.task_dir / ATTACH_DIR_NAME).exists())

    def test_odd_name_is_sanitized_and_multiple_formats_keep_extension(self):
        for name in ("demo.tar.gz", "数据 (终版).xlsx", "a.b.c"):
            with self.subTest(name=name):
                p = self.src_dir / name
                p.write_bytes(name.encode("utf-8"))
                r = save_attachment(self.task_dir, p)
                self.assertTrue(r["ok"], r)
                self.assertEqual(Path(r["path"]).name, name)
                self.assertEqual(Path(r["path"]).read_bytes(), name.encode("utf-8"))

    def test_list_and_remove_attachments(self):
        from handoff.attachments import list_attachments, remove_attachment

        self.assertEqual(list_attachments(self.task_dir), [])
        a = self.src_dir / "甲.txt"
        a.write_text("A", encoding="utf-8")
        b = self.src_dir / "乙.bin"
        b.write_bytes(b"B" * 2048)
        save_attachment(self.task_dir, a)
        save_attachment(self.task_dir, b)
        items = list_attachments(self.task_dir)
        self.assertEqual([x["name"] for x in items], ["乙.bin", "甲.txt"])
        self.assertEqual(items[0]["size"], 2048)
        self.assertTrue(all(Path(x["path"]).is_file() and x["mtime"] > 0 for x in items))

        # 只允许删 attachments 目录里的普通文件
        outside = self.src_dir / "外.txt"
        outside.write_text("x", encoding="utf-8")
        bad = remove_attachment(self.task_dir, str(outside))
        self.assertFalse(bad["ok"])
        self.assertIn("attachments", bad["error"])
        self.assertTrue(outside.exists())
        bad2 = remove_attachment(self.task_dir, "..")
        self.assertFalse(bad2["ok"])

        ok = remove_attachment(self.task_dir, "甲.txt")  # 可直接传文件名
        self.assertTrue(ok["ok"], ok)
        self.assertFalse((self.task_dir / ATTACH_DIR_NAME / "甲.txt").exists())
        self.assertEqual([x["name"] for x in list_attachments(self.task_dir)], ["乙.bin"])
        again = remove_attachment(self.task_dir, "甲.txt")
        self.assertFalse(again["ok"])
        self.assertIn("不存在", again["error"])

    def test_save_with_cancel_before_and_during_copy(self):
        p = self.src_dir / "大文件.bin"
        p.write_bytes(b"x" * (3 * 1024 * 1024 + 10))
        r = save_attachment(self.task_dir, p, cancel=lambda: True)
        self.assertFalse(r["ok"])
        self.assertTrue(r["cancelled"])
        self.assertEqual(r["error"], "已取消")
        self.assertFalse((self.task_dir / ATTACH_DIR_NAME / "大文件.bin").exists())

        calls = {"n": 0}

        def cancel_after_two():
            calls["n"] += 1
            return calls["n"] >= 2

        r2 = save_attachment(self.task_dir, p, cancel=cancel_after_two)
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["cancelled"])
        self.assertFalse((self.task_dir / ATTACH_DIR_NAME / "大文件.bin").exists(), "取消后应删掉没拷完的半成品")


if __name__ == "__main__":
    unittest.main()
