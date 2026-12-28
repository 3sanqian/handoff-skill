"""调度（run）测试：用通用 command 类型的假工具验证，不依赖真实 WorkBuddy。"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from handoff.cli import main


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.run_ok("init")
        # 往 runners.json 里加两个假工具
        p = self.root + "/runners.json"
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        data["runners"]["echo"] = {
            "type": "command",
            "argv": [sys.executable, "-X", "utf8", "-c",
                     "import sys; d=sys.stdin.read(); print('【结论】回声:' + ('有说明' if sys.argv else ''))"],
            "prompt_via": "stdin",
            "timeout": 20,
        }
        data["runners"]["boom"] = {
            "type": "command",
            "argv": [sys.executable, "-c", "import sys; sys.stderr.write('炸了'); sys.exit(3)"],
            "prompt_via": "stdin",
            "timeout": 20,
        }
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--dir", self.root, *argv])
        return code, buf.getvalue()

    def run_ok(self, *argv):
        code, out = self.run_cli(*argv)
        self.assertEqual(code, 0, out)
        return out

    def test_init_writes_runners_json(self):
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            data = json.load(f)
        self.assertIn("workbuddy", data["runners"])
        self.assertEqual(data["runners"]["workbuddy"]["type"], "workbuddy")

    def test_list_workbuddy_models_filters_and_no_secrets(self):
        import json as _json
        import os as _os
        from unittest import mock
        from handoff.runners import list_workbuddy_models

        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td)
            (cfg / "models.json").write_text(
                _json.dumps(
                    [
                        {"id": "deepseek-flash", "name": "DeepSeek-V4.1-Flash", "apiKey": "sk-FAKE-UNIT-TEST-000000"}
                    ]
                ),
                encoding="utf-8",
            )
            cache = cfg / "cache"
            cache.mkdir()
            old = cache / "acc-product-config-v3-1.json"
            old.write_text(_json.dumps({"models": []}), encoding="utf-8")
            older = cache / "acc-product-config-v3-0.json"
            older.write_text(_json.dumps({"models": [{"id": "stale-model", "name": "旧", "credits": "x1", "supportsToolCall": True}]}), encoding="utf-8")
            _os.utime(old, (1000, 1000))
            _os.utime(older, (900, 900))
            newest = cache / "acc-product-config-v3-2.json"
            newest.write_text(
                _json.dumps(
                    {
                        "models": [
                            {"id": "balanced-model", "name": "均衡", "credits": "x0.50", "supportsToolCall": True, "apiKey": "sk-LEAK-FAKE-111111"},
                            {"id": "hy4.1-flash", "name": "Hy4.1 flash", "credits": "x0.00", "supportsToolCall": True},
                            {"id": "custom-local:deepseek-flash", "name": "DeepSeek-V4.1-Flash"},
                            {"id": "codewise-nes-a4", "name": "cw", "credits": "x1", "supportsToolCall": True},
                            {"id": "completion-gf", "name": "comp", "credits": "x1", "supportsToolCall": True},
                            {"id": "no-tool-model", "name": "nt", "credits": "x1", "supportsToolCall": False},
                            {"id": "no-credits", "name": "nc", "credits": ""},
                            {"id": "kimi-k3.2-flash", "name": "Kimi-K3.2-Flash", "credits": "x0.10", "supportsToolCall": True},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            _os.utime(newest, (2000, 2000))
            with mock.patch.dict(_os.environ, {"WORKBUDDY_CONFIG_DIR": str(cfg)}):
                got = list_workbuddy_models()
            ids = [m["id"] for m in got]
            self.assertEqual(ids[0], "custom-local:deepseek-flash")
            self.assertIn("balanced-model", ids)
            self.assertIn("hy4.1-flash", ids)
            self.assertIn("kimi-k3.2-flash", ids)
            for bad in ("codewise-nes-a4", "completion-gf", "no-tool-model", "no-credits", "stale-model"):
                self.assertNotIn(bad, ids)
            self.assertEqual(len(ids), len(set(ids)))
            local = got[0]
            self.assertTrue(local["local"])
            self.assertEqual(local["name"], "DeepSeek-V4.1-Flash")
            dump = _json.dumps(got, ensure_ascii=False)
            self.assertNotIn("sk-", dump)
            self.assertNotIn("apiKey", dump)
            hydrate = [m for m in got if m["id"] == "hy4.1-flash"][0]
            self.assertEqual(hydrate["credits"], "x0.00")

    def test_resolve_program_and_dsh_by_rough_folder(self):
        from handoff.runners import looks_like_uninstaller, resolve_dsh_cli, resolve_program_in_folder

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # DSH 大文件夹：D:\DSH 那种结构
            dsh_root = root / "DSH"
            dsh = dsh_root / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
            dsh.parent.mkdir(parents=True)
            dsh.write_bytes(b"stub")
            # 上层目录也能找到
            self.assertEqual(resolve_dsh_cli(str(root)), str(dsh))
            self.assertEqual(resolve_dsh_cli(str(dsh_root)), str(dsh))
            self.assertEqual(resolve_dsh_cli(str(dsh)), str(dsh))
            self.assertIsNone(resolve_dsh_cli(str(root / "nope")))
            self.assertIsNone(resolve_dsh_cli(""))
            # 通用：hint 优先；无 hint 按已知名找；保留同一目录其它不相关 exe 也能跳过多 exe 场景
            tools = root / "tools"
            (tools / "deep").mkdir(parents=True)
            claude = tools / "bin" / "claude.exe"
            claude.parent.mkdir(parents=True)
            claude.write_bytes(b"stub")
            (tools / "bin" / "helper.exe").write_bytes(b"stub")
            self.assertEqual(resolve_program_in_folder(str(tools), hint_name="claude.exe"), str(claude))
            self.assertEqual(resolve_program_in_folder(str(tools)), str(claude))
            # 卸载/修复/更新类程序会被跳过；目录里只有它们时找不到
            bad = root / "bad"
            bad.mkdir()
            (bad / "Uninstall WorkBuddy.exe").write_bytes(b"stub")
            (bad / "RepairApp.exe").write_bytes(b"stub")
            (bad / "WorkBuddyUpdateService.exe").write_bytes(b"stub")
            self.assertIsNone(resolve_program_in_folder(str(bad)))
            self.assertTrue(looks_like_uninstaller("Uninstall WorkBuddy.exe"))
            self.assertTrue(looks_like_uninstaller(r"C:\x\卸载.exe"))
            self.assertFalse(looks_like_uninstaller("dsh.cmd"))
            # 只有一个未知 exe 时也返回
            only = root / "only"
            only.mkdir()
            (only / "mycli.exe").write_bytes(b"stub")
            self.assertEqual(resolve_program_in_folder(str(only)), str(only / "mycli.exe"))

    def test_workbuddy_home_auto_resolve_from_parent_folder(self):
        from handoff.runners import _find_workbuddy, resolve_workbuddy_home

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rough = root / "部署目录"
            home = rough / "WorkBuddy"
            ver = home / "versions" / "5.13.2"
            (ver / "resources" / "cli" / "bin").mkdir(parents=True)
            (ver / "WorkBuddy-app.exe").write_bytes(b"stub")
            (ver / "resources" / "app.asar").write_bytes(b"stub")
            self.assertEqual(resolve_workbuddy_home(str(rough)), home)
            self.assertEqual(resolve_workbuddy_home(str(home)), home)
            self.assertEqual(resolve_workbuddy_home(str(ver)), home)
            self.assertIsNone(resolve_workbuddy_home(str(root / "空目录不存在")))
            self.assertIsNone(resolve_workbuddy_home(""))
            exe, script = _find_workbuddy(str(rough))
            self.assertEqual(Path(exe), ver / "WorkBuddy-app.exe")
            self.assertTrue(script.replace("\\", "/").endswith("resources/app.asar/cli/bin/codebuddy"))

    def test_run_success_defers_to_runner(self):
        out = self.run_ok("run", "t-1", "--with", "echo", "--text", "把 A 改成 B")
        self.assertIn("已认领 t-1：token=1", out)
        self.assertIn("【结论】回声:有说明", out)

        out = self.run_ok("status")
        self.assertIn("已完成", out)
        self.assertIn("回声:有说明", out)
        self.assertIn("t-1/t-1-thread.md", out)
        with open(self.root + "/t-1/t-1-thread.md", encoding="utf-8") as f:
            art = f.read()
        self.assertIn("共享对话上下文", art)
        self.assertIn("第 1 轮 · echo", art)
        self.assertIn("【结论】回声:有说明", art)
        # 默认在工作目录下建任务同名文件夹
        self.assertTrue((Path(self.root) / "t-1").is_dir())

        # 别的工具 inbox 能看到
        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("result t-1", out)
        self.assertIn("回声:有说明", out)

        out = self.run_ok("doctor")
        self.assertIn("未发现问题", out)

    def test_run_failure_releases_lease(self):
        code, out = self.run_cli("run", "t-2", "--with", "boom", "--text", "会失败")
        self.assertEqual(code, 1, out)
        self.assertIn("调度失败", out)
        out = self.run_ok("status")
        self.assertIn("已放弃", out)

        # 失败后别人能接手重新跑
        out = self.run_ok("run", "t-2", "--with", "echo")
        self.assertIn("token=2", out)
        out = self.run_ok("status")
        self.assertIn("已完成", out)

    def test_run_refuses_when_held_by_other(self):
        self.run_ok("claim", "t-3", "--as", "workbuddy", "--text", "别人在做")
        code, out = self.run_cli("run", "t-3", "--with", "echo", "--text", "我来")
        self.assertEqual(code, 1)
        self.assertIn("拒绝", out)
        self.assertIn("workbuddy", out)

    def test_run_needs_desc_or_previous_claim(self):
        code, out = self.run_cli("run", "t-4", "--with", "echo")
        self.assertEqual(code, 1)
        self.assertIn("说明", out)

    def test_run_unknown_runner(self):
        code, out = self.run_cli("run", "t-5", "--with", "nope", "--text", "x")
        self.assertEqual(code, 1)
        self.assertIn("没有名为 nope", out)

    def test_run_inherits_previous_desc(self):
        self.run_ok("claim", "t-6", "--as", "dsh", "--text", "旧说明")
        self.run_ok("release", "t-6", "--as", "dsh", "--token", "1")
        out = self.run_ok("run", "t-6", "--with", "echo")
        self.assertIn("token=2", out)

    def test_save_runner_adds_and_validates(self):
        from handoff.events import Store
        from handoff.runners import RunnerError, save_runner

        store = Store(self.root)
        clean = save_runner(
            store, "claude2",
            {"type": "command", "argv": ["claude", "-p"], "prompt_via": "arg", "timeout": 120, "env": {"FOO": "1"}},
        )
        self.assertEqual(clean["argv"], ["claude", "-p"])
        self.assertEqual(clean["prompt_via"], "arg")
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            saved = json.load(f)["runners"]["claude2"]
        self.assertEqual(saved["timeout"], 120)
        self.assertEqual(saved["env"], {"FOO": "1"})

        # 重名默认拒绝，overwrite 才覆盖
        with self.assertRaises(RunnerError):
            save_runner(store, "claude2", {"type": "command", "argv": ["x"], "timeout": 10})
        save_runner(store, "claude2", {"type": "command", "argv": ["y"], "timeout": 10}, overwrite=True)
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["runners"]["claude2"]["argv"], ["y"])

        # 非法输入
        for bad in ("中文名", "a b", "", "x" * 41):
            with self.assertRaises(RunnerError):
                save_runner(store, bad, {"type": "command", "argv": ["x"], "timeout": 10})
        for cfg in (
            {"type": "weird", "timeout": 10},
            {"type": "command", "argv": [], "timeout": 10},
            {"type": "command", "argv": ["x"], "prompt_via": "pipe", "timeout": 10},
            {"type": "command", "argv": ["x"], "timeout": 0},
            {"type": "command", "argv": ["x"], "timeout": 99999},
            {"type": "workbuddy", "permission_mode": "bad", "timeout": 300},
            {"type": "workbuddy", "max_turns": 0, "timeout": 300},
        ):
            with self.assertRaises(RunnerError):
                save_runner(store, "okname", cfg)

        wb = save_runner(
            store, "wb2",
            {"type": "workbuddy", "permission_mode": "acceptEdits", "max_turns": 5, "timeout": 300},
        )
        self.assertEqual(wb["permission_mode"], "acceptEdits")
        self.assertEqual(wb["max_turns"], 5)

        # 删除工具：删掉后 runners.json 里不再有它，别人还在；删不存在的要报错
        from handoff.runners import delete_runner

        removed = delete_runner(store, "claude2")
        self.assertEqual(removed["argv"], ["y"])
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            left = json.load(f)["runners"]
        self.assertNotIn("claude2", left)
        self.assertIn("wb2", left)
        self.assertIn("workbuddy", left)
        with self.assertRaises(RunnerError):
            delete_runner(store, "claude2")
        with self.assertRaises(RunnerError):
            delete_runner(store, "中文")

    # 保留：删除空名也要拒绝
    def test_delete_runner_rejects_blank_name(self):
        from handoff.events import Store
        from handoff.runners import RunnerError, delete_runner

        store = Store(self.root)
        with self.assertRaises(RunnerError):
            delete_runner(store, "  ")

    def test_set_runner_model_switches_only_model(self):
        from handoff.events import Store
        from handoff.runners import RunnerError, save_runner, set_runner_model

        store = Store(self.root)
        save_runner(
            store,
            "wbmodel",
            {"type": "workbuddy", "home": "", "permission_mode": "acceptEdits", "model": "", "timeout": 120},
        )
        # 切到云端模型：只改 model，权限/超时等原样保留
        got = set_runner_model(store, "wbmodel", "kimi-k3.2-flash")
        self.assertEqual(got["model"], "kimi-k3.2-flash")
        self.assertEqual(got["permission_mode"], "acceptEdits")
        self.assertEqual(got["timeout"], 120)
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            saved = json.load(f)["runners"]["wbmodel"]
        self.assertEqual(saved["model"], "kimi-k3.2-flash")
        # 切回自动（空）与本地自定义
        set_runner_model(store, "wbmodel", "")
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["runners"]["wbmodel"]["model"], "")
        set_runner_model(store, "wbmodel", "custom-local:deepseek-flash")
        with open(self.root + "/runners.json", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["runners"]["wbmodel"]["model"], "custom-local:deepseek-flash")
        # 非 workbuddy / 不存在的工具要报错
        with self.assertRaises(RunnerError):
            set_runner_model(store, "echo", "hy4.1-flash")
        with self.assertRaises(RunnerError):
            set_runner_model(store, "nope", "hy4.1-flash")

    def test_controller_and_estimate_task(self):
        from handoff.events import Store
        from handoff.runners import (
            RunnerError,
            estimate_by_rule,
            estimate_task,
            get_controller_setting,
            resolve_controller,
            save_runner,
            set_controller,
        )

        store = Store(self.root)
        # 默认没设置：自动挑 workbuddy
        self.assertEqual(get_controller_setting(store), "")
        self.assertEqual(resolve_controller(store), "workbuddy")
        # 设置为 echo / 关闭 / 不存在
        self.assertEqual(set_controller(store, "echo"), "echo")
        self.assertEqual(get_controller_setting(store), "echo")
        self.assertEqual(resolve_controller(store), "echo")
        self.assertEqual(set_controller(store, "off"), "off")
        self.assertEqual(resolve_controller(store), "")
        with self.assertRaises(RunnerError):
            set_controller(store, "不存在的工具")
        set_controller(store, "echo")

        # 规则兜底：字数越多超时越长，且 TTL >= 超时+120
        small = estimate_by_rule("写一句话")
        big = estimate_by_rule("很长的任务说明" * 200)
        self.assertGreater(big["timeout"], small["timeout"])
        for est in (small, big):
            self.assertLessEqual(est["timeout"], 1800)
            self.assertGreaterEqual(est["ttl"], est["timeout"] + 120)
            self.assertGreaterEqual(est["ttl"], 900)

        # AI 估算：返回超时与 TTL；TTL 低于 timeout+120 时自动拉高；容忍代码块和文字包裹
        save_runner(
            store, "estimator",
            {
                "type": "command",
                "argv": [
                    sys.executable, "-X", "utf8", "-c",
                    "import sys;sys.stdin.read();print('好的：\\n```json\\n{\"timeout_seconds\": 300, \"ttl_seconds\": 200, \"reason\": \"测试理由\"}\\n```')",
                ],
                "prompt_via": "stdin",
                "timeout": 20,
            },
        )
        est = estimate_task(store, "写一份产品说明", "estimator")
        self.assertEqual(est["source"], "ai")
        self.assertEqual(est["controller"], "estimator")
        self.assertEqual(est["timeout"], 300)
        self.assertEqual(est["ttl"], 900)
        self.assertIn("测试理由", est["reason"])

        # 主控回复不是 JSON：自动降级为规则估算，不抛异常
        save_runner(
            store, "badest",
            {
                "type": "command",
                "argv": [sys.executable, "-c", "import sys;sys.stdin.read();print('我不知道')"],
                "prompt_via": "stdin",
                "timeout": 20,
            },
        )
        est2 = estimate_task(store, "随便写点", "badest")
        self.assertEqual(est2["source"], "rule")
        self.assertIn("规则估算", est2["reason"])
        self.assertEqual(est2["controller"], "badest")

        # 主控命令直接失败：同样降级为规则估算
        est3 = estimate_task(store, "随便写点", "boom")
        self.assertEqual(est3["source"], "rule")
        self.assertTrue(est3.get("error"))

        # 没有可用主控（off）：直接规则估算
        set_controller(store, "off")
        est4 = estimate_task(store, "随便写点")
        self.assertEqual(est4["source"], "rule")
        self.assertEqual(est4["controller"], "")

    def test_run_task_accepts_explicit_ttl(self):
        from handoff.events import Store
        from handoff.runners import run_task

        store = Store(self.root)
        info = run_task(store, "t-ttl", "echo", desc="带租约", timeout=10, ttl=1200, actor="echo", log=lambda *a: None)
        # 租约取 max(给定 ttl, timeout+120) = 1200
        self.assertEqual(info["token"], 1)
        from handoff.derive import fold
        from handoff.events import load_all

        st = fold(load_all(store))["tasks"]["t-ttl"]
        self.assertEqual(st["status"], "done")

    def test_run_task_ttl_validation_and_cli_option(self):
        code, out = self.run_cli("run", "t-badttl", "--with", "echo", "--text", "x", "--timeout", "10", "--ttl", "5")
        self.assertEqual(code, 1)
        self.assertIn("ttl", out.lower())
        code, out = self.run_cli("run", "t-cli-ttl", "--with", "echo", "--text", "带租约", "--timeout", "10", "--ttl", "1000")
        self.assertEqual(code, 0, out)

    def test_thread_shared_context_append_only_and_isolated(self):
        """同一任务多工具共享完整上下文；thread 只追加不覆盖；不同任务互不串上下文。"""
        from unittest import mock

        from handoff.events import Store
        from handoff.runners import (
            build_thread_context,
            read_thread,
            run_task,
            save_runner,
            thread_path,
        )

        store = Store(self.root)
        save_runner(store, "toolA", {"type": "command", "argv": ["a"], "timeout": 20})
        save_runner(store, "toolB", {"type": "command", "argv": ["b"], "timeout": 20})

        first_reply = "【结论】甲：初稿完成\n\n甲留下的完整正文：\n第一段细节 ALPHA-123\n第二段细节 BETA-456"
        second_reply = "【结论】乙：在甲的基础上补完\n\n乙的完整正文 GAMMA-789"
        third_reply = "【结论】甲：收尾完成\n\n甲第二轮正文 DELTA-000"
        other_reply = "【结论】别的任务结论 ZZTOP-999"

        prompts = []

        def fake_exec(cfg, prompt, cwd, timeout, **kw):
            prompts.append(prompt)
            i = len(prompts)
            if i == 1:
                return first_reply
            if i == 2:
                return second_reply
            if i == 3:
                return third_reply
            return other_reply

        with mock.patch("handoff.runners.execute_runner", side_effect=fake_exec):
            r1 = run_task(store, "T-share", "toolA", desc="先写初稿", actor="toolA", log=lambda *a: None)
            self.assertEqual(r1["artifact"], "T-share/T-share-thread.md")
            raw1 = thread_path(store, "T-share").read_text(encoding="utf-8")

            # 换工具 B：提示词里要能看到 A 的完整答复（不只是结论），且 B 是同一线程第 2 轮
            r2 = run_task(store, "T-share", "toolB", desc="在初稿上补完", actor="toolB", log=lambda *a: None)
            self.assertIn("初稿完成", prompts[1])
            self.assertIn("ALPHA-123", prompts[1])
            self.assertIn("BETA-456", prompts[1])
            self.assertIn("第 1 轮 · toolA", prompts[1])
            self.assertIn("在初稿上补完", prompts[1])
            self.assertNotIn("GAMMA-789", prompts[1])  # 本轮还没发生，不该出现在历史里

            # 同工具 A 再跑一轮：能看到 A+B 的完整历史；旧记录一字不差地被保留（append-only）
            run_task(store, "T-share", "toolA", desc="收尾", actor="toolA", log=lambda *a: None)
            self.assertIn("ALPHA-123", prompts[2])
            self.assertIn("GAMMA-789", prompts[2])
            self.assertIn("第 2 轮 · toolB", prompts[2])
            raw2 = thread_path(store, "T-share").read_text(encoding="utf-8")
            self.assertTrue(raw2.startswith(raw1), "thread 只应追加，不应改动已有内容")
            self.assertIn("DELTA-000", raw2)
            turns = read_thread(store, "T-share")
            self.assertEqual([t["n"] for t in turns], [1, 2, 3])
            self.assertEqual(turns[0]["reply"], first_reply)
            self.assertEqual(turns[1]["reply"], second_reply)
            self.assertEqual(turns[2]["reply"], third_reply)
            self.assertEqual(r2["conclusion"], "乙：在甲的基础上补完")

            # 另一个任务不共享上下文：提示词里没有 T-share 的答复内容，只有状态行
            run_task(store, "T-other", "toolB", desc="完全不同的任务", actor="toolB", log=lambda *a: None)
            self.assertNotIn("ALPHA-123", prompts[3])
            self.assertNotIn("GAMMA-789", prompts[3])
            self.assertIn("完全不同的任务", prompts[3])
            self.assertIn("T-share", prompts[3])
            # 反过来 T-share 的提示词里也没有别的任务的内容
            ctx, n = build_thread_context(store, "T-share")
            self.assertEqual(n, 3)
            self.assertNotIn("ZZTOP-999", ctx)
            self.assertEqual(read_thread(store, "T-other")[0]["reply"], other_reply)

    def test_thread_budget_truncates_recent_full_older_compact(self):
        from handoff.events import Store
        from handoff.runners import append_thread_turn, build_thread_context

        store = Store(self.root)
        big_early = "早轮全文-" + "E" * 900
        big_mid = "中轮全文-" + "M" * 900
        big_last = "末轮全文-" + "L" * 900
        append_thread_turn(store, "T-budget", "a", "第一轮要求", reply=big_early, conclusion="一")
        append_thread_turn(store, "T-budget", "b", "第二轮要求", reply=big_mid, conclusion="二")
        append_thread_turn(store, "T-budget", "c", "第三轮要求", reply=big_last, conclusion="三")

        ctx, n = build_thread_context(store, "T-budget", max_chars=1600)
        self.assertEqual(n, 3)
        self.assertLessEqual(len(ctx), 1700)
        self.assertIn(big_last, ctx)  # 最近的整轮保留全文
        self.assertNotIn(big_mid, ctx)  # 较早的不再全文投喂，被压成结论摘要
        self.assertIn("b：第二轮要求", ctx)
        self.assertIn("结论：二", ctx)
        self.assertIn("结论：一", ctx)
        # 磁盘上全文仍在
        from handoff.runners import read_thread

        self.assertEqual(len(read_thread(store, "T-budget")), 3)
        self.assertEqual(read_thread(store, "T-budget")[0]["reply"], big_early)

        # 轮次更多、预算更紧：更早的整轮被省略并标注（投喂下限 1500 字符）
        for i in range(1, 13):
            append_thread_turn(
                store, "T-many", "tool", f"第 {i} 轮要求",
                reply=f"第{i}轮正文-" + "R" * 400, conclusion=f"第{i}条结论",
            )
        ctx3, n3 = build_thread_context(store, "T-many", max_chars=1500)
        self.assertEqual(n3, 12)
        self.assertLessEqual(len(ctx3), 1800)
        self.assertIn("第12轮正文-", ctx3)
        self.assertIn("第11轮正文-", ctx3)  # 最近几轮仍保留全文
        self.assertNotIn("第1轮正文-", ctx3)  # 更早的整轮答复不再投喂
        self.assertIn("结论：第8条结论", ctx3)
        self.assertIn("更早的", ctx3)
        self.assertIn("已省略", ctx3)

        # 单条最新答复超过预算：截断并标注，但结论仍在
        append_thread_turn(
            store, "T-huge", "a", "写超长文", reply="【结论】超长结论\n" + "X" * 5000, conclusion="超长结论"
        )
        ctx2, n2 = build_thread_context(store, "T-huge", max_chars=1500)
        self.assertEqual(n2, 1)
        self.assertLessEqual(len(ctx2), 1700)
        self.assertIn("超长结论", ctx2)
        self.assertIn("后文截断", ctx2)

    def test_thread_auto_compresses_when_too_many_turns(self):
        from handoff.events import Store
        from handoff.runners import (
            THREAD_MAX_TURNS,
            THREAD_RECENT_TURNS,
            append_thread_turn,
            build_thread_context,
            read_thread,
        )

        store = Store(self.root)
        self.assertEqual((THREAD_MAX_TURNS, THREAD_RECENT_TURNS), (12, 4))

        # 1) 刚好等于阈值：不触发压缩，短轮次全部给全文
        for i in range(1, 13):
            append_thread_turn(
                store, "T-turns-12", "tool", f"十二轮内问题{i}",
                reply=f"【结论】第{i}条结论\n回复标记-{i:02d}", conclusion=f"第{i}条结论",
            )
        ctx12, n12 = build_thread_context(store, "T-turns-12")
        self.assertEqual(n12, 12)
        self.assertNotIn("轮数较多已自动压缩", ctx12)
        self.assertIn("回复标记-01", ctx12)
        self.assertIn("回复标记-12", ctx12)

        # 2) 超过阈值（15 轮，字数远没到 24000）：按轮数自动压缩——
        #    最近 4 轮保留全文，更早的 11 轮只留“轮次 · 工具：指令 → 结论（或失败）”摘要
        for i in range(1, 16):
            if i == 2:
                append_thread_turn(
                    store, "T-turns-15", "tool", f"第{i}轮问题", reply="",
                    elapsed=0.2, ok=False, error="第二阶段炸了-ERR",
                )
            else:
                append_thread_turn(
                    store, "T-turns-15", "tool", f"第{i}轮问题",
                    reply=f"【结论】第{i}条结论\n回复标记-{i:02d}", conclusion=f"第{i}条结论",
                )
        ctx, n = build_thread_context(store, "T-turns-15")
        self.assertEqual(n, 15)
        self.assertLess(len(ctx), 24000)
        self.assertIn("共 15 轮", ctx)
        self.assertIn("轮数较多已自动压缩", ctx)
        self.assertIn("较早的 11 轮只保留结论摘要", ctx)
        self.assertIn("最近 4 轮保留原文", ctx)
        # 最近 4 轮（12~15）全文都在
        for i in range(12, 16):
            self.assertIn(f"回复标记-{i:02d}", ctx)
            self.assertIn(f"### 第 {i} 轮 · tool", ctx)
        # 更早的轮次不给全文，只留摘要（含失败轮的错误）
        for i in range(1, 12):
            self.assertNotIn(f"回复标记-{i:02d}", ctx)
            self.assertIn(f"第{i}轮问题", ctx)
        self.assertIn("结论：第1条结论", ctx)
        self.assertIn("- 第 2 轮 · tool（失败）：第2轮问题 → 第二阶段炸了-ERR", ctx)
        self.assertIn("结论：第11条结论", ctx)
        # 磁盘上的 thread 仍是全部 15 轮全文，不受压缩影响
        turns = read_thread(store, "T-turns-15")
        self.assertEqual(len(turns), 15)
        self.assertIn("回复标记-01", turns[0]["reply"])
        self.assertIn("回复标记-11", turns[10]["reply"])

        # 3) 轮数压缩 + 很紧的字数预算：放不下的早期摘要被省略并标注，最新轮全文仍在
        for i in range(1, 26):
            append_thread_turn(
                store, "T-turns-tiny", "tool", f"第{i:02d}轮问题-" + "问" * 20,
                reply=f"【结论】第{i:02d}条结论\n回复标记-小预算-{i:02d}-" + "R" * 300,
                conclusion=f"第{i:02d}条结论",
            )
        ctx_tiny, n_tiny = build_thread_context(store, "T-turns-tiny", max_chars=1500)
        self.assertEqual(n_tiny, 25)
        self.assertLessEqual(len(ctx_tiny), 1800)
        self.assertIn("回复标记-小预算-25-", ctx_tiny)  # 最新一轮仍保留全文
        self.assertIn("已省略", ctx_tiny)
        self.assertIn("轮数较多已自动压缩", ctx_tiny)
        self.assertNotIn("回复标记-小预算-01-", ctx_tiny)

    def test_thread_max_turns_setting_change_takes_effect_next_round(self):
        from unittest import mock

        from handoff.events import Store
        from handoff.runners import (
            THREAD_MAX_TURNS,
            THREAD_MAX_TURNS_MAX,
            RunnerError,
            append_thread_turn,
            build_thread_context,
            get_thread_max_turns,
            run_task,
            save_runner,
            set_thread_max_turns,
        )

        store = Store(self.root)
        # init 生成的 runners.json 自带默认阈值
        self.assertEqual(THREAD_MAX_TURNS, 12)
        self.assertEqual(get_thread_max_turns(store), 12)

        # 保存/读取：可自由改（字符串也可），其它配置原样保留
        save_runner(store, "mocktool", {"type": "command", "argv": ["x"], "timeout": 20})
        self.assertEqual(set_thread_max_turns(store, "5"), 5)
        self.assertEqual(get_thread_max_turns(store), 5)
        self.assertEqual(set_thread_max_turns(store, 0), 0)
        self.assertEqual(get_thread_max_turns(store), 0)
        self.assertEqual(set_thread_max_turns(store, THREAD_MAX_TURNS_MAX), THREAD_MAX_TURNS_MAX)
        self.assertEqual(get_thread_max_turns(store), THREAD_MAX_TURNS_MAX)
        rj = json.loads((Path(self.root) / "runners.json").read_text(encoding="utf-8"))
        self.assertEqual(rj["thread_max_turns"], THREAD_MAX_TURNS_MAX)
        self.assertIn("workbuddy", rj["runners"])
        self.assertIn("mocktool", rj["runners"])

        # 非法值：报 RunnerError，且不改动已保存的值
        for bad in (-1, THREAD_MAX_TURNS_MAX + 1, "abc", "", "5.5", 2.5, True):
            with self.assertRaises(RunnerError):
                set_thread_max_turns(store, bad)
        self.assertEqual(get_thread_max_turns(store), THREAD_MAX_TURNS_MAX)

        # 手工写坏配置：读取时回退默认 12
        rj["thread_max_turns"] = "oops"
        (Path(self.root) / "runners.json").write_text(json.dumps(rj, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(get_thread_max_turns(store), THREAD_MAX_TURNS)
        rj["thread_max_turns"] = 9999
        (Path(self.root) / "runners.json").write_text(json.dumps(rj, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(get_thread_max_turns(store), THREAD_MAX_TURNS)

        # 6 轮：阈值 6 不压缩；改成 5 后下一轮调用立刻压缩；改成 0 关闭压缩
        for i in range(1, 7):
            append_thread_turn(
                store, "T-cfg", "tool", f"配置问题{i}",
                reply=f"【结论】配置结论{i}\n配置回复-{i:02d}", conclusion=f"配置结论{i}",
            )
        set_thread_max_turns(store, 6)
        ctx, n = build_thread_context(store, "T-cfg")
        self.assertEqual(n, 6)
        self.assertNotIn("轮数较多已自动压缩", ctx)
        self.assertIn("配置回复-01", ctx)

        set_thread_max_turns(store, 5)
        ctx, n = build_thread_context(store, "T-cfg")
        self.assertEqual(n, 6)
        self.assertIn("轮数较多已自动压缩", ctx)
        self.assertIn("共 6 轮", ctx)
        self.assertNotIn("配置回复-01", ctx)
        self.assertNotIn("配置回复-02", ctx)
        self.assertIn("结论：配置结论1", ctx)
        for i in range(3, 7):
            self.assertIn(f"配置回复-{i:02d}", ctx)

        set_thread_max_turns(store, 0)
        ctx, n = build_thread_context(store, "T-cfg")
        self.assertEqual(n, 6)
        self.assertNotIn("轮数较多已自动压缩", ctx)
        self.assertIn("配置回复-01", ctx)

        # 下一轮对话触发：改完阈值后，下一次 run_task 拼提示词时按新值压缩/恢复
        for i in range(1, 5):
            append_thread_turn(
                store, "T-next", "tool", f"种子问题{i}",
                reply=f"【结论】种子结论{i}\n种子答复-{i:02d}", conclusion=f"种子结论{i}",
            )
        prompts = []

        def fake_exec(cfg, prompt, cwd, timeout, **kw):
            prompts.append(prompt)
            return "【结论】新一轮完成\n本轮答复"

        set_thread_max_turns(store, 10)
        with mock.patch("handoff.runners.execute_runner", side_effect=fake_exec):
            run_task(store, "T-next", "mocktool", desc="第五问", actor="mocktool", log=lambda *a: None)
            self.assertIn("种子答复-01", prompts[-1])
            self.assertNotIn("轮数较多已自动压缩", prompts[-1])

            # 运行途中/之后把阈值改成 4：下一轮（第 6 轮，历史 5 轮 > 4）就触发压缩
            set_thread_max_turns(store, 4)
            run_task(store, "T-next", "mocktool", desc="第六问", actor="mocktool", log=lambda *a: None)
            self.assertIn("轮数较多已自动压缩", prompts[-1])
            self.assertIn("共 5 轮", prompts[-1])
            self.assertNotIn("种子答复-01", prompts[-1])
            self.assertIn("结论：种子结论1", prompts[-1])  # 第 1 轮压缩成摘要
            self.assertIn("种子答复-04", prompts[-1])  # 最近 4 轮（第 2~5 轮）仍全文

            # 再改回 0（关闭）：下一轮立刻恢复全文、不再按轮数压缩
            set_thread_max_turns(store, 0)
            run_task(store, "T-next", "mocktool", desc="第七问", actor="mocktool", log=lambda *a: None)
            self.assertNotIn("轮数较多已自动压缩", prompts[-1])
            self.assertIn("种子答复-01", prompts[-1])
        self.assertEqual(len(prompts), 3)

    def test_thread_records_failed_turn_and_next_retry_sees_it(self):
        from unittest import mock

        from handoff.events import Store
        from handoff.runners import RunnerError, read_thread, run_task, save_runner

        store = Store(self.root)
        save_runner(store, "good", {"type": "command", "argv": ["g"], "timeout": 20})
        with self.assertRaises(RunnerError):
            run_task(store, "T-fail", "boom", desc="第一次会失败", actor="boom", log=lambda *a: None)
        turns = read_thread(store, "T-fail")
        self.assertEqual(len(turns), 1)
        self.assertFalse(turns[0]["ok"])
        self.assertIn("炸了", turns[0]["error"])
        self.assertIn("第一次会失败", turns[0]["instruction"])

        prompts = []

        def fake_exec(cfg, prompt, cwd, timeout, **kw):
            prompts.append(prompt)
            return "【结论】重试成功"

        with mock.patch("handoff.runners.execute_runner", side_effect=fake_exec):
            run_task(store, "T-fail", "good", desc="重试一次", actor="good", log=lambda *a: None)
        self.assertIn("失败", prompts[0])
        self.assertIn("炸了", prompts[0])
        self.assertIn("第一次会失败", prompts[0])
        turns = read_thread(store, "T-fail")
        self.assertEqual([t["ok"] for t in turns], [False, True])
        self.assertEqual(turns[1]["reply"], "【结论】重试成功")


    def test_thread_reply_truncated_and_rotated_to_history(self):
        from unittest import mock

        from handoff.events import Store
        from handoff.runners import (
            append_thread_turn,
            read_thread,
            thread_history_path,
            thread_path,
        )

        store = Store(self.root)
        # 单轮答复超长：落盘截断并注明，原文长度保留在提示里
        append_thread_turn(store, "T-long", "a", "要求", reply="Z" * 20000, conclusion="长")
        turns = read_thread(store, "T-long")
        self.assertEqual(turns[0]["n"], 1)
        self.assertLess(len(turns[0]["reply"]), 17000)
        self.assertIn("已截断", turns[0]["reply"])
        self.assertIn("20000", turns[0]["reply"])

        # 文件超过阈值：较早轮次挪到 -thread-history.md，主文件只留近期；编号持续递增不重复
        with mock.patch("handoff.runners.THREAD_ROTATE_BYTES", 3000), \
                mock.patch("handoff.runners.THREAD_KEEP_BYTES", 900):
            for i in range(1, 7):
                append_thread_turn(
                    store, "T-rot", "tool", f"第 {i} 轮要求",
                    reply=f"第{i}轮答复-" + "R" * 500, conclusion=f"结论{i}",
                )
            hist = thread_history_path(store, "T-rot")
            main = thread_path(store, "T-rot")
            self.assertTrue(hist.is_file())
            hist_text = hist.read_text(encoding="utf-8")
            main_text = main.read_text(encoding="utf-8")
            self.assertIn("第 1 轮 · tool", hist_text)
            self.assertIn("第1轮答复-", hist_text)
            self.assertNotIn("第 1 轮 · tool", main_text)  # 旧轮次已挪走
            self.assertIn("第 6 轮 · tool", main_text)  # 最近轮次留在主文件
            self.assertLess(len(main_text.encode("utf-8")), 3000)
            main_ns = [t["n"] for t in read_thread(store, "T-rot")]
            self.assertEqual(main_ns[-1], 6)
            self.assertEqual(main_ns, sorted(main_ns))

            # 轮转后继续追加：编号接在历史最大轮次之后
            append_thread_turn(
                store, "T-rot", "tool", "第 7 轮要求", reply="第七轮", conclusion="结论7"
            )
            self.assertIn("第 7 轮 · tool", main.read_text(encoding="utf-8"))
            hist_after = hist.read_text(encoding="utf-8")
            self.assertEqual(hist_after.count("<!-- handoff-turn "), hist_after.count("<!-- /handoff-turn -->"))
            # 历史文件只追加，不改旧内容（新挪入的可以追加，但旧行仍在）
            self.assertTrue(hist_after.startswith(hist_text))


    def test_rule_estimate_factors_and_history(self):
        from handoff.events import Store
        from handoff.runners import (
            estimate_by_rule,
            estimate_desc_feature,
            estimate_for_run,
            record_actual_elapsed,
        )

        store = Store(self.root)
        base = estimate_by_rule("写一句话")
        self.assertGreaterEqual(base["timeout"], 300)
        self.assertLessEqual(base["timeout"], 1800)
        self.assertGreaterEqual(base["ttl"], base["timeout"] + 120)
        self.assertIn("规则估算", base["reason"])

        dsh = estimate_by_rule("写一句话", runner_cfg={"type": "command", "argv": ["dsh.cmd", "headless", "-"]})
        self.assertEqual(dsh["timeout"], base["timeout"] + 60, "DSH 启动慢 +60")
        act = estimate_by_rule("分析一下修改后的文件")
        self.assertEqual(act["timeout"], base["timeout"] + 120, "动作词 +120")
        att = estimate_by_rule("读一下", attachments=3, attach_chars=8000)
        self.assertEqual(att["timeout"], estimate_by_rule("读一下")["timeout"] + (8000 // 500) * 30 + 90)
        capped = estimate_by_rule("长" * 5000, attachments=50, attach_chars=500000)
        self.assertEqual(capped["timeout"], 1800)

        desc = "分析一下修改后的文件"
        dsh_cfg = {"type": "command", "argv": ["dsh.cmd", "headless", "-"]}
        est = estimate_for_run(store, "t-h", "dsh", desc, runner_cfg=dsh_cfg, attachments=1, attach_chars=2000)
        self.assertEqual(est["source"], "rule")
        self.assertEqual(est["idle_timeout"], 0, "DSH 不流式输出，空闲超时关闭")
        wb = estimate_for_run(store, "t-h", "workbuddy", desc, runner_cfg={"type": "workbuddy"})
        self.assertEqual(wb["idle_timeout"], 120)

        # 历史校准：按 工具+任务+说明特征 记录；附件正文不影响特征
        record_actual_elapsed(store, "dsh", "t-h", desc, 700.0, timeout=est["timeout"], ok=True)
        est2 = estimate_for_run(
            store, "t-h", "dsh", desc + "\n\n【附件：x.txt】\n正文", runner_cfg=dsh_cfg,
            attachments=1, attach_chars=2000,
        )
        self.assertEqual(est2["source"], "history")
        self.assertEqual(est2["timeout"], 1050)
        self.assertIn("历史校准", est2["reason"])
        # 不同工具互不影响；历史留在 .handoff 下
        wb2 = estimate_for_run(store, "t-h", "workbuddy", desc, runner_cfg={"type": "workbuddy"})
        self.assertEqual(wb2["source"], "rule")
        self.assertTrue((Path(self.root) / ".handoff" / "estimate_history.json").is_file())
        self.assertEqual(estimate_desc_feature(desc + "\n\n【附件：a】\nxxx"), desc)
        # 历史封顶 1800
        record_actual_elapsed(store, "dsh", "t-h", desc, 5000.0, timeout=1800, ok=False)
        est3 = estimate_for_run(store, "t-h", "dsh", desc, runner_cfg=dsh_cfg)
        self.assertEqual(est3["timeout"], 1800)

    def test_call_command_idle_timeout_and_activity(self):
        import time as _time

        from handoff.runners import RunnerError, call_command

        cfg = {
            "type": "command",
            "argv": [sys.executable, "-X", "utf8", "-c", "import time; time.sleep(20)"],
            "prompt_via": "stdin",
        }
        t0 = _time.monotonic()
        with self.assertRaises(RunnerError) as ctx:
            call_command(cfg, "", self.root, 10.0, idle_timeout=0.8)
        self.assertIn("空闲超时", str(ctx.exception))
        self.assertLess(_time.monotonic() - t0, 8.0)

        cfg2 = {
            "type": "command",
            "argv": [
                sys.executable, "-X", "utf8", "-c",
                "import time\nfor i in range(6):\n print('tick', i, flush=True); time.sleep(0.4)",
            ],
            "prompt_via": "stdin",
        }
        out = call_command(cfg2, "", self.root, 10.0, idle_timeout=0.8)
        self.assertIn("tick 5", out)

    def test_run_task_auto_heartbeat_and_records_history(self):
        from unittest import mock

        from handoff import runners as R
        from handoff.events import Store, load_all
        from handoff.runners import save_runner

        store = Store(self.root)
        save_runner(store, "slowecho", {
            "type": "command",
            "argv": [
                sys.executable, "-X", "utf8", "-c",
                "import time,sys; sys.stdin.read(); time.sleep(1.2); print('OK')",
            ],
            "prompt_via": "stdin",
            "timeout": 10,
        })
        with mock.patch.object(R, "AUTO_HEARTBEAT_MIN_INTERVAL", 0.2), mock.patch.object(
            R, "AUTO_HEARTBEAT_MAX_INTERVAL", 0.3
        ):
            info = R.run_task(store, "t-hb", "slowecho", desc="心跳测试", timeout=10, ttl=300, log=lambda *a: None)
        evs = load_all(store).get("slowecho", [])
        hbs = [e for e in evs if e.get("type") == "heartbeat" and e.get("task") == "t-hb"]
        self.assertGreaterEqual(len(hbs), 1, evs)
        self.assertTrue(all(e.get("token") == info["token"] for e in hbs))
        hist = R.load_estimate_history(store)
        recs = [v for v in hist.values() if v.get("task") == "t-hb"]
        self.assertEqual(len(recs), 1)
        self.assertGreater(recs[0]["elapsed"], 1.0)

    def test_task_folder_created_and_custom_out_dir(self):
        from unittest import mock

        from handoff.events import Store
        from handoff.runners import default_out_dir, read_thread, run_task

        store = Store(self.root)
        # 创建任务（claim）就自动建任务同名文件夹
        out = self.run_ok("claim", "t-folder", "--as", "echo")
        self.assertIn("产物目录", out)
        self.assertTrue((Path(self.root) / "t-folder").is_dir())
        self.assertEqual(default_out_dir(store, "t-folder"), Path(self.root) / "t-folder")

        # 默认 run：共享记录落在任务同名文件夹里，artifact 指向它
        with mock.patch("handoff.runners.execute_runner", return_value="【结论】好\n正文"):
            info = run_task(store, "t-def", "echo", desc="测试默认目录", actor="echo", log=lambda *a: None)
        self.assertEqual(info["artifact"], "t-def/t-def-thread.md")
        self.assertTrue((Path(self.root) / "t-def" / "t-def-thread.md").is_file())

        # 手动选的文件夹（可在工作目录外）：自动创建并写进去，不再新建默认同名文件夹
        with tempfile.TemporaryDirectory() as other:
            with mock.patch("handoff.runners.execute_runner", return_value="【结论】一\n正文一"):
                info1 = run_task(
                    store, "t-out", "echo", desc="第一轮", actor="echo", log=lambda *a: None, out_dir=other,
                )
            self.assertEqual(Path(info1["artifact"]), Path(other) / "t-out-thread.md")
            self.assertTrue((Path(other) / "t-out-thread.md").is_file())
            self.assertFalse((Path(self.root) / "t-out").exists())
            with mock.patch("handoff.runners.execute_runner", return_value="【结论】二\n正文二"):
                run_task(store, "t-out", "echo", desc="第二轮", actor="echo", log=lambda *a: None, out_dir=other)
            turns = read_thread(store, "t-out", out_dir=other)
            self.assertEqual([t["n"] for t in turns], [1, 2])
            self.assertIn("正文一", turns[0]["reply"])


if __name__ == "__main__":
    unittest.main()
