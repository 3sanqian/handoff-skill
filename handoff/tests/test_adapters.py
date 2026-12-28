# -*- coding: utf-8 -*-
"""适配模板与工具连通性检查（adapters + CLI attach / doctor --runners）。"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from handoff import adapters, service
from handoff.cli import main
from handoff.events import Store


class AdaptersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def write_runners(self, runners: dict):
        (self.root / "runners.json").write_text(
            json.dumps({"runners": runners}, ensure_ascii=False), encoding="utf-8"
        )

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--dir", str(self.root), *argv])
        return code, buf.getvalue()

    def test_check_runners_various_configs(self):
        fake = self.root / "fake_tool.exe"
        fake.write_text("x", encoding="utf-8")
        self.write_runners({
            "okcmd": {"type": "command", "argv": [str(fake)], "prompt_via": "stdin", "timeout": 100},
            "pystool": {"type": "command", "argv": [sys.executable], "prompt_via": "arg", "timeout": 100},
            "missing": {"type": "command", "argv": ["definitely-not-a-real-program-xyz-123"], "timeout": 100},
            "badargv": {"type": "command", "argv": [], "timeout": 100},
            "dsh": {"type": "command", "argv": ["dsh", "-"], "prompt_via": "arg", "timeout": 100},
            "wb-badperm": {"type": "workbuddy", "permission_mode": "乱写", "timeout": 100},
            "wb-ok": {"type": "workbuddy", "permission_mode": "default", "timeout": 100},
            "unknown": {"type": "magic", "timeout": 100},
        })
        with mock.patch.object(adapters, "_find_workbuddy", return_value=(sys.executable, str(fake))), \
                mock.patch.object(adapters, "resolve_dsh_cli", return_value=None), \
                mock.patch.object(adapters, "find_dsh_cli", return_value=None):
            rows = {r["name"]: r for r in adapters.check_runners(self.store)}
        self.assertTrue(rows["okcmd"]["ok"], rows["okcmd"])
        self.assertIn("程序可用", rows["okcmd"]["detail"])
        self.assertTrue(rows["pystool"]["ok"], rows["pystool"])
        self.assertTrue(rows["pystool"]["detail"].startswith("程序可用"))

        self.assertFalse(rows["missing"]["ok"])
        self.assertIn("找不到程序", rows["missing"]["detail"])
        self.assertFalse(rows["badargv"]["ok"])
        self.assertIn("非空", rows["badargv"]["detail"])
        self.assertFalse(rows["dsh"]["ok"])
        self.assertIn("找不到 DSH CLI", rows["dsh"]["detail"])
        self.assertFalse(rows["wb-badperm"]["ok"])
        self.assertIn("permission_mode 不合法", rows["wb-badperm"]["detail"])
        self.assertTrue(rows["wb-ok"]["ok"], rows["wb-ok"])
        self.assertIn("WorkBuddy 安装已找到", rows["wb-ok"]["detail"])
        self.assertFalse(rows["unknown"]["ok"])
        self.assertIn("未知 runner 类型", rows["unknown"]["detail"])

        # WorkBuddy CLI 文件缺失
        with mock.patch.object(adapters, "_find_workbuddy",
                               return_value=(str(self.root / "no.exe"), str(self.root / "no.js"))):
            rows = {r["name"]: r for r in adapters.check_runners(self.store)}
        self.assertFalse(rows["wb-ok"]["ok"])
        self.assertIn("文件不存在", rows["wb-ok"]["detail"])

        # _find_workbuddy 抛错
        from handoff.runners import RunnerError

        with mock.patch.object(adapters, "_find_workbuddy", side_effect=RunnerError("找不到安装")):
            rows = {r["name"]: r for r in adapters.check_runners(self.store)}
        self.assertFalse(rows["wb-ok"]["ok"])
        self.assertIn("找不到安装", rows["wb-ok"]["detail"])

    def test_dsh_effective_argv_legacy_autofill(self):
        from handoff.runners import dsh_effective_argv

        exe = r"D:\DSH\resources\runtime\cli\bin\dsh.cmd"
        # 旧配置：只有 dsh.cmd，自动补 headless + -（stdin）
        self.assertEqual(
            dsh_effective_argv({"type": "command", "argv": [exe], "prompt_via": "stdin"}),
            [exe, "headless", "-"],
        )
        # arg 传入只补 headless，由调用方把提示词追加在最后
        self.assertEqual(
            dsh_effective_argv({"type": "command", "argv": [exe], "prompt_via": "arg"}),
            [exe, "headless"],
        )
        # 已有任何参数都原样保留，不覆盖用户配置
        self.assertEqual(
            dsh_effective_argv({"type": "command", "argv": [exe, "headless", "-"]}),
            [exe, "headless", "-"],
        )
        self.assertEqual(
            dsh_effective_argv({"type": "command", "argv": [exe, "--profile", "desktop"]}),
            [exe, "--profile", "desktop"],
        )
        self.assertEqual(
            dsh_effective_argv({"type": "command", "argv": [exe, "web"]}),
            [exe, "web"],
        )
        # 非 DSH 普通命令不碰
        self.assertEqual(
            dsh_effective_argv({"type": "command", "argv": ["python", "x.py"]}),
            ["python", "x.py"],
        )

    def test_check_runners_legacy_dsh_autofill_note(self):
        fake = self.root / "dsh.exe"
        fake.write_text("x", encoding="utf-8")
        self.write_runners({
            "dsh": {"type": "command", "argv": ["dsh"], "prompt_via": "stdin", "timeout": 300},
        })
        with mock.patch.object(adapters, "resolve_dsh_cli", return_value=str(fake)), \
                mock.patch.object(adapters, "read_dsh_api_key", return_value="sk-xxx"):
            row = adapters.check_runners(self.store)[0]
        self.assertTrue(row["ok"], row)
        self.assertIn("旧版 DSH 配置缺少 headless 参数", row["detail"])
        self.assertIn("headless -", row["detail"])

    def test_check_runners_dsh_and_notes(self):
        fake = self.root / "dsh.exe"
        fake.write_text("x", encoding="utf-8")
        self.write_runners({
            "dsh": {"type": "command", "argv": ["dsh", "-p"], "prompt_via": "arg", "timeout": 99999},
        })
        with mock.patch.object(adapters, "resolve_dsh_cli", return_value=str(fake)), \
                mock.patch.object(adapters, "read_dsh_api_key", return_value=""):
            row = adapters.check_runners(self.store)[0]
        self.assertTrue(row["ok"], row)
        self.assertIn("DEEPSEEK_API_KEY", row["detail"])
        self.assertIn("prompt_via 应为 stdin", row["detail"])
        self.assertIn("timeout=99999", row["detail"])
        with mock.patch.object(adapters, "resolve_dsh_cli", return_value=str(fake)), \
                mock.patch.object(adapters, "read_dsh_api_key", return_value="sk-xxx"):
            row = adapters.check_runners(self.store)[0]
        self.assertTrue(row["ok"])
        self.assertNotIn("DEEPSEEK_API_KEY", row["detail"])

    def test_check_runners_empty_and_missing_file(self):
        # 没 runners.json 时用默认配置（至少要有 workbuddy 这一行）
        store2 = Store(self.root / "fresh")
        store2.init_layout()
        rows = adapters.check_runners(store2)
        self.assertTrue(any(r["name"] == "workbuddy" for r in rows))
        # 空 runners 列表
        self.write_runners({})
        rows = adapters.check_runners(self.store)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["ok"])
        self.assertIn("还没有配置任何工具", rows[0]["detail"])
        # 坏配置
        (self.root / "runners.json").write_text("{bad json", encoding="utf-8")
        rows = adapters.check_runners(self.store)
        self.assertFalse(rows[0]["ok"])
        self.assertIn("读不了 runners.json", rows[0]["detail"])

    def test_cmd_prefix_source_and_frozen(self):
        src = adapters.cmd_prefix()
        self.assertIn(sys.executable, src)
        self.assertIn("-m handoff", src)
        with mock.patch.object(sys, "frozen", True, create=True):
            frozen = adapters.cmd_prefix()
        self.assertIn(sys.executable, frozen)
        self.assertNotIn("-m handoff", frozen)

    def test_build_attach_prompt_content(self):
        service.claim(self.store, "t-a", "wb-1", text="写报告")
        service.result(self.store, "t-a", "wb-1", 1, "初稿完成", artifact="t-a/t-a-thread.md")
        self.write_runners({
            "wb": {"type": "workbuddy", "name": "WorkBuddy", "permission_mode": "default", "timeout": 300},
            "dsh": {"type": "command", "argv": ["dsh"], "prompt_via": "stdin", "timeout": 300},
            "echo": {"type": "command", "argv": [sys.executable], "prompt_via": "stdin", "timeout": 300},
        })
        p = adapters.build_attach_prompt(self.store, "alice", cmd="handoff")
        self.assertIn("给身份「alice」的标准说明", p)
        self.assertIn(str(self.store.root), p)
        self.assertIn("handoff inbox --as alice", p)
        self.assertIn("handoff claim", p)
        self.assertIn("handoff await --as alice", p)
        self.assertIn("handoff mcp", p)
        self.assertIn("handoff serve", p)
        self.assertIn("## 当前状态", p)
        self.assertIn("t-a", p)

        for runner, expect in (("wb", "你是 WorkBuddy"), ("dsh", "你是 DSH"), ("echo", "命令行工具")):
            p = adapters.build_attach_prompt(self.store, "alice", runner=runner, cmd="handoff")
            self.assertIn(expect, p)
        p = adapters.build_attach_prompt(self.store, "alice", runner="nope", cmd="handoff")
        self.assertIn("还没有配置名为「nope」", p)

        p = adapters.build_attach_prompt(self.store, "alice", task="t-a", cmd="handoff")
        self.assertIn("## 指定任务：t-a", p)
        self.assertIn("初稿完成", p)
        self.assertIn("t-a-thread.md", p)
        self.assertIn("产物：t-a/t-a-thread.md", p)
        p = adapters.build_attach_prompt(self.store, "alice", task="t-new", cmd="handoff")
        self.assertIn("该任务还不存在", p)

    def test_cli_attach_prints_and_writes_file(self):
        code, out = self.run_cli("attach", "--as", "alice")
        self.assertEqual(code, 0, out)
        self.assertIn("给身份「alice」的标准说明", out)
        self.assertIn("handoff claim", out)

        code, out = self.run_cli("attach", "--as", "alice", "--runner", "workbuddy", "--write", "接入说明.md")
        self.assertEqual(code, 0, out)
        self.assertIn("已写入接入模板", out)
        f = self.root / "接入说明.md"
        self.assertTrue(f.is_file())
        text = f.read_text(encoding="utf-8")
        self.assertIn("给身份「alice」的标准说明", text)
        self.assertIn("你是 WorkBuddy", text)

        code, out = self.run_cli("attach", "--as", "bad actor")
        self.assertEqual(code, 2)
        self.assertIn("不合法", out)

    def test_cli_doctor_runners_prints_rows(self):
        fake = self.root / "fake.exe"
        fake.write_text("x", encoding="utf-8")
        self.write_runners({
            "okcmd": {"type": "command", "argv": [str(fake)], "timeout": 100},
            "missing": {"type": "command", "argv": ["definitely-not-real-xyz"], "timeout": 100},
        })
        code, out = self.run_cli("doctor", "--runners")
        self.assertEqual(code, 0, out)
        self.assertIn("未发现问题", out)
        self.assertIn("工具连通性（runners.json）", out)
        self.assertIn("OK okcmd（command）", out)
        self.assertIn("不可用 missing（command）", out)


if __name__ == "__main__":
    unittest.main()
