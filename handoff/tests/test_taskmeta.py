# -*- coding: utf-8 -*-
"""任务元数据（工作目录 .handoff/taskmeta/）：产物位置读写、默认清除、不串任务、与线程/调度配合。"""
import tempfile
import unittest
from pathlib import Path

from handoff import taskmeta
from handoff.events import Store
from handoff.runners import default_out_dir, ensure_out_dir, resolve_out_dir, run_task, thread_path


class TaskMetaTest(unittest.TestCase):
    def test_set_get_clear_and_all_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.init_layout()
            self.assertEqual(taskmeta.get_out_dir(store, "t-a"), "")
            taskmeta.set_out_dir(store, "t-a", r"D:\成果\t-a")
            self.assertEqual(taskmeta.get_out_dir(store, "t-a"), r"D:\成果\t-a")
            self.assertTrue(taskmeta.meta_path(store, "t-a").is_file())
            self.assertEqual(taskmeta.get_out_dir(store, "t-b"), "")
            taskmeta.set_out_dir(store, "t-b", "/x/y")
            taskmeta.update_meta(store, "t-b", note="hi")
            self.assertEqual(taskmeta.get_out_dir(store, "t-b"), "/x/y")
            self.assertEqual(taskmeta.all_meta(store)["t-b"].get("note"), "hi")
            taskmeta.set_out_dir(store, "t-a", None)
            self.assertFalse(taskmeta.meta_path(store, "t-a").is_file(), "清空后元数据文件应删除")
            taskmeta.set_out_dir(store, "t-b", "")
            self.assertEqual(taskmeta.get_out_dir(store, "t-b"), "")
            self.assertEqual(taskmeta.load_meta(store, "t-b").get("note"), "hi", "只清 out_dir，不动其它字段")
            taskmeta.clear_meta(store, "t-b")
            self.assertEqual(taskmeta.load_meta(store, "t-b"), {})
            # 没有元数据目录时 all_meta 返回 {}
            store2 = Store(Path(tmp) / "nope")
            store2.base.mkdir(parents=True)
            self.assertEqual(taskmeta.all_meta(store2), {})

    def test_meta_file_belongs_to_exact_task_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.init_layout()
            # 文件名转义后可能撞名（"a b" 和 "a_b"）：只认文件里记的任务名，不能把别人的产物位置套过来
            p = taskmeta.meta_path(store, "a b")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{"task": "a_b", "out_dir": "D:\\\\other"}', encoding="utf-8")
            # "a b" 和 "a_b" 转义后撞到同一个文件名：只认文件里记着的任务名，不能把 a_b 的产物位置套给 a b
            self.assertEqual(taskmeta.get_out_dir(store, "a b"), "")
            self.assertEqual(taskmeta.get_out_dir(store, "a_b"), "D:\\other")
            self.assertEqual(set(taskmeta.all_meta(store)), {"a_b"})
            # 坏 JSON 不崩
            taskmeta.meta_path(store, "bad").write_text("{not json", encoding="utf-8")
            self.assertEqual(taskmeta.load_meta(store, "bad"), {})

    def test_ensure_out_dir_records_and_resolves_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = str(Path(tmp).resolve())
            store = Store(tmp)
            store.init_layout()
            other = Path(tmp) / "自定义成果"
            d = ensure_out_dir(store, "t1", str(other))
            self.assertEqual(d, other)
            self.assertTrue(other.is_dir())
            self.assertEqual(taskmeta.get_out_dir(store, "t1"), str(other))
            # 不显式给 out_dir 时按元数据解析（其它工具/命令行 run 都走同一份）
            self.assertEqual(resolve_out_dir(store, "t1"), other)
            self.assertEqual(thread_path(store, "t1"), other / "t1-thread.md")
            # 另一个任务不受影响，仍走默认 <工作目录>/<任务名>/
            self.assertEqual(resolve_out_dir(store, "t2"), default_out_dir(store, "t2"))
            self.assertEqual(thread_path(store, "t2"), default_out_dir(store, "t2") / "t2-thread.md")
            # 显式给回默认位置 = 恢复默认（清掉元数据）
            d2 = ensure_out_dir(store, "t1", str(default_out_dir(store, "t1")))
            self.assertEqual(d2, default_out_dir(store, "t1"))
            self.assertEqual(taskmeta.get_out_dir(store, "t1"), "")
            self.assertEqual(resolve_out_dir(store, "t1"), default_out_dir(store, "t1"))
            # 相对路径按工作目录解析并记下
            d3 = ensure_out_dir(store, "t3", "relative-out")
            self.assertEqual(d3, Path(tmp) / "relative-out")
            self.assertEqual(taskmeta.get_out_dir(store, "t3"), str(Path(tmp) / "relative-out"))

    def test_run_task_without_out_dir_uses_recorded_metadata(self):
        import json
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root)
            store.init_layout()
            (root / "runners.json").write_text(json.dumps({
                "runners": {
                    "echo": {
                        "type": "command",
                        "argv": [sys.executable, "-c", "import sys; sys.stdin.read(); print('【结论】元数据目录生效')"],
                        "prompt_via": "stdin",
                        "timeout": 20,
                    }
                }
            }, ensure_ascii=False), encoding="utf-8")
            other = root / "成果位置"
            ensure_out_dir(store, "t-meta", str(other))
            info = run_task(store, "t-meta", "echo", desc="元数据目录", actor="echo", log=lambda *a: None)
            self.assertTrue((other / "t-meta-thread.md").is_file(), "没显式给 out_dir 时应写进元数据记的文件夹")
            self.assertFalse((root / "t-meta" / "t-meta-thread.md").exists())
            self.assertIn("成果位置", info["artifact"])
            self.assertIn("元数据目录生效", (other / "t-meta-thread.md").read_text(encoding="utf-8"))
            # 再跑一轮（不带 out_dir）：仍在元数据目录继续追加，不会跑到默认文件夹去
            run_task(store, "t-meta", "echo", desc="第二轮", actor="echo", log=lambda *a: None)
            text = (other / "t-meta-thread.md").read_text(encoding="utf-8")
            self.assertIn("第二轮", text)
            self.assertFalse((root / "t-meta" / "t-meta-thread.md").exists())


if __name__ == "__main__":
    unittest.main()
