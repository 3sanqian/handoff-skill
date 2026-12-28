# -*- coding: utf-8 -*-
"""改动前自动备份（handoff/backup.py）测试。"""
import tempfile
import unittest
from pathlib import Path

from handoff.backup import BACKUP_DIR_NAME, backup_files


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".handoff").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_existing_file_keeps_relative_path_and_content(self):
        src = self.root / "src" / "a.txt"
        src.parent.mkdir()
        src.write_text("原始内容", encoding="utf-8")
        res = backup_files(self.root, "t-1", [str(src), "src/a.txt"], stamp="20261227-120000")
        out_dir = self.root / ".handoff" / BACKUP_DIR_NAME / "20261227-120000-t-1"
        self.assertEqual(res["dir"], out_dir)
        self.assertEqual(len(res["backed"]), 1)  # 同一文件（绝对/相对路径）只备份一次
        self.assertEqual(res["skipped"], [])
        dest = out_dir / "src" / "a.txt"
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.read_text(encoding="utf-8"), "原始内容")

        # 相对路径按工作目录解析；内容在允许写之前保持不变
        src2 = self.root / "b.txt"
        src2.write_text("B", encoding="utf-8")
        res2 = backup_files(self.root, "t-2", ["b.txt"])
        self.assertEqual(len(res2["backed"]), 1)
        self.assertIn("-t-2", res2["dir"].name)
        self.assertTrue((res2["dir"] / "b.txt").is_file())

    def test_missing_new_file_and_directory_are_skipped(self):
        (self.root / "adir").mkdir()
        res = backup_files(self.root, "t", [str(self.root / "new.txt"), str(self.root / "adir"), "", "  "])
        self.assertIsNone(res["dir"])
        self.assertEqual(res["backed"], [])
        reasons = dict(res["skipped"])
        self.assertIn("不存在", reasons[str(self.root / "new.txt")])
        self.assertIn("不是普通文件", reasons[str(self.root / "adir")])
        self.assertFalse((self.root / ".handoff" / BACKUP_DIR_NAME).exists())

    def test_outside_root_file_goes_under_outside_dir(self):
        with tempfile.TemporaryDirectory() as other:
            p = Path(other) / "外.txt"
            p.write_text("外部", encoding="utf-8")
            res = backup_files(self.root, "t-out", [str(p)], stamp="20261227-1")
            self.assertEqual(len(res["backed"]), 1)
            dests = [d for d in res["dir"].rglob("外.txt") if "_outside" in d.parts]
            self.assertEqual(len(dests), 1, list(res["dir"].rglob("*")))
            self.assertEqual(dests[0].read_text(encoding="utf-8"), "外部")

    def test_oversize_file_skipped_with_reason(self):
        big = self.root / "big.bin"
        big.write_bytes(b"x" * 100)
        res = backup_files(self.root, "t", [str(big)], max_bytes=10)
        self.assertIsNone(res["dir"])
        self.assertEqual(len(res["skipped"]), 1)
        self.assertIn("太大", res["skipped"][0][1])
        # 上限内的另一个文件照常备份（单个失败不影响其它文件）
        small = self.root / "small.txt"
        small.write_text("ok", encoding="utf-8")
        res2 = backup_files(self.root, "t", [str(big), str(small)], max_bytes=10)
        self.assertEqual(len(res2["backed"]), 1)
        self.assertEqual(res2["backed"][0][0], small.resolve())


if __name__ == "__main__":
    unittest.main()
