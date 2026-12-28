# -*- coding: utf-8 -*-
"""WorkBuddy 独立登录（ACP 方式）与凭据优先级测试（用假 CLI / 假凭据，不碰真实账号）。"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from handoff import runners
from handoff import wb_login


FAKE_ACP_OK = r'''
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    m = msg.get("method")
    if m == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"protocolVersion": 1, "authMethods": [{"id": "external", "name": "Login with Google/Github"}]}}), flush=True)
    elif m == "authenticate":
        print("CodeBuddy Code HTTP Server", flush=True)
        print(json.dumps({"jsonrpc": "2.0", "method": "_codebuddy.ai/authUrl", "params": {"authUrl": "https://www.workbuddy.cn/login?platform=workbuddy&state=test-state&version=2.185.0"}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": "int", "result": {"_meta": {"codebuddy.ai/userinfo": {"userId": "u-1", "userName": "tester", "nickname": "测试用户", "authType": "external"}}}}), flush=True)
        break
'''

FAKE_ACP_ERR = r'''
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    if msg.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"protocolVersion": 1, "authMethods": []}}), flush=True)
    elif msg.get("method") == "authenticate":
        print(json.dumps({"jsonrpc": "2.0", "id": "int", "error": {"code": -32000, "message": "用户取消了授权"}}), flush=True)
        break
'''

FAKE_ACP_EXIT = r'''
import sys
sys.exit(3)
'''


def _write_fake_cli(folder: Path, source: str) -> Path:
    p = folder / "fake_acp_cli.py"
    p.write_text(source, encoding="utf-8")
    return p


class WbLoginTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_auth_status_missing_valid_and_expired(self):
        missing = self.tmp / "nope.info"
        st = wb_login.workbuddy_auth_status(missing)
        self.assertFalse(st["exists"])
        self.assertFalse(st["logged_in"])
        self.assertIn("未登录", wb_login.workbuddy_auth_status_text(st))

        now_ms = int(time.time() * 1000)
        good = self.tmp / "good.info"
        good.write_text(json.dumps({
            "auth": {
                "accessToken": "tok",
                "refreshToken": "rtok",
                "expiresAt": now_ms + 28 * 86400 * 1000,
                "refreshExpiresAt": now_ms + 30 * 86400 * 1000,
            },
            "account": {"nickname": "小明"},
        }, ensure_ascii=False), encoding="utf-8")
        st = wb_login.workbuddy_auth_status(good)
        self.assertTrue(st["exists"])
        self.assertTrue(st["logged_in"])
        self.assertFalse(st["expired"])
        self.assertEqual(st["nickname"], "小明")
        txt = wb_login.workbuddy_auth_status_text(st)
        self.assertIn("已登录", txt)
        self.assertIn("小明", txt)
        self.assertIn("有效期至", txt)

        expired = self.tmp / "expired.info"
        expired.write_text(json.dumps({
            "auth": {
                "accessToken": "tok",
                "refreshToken": "rtok",
                "expiresAt": now_ms - 1000,
                "refreshExpiresAt": now_ms - 1000,
            },
            "account": {"nickname": "小明"},
        }, ensure_ascii=False), encoding="utf-8")
        st = wb_login.workbuddy_auth_status(expired)
        self.assertTrue(st["exists"])
        self.assertFalse(st["logged_in"])
        self.assertTrue(st["expired"])
        self.assertIn("过期", wb_login.workbuddy_auth_status_text(st))

        bad = self.tmp / "bad.info"
        bad.write_text("not json", encoding="utf-8")
        st = wb_login.workbuddy_auth_status(bad)
        self.assertTrue(st["exists"])
        self.assertFalse(st["logged_in"])
        self.assertTrue(st["error"])

    def test_build_workbuddy_env(self):
        with mock.patch.dict(os.environ, {"CODEBUDDY_AUTH_FILE_PATH": "old.info"}, clear=False):
            env = wb_login.build_workbuddy_env(self.tmp, None)
            self.assertNotIn("CODEBUDDY_AUTH_FILE_PATH", env)
            self.assertEqual(env["ELECTRON_RUN_AS_NODE"], "1")
            self.assertEqual(env["CODEBUDDY_FORCE_LITE_WB_BUNDLE"], "1")
            self.assertEqual(env["WORKBUDDY_CONFIG_DIR"], str(self.tmp))
            env2 = wb_login.build_workbuddy_env(self.tmp, self.tmp / "auth" / "handoff-workbuddy.info")
            self.assertEqual(env2["CODEBUDDY_AUTH_FILE_PATH"], str(self.tmp / "auth" / "handoff-workbuddy.info"))

    def test_acp_login_reads_url_and_userinfo(self):
        fake = _write_fake_cli(self.tmp, FAKE_ACP_OK)
        env = wb_login.build_workbuddy_env(self.tmp, self.tmp / "handoff-workbuddy.info")
        urls = []
        res = wb_login.acp_login(
            sys.executable, str(fake), env, cwd=self.tmp, on_url=urls.append,
            timeout=20, init_timeout=10, url_timeout=10,
        )
        self.assertEqual(urls, ["https://www.workbuddy.cn/login?platform=workbuddy&state=test-state&version=2.185.0"])
        self.assertEqual(res["userinfo"]["nickname"], "测试用户")
        self.assertEqual(res["userinfo"]["userId"], "u-1")
        self.assertEqual(res["auth_file"], str(self.tmp / "handoff-workbuddy.info"))

    def test_acp_login_error_response_raises(self):
        fake = _write_fake_cli(self.tmp, FAKE_ACP_ERR)
        env = wb_login.build_workbuddy_env(self.tmp, self.tmp / "handoff-workbuddy.info")
        with self.assertRaises(wb_login.WorkBuddyLoginError) as cm:
            wb_login.acp_login(sys.executable, str(fake), env, cwd=self.tmp,
                               timeout=20, init_timeout=10, url_timeout=10)
        self.assertIn("用户取消了授权", str(cm.exception))

    def test_script_exists_accepts_asar_virtual_path(self):
        # 真实 WorkBuddy 的 CLI 脚本在 app.asar 里：Path(...).is_file() 为假，但 app.asar 存在即可
        res = self.tmp / "resources"
        res.mkdir(parents=True)
        asar = res / "app.asar"
        asar.write_bytes(b"fake asar")
        script = str(asar / "cli" / "bin" / "codebuddy")
        self.assertFalse(Path(script).is_file())
        self.assertTrue(wb_login._script_exists(script))
        self.assertFalse(wb_login._script_exists(str(res / "nope.asar" / "cli" / "bin" / "codebuddy")))
        self.assertFalse(wb_login._script_exists(""))
        # 普通真实脚本文件仍然接受
        real = self.tmp / "cli.js"
        real.write_text("// x", encoding="utf-8")
        self.assertTrue(wb_login._script_exists(str(real)))
        # acp_login：虚拟路径合法但 exe 不存在 / asar 不存在时给出明确错误
        env = wb_login.build_workbuddy_env(self.tmp, self.tmp / "a.info")
        with self.assertRaises(wb_login.WorkBuddyLoginError) as cm:
            wb_login.acp_login(sys.executable, str(self.tmp / "missing" / "codebuddy"), env, cwd=self.tmp)
        self.assertIn("未找到 WorkBuddy 内置 CLI 脚本", str(cm.exception))

    def test_acp_login_early_exit_and_cancel(self):
        fake = _write_fake_cli(self.tmp, FAKE_ACP_EXIT)
        env = wb_login.build_workbuddy_env(self.tmp, self.tmp / "handoff-workbuddy.info")
        with self.assertRaises(wb_login.WorkBuddyLoginError):
            wb_login.acp_login(sys.executable, str(fake), env, cwd=self.tmp,
                               timeout=20, init_timeout=10, url_timeout=10)
        # 取消：stop_event 预先置位 → 立刻报“已取消”
        fake_ok = _write_fake_cli(self.tmp, FAKE_ACP_OK)
        ev = threading.Event()
        ev.set()
        with self.assertRaises(wb_login.WorkBuddyLoginError) as cm:
            wb_login.acp_login(sys.executable, str(fake_ok), env, cwd=self.tmp,
                               stop_event=ev, timeout=20, init_timeout=10, url_timeout=10)
        self.assertIn("取消", str(cm.exception))

    def test_auth_file_prefers_handoff_credential_and_skips_desktop(self):
        cfg = self.tmp / "wcfg"
        auth_dir = cfg / "auth"
        auth_dir.mkdir(parents=True)
        # 只有桌面端凭据 → 不采用（独立 CLI 解不开桌面端加密信封）
        (auth_dir / "workbuddy-desktop.info").write_text("{}", encoding="utf-8")
        self.assertIsNone(runners._wb_auth_file(cfg))
        # 有 Handoff 独立凭据 → 优先用它
        handoff_auth = runners.workbuddy_handoff_auth_file(cfg)
        self.assertEqual(handoff_auth, auth_dir / "handoff-workbuddy.info")
        handoff_auth.write_text("{}", encoding="utf-8")
        self.assertEqual(runners._wb_auth_file(cfg), handoff_auth)
        # 其他旧独立文件仍可兜底
        handoff_auth.unlink()
        legacy = auth_dir / "other-standalone.info"
        legacy.write_text("{}", encoding="utf-8")
        self.assertEqual(runners._wb_auth_file(cfg), legacy)

    def test_call_workbuddy_uses_handoff_auth_file_env(self):
        cfg = self.tmp / "wcfg"
        auth_dir = cfg / "auth"
        auth_dir.mkdir(parents=True)
        handoff_auth = auth_dir / "handoff-workbuddy.info"
        handoff_auth.write_text('{"auth":{"accessToken":"t"}}', encoding="utf-8")
        (auth_dir / "workbuddy-desktop.info").write_text("{}", encoding="utf-8")
        probe = self.tmp / "probe.json"
        fake = self.tmp / "fake_wb.py"
        # 假 ACP CLI：记录启动参数/环境变量，按 initialize → session/new → session/prompt 回应
        fake.write_text(
            "import json, os, sys\n"
            "open(r'%s', 'w', encoding='utf-8').write(json.dumps({"
            "'argv': sys.argv, 'auth': os.environ.get('CODEBUDDY_AUTH_FILE_PATH'), "
            "'cfg': os.environ.get('WORKBUDDY_CONFIG_DIR'), 'lite': os.environ.get('CODEBUDDY_FORCE_LITE_WB_BUNDLE'), "
            "'node': os.environ.get('ELECTRON_RUN_AS_NODE')}, ensure_ascii=False))\n"
            "for line in sys.stdin:\n"
            "    try:\n"
            "        msg = json.loads(line)\n"
            "    except Exception:\n"
            "        continue\n"
            "    m = msg.get('method')\n"
            "    if m == 'initialize':\n"
            "        print('CodeBuddy Code HTTP Server', flush=True)\n"
            "        print(json.dumps({'jsonrpc': '2.0', 'id': msg.get('id'), 'result': {'protocolVersion': 1, 'authMethods': []}}), flush=True)\n"
            "    elif m == 'session/new':\n"
            "        print(json.dumps({'jsonrpc': '2.0', 'id': msg.get('id'), 'result': {'sessionId': 's-1', 'models': {'availableModels': []}}}), flush=True)\n"
            "    elif m == 'session/prompt':\n"
            "        print(json.dumps({'jsonrpc': '2.0', 'method': 'session/update', 'params': {'sessionId': 's-1', 'update': {'sessionUpdate': 'agent_message_chunk', 'content': {'type': 'text', 'text': '【结论】ok'}}}}, ensure_ascii=False), flush=True)\n"
            "        print(json.dumps({'jsonrpc': '2.0', 'id': msg.get('id'), 'result': {'stopReason': 'end_turn'}}), flush=True)\n"
            "        break\n"
            % str(probe),
            encoding="utf-8",
        )
        with mock.patch.object(runners, "_find_workbuddy", return_value=(sys.executable, str(fake))), \
                mock.patch.dict(os.environ, {"WORKBUDDY_CONFIG_DIR": str(cfg)}, clear=False):
            reply = runners.call_workbuddy(
                {"type": "workbuddy", "model": "hy4.1-flash", "permission_mode": "acceptEdits"},
                "你好", self.tmp, 30,
            )
        self.assertEqual(reply, "【结论】ok")
        got = json.loads(probe.read_text(encoding="utf-8"))
        argv = got["argv"]
        self.assertEqual(got["auth"], str(handoff_auth))
        self.assertEqual(got["cfg"], str(cfg))
        self.assertEqual(got["lite"], "1")
        self.assertEqual(got["node"], "1")
        # 走 ACP 会话，不是旧的 -p 无头模式
        self.assertNotIn("-p", argv)
        self.assertEqual(argv[1:3], ["--serve", "--acp"])
        self.assertEqual(argv[argv.index("--acp-transport") + 1], "stdio")
        self.assertEqual(argv[argv.index("--model") + 1], "hy4.1-flash")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "acceptEdits")
        self.assertIn("--no-session-persistence", argv)


if __name__ == "__main__":
    unittest.main()
