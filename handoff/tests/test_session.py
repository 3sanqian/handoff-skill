# -*- coding: utf-8 -*-
"""会话续聊：runners.json keep_session、taskmeta 里的会话 id、run_task 第二次自动带上续聊。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from handoff import runners, taskmeta
from handoff.events import Store


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def test_taskmeta_session_helpers(self):
        self.assertEqual(taskmeta.get_session(self.store, "t1", "wb"), "")
        taskmeta.set_session(self.store, "t1", "wb", "sid-1")
        taskmeta.set_session(self.store, "t1", "dsh", "sid-2")
        self.assertEqual(taskmeta.get_session(self.store, "t1", "wb"), "sid-1")
        self.assertEqual(taskmeta.get_session(self.store, "t1", "dsh"), "sid-2")
        # 不影响同一任务别的元数据字段
        taskmeta.set_out_dir(self.store, "t1", "/tmp/out")
        taskmeta.set_session(self.store, "t1", "wb", "sid-3")
        self.assertEqual(taskmeta.get_out_dir(self.store, "t1"), "/tmp/out")
        self.assertEqual(taskmeta.get_session(self.store, "t1", "wb"), "sid-3")
        # 清掉单个工具 / 清掉全部会话，保留其它字段
        taskmeta.set_session(self.store, "t1", "wb", None)
        self.assertEqual(taskmeta.get_session(self.store, "t1", "wb"), "")
        self.assertEqual(taskmeta.get_session(self.store, "t1", "dsh"), "sid-2")
        taskmeta.clear_sessions(self.store, "t1")
        self.assertEqual(taskmeta.get_session(self.store, "t1", "dsh"), "")
        self.assertEqual(taskmeta.get_out_dir(self.store, "t1"), "/tmp/out")
        self.assertNotIn("sessions", taskmeta.load_meta(self.store, "t1"))
        # 没有会话也没有 out_dir 时元数据文件会被删
        taskmeta.set_out_dir(self.store, "t1", None)
        self.assertFalse(taskmeta.meta_path(self.store, "t1").is_file())

    def test_save_runner_keep_session_flag(self):
        clean = runners.save_runner(self.store, "wb2", {
            "type": "workbuddy", "permission_mode": "default", "timeout": 60, "keep_session": True,
        })
        self.assertTrue(clean.get("keep_session"))
        clean2 = runners.save_runner(self.store, "wb3", {
            "type": "workbuddy", "permission_mode": "default", "timeout": 60,
        })
        self.assertNotIn("keep_session", clean2)
        data = runners.load_runners(self.store)
        self.assertTrue(data["runners"]["wb2"].get("keep_session"))
        self.assertNotIn("keep_session", data["runners"]["wb3"])

    def test_run_task_passes_and_persists_session_when_keep_session(self):
        (self.root / "runners.json").write_text(json.dumps({"runners": {
            "wb": {"type": "workbuddy", "home": "", "permission_mode": "default", "model": "",
                   "timeout": 60, "keep_session": True},
            "wb2": {"type": "workbuddy", "home": "", "permission_mode": "default", "model": "",
                    "timeout": 60},
        }}, ensure_ascii=False), encoding="utf-8")
        seen = []

        def fake_exec(cfg, prompt, cwd, timeout, session_id=None, on_session=None, **kw):
            seen.append({"session_id": session_id, "has_cb": on_session is not None})
            if on_session is not None:
                on_session("s-42")
            return "【结论】续聊完成"

        with mock.patch.object(runners, "execute_runner", side_effect=fake_exec):
            info = runners.run_task(self.store, "t-s", "wb", desc="第一轮", actor="wb",
                                    log=lambda *a: None, out_dir=str(self.root / "out-a"))
            self.assertEqual(info["conclusion"], "续聊完成")
            self.assertEqual(seen[0], {"session_id": None, "has_cb": True})
            self.assertEqual(taskmeta.get_session(self.store, "t-s", "wb"), "s-42")

            runners.run_task(self.store, "t-s", "wb", desc="第二轮", actor="wb",
                             log=lambda *a: None, out_dir=str(self.root / "out-a"))
            self.assertEqual(seen[1], {"session_id": "s-42", "has_cb": True})

            # 没开 keep_session 的 runner：不传 session id、不给回调、不记会话
            runners.run_task(self.store, "t-s", "wb2", desc="第三轮", actor="wb2",
                             log=lambda *a: None, out_dir=str(self.root / "out-a"))
            self.assertEqual(seen[2], {"session_id": None, "has_cb": False})
            self.assertEqual(taskmeta.get_session(self.store, "t-s", "wb2"), "")

        # 会话 id 和其他任务的元数据不串
        taskmeta.set_session(self.store, "t-other", "wb", "other-sid")
        self.assertEqual(taskmeta.get_session(self.store, "t-s", "wb"), "s-42")
        self.assertEqual(taskmeta.get_session(self.store, "t-other", "wb"), "other-sid")

    def test_purge_clears_recorded_session(self):
        (self.root / "runners.json").write_text(json.dumps({"runners": {
            "wb": {"type": "workbuddy", "home": "", "permission_mode": "default", "model": "",
                   "timeout": 60, "keep_session": True},
        }}, ensure_ascii=False), encoding="utf-8")
        with mock.patch.object(runners, "execute_runner",
                               side_effect=lambda *a, **k: "【结论】ok"):
            runners.run_task(self.store, "t-p", "wb", desc="x", actor="wb",
                             log=lambda *a: None, out_dir=str(self.root / "out-p"))
        from handoff import cli
        from contextlib import redirect_stdout
        import io

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["--dir", str(self.root), "purge", "t-p", "--as", "wb"])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertEqual(taskmeta.get_session(self.store, "t-p", "wb"), "")
        self.assertEqual(taskmeta.load_meta(self.store, "t-p"), {})


if __name__ == "__main__":
    unittest.main()
