# -*- coding: utf-8 -*-
"""清单 1/2/3 的新能力测试：OpenAI 兼容 runner、附件按能力分流、多工具自动串联。"""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from handoff.cli import main
from handoff.attach_batch import AttachmentBatch
from handoff.adapters import check_runners
from handoff.events import Store, load_all
from handoff.runners import (
    DEFAULT_ATTACH_DESC,
    RunnerError,
    _attachment_prompt_block,
    _find_workbuddy,
    call_openai,
    estimate_for_run,
    execute_runner,
    normalize_attachment_files,
    read_thread,
    run_task,
    save_runner,
)


def _init_work(root: str):
    code = main(["--dir", root, "init"])
    assert code == 0


def _write_runners(root: str, runners: dict):
    p = Path(root) / "runners.json"
    data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    data.setdefault("runners", {}).update(runners)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _fake_command_cfg(timeout=30):
    return {"type": "command", "argv": [sys.executable, "-c", "pass"], "prompt_via": "stdin", "timeout": timeout}


class OpenAICompatRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        _init_work(self.root)
        self.store = Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_runner_openai_validation_and_no_secret_fields(self):
        saved = save_runner(self.store, "ds", {
            "type": "openai", "base_url": "https://api.deepseek.com/", "model": "deepseek-chat", "timeout": 600,
        })
        self.assertEqual(saved["type"], "openai")
        self.assertEqual(saved["base_url"], "https://api.deepseek.com")
        self.assertEqual(saved["api_key_env"], "DEEPSEEK_API_KEY")
        raw = (Path(self.root) / "runners.json").read_text(encoding="utf-8")
        self.assertNotIn("sk-", raw)

        # 明文密钥字段一律拒绝
        with self.assertRaises(RunnerError) as cm:
            save_runner(self.store, "ds2", {
                "type": "openai", "base_url": "https://api.deepseek.com", "model": "deepseek-chat",
                "api_key": "sk-123",
            })
        self.assertIn("不要把 API Key 写进 runners.json", str(cm.exception))
        # 各类非法字段
        for bad in (
            {"base_url": "ftp://x", "model": "m"},
            {"base_url": "https://x y", "model": "m"},
            {"base_url": "https://x", "model": ""},
            {"base_url": "https://x", "model": "m", "api_key_env": "1BAD-NAME"},
        ):
            cfg = {"type": "openai", "timeout": 30, **bad}
            with self.assertRaises(RunnerError):
                save_runner(self.store, "dsbad", cfg)
        # 自定义环境变量名
        saved2 = save_runner(self.store, "ds3", {
            "type": "openai", "base_url": "http://127.0.0.1:9/v1", "model": "m", "api_key_env": "MY_LLM_KEY",
        })
        self.assertEqual(saved2["api_key_env"], "MY_LLM_KEY")

    def _serve(self, status=200, body=None, content_type="application/json"):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n).decode("utf-8", errors="replace")
                seen.append({"path": self.path, "headers": dict(self.headers), "body": raw})
                if isinstance(body, (dict, list)):
                    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                else:
                    data = (body or "").encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, seen

    def test_call_openai_success_request_shape_and_headers(self):
        srv, seen = self._serve(200, {"choices": [{"message": {"content": " 你好，世界 "}}]})
        try:
            base = f"http://127.0.0.1:{srv.server_port}"
            cfg = {"type": "openai", "base_url": base, "model": "deepseek-chat", "api_key_env": "TEST_LLM_KEY"}
            with mock.patch.dict(os.environ, {"TEST_LLM_KEY": "sk-test-secret", "NO_PROXY": "127.0.0.1,localhost"}):
                out = execute_runner(cfg, "提示词ABC", Path(self.root), 20)
            self.assertEqual(out, "你好，世界")
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0]["path"], "/chat/completions")
            self.assertEqual(seen[0]["headers"].get("Authorization"), "Bearer sk-test-secret")
            req = json.loads(seen[0]["body"])
            self.assertEqual(req["model"], "deepseek-chat")
            self.assertFalse(req["stream"])
            self.assertEqual(req["messages"][0]["content"], "提示词ABC")
            # 已经带 /chat/completions 的地址不重复拼
            srv2, seen2 = self._serve(200, {"choices": [{"message": {"content": "ok"}}]})
            try:
                base2 = f"http://127.0.0.1:{srv2.server_port}/v1/chat/completions"
                cfg2 = dict(cfg, base_url=base2)
                with mock.patch.dict(os.environ, {"TEST_LLM_KEY": "sk-test-secret", "NO_PROXY": "127.0.0.1,localhost"}):
                    self.assertEqual(call_openai(cfg2, "hi", Path(self.root), 20), "ok")
                self.assertEqual(seen2[0]["path"], "/v1/chat/completions")
            finally:
                srv2.shutdown()
                srv2.server_close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_call_openai_missing_key_and_error_redaction(self):
        cfg = {"type": "openai", "base_url": "http://127.0.0.1:1", "model": "m", "api_key_env": "NO_SUCH_KEY_XYZ"}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NO_SUCH_KEY_XYZ", None)
            with self.assertRaises(RunnerError) as cm:
                call_openai(cfg, "hi", Path(self.root), 5)
        self.assertIn("NO_SUCH_KEY_XYZ", str(cm.exception))
        self.assertIn("不要把 Key 写进 runners.json", str(cm.exception))

        # HTTP 错误：把响应体里的 key 脱敏，并给中文提示
        srv, _seen = self._serve(401, {"error": {"message": "Incorrect API key sk-leak-me-123456"}})
        try:
            cfg2 = {"type": "openai", "base_url": f"http://127.0.0.1:{srv.server_port}",
                    "model": "m", "api_key_env": "TEST_LLM_KEY"}
            with mock.patch.dict(os.environ, {"TEST_LLM_KEY": "sk-leak-me-123456", "NO_PROXY": "127.0.0.1,localhost"}):
                with self.assertRaises(RunnerError) as cm2:
                    call_openai(cfg2, "hi", Path(self.root), 10)
            msg = str(cm2.exception)
            self.assertIn("HTTP 401", msg)
            self.assertNotIn("sk-leak-me-123456", msg)
            self.assertIn("API Key", msg)
        finally:
            srv.shutdown()
            srv.server_close()

        # 非 JSON 返回
        srv, _ = self._serve(200, "<html>oops</html>", content_type="text/html")
        try:
            cfg3 = {"type": "openai", "base_url": f"http://127.0.0.1:{srv.server_port}",
                    "model": "m", "api_key_env": "TEST_LLM_KEY"}
            with mock.patch.dict(os.environ, {"TEST_LLM_KEY": "k", "NO_PROXY": "127.0.0.1,localhost"}):
                with self.assertRaises(RunnerError) as cm3:
                    call_openai(cfg3, "hi", Path(self.root), 10)
            self.assertIn("不是 JSON", str(cm3.exception))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_execute_runner_dispatch_and_estimate_idle_zero(self):
        with mock.patch("handoff.runners.call_openai", return_value="OK") as m:
            cfg = {"type": "openai", "base_url": "https://api.deepseek.com", "model": "m", "api_key_env": "X"}
            self.assertEqual(execute_runner(cfg, "p", Path(self.root), 20), "OK")
            m.assert_called_once()
        est = estimate_for_run(self.store, "t-openai", "oa", "写一段说明",
                               runner_cfg={"type": "openai", "timeout": 600})
        self.assertEqual(est.get("idle_timeout"), 0)
        self.assertGreaterEqual(est.get("timeout"), 300)

    def test_doctor_openai_row_without_network(self):
        save_runner(self.store, "oa", {
            "type": "openai", "base_url": "https://api.deepseek.com", "model": "deepseek-chat",
            "api_key_env": "DOC_TEST_KEY",
        })
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DOC_TEST_KEY", None)
            rows = {r["name"]: r for r in check_runners(self.store)}
        row = rows["oa"]
        self.assertTrue(row["ok"])
        self.assertIn("https://api.deepseek.com", row["detail"])
        self.assertIn("deepseek-chat", row["detail"])
        self.assertIn("DOC_TEST_KEY", row["detail"])
        self.assertIn("不联网", row["detail"])
        self.assertIn("未设置", row["detail"])

        # 手改坏配置（含明文 key 字段）→ doctor 报不可用，而不是崩
        p = Path(self.root) / "runners.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["runners"]["oa_bad"] = {"type": "openai", "base_url": "api.deepseek.com", "model": "", "api_key": "sk-x"}
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        rows = {r["name"]: r for r in check_runners(self.store)}
        self.assertFalse(rows["oa_bad"]["ok"])
        self.assertIn("base_url", rows["oa_bad"]["detail"])
        self.assertIn("api_key", rows["oa_bad"]["detail"])


class AttachmentRoutingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        _init_work(self.root)
        _write_runners(self.root, {
            "wb": {"type": "workbuddy", "timeout": 30, "home": "", "permission_mode": "default"},
            "cmd": _fake_command_cfg(30),
        })
        self.store = Store(self.root)
        self.doc = Path(self.root) / "数据.txt"
        self.doc.write_text("表格正文ABC-987", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_attachment_files(self):
        out = normalize_attachment_files([str(self.doc), {"path": "数据.txt", "text": "预置文字", "truncated": True}],
                                         self.root)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["name"], "数据.txt")
        self.assertTrue(Path(out[0]["path"]).is_absolute())
        self.assertEqual(out[0]["text"], None)
        self.assertEqual(out[1]["path"], str(self.doc.resolve()))
        self.assertEqual(out[1]["text"], "预置文字")
        self.assertTrue(out[1]["truncated"])

    def test_batch_done_reports_structured_attachments(self):
        batch = AttachmentBatch("t-att", Path(self.root) / "t-att", [str(self.doc)])
        batch.start()
        events = []
        deadline = threading.Event()
        # 简单轮询收集事件
        import time
        end = time.time() + 10
        while time.time() < end:
            try:
                kind, payload = batch.events.get(timeout=0.2)
            except Exception:
                if batch.is_done():
                    break
                continue
            events.append((kind, payload))
            if kind == "done":
                break
        done = [p for k, p in events if k == "done"][0]
        atts = done.get("attachments")
        self.assertEqual(len(atts), 1)
        a = atts[0]
        self.assertEqual(a["name"], "数据.txt")
        self.assertTrue(Path(a["path"]).is_file())
        self.assertIn("表格正文ABC-987", a["text"] or "")
        self.assertFalse(a["truncated"])
        self.assertTrue(a["ok"])
        item = [p for k, p in events if k == "item"][0]
        self.assertEqual(item.get("path"), a["path"])
        self.assertIn("表格正文ABC-987", item.get("text") or "")
        self.assertFalse(item.get("truncated"))

    def test_workbuddy_prompt_gets_path_list_without_body(self):
        seen = []

        def fake(cfg, prompt, cwd, timeout, **kw):
            seen.append(prompt)
            return "【结论】已读文件"

        with mock.patch("handoff.runners.execute_runner", side_effect=fake):
            info = run_task(self.store, "t-wb", "wb", desc="请读附件", files=[str(self.doc)], log=lambda *a: None)
        self.assertEqual(info["conclusion"], "已读文件")
        prompt = seen[0]
        self.assertIn("附件清单", prompt)
        self.assertIn("请用你的读文件能力直接读取原件", prompt)
        self.assertIn(str(self.doc.resolve()), prompt)
        self.assertNotIn("表格正文ABC-987", prompt)
        self.assertNotIn("【附件：", prompt)

    def test_command_prompt_gets_extracted_text_or_supplied_text(self):
        seen = []

        def fake(cfg, prompt, cwd, timeout, **kw):
            seen.append(prompt)
            return "【结论】好"

        with mock.patch("handoff.runners.execute_runner", side_effect=fake):
            run_task(self.store, "t-cmd", "cmd", desc="读附件", files=[str(self.doc)], log=lambda *a: None)
        prompt = seen[0]
        self.assertIn("【附件：数据.txt】", prompt)
        self.assertIn("原件路径：", prompt)
        self.assertIn("表格正文ABC-987", prompt)
        self.assertNotIn("附件清单（这些是文件", prompt)

        # 已带 text 时直接用，不再去读文件
        seen.clear()
        with mock.patch("handoff.runners.execute_runner", side_effect=fake):
            run_task(self.store, "t-cmd2", "cmd", desc="读附件",
                     files=[{"path": str(self.doc), "name": "预置.txt", "text": "预置正文ZZZ"}], log=lambda *a: None)
        self.assertIn("【附件：预置.txt】", seen[0])
        self.assertIn("预置正文ZZZ", seen[0])
        self.assertNotIn("表格正文ABC-987", seen[0])

    def test_files_only_run_uses_default_desc(self):
        seen = []
        with mock.patch("handoff.runners.execute_runner",
                        side_effect=lambda cfg, prompt, cwd, timeout, **kw: (seen.append(prompt), "【结论】x")[1]):
            run_task(self.store, "t-only", "wb", desc=None, files=[str(self.doc)], log=lambda *a: None)
        self.assertIn(DEFAULT_ATTACH_DESC, seen[0])
        claims = [e for e in load_all(self.store).get("wb", []) if e.get("type") == "claim"]
        self.assertEqual(claims[-1].get("text"), DEFAULT_ATTACH_DESC)

    def test_attachment_block_truncation_and_missing_file(self):
        block = _attachment_prompt_block([
            {"path": str(self.doc), "name": "数据.txt", "text": "X" * 50000},
            {"path": str(self.doc), "name": "第二个.txt", "text": "Y" * 50000},
        ], "command")
        self.assertIn("原件在：", block)
        self.assertIn("附件总字数已达上限", block)
        missing = _attachment_prompt_block([
            {"path": str(Path(self.root) / "不存在.txt"), "name": "不存在.txt"},
        ], "command")
        self.assertIn("找不到附件原件", missing)


class ChainRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        _init_work(self.root)
        _write_runners(self.root, {
            "a": _fake_command_cfg(20),
            "b": _fake_command_cfg(35),
            "slow1": _fake_command_cfg(500),
            "slow2": _fake_command_cfg(600),
        })
        self.store = Store(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_chain_two_tools_single_claim_thread_and_result_from_b(self):
        calls = []

        def fake(cfg, prompt, cwd, timeout, **kw):
            calls.append({"timeout": timeout, "prompt": prompt})
            if len(calls) == 1:
                return "【结论】A 草稿完成\nA-FULL-BODY"
            return "【结论】B 审校定稿\nB-FULL-BODY"

        with mock.patch("handoff.runners.execute_runner", side_effect=fake):
            info = run_task(self.store, "t-chain", ["a", "b"], desc="先出草稿再审校", log=lambda *a: None)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["timeout"], 20)
        self.assertEqual(calls[1]["timeout"], 35)
        # 第二棒提示词里带上了第一棒的结论/答复和接力说明
        p2 = calls[1]["prompt"]
        self.assertIn("A-FULL-BODY", p2)
        self.assertIn("接力说明", p2)
        self.assertIn("a", p2)
        self.assertIn("先出草稿再审校", p2)

        turns = read_thread(self.store, "t-chain")
        self.assertEqual([t.get("tool") for t in turns], ["a", "b"])
        self.assertEqual(turns[1]["conclusion"], "B 审校定稿")
        self.assertEqual(info["conclusion"], "B 审校定稿")
        self.assertEqual(info["runners"], ["a", "b"])
        self.assertEqual(info["runner"], "a,b")
        self.assertEqual(len(info["rounds"]), 2)
        self.assertEqual([r["runner"] for r in info["rounds"]], ["a", "b"])

        events = load_all(self.store).get("a", [])
        self.assertEqual(len([e for e in events if e.get("type") == "claim"]), 1, "整条链只认领一次")
        results = [e for e in events if e.get("type") == "result"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[-1].get("text"), "B 审校定稿")
        self.assertEqual(results[-1].get("artifact"), "t-chain/t-chain-thread.md")

    def test_chain_stops_on_failure_releases_and_notes(self):
        calls = []

        def fake(cfg, prompt, cwd, timeout, **kw):
            calls.append(prompt)
            raise RunnerError("模拟炸了")

        with mock.patch("handoff.runners.execute_runner", side_effect=fake):
            with self.assertRaises(RunnerError) as cm:
                run_task(self.store, "t-fail", ["a", "b"], desc="两步任务", log=lambda *a: None)
        self.assertEqual(len(calls), 1, "第一棒失败后不能再跑第二棒")
        msg = str(cm.exception)
        self.assertIn("第 1/2 棒 a 执行失败", msg)
        self.assertIn("后续工具不再执行", msg)
        events = load_all(self.store).get("a", [])
        self.assertTrue(any(e.get("type") == "note" and "第 1/2 棒 a 执行失败" in str(e.get("text")) for e in events))
        self.assertTrue(any(e.get("type") == "release" for e in events))
        self.assertFalse(any(e.get("type") == "result" for e in events))
        # 释放后任务不再是 active，可重新派发
        from handoff.derive import fold
        st = fold(load_all(self.store))["tasks"].get("t-fail") or {}
        self.assertNotEqual(st.get("status"), "active")

    def test_chain_ttl_covers_whole_chain(self):
        with mock.patch("handoff.runners.execute_runner", return_value="【结论】ok"):
            run_task(self.store, "t-ttl", ["slow1", "slow2"], desc="两步长任务", ttl=30, log=lambda *a: None)
        claims = [e for e in load_all(self.store).get("slow1", []) if e.get("type") == "claim"]
        self.assertEqual(len(claims), 1)
        self.assertGreaterEqual(int(claims[-1].get("ttl") or 0), 500 + 600 + 120)

    def test_cli_repeated_with_flags_chain(self):
        seen = []
        with mock.patch("handoff.runners.execute_runner",
                        side_effect=lambda cfg, prompt, cwd, timeout, **kw: (seen.append(prompt), f"【结论】第{len(seen)}棒")[1]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["--dir", self.root, "run", "t-cli", "--with", "a", "--with", "b",
                             "--text", "两步走"])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertEqual(len(seen), 2)
        out = buf.getvalue()
        self.assertIn("串联完成：a", out)
        self.assertIn("b", out)
        self.assertIn("完成：第2棒", out)
        turns = read_thread(self.store, "t-cli")
        self.assertEqual([t.get("tool") for t in turns], ["a", "b"])


class WorkBuddyLayoutTest(unittest.TestCase):
    def test_find_workbuddy_supports_unpacked_cli_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ver = root / "versions" / "5.13.2"
            (ver / "resources" / "app.asar.unpacked" / "cli" / "bin").mkdir(parents=True)
            (ver / "WorkBuddy-app.exe").write_bytes(b"stub")
            (ver / "resources" / "app.asar").write_bytes(b"stub")
            cli = ver / "resources" / "app.asar.unpacked" / "cli" / "bin" / "codebuddy"
            cli.write_bytes(b"stub")
            exe, script = _find_workbuddy(str(root))
            self.assertEqual(Path(exe), ver / "WorkBuddy-app.exe")
            self.assertEqual(Path(script), cli)


if __name__ == "__main__":
    unittest.main()
