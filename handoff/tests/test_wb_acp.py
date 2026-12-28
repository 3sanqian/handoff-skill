# -*- coding: utf-8 -*-
"""WorkBuddy ACP 会话执行与权限确认测试（用假 ACP CLI，不启动真实 WorkBuddy）。"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from handoff import runners, wb_acp
from handoff.wb_acp import WorkBuddyAcpError, _permission_files, _permission_text, _pick_option, acp_run

# 假 ACP CLI：按 FAKE_ACP_MODE 模拟 initialize / session/new / session/prompt / session/request_permission。
# 额外往 stdout 打非 JSON 横幅，验证客户端会忽略。
FAKE_ACP_CLI = r'''
import json, os, sys, time

LOG = os.environ.get("FAKE_ACP_LOG") or ""
TARGET = os.environ.get("FAKE_ACP_TARGET") or ""
MODE = os.environ.get("FAKE_ACP_MODE") or "perm"
SECOND = os.environ.get("FAKE_ACP_SECOND") == "1"

log = {"argv": list(sys.argv[1:]), "seq": []}


def save():
    if LOG:
        with open(LOG, "w", encoding="utf-8") as f:
            json.dump(log, f, ensure_ascii=False)


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def emit_raw(s):
    sys.stdout.write(s + "\n")
    sys.stdout.flush()


def read_msg():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            return json.loads(line)
        except Exception:
            continue
    return None


emit_raw("CodeBuddy Code HTTP Server")
emit_raw("Endpoint: http://127.0.0.1:0")
if MODE == "exit_now":
    save()
    sys.exit(3)

PROMPT_ID = None
while True:
    msg = read_msg()
    if msg is None:
        break
    m = msg.get("method")
    mid = msg.get("id")
    log["seq"].append(m if m else ("resp:" + str(mid)))
    save()
    if m == "initialize":
        if MODE == "init_err":
            emit({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "初始化炸了"}})
            break
        emit_raw("some startup noise that is not json")
        emit({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "authMethods": [{"id": "external"}]}})
    elif m == "session/new":
        log["new_params"] = msg.get("params")
        save()
        emit_raw("")
        emit({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "sess-1", "models": {"availableModels": []}}})
    elif m == "session/load":
        log["load_params"] = msg.get("params")
        save()
        sid = str((msg.get("params") or {}).get("sessionId") or "")
        if MODE == "load_err" or sid == "sess-bad":
            emit({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "会话不存在"}})
        else:
            emit({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}})
    elif m == "session/prompt":
        log["prompt"] = msg.get("params")
        save()
        if MODE == "exit_after_prompt":
            save()
            sys.exit(2)
        if MODE == "hang":
            time.sleep(30)
            break
        if MODE == "rpc_err":
            emit({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "模型不可用"}})
            break
        if MODE == "no_text":
            emit({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "cancelled"}})
            break
        if MODE == "meta_err":
            emit({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "error", "_meta": {"codebuddy.ai/errorMessage": "余额不足"}}})
            break
        # 权限确认流程
        emit({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": "sess-1",
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "准备操作。"}}}})
        reqs = [{"id": 101, "tool": "Write", "raw": {"file_path": TARGET, "content": "hello-acp"}}]
        if SECOND:
            reqs.append({"id": 102, "tool": "Bash", "raw": {"command": "echo hi"}})
        results = []
        for i, rq in enumerate(reqs):
            emit({
                "jsonrpc": "2.0", "id": rq["id"], "method": "session/request_permission",
                "params": {
                    "sessionId": "sess-1",
                    "options": [
                        {"kind": "allow_always", "name": "Always Allow", "optionId": "allow_always"},
                        {"kind": "allow_once", "name": "Allow", "optionId": "allow"},
                        {"kind": "reject_once", "name": "Reject", "optionId": "reject"},
                    ],
                    "toolCall": {
                        "toolCallId": "tc-%d" % i,
                        "rawInput": rq["raw"],
                        "_meta": {"codebuddy.ai/toolName": rq["tool"]},
                    },
                },
            })
            resp = read_msg()
            while resp is not None and str(resp.get("id")) != str(rq["id"]):
                resp = read_msg()
            if resp is None:
                break
            outcome = (resp.get("result") or {}).get("outcome") or {}
            results.append({"id": rq["id"], "outcome": outcome})
            log["permission_results"] = results
            save()
            selected = outcome.get("outcome") == "selected"
            if selected and outcome.get("optionId") in ("allow", "allow_always") and rq["tool"] == "Write":
                with open(TARGET, "w", encoding="utf-8") as f:
                    f.write(rq["raw"]["content"])
        if resp is None:
            break
        final = "已写入。" if (TARGET and os.path.exists(TARGET)) else "未写入。"
        emit({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": "sess-1",
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": final}}}})
        emit({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
        break
'''

REAL_OPTIONS = [
    {"kind": "allow_always", "name": "Always Allow", "optionId": "allow_always"},
    {"kind": "allow_once", "name": "Allow", "optionId": "allow"},
    {"kind": "reject_once", "name": "Reject", "optionId": "reject"},
]


class WbAcpTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.fake = self.tmp / "fake_acp_cli.py"
        self.fake.write_text(FAKE_ACP_CLI, encoding="utf-8")
        self.target = self.tmp / "out.txt"
        self.log = self.tmp / "acp_log.json"
        runners.set_permission_asker(None)

    def tearDown(self):
        runners.set_permission_asker(None)
        self.tmpdir.cleanup()

    def _env(self, mode: str, second: bool = False) -> dict:
        env = os.environ.copy()
        for k in list(env):
            if k.startswith("FAKE_ACP_"):
                env.pop(k, None)
        env.update({
            "FAKE_ACP_LOG": str(self.log),
            "FAKE_ACP_TARGET": str(self.target),
            "FAKE_ACP_MODE": mode,
            "FAKE_ACP_SECOND": "1" if second else "",
        })
        return env

    def _run(self, mode: str, on_permission=None, timeout=20, second=False, **kw):
        return acp_run(
            sys.executable, str(self.fake), self._env(mode, second), self.tmp, "写文件",
            model="hy4.1-flash", permission_mode="default", timeout=timeout,
            on_permission=on_permission, **kw,
        )

    def _log(self) -> dict:
        return json.loads(self.log.read_text(encoding="utf-8"))

    # ---- 选项挑选 / 说明文本 ----
    def test_pick_option_maps_decisions(self):
        self.assertEqual(_pick_option(REAL_OPTIONS, "allow"), "allow")
        self.assertEqual(_pick_option(REAL_OPTIONS, "allow_always"), "allow_always")
        self.assertEqual(_pick_option(REAL_OPTIONS, "reject"), "reject")
        self.assertEqual(_pick_option(REAL_OPTIONS, "未知决定"), "reject")
        # 缺 allow 时 allow 类决定可退到 allow_always，allow_always 优先挑 allow_always
        only_always = [{"kind": "allow_always", "optionId": "aa"}]
        self.assertEqual(_pick_option(only_always, "allow"), "aa")
        self.assertEqual(_pick_option(only_always, "allow_always"), "aa")
        # 按 kind 前缀兜底（CLI 以后改 kind 名字）
        self.assertEqual(_pick_option([{"kind": "allow_once", "optionId": "ok"}], "allow_always"), "ok")
        self.assertEqual(_pick_option([{"kind": "reject_always", "optionId": "no"}], "reject"), "no")
        # 找不到匹配 / 空列表 → None（回 cancelled）
        self.assertIsNone(_pick_option([{"kind": "reject_once", "optionId": "r"}], "allow"))
        self.assertIsNone(_pick_option([], "allow"))
        self.assertIsNone(_pick_option(None, "reject"))
        self.assertIsNone(_pick_option([{"kind": "allow_once"}], "allow"))  # 没有 optionId

    def test_permission_text_formats_write_bash_edit_and_fallback(self):
        tool, detail = _permission_text({
            "toolCall": {
                "rawInput": {"file_path": "C:/x/out.txt", "content": "hello"},
                "_meta": {"codebuddy.ai/toolName": "Write"},
            }
        })
        self.assertEqual(tool, "Write")
        self.assertIn("文件：C:/x/out.txt", detail)
        self.assertIn("写入内容（5 字）", detail)
        self.assertIn("hello", detail)

        tool, detail = _permission_text({
            "toolCall": {"title": "Bash", "rawInput": {"command": "echo hi"}}
        })
        self.assertEqual(tool, "Bash")
        self.assertIn("命令：echo hi", detail)

        long_cmd = "x" * 900
        _, detail = _permission_text({"toolCall": {"rawInput": {"command": long_cmd}}})
        self.assertIn("命令：" + "x" * 800, detail)
        self.assertNotIn("x" * 801, detail)

        _, detail = _permission_text({
            "toolCall": {"rawInput": {"file_path": "a.txt", "old_string": "旧内容", "new_string": "新内容"}}
        })
        self.assertIn("原内容：旧内容", detail)
        self.assertIn("新内容：新内容", detail)

        _, detail = _permission_text({"toolCall": {"rawInput": {"url": "https://example.com"}}})
        self.assertIn("地址：https://example.com", detail)

        _, detail = _permission_text({"toolCall": {"rawInput": {"foo": "bar", "n": 1}}})
        self.assertIn('"foo": "bar"', detail)

        _, detail = _permission_text({})
        self.assertEqual(detail, "（无参数）")
        _, detail = _permission_text("不是字典")
        self.assertEqual(detail, "（无参数）")

    def test_permission_files_extracts_target_files(self):
        self.assertEqual(_permission_files({
            "toolCall": {"rawInput": {"file_path": "C:/x/out.txt", "content": "hi"}}
        }), ["C:/x/out.txt"])
        self.assertEqual(_permission_files({
            "toolCall": {"rawInput": {"path": "a.py", "notebook_path": "b.ipynb"}}
        }), ["a.py", "b.ipynb"])
        # 去重、保序、支持 files / edits / locations 里的路径
        self.assertEqual(_permission_files({
            "toolCall": {
                "rawInput": {
                    "file_path": "a.txt",
                    "files": ["b.txt", {"file_path": "a.txt"}, {"path": "c.txt"}],
                    "edits": [{"file_path": "d.txt"}, {"target_file": "e.txt"}],
                },
                "locations": [{"path": "f.txt"}, {"file_path": "b.txt"}],
            }
        }), ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt", "f.txt"])
        self.assertEqual(_permission_files({"toolCall": {"rawInput": {"command": "echo hi"}}}), [])
        self.assertEqual(_permission_files({}), [])
        self.assertEqual(_permission_files("不是字典"), [])

    def test_acp_run_includes_files_in_permission_request(self):
        asked = []
        self._run("perm", on_permission=lambda req: (asked.append(req), "allow")[1])
        self.assertEqual(len(asked), 1)
        self.assertEqual(asked[0].get("files"), [str(self.target)])

    def test_acp_run_stop_requested_kills_cli_and_raises(self):
        import threading

        task = "t-acp-stop"
        runners.begin_active_task(task)
        box = {}

        def worker():
            old = getattr(runners._RUN_CTX, "task", None)
            runners._RUN_CTX.task = task
            try:
                self._run("hang", timeout=20)
            except Exception as ex:
                box["err"] = ex
            finally:
                if old is None:
                    try:
                        del runners._RUN_CTX.task
                    except Exception:
                        pass
                else:
                    runners._RUN_CTX.task = old

        th = threading.Thread(target=worker, daemon=True)
        th.start()
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.log.exists():
                    break
                time.sleep(0.05)
            self.assertTrue(self.log.exists(), "假 CLI 应已进入 prompt 阶段")
            self.assertTrue(runners.stop_active_task(task))
            th.join(timeout=8)
            self.assertFalse(th.is_alive(), "停止后 acp_run 应尽快退出")
            self.assertIn("已手动停止", str(box.get("err")))
        finally:
            runners.clear_active_task(task)

    # ---- 正常流程 ----
    def test_acp_run_allow_once_writes_file_and_returns_reply(self):
        asked = []

        def ask(req):
            asked.append(req)
            return "allow"

        reply = self._run("perm", on_permission=ask)
        self.assertIn("准备操作。", reply)
        self.assertIn("已写入。", reply)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "hello-acp")
        self.assertEqual(len(asked), 1)
        self.assertEqual(asked[0]["tool"], "Write")
        self.assertIn("文件：" + str(self.target), asked[0]["detail"])
        self.assertIn("写入内容", asked[0]["detail"])
        self.assertIn("toolCall", asked[0]["raw"])

        log = self._log()
        argv = log["argv"]
        self.assertEqual(argv[:3], ["--serve", "--acp", "--acp-transport"])
        self.assertEqual(argv[3], "stdio")
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "hy4.1-flash")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "default")
        self.assertEqual(log["new_params"]["cwd"], str(self.tmp))
        self.assertEqual(log["new_params"]["workingDirectory"], str(self.tmp))
        self.assertEqual(log["new_params"]["mcpServers"], [])
        self.assertEqual(log["prompt"]["sessionId"], "sess-1")
        self.assertEqual(log["prompt"]["prompt"], [{"type": "text", "text": "写文件"}])
        self.assertEqual(log["permission_results"][0]["outcome"], {"outcome": "selected", "optionId": "allow"})

    def test_acp_run_allow_always_picks_allow_always_option(self):
        reply = self._run("perm", on_permission=lambda req: "allow_always")
        self.assertIn("已写入。", reply)
        self.assertEqual(self.target.read_text(encoding="utf-8"), "hello-acp")
        log = self._log()
        self.assertEqual(log["permission_results"][0]["outcome"], {"outcome": "selected", "optionId": "allow_always"})

    def test_acp_run_reject_and_invalid_answers_do_not_write(self):
        for ans in ("reject", "yes", "", None):
            if self.target.exists():
                self.target.unlink()
            asked = []
            reply = self._run("perm", on_permission=lambda req, a=ans: (asked.append(req), a)[1])
            self.assertFalse(self.target.exists(), f"决定 {ans!r} 不应写文件")
            self.assertIn("未写入。", reply)
            self.assertIn("准备操作。", reply)
            self.assertEqual(len(asked), 1)
            log = self._log()
            self.assertEqual(log["permission_results"][0]["outcome"], {"outcome": "selected", "optionId": "reject"})

    def test_acp_run_no_callback_or_callback_exception_rejects(self):
        reply = self._run("perm", on_permission=None)
        self.assertFalse(self.target.exists())
        self.assertIn("未写入。", reply)
        self.assertEqual(self._log()["permission_results"][0]["outcome"]["optionId"], "reject")

        def boom(req):
            raise RuntimeError("弹窗炸了")

        reply = self._run("perm", on_permission=boom)
        self.assertFalse(self.target.exists())
        self.assertIn("未写入。", reply)
        self.assertEqual(self._log()["permission_results"][0]["outcome"]["optionId"], "reject")

    def test_acp_run_handles_multiple_permission_requests_in_order(self):
        seen = []

        def ask(req):
            seen.append(req["tool"])
            return "allow" if req["tool"] == "Write" else "reject"

        reply = self._run("perm", on_permission=ask, second=True)
        self.assertEqual(seen, ["Write", "Bash"])
        self.assertIn("已写入。", reply)
        log = self._log()
        self.assertEqual([r["outcome"]["optionId"] for r in log["permission_results"]], ["allow", "reject"])

    def test_acp_run_waits_for_user_without_counting_time_into_timeout(self):
        def slow_ask(req):
            time.sleep(1.0)
            return "allow"

        t0 = time.monotonic()
        reply = self._run("perm", on_permission=slow_ask, timeout=0.5)
        elapsed = time.monotonic() - t0
        self.assertIn("已写入。", reply)
        self.assertTrue(self.target.exists())
        self.assertGreaterEqual(elapsed, 0.9, "应等用户决定 1 秒")

    # ---- 会话续聊（keep_session / session/load） ----
    def test_acp_run_keep_session_and_resume(self):
        saved = []
        reply = self._run("perm", on_permission=lambda r: "allow", keep_session=True, on_session=saved.append)
        self.assertIn("已写入。", reply)
        log = self._log()
        self.assertNotIn("--no-session-persistence", log["argv"])
        self.assertEqual(saved, ["sess-1"])

        # 带上次会话 id 续聊：先 session/load，再用同一个 sessionId 发 prompt
        saved2 = []
        reply = self._run("perm", on_permission=lambda r: "allow", keep_session=True,
                          session_id="sess-old", on_session=saved2.append)
        self.assertIn("已写入。", reply)
        log = self._log()
        self.assertIn("session/load", log["seq"])
        self.assertEqual(log["load_params"]["sessionId"], "sess-old")
        self.assertEqual(log["load_params"]["cwd"], str(self.tmp))
        self.assertEqual(log["prompt"]["sessionId"], "sess-old")
        self.assertEqual(saved2, ["sess-old"])

        # 加载失败（会话不存在）自动退回新建会话
        saved3 = []
        reply = self._run("perm", on_permission=lambda r: "allow", keep_session=True,
                          session_id="sess-bad", on_session=saved3.append)
        self.assertIn("已写入。", reply)
        log = self._log()
        self.assertIn("session/load", log["seq"])
        self.assertIn("session/new", log["seq"])
        self.assertEqual(log["prompt"]["sessionId"], "sess-1")
        self.assertEqual(saved3, ["sess-1"])

        # 默认（不续聊）：仍带 --no-session-persistence，且绝不发 session/load
        saved4 = []
        self._run("perm", session_id="sess-old", on_session=saved4.append)
        log = self._log()
        self.assertIn("--no-session-persistence", log["argv"])
        self.assertNotIn("load_params", log)
        self.assertNotIn("session/load", log["seq"])
        self.assertEqual(saved4, [])

    def test_call_workbuddy_keep_session_routing(self):
        cfg_dir = self.tmp / "wcfg"
        (cfg_dir / "auth").mkdir(parents=True)
        env = self._env("perm")
        env["WORKBUDDY_CONFIG_DIR"] = str(cfg_dir)
        cfg = {"type": "workbuddy", "name": "WorkBuddy", "model": "hy4.1-flash",
               "permission_mode": "default", "keep_session": True}
        saved = []
        with mock.patch.object(runners, "_find_workbuddy", return_value=(sys.executable, str(self.fake))), \
                mock.patch.dict(os.environ, env, clear=True):
            reply = runners.call_workbuddy(cfg, "写文件", self.tmp, 20,
                                           session_id="sess-old", on_session=saved.append)
        self.assertIn("未写入。", reply)
        log = self._log()
        self.assertNotIn("--no-session-persistence", log["argv"])
        self.assertEqual(log["prompt"]["sessionId"], "sess-old")
        self.assertEqual(saved, ["sess-old"])

        cfg2 = {"type": "workbuddy", "name": "WorkBuddy", "model": "hy4.1-flash", "permission_mode": "default"}
        saved2 = []
        with mock.patch.object(runners, "_find_workbuddy", return_value=(sys.executable, str(self.fake))), \
                mock.patch.dict(os.environ, env, clear=True):
            runners.call_workbuddy(cfg2, "写文件", self.tmp, 20,
                                   session_id="sess-old", on_session=saved2.append)
        log = self._log()
        self.assertIn("--no-session-persistence", log["argv"])
        self.assertNotIn("session/load", log["seq"])
        self.assertEqual(saved2, [])

    # ---- 异常路径 ----
    def test_acp_run_missing_script_raises(self):
        with self.assertRaises(WorkBuddyAcpError) as cm:
            acp_run(sys.executable, str(self.tmp / "missing.py"), self._env("perm"), self.tmp, "hi")
        self.assertIn("未找到 WorkBuddy 内置 CLI 脚本", str(cm.exception))

    def test_acp_run_init_error_and_early_exit(self):
        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("init_err")
        self.assertIn("初始化失败", str(cm.exception))
        self.assertIn("初始化炸了", str(cm.exception))

        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("exit_now")
        self.assertIn("提前退出", str(cm.exception))
        self.assertIn("3", str(cm.exception))

        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("exit_after_prompt")
        self.assertIn("提前退出", str(cm.exception))

    def test_acp_run_timeout(self):
        t0 = time.monotonic()
        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("hang", timeout=0.5)
        elapsed = time.monotonic() - t0
        self.assertIn("超时", str(cm.exception))
        self.assertLess(elapsed, 8, "超时应及时返回而不是等子进程睡完")

    def test_acp_run_rpc_error_meta_error_and_empty_reply(self):
        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("rpc_err")
        self.assertIn("报告错误", str(cm.exception))
        self.assertIn("模型不可用", str(cm.exception))

        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("meta_err")
        self.assertIn("余额不足", str(cm.exception))

        with self.assertRaises(WorkBuddyAcpError) as cm:
            self._run("no_text")
        self.assertIn("未返回答复", str(cm.exception))
        self.assertIn("cancelled", str(cm.exception))

    # ---- 权限回调注册 / call_workbuddy 接线 ----
    def test_permission_asker_registry(self):
        self.assertEqual(runners._ask_permission({"tool": "Write"}), "reject")
        runners.set_permission_asker(lambda req: "allow")
        self.assertEqual(runners._ask_permission({"tool": "Write"}), "allow")
        runners.set_permission_asker(lambda req: "乱写")
        self.assertEqual(runners._ask_permission({"tool": "Write"}), "reject")

        def boom(req):
            raise RuntimeError("x")

        runners.set_permission_asker(boom)
        self.assertEqual(runners._ask_permission({"tool": "Write"}), "reject")

        class Holder:
            def ask(self, req):
                return "allow_always"

        h = Holder()
        runners.set_permission_asker(h.ask)
        runners.clear_permission_asker(lambda req: "reject")  # 不是当前回调 → 不清
        self.assertEqual(runners._ask_permission({"tool": "Write"}), "allow_always")
        runners.clear_permission_asker(h.ask)  # 同一个方法（新绑定对象）→ 清掉
        self.assertEqual(runners._ask_permission({"tool": "Write"}), "reject")

    def test_call_workbuddy_routes_permission_through_registered_asker(self):
        cfg_dir = self.tmp / "wcfg"
        (cfg_dir / "auth").mkdir(parents=True)
        seen = []

        def asker(req):
            seen.append(req)
            return "allow"

        old = getattr(runners._RUN_CTX, "task", None)
        runners._RUN_CTX.task = "t-perm"
        runners.set_permission_asker(asker)
        try:
            env = self._env("perm")
            env["WORKBUDDY_CONFIG_DIR"] = str(cfg_dir)
            cfg = {"type": "workbuddy", "name": "WorkBuddy", "model": "hy4.1-flash", "permission_mode": "default"}
            with mock.patch.object(runners, "_find_workbuddy", return_value=(sys.executable, str(self.fake))), \
                    mock.patch.dict(os.environ, env, clear=True):
                reply = runners.call_workbuddy(cfg, "写文件", self.tmp, 20)
        finally:
            if old is None:
                try:
                    del runners._RUN_CTX.task
                except Exception:
                    pass
            else:
                runners._RUN_CTX.task = old
        self.assertIn("已写入。", reply)
        self.assertTrue(self.target.exists())
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["task"], "t-perm")
        self.assertEqual(seen[0]["runner"], "WorkBuddy")
        self.assertEqual(seen[0]["tool"], "Write")
        self.assertIn("文件：", seen[0]["detail"])
        self.assertIn("raw", seen[0])

    def test_call_workbuddy_without_gui_rejects_file_ops(self):
        cfg_dir = self.tmp / "wcfg"
        (cfg_dir / "auth").mkdir(parents=True)
        env = self._env("perm")
        env["WORKBUDDY_CONFIG_DIR"] = str(cfg_dir)
        cfg = {"type": "workbuddy", "model": "hy4.1-flash"}
        with mock.patch.object(runners, "_find_workbuddy", return_value=(sys.executable, str(self.fake))), \
                mock.patch.dict(os.environ, env, clear=True):
            reply = runners.call_workbuddy(cfg, "写文件", self.tmp, 20)
        self.assertFalse(self.target.exists(), "没有界面回调时应拒绝写文件")
        self.assertIn("未写入。", reply)


if __name__ == "__main__":
    unittest.main()
