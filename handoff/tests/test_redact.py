"""密钥脱敏测试：写入事件与共享上下文前必须把形似密钥的内容打码。"""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from handoff import cli
from handoff.events import Store
from handoff.redact import redact_secrets
from handoff.runners import run_task

KEY = "sk-88bvFakeKeyForUnitTest1234567890abcd"  # 假 key，仅测试用


class RedactTest(unittest.TestCase):
    def test_patterns(self):
        # KEY=value
        out = redact_secrets("DEEPSEEK_API_KEY=" + KEY)
        self.assertNotIn("88bv", out)
        self.assertEqual(out, "DEEPSEEK_API_KEY=***")
        # 裸 key
        out = redact_secrets("答复里带了 " + KEY + " 结束")
        self.assertNotIn("88bv", out)
        self.assertIn("sk-***", out)
        # JSON 形态
        out = redact_secrets('{"api_key": "' + KEY + '", "n": 1}')
        self.assertNotIn("88bv", out)
        self.assertIn('"api_key": "***"', out)
        # Bearer / GitHub / AWS
        self.assertNotIn("abcdefgh", redact_secrets("Authorization: Bearer abcdefghijklmnopqrstuv12345"))
        self.assertEqual(redact_secrets("token ghp_" + "a" * 30), "token ghp_***")
        self.assertEqual(redact_secrets("AKIAIOSFODNN7EXAMPLE"), "AKIA***")
        # 普通文本不误伤
        for s in ("检查联合工具", "token=1", "task-name", "sk-short", "max_tokens=4096", "一加一等于二（1 + 1 = 2）。"):
            self.assertEqual(redact_secrets(s), s, s)

    def test_run_task_redacts_thread_and_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            store = Store(Path(tmp))
            reply = f"【结论】用 {KEY} 跑通了\n答复全文 DEEPSEEK_API_KEY={KEY} 和 Bearer {'x' * 24}"
            with mock.patch("handoff.runners.execute_runner", return_value=reply):
                info = run_task(store, "sec", "workbuddy", desc="帮我测 " + KEY, actor="workbuddy", log=lambda *a: None)
            self.assertNotIn("88bv", info["conclusion"])
            self.assertNotIn("88bv", info["reply"])
            thread = Path(tmp, info["artifact"]).read_text(encoding="utf-8")
            self.assertNotIn("88bv", thread)
            self.assertIn("sk-***", thread)
            ev_text = (store.events / "workbuddy.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("88bv", ev_text)
            self.assertIn("sk-***", ev_text)  # claim 的说明也被打码

    def test_result_and_note_redacted_via_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                cli.main(["--dir", tmp, "init"])
                cli.main(["--dir", tmp, "claim", "t1", "--as", "wb"])
                cli.main(["--dir", tmp, "note", "--as", "wb", "--text", "key " + KEY])
                cli.main(["--dir", tmp, "result", "t1", "--as", "wb", "--token", "1", "--text", "完成 " + KEY])
            raw = (Path(tmp) / ".handoff" / "events" / "wb.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("88bv", raw)
            self.assertIn("sk-***", raw)
            digest = (Path(tmp) / ".handoff" / "views" / "digest.md").read_text(encoding="utf-8")
            self.assertNotIn("88bv", digest)


if __name__ == "__main__":
    unittest.main()
