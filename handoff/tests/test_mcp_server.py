# -*- coding: utf-8 -*-
"""MCP stdio 服务：initialize / tools/list / tools/call 全流程、权限与错误隔离。"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

from handoff import mcp_server, service
from handoff.events import Store


class McpServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, method, params=None, mid=1, actor="mcp"):
        msg = {"jsonrpc": "2.0", "method": method}
        if mid is not None:
            msg["id"] = mid
        if params is not None:
            msg["params"] = params
        return mcp_server.handle_message(msg, self.store, actor)

    def tool(self, name, args=None, actor="mcp"):
        resp = self.send("tools/call", {"name": name, "arguments": args or {}}, actor=actor)
        res = resp["result"]
        self.assertEqual(len(res["content"]), 1)
        self.assertEqual(res["content"][0]["type"], "text")
        return res["content"][0]["text"], res["isError"]

    def test_initialize_ping_tools_list_and_unknown_method(self):
        resp = self.send("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}}, mid=1)
        res = resp["result"]
        self.assertEqual(resp["jsonrpc"], "2.0")
        self.assertEqual(res["protocolVersion"], "2025-03-26")
        self.assertEqual(res["capabilities"], {"tools": {}})
        self.assertEqual(res["serverInfo"]["name"], "handoff")
        self.assertTrue(res["serverInfo"]["version"])
        self.assertIn("handoff_inbox", res["instructions"])
        # 没带协议版本时给默认版本
        self.assertEqual(self.send("initialize", mid=2)["result"]["protocolVersion"], mcp_server.PROTOCOL_VERSION)
        # 通知没有响应
        self.assertIsNone(self.send("notifications/initialized", mid=None))
        self.assertIsNone(self.send("notifications/cancelled", {"requestId": 1}, mid=None))
        self.assertEqual(self.send("ping", mid=3)["result"], {})
        tools = self.send("tools/list", mid=4)["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertEqual(names, {
            "handoff_status", "handoff_task", "handoff_inbox", "handoff_claim",
            "handoff_heartbeat", "handoff_result", "handoff_release",
            "handoff_note", "handoff_veto", "handoff_await", "handoff_search",
        })
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertTrue(t.get("description"))
        claim_schema = next(t for t in tools if t["name"] == "handoff_claim")["inputSchema"]
        self.assertEqual(claim_schema["required"], ["task"])
        # 未知方法
        resp = self.send("no/such", mid=9)
        self.assertEqual(resp["error"]["code"], -32601)
        self.assertIn("未知方法", resp["error"]["message"])
        # 非 dict / 无 id 非通知 → 无响应
        self.assertIsNone(mcp_server.handle_message("x", self.store))
        self.assertIsNone(mcp_server.handle_message({"jsonrpc": "2.0", "method": "ping"}, self.store))

    def test_tools_call_full_workflow(self):
        text, err = self.tool("handoff_claim", {"task": "t1", "actor": "a", "ttl": 600, "text": "写第二章"})
        self.assertFalse(err)
        self.assertIn("token=1", text)

        text, err = self.tool("handoff_claim", {"task": "t1", "actor": "b"})
        self.assertTrue(err)
        self.assertIn("正由 a 持有", text)

        text, err = self.tool("handoff_task", {"task": "t1"})
        self.assertFalse(err)
        self.assertIn("持有者 a token=1", text)
        text, err = self.tool("handoff_task", {"task": "nope"})
        self.assertFalse(err)
        self.assertIn("不存在", text)
        self.assertTrue(self.tool("handoff_task", {})[1])

        text, err = self.tool("handoff_heartbeat", {"task": "t1", "actor": "a", "token": 1})
        self.assertFalse(err)
        self.assertIn("续租", text)
        self.assertTrue(self.tool("handoff_heartbeat", {"task": "t1", "actor": "a"})[1])  # 缺 token
        text, err = self.tool("handoff_heartbeat", {"task": "t1", "actor": "a", "token": "abc"})
        self.assertTrue(err)
        self.assertIn("整数", text)
        text, err = self.tool("handoff_heartbeat", {"task": "t1", "actor": "b", "token": 1})
        self.assertTrue(err)
        self.assertIn("由 a 持有", text)

        text, err = self.tool("handoff_result", {"task": "t1", "actor": "a", "token": 1,
                                                "text": "做完了", "artifact": "t1/x.md"})
        self.assertFalse(err)
        self.assertIn("已交结果 t1", text)
        self.assertTrue(self.tool("handoff_result", {"task": "t1", "actor": "a", "text": "缺token"})[1])
        self.assertTrue(self.tool("handoff_result", {"task": "t1", "actor": "a", "token": 1, "text": "  "})[1])

        text, err = self.tool("handoff_status")
        self.assertFalse(err)
        self.assertIn("t1", text)
        self.assertIn("做完了", text)

        # 完成后没有租约，release 被拒
        text, err = self.tool("handoff_release", {"task": "t1", "actor": "a", "token": 1})
        self.assertTrue(err)
        self.assertIn("没有租约", text)
        self.assertTrue(self.tool("handoff_release", {"task": "t1", "actor": "a"})[1])

        text, err = self.tool("handoff_note", {"actor": "b", "text": "补一句", "task": "t1"})
        self.assertFalse(err)
        self.assertIn("seq=", text)
        text, err = self.tool("handoff_inbox", {"actor": "a", "advance": False})
        self.assertFalse(err)
        self.assertIn("补一句", text)
        self.assertIn("新增", text)
        text, err = self.tool("handoff_inbox", {"actor": "a", "advance": False})
        self.assertIn("补一句", text, "advance=False 不应推进游标")
        text, err = self.tool("handoff_inbox", {"actor": "a"})
        self.assertIn("补一句", text)
        text, err = self.tool("handoff_inbox", {"actor": "a"})
        self.assertIn("没有新事件", text)

        text, err = self.tool("handoff_veto", {"actor": "a", "text": "别动 .handoff"})
        self.assertFalse(err)
        self.assertIn("已记 veto", text)

        # 搜索工具
        text, err = self.tool("handoff_claim", {"task": "t-search", "actor": "a", "text": "写年度总结"})
        self.assertFalse(err)
        self.tool("handoff_result", {"task": "t-search", "actor": "a", "token": 1, "text": "年度总结已完成"})
        text, err = self.tool("handoff_search", {"query": "年度总结"})
        self.assertFalse(err)
        self.assertIn("t-search", text)
        text, err = self.tool("handoff_search", {"query": "不存在的词zzz"})
        self.assertFalse(err)
        self.assertIn("没找到", text)
        self.assertTrue(self.tool("handoff_search", {})[1])

        # 未知工具
        text, err = self.tool("handoff_magic")
        self.assertTrue(err)
        self.assertIn("未知工具", text)

    def test_await_tool_claim_and_wake_and_timeout(self):
        text, err = self.tool("handoff_await", {"task": "t-aw", "timeout": 0, "claim": True, "ttl": 600, "actor": "a"})
        self.assertFalse(err)
        self.assertIn("token=1", text)
        self.assertEqual(service.task_state(self.store, "t-aw")["lease"]["actor"], "a")

        service.note(self.store, "b", "给你的消息")
        text, err = self.tool("handoff_await", {"actor": "a", "timeout": 0})
        self.assertFalse(err)
        self.assertIn("唤醒", text)
        self.assertIn("给你的消息", text)

        text, err = self.tool("handoff_await", {"actor": "c", "task": "t-aw", "timeout": 0})
        self.assertFalse(err)
        self.assertIn("超时", text)

        # 可认领但不 claim：只报告可认领
        text, err = self.tool("handoff_await", {"actor": "c", "task": "t-free", "timeout": 0})
        self.assertFalse(err)
        self.assertIn("可以被 c 认领", text)

    def test_default_actor_and_exception_isolation(self):
        resp = mcp_server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "handoff_claim", "arguments": {"task": "t-def"}}},
            self.store, "mcp1",
        )
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(service.task_state(self.store, "t-def")["lease"]["actor"], "mcp1")
        # 工具内异常被包成 isError，不让服务崩
        with mock.patch.object(mcp_server, "_call_tool", side_effect=RuntimeError("炸了")):
            resp = self.send("tools/call", {"name": "handoff_status"}, mid=7)
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("执行出错", resp["result"]["content"][0]["text"])
        self.assertIn("炸了", resp["result"]["content"][0]["text"])

    def test_run_stdio_loop(self):
        lines = [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "",
            "not json at all",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "handoff_claim", "arguments": {"task": "t-loop", "text": "stdio 测试"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                        "params": {"name": "handoff_status", "arguments": {}}}),
        ]
        stdin = io.StringIO("\n".join(lines) + "\n")
        out = io.StringIO()
        rc = mcp_server.run(self.store, actor="stdio", stdin=stdin, stdout=out)
        self.assertEqual(rc, 0)
        resps = [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]
        self.assertEqual([r["id"] for r in resps], [1, 2, 3])
        self.assertEqual(resps[0]["result"]["serverInfo"]["name"], "handoff")
        self.assertFalse(resps[1]["result"]["isError"])
        self.assertIn("token=1", resps[1]["result"]["content"][0]["text"])
        self.assertIn("t-loop", resps[2]["result"]["content"][0]["text"])

        # 非法身份：打印错误并返回 2
        err = io.StringIO()
        with redirect_stderr(err):
            rc = mcp_server.run(self.store, actor="bad actor", stdin=io.StringIO(""), stdout=io.StringIO())
        self.assertEqual(rc, 2)
        self.assertIn("不合法", err.getvalue())

    def test_cli_mcp_entry_uses_stdio(self):
        from handoff.cli import main
        from contextlib import redirect_stdout

        req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
        old_in, old_out = __import__("sys").stdin, __import__("sys").stdout
        out = io.StringIO()
        try:
            __import__("sys").stdin = io.StringIO(req)
            with redirect_stdout(out):
                rc = main(["--dir", self.tmp.name, "mcp", "--as", "cli-mcp"])
        finally:
            __import__("sys").stdin = old_in
        self.assertEqual(rc, 0)
        resp = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(len(resp["result"]["tools"]), 11)


if __name__ == "__main__":
    unittest.main()
