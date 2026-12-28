"""乱码修复工具测试。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from handoff import cli
from handoff.events import Store
from handoff.repair import repair_mojibake, repair_store

ORIG = "检查联合工具"
BAD_LATIN = ORIG.encode("utf-8").decode("latin-1")  # æ£\x80æ\x9f¥... 形态
BAD_GBK_LOSSY = ORIG.encode("utf-8").decode("gbk", errors="replace")  # 含 U+FFFD，丢字节


class RepairTest(unittest.TestCase):
    def test_repair_mojibake_roundtrip(self):
        # UTF-8 被当 latin-1 解码 -> 精确还原
        self.assertEqual(repair_mojibake(BAD_LATIN), ORIG)
        # 混在 ASCII/JSON 里也能整体还原
        self.assertEqual(repair_mojibake('{"last_dir": "' + BAD_LATIN + '"}'), '{"last_dir": "' + ORIG + '"}')
        # 丢字节（U+FFFD）的乱码不瞎改，原样返回
        self.assertEqual(repair_mojibake(BAD_GBK_LOSSY), BAD_GBK_LOSSY)
        # 正常文本一律不动
        for s in ("", "abc", "123", "检查联合工具", "artifacts/检查联合工具-thread.md", "café 已经是正常文本"):
            self.assertEqual(repair_mojibake(s), s)

    def test_repair_store_fixes_dirty_data_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            store = Store(root)
            ev = store.events / "workbuddy.jsonl"
            dirty_line = json.dumps(
                {"v": 1, "seq": 1, "ts": "2026-12-25T19:17:55+08:00", "actor": "workbuddy",
                 "type": "claim", "task": BAD_LATIN, "token": 1, "ttl": 900, "text": BAD_LATIN},
                ensure_ascii=False,
            )
            clean_line = json.dumps(
                {"v": 1, "seq": 2, "ts": "2026-12-25T19:18:00+08:00", "actor": "workbuddy",
                 "type": "note", "task": "正常任务", "text": "正常文本"},
                ensure_ascii=False,
            )
            dirty_text = dirty_line + "\n" + clean_line + "\n"
            ev.write_text(dirty_text, encoding="utf-8")
            digest = store.views / "digest.md"
            digest.write_text(f"# 任务状态\n\n- {BAD_LATIN}: 已完成\n", encoding="utf-8")
            gs = root / "gui_state.json"
            gs_dirty = '{"theme": "dark", "last_dir": "C:/Users/user/Desktop/' + BAD_LATIN + '"}'
            gs.write_text(gs_dirty, encoding="utf-8")

            # 演练：不改任何文件、不备份
            rep0 = repair_store(store, gui_state_path=gs, dry_run=True)
            self.assertEqual(rep0["changed"], ["events/workbuddy.jsonl", "views/digest.md", str(gs)])
            self.assertIsNone(rep0["backup"])
            self.assertEqual(ev.read_text(encoding="utf-8"), dirty_text)
            self.assertEqual(gs.read_text(encoding="utf-8"), gs_dirty)

            # 正式修复：先备份再改
            rep = repair_store(store, gui_state_path=gs)
            self.assertEqual(rep["changed"], ["events/workbuddy.jsonl", "views/digest.md", str(gs)])
            backup = Path(rep["backup"])
            self.assertEqual((backup / "events" / "workbuddy.jsonl").read_text(encoding="utf-8"), dirty_text)
            self.assertEqual((backup / "gui_state.json").read_text(encoding="utf-8"), gs_dirty)

            text = ev.read_text(encoding="utf-8")
            self.assertIn(ORIG, text)
            self.assertNotIn("æ", text)
            self.assertIn("正常文本", text)
            self.assertIn(ORIG, digest.read_text(encoding="utf-8"))
            fixed_state = json.loads(gs.read_text(encoding="utf-8"))
            self.assertEqual(fixed_state["last_dir"], "C:/Users/user/Desktop/" + ORIG)

            # 再跑一遍：全部干净，不再改动
            rep2 = repair_store(store, gui_state_path=gs)
            self.assertEqual(rep2["changed"], [])
            self.assertEqual(rep2["unresolved"], [])

            # 丢字节的乱码只报告、不自动改
            ev.write_text(
                json.dumps({"v": 1, "seq": 3, "ts": "2026-12-25T19:19:00+08:00", "actor": "workbuddy",
                            "type": "note", "task": "x", "text": BAD_GBK_LOSSY}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            rep3 = repair_store(store, gui_state_path=gs)
            self.assertEqual(rep3["changed"], [])
            self.assertEqual(rep3["unresolved"], [".handoff/events/workbuddy.jsonl"])


if __name__ == "__main__":
    unittest.main()
