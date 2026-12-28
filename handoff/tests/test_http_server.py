# -*- coding: utf-8 -*-
"""本地 HTTP 接口：只监听本机、各端点、状态码映射、请求校验。"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

from handoff.events import Store
from handoff.http_server import make_server


class HttpServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.store.init_layout()
        self.srv = make_server(self.store, port=0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def get(self, path):
        try:
            with self.opener.open(self.base + path, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            return ex.code, json.loads(ex.read().decode("utf-8"))

    def post(self, path, data, raw=None):
        body = raw if raw is not None else json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            return ex.code, json.loads(ex.read().decode("utf-8"))

    def test_health_state_and_unknown_paths(self):
        code, body = self.get("/health")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["service"], "handoff")
        self.assertEqual(body["root"], str(self.store.root))
        self.assertTrue(body["version"])

        code, body = self.get("/state")
        self.assertEqual(code, 200)
        self.assertEqual(body["state"]["tasks"], {})
        self.assertIn("暂无任务", body["text"])

        self.assertEqual(self.get("/nope")[0], 404)
        code, body = self.get("/task")
        self.assertEqual(code, 400)
        self.assertIn("缺少 task", body["message"])
        code, body = self.get("/task?task=missing")
        self.assertEqual(code, 404)
        self.assertIn("不存在", body["message"])
        code, body = self.get("/inbox")
        self.assertEqual(code, 400)
        self.assertIn("缺少 as", body["message"])
        code, body = self.get("/await")
        self.assertEqual(code, 400)
        code, body = self.get("/await?as=b&timeout=abc")
        self.assertEqual(code, 400)
        self.assertIn("参数错误", body["message"])
        code, body = self.post("/unknown", {})
        self.assertEqual(code, 400)
        self.assertIn("未知路径", body["message"])

    def test_claim_heartbeat_result_flow_and_status_codes(self):
        code, body = self.post("/claim", {"task": "t1", "actor": "a", "ttl": 600, "text": "干活"})
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["token"], 1)

        code, body = self.get("/task?task=t1")
        self.assertEqual(code, 200)
        self.assertEqual(body["task"], "t1")
        self.assertEqual(body["state"]["lease"]["actor"], "a")
        self.assertEqual(body["state"]["status"], "active")

        # 被占 → 409
        code, body = self.post("/claim", {"task": "t1", "actor": "b"})
        self.assertEqual(code, 409)
        self.assertFalse(body["ok"])
        self.assertIn("正由 a 持有", body["message"])

        # 缺参数 → 400
        code, body = self.post("/claim", {"task": "t2"})
        self.assertEqual(code, 400)
        self.assertIn("缺少参数", body["message"])
        code, body = self.post("/claim", {"task": "t2", "actor": "bad actor"})
        self.assertEqual(code, 400)
        code, body = self.post("/claim", {"task": "t2", "actor": "a", "ttl": 5})
        self.assertEqual(code, 400)

        # 错 token → 403
        code, body = self.post("/heartbeat", {"task": "t1", "actor": "a", "token": 99})
        self.assertEqual(code, 403)
        self.assertIn("token 不对", body["message"])
        code, body = self.post("/heartbeat", {"task": "t1", "actor": "b", "token": 1})
        self.assertEqual(code, 403)
        code, body = self.post("/heartbeat", {"task": "t1", "actor": "a", "token": "abc"})
        self.assertEqual(code, 400)
        self.assertIn("整数", body["message"])
        code, body = self.post("/heartbeat", {"task": "t1", "actor": "a", "token": 1, "ttl": 900})
        self.assertEqual(code, 200)
        self.assertIn("续租", body["message"])

        code, body = self.post("/result", {"task": "t1", "actor": "a", "token": 1, "text": "完成"})
        self.assertEqual(code, 200)
        self.assertIn("已交结果", body["message"])
        code, body = self.post("/result", {"task": "t1", "actor": "a", "token": 1, "text": ""})
        self.assertEqual(code, 400)
        code, body = self.post("/result", {"task": "t1", "actor": "a", "token": 2, "text": "x"})
        self.assertEqual(code, 403)

        # 完成后没有租约 → 403
        code, body = self.post("/release", {"task": "t1", "actor": "a", "token": 1})
        self.assertEqual(code, 403)
        self.assertIn("没有租约", body["message"])

        code, body = self.get("/state")
        self.assertEqual(body["state"]["tasks"]["t1"]["result"]["text"], "完成")
        self.assertIn("完成", body["text"])

        # 新任务认领后 release 成功
        self.assertEqual(self.post("/claim", {"task": "t1", "actor": "b"})[0], 200)
        code, body = self.post("/release", {"task": "t1", "actor": "b", "token": 2})
        self.assertEqual(code, 200)
        self.assertIn("已释放", body["message"])

    def test_note_veto_meta_inbox_and_await(self):
        self.post("/claim", {"task": "t1", "actor": "a"})
        code, body = self.post("/note", {"actor": "a", "text": "备注内容", "task": "t1"})
        self.assertEqual(code, 200)
        self.assertIn("seq=", body["message"])
        code, body = self.post("/veto", {"actor": "b", "text": "禁区内容"})
        self.assertEqual(code, 200)
        code, body = self.post("/note", {"actor": "a"})
        self.assertEqual(code, 400)
        self.assertIn("缺少参数", body["message"])

        code, body = self.get("/inbox?as=c")
        self.assertEqual(code, 200)
        self.assertEqual(body["new_count"], 3)
        self.assertIn("备注内容", body["text"])
        self.assertNotIn("new", body, "HTTP 返回不应带原始事件数组")
        code, body = self.get("/inbox?as=c")
        self.assertEqual(body["new_count"], 0)
        code, body = self.get("/inbox?as=c&advance=0")
        self.assertEqual(body["new_count"], 0)
        code, body = self.get("/inbox?as=c&advance=1")
        self.assertEqual(code, 200)

        # meta：a 是参与者可操作；c 没参与被拒（403）；force=1 可以
        code, body = self.post("/meta", {"task": "t1", "action": "pin", "actor": "a"})
        self.assertEqual(code, 200)
        self.assertIn("已置顶", body["message"])
        code, body = self.post("/meta", {"task": "t1", "action": "archive", "actor": "c"})
        self.assertEqual(code, 403)
        code, body = self.post("/meta", {"task": "t1", "action": "archive", "actor": "c", "force": True})
        self.assertEqual(code, 200)
        code, body = self.post("/meta", {"task": "t1", "action": "乱来", "actor": "a"})
        self.assertEqual(code, 400)
        code, body = self.post("/meta", {"task": "nope", "action": "pin", "actor": "a"})
        self.assertEqual(code, 400)
        code, body = self.post("/meta", {"task": "t1", "action": "pin"})
        self.assertEqual(code, 400)
        code, body = self.get("/state")
        self.assertTrue(body["state"]["tasks"]["t1"]["pinned"])
        self.assertTrue(body["state"]["tasks"]["t1"]["archived"])

        # await：没有新事件（新身份没游标但没事件？前面已有事件，用只看事件已读的身份）
        code, body = self.get("/inbox?as=d")
        self.assertEqual(code, 200)
        code, body = self.get("/await?as=d&timeout=0")
        self.assertEqual(code, 200)
        self.assertFalse(body["woken"])
        self.assertEqual(body["reason"], "timeout")
        # await 指定任务：可认领 + claim=1
        code, body = self.get("/await?as=d&task=t-new&timeout=0&claim=1&ttl=600&text=" + urllib.parse.quote("自动接"))
        self.assertEqual(code, 200)
        self.assertTrue(body["woken"])
        self.assertEqual(body["reason"], "claimed")
        self.assertEqual(body["token"], 1)
        self.assertEqual(body["out_dir"], str(self.store.root / "t-new"))
        # 任务被 d 占着：e 等到超时
        code, body = self.get("/await?as=e&task=t-new&timeout=0")
        self.assertEqual(code, 200)
        self.assertEqual(body["reason"], "timeout")
        self.assertFalse(body["woken"])
        # 新事件唤醒（peek=1 不推进游标）
        self.post("/note", {"actor": "d", "text": "新事件提醒"})
        code, body = self.get("/await?as=g&timeout=0&peek=1")
        self.assertEqual(body["reason"], "events")
        self.assertGreaterEqual(body["new_count"], 1)
        self.assertIn("新事件提醒", body["text"])
        code, body = self.get("/await?as=g&timeout=0")
        self.assertEqual(body["reason"], "events")
        self.assertIn("新事件提醒", body["text"])
        code, body = self.get("/await?as=g&timeout=0")
        self.assertEqual(body["reason"], "timeout")
        # 参数错误
        code, body = self.get("/await?as=bad%20actor&timeout=0")
        self.assertEqual(code, 400)

    def test_search_endpoint(self):
        self.post("/claim", {"task": "t-s1", "actor": "a", "text": "写季度总结"})
        self.post("/result", {"task": "t-s1", "actor": "a", "token": 1, "text": "季度总结已完成",
                              "artifact": "t-s1/report.md"})
        code, body = self.get("/search?q=" + urllib.parse.quote("季度总结"))
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["results"][0]["task"], "t-s1")
        self.assertIn("季度总结", body["results"][0]["snippet"])
        code, body = self.get("/search?q=report.md")
        self.assertEqual(body["count"], 1)
        code, body = self.get("/search?q=" + urllib.parse.quote("找不到的词zz"))
        self.assertEqual(code, 200)
        self.assertEqual(body["count"], 0)
        code, body = self.get("/search")
        self.assertEqual(code, 400)
        self.assertIn("缺少 q", body["message"])
        code, body = self.get("/search?q=x&limit=abc")
        self.assertEqual(code, 400)

    def test_bad_bodies_and_listen_restriction(self):
        code, body = self.post("/claim", None, raw=b"{not json")
        self.assertEqual(code, 400)
        self.assertIn("不是合法 JSON", body["message"])
        code, body = self.post("/claim", None, raw=b"[1,2,3]")
        self.assertEqual(code, 400)
        self.assertIn("JSON 对象", body["message"])
        code, body = self.post("/claim", None, raw=b"")
        self.assertEqual(code, 400)
        self.assertIn("缺少参数", body["message"])
        # 空 Content-Length 的请求体被当空对象 → 缺参数 400
        # 只允许本机地址
        for bad in ("0.0.0.0", "192.168.1.5", "example.com"):
            with self.assertRaises(ValueError):
                make_server(self.store, port=0, host=bad)


if __name__ == "__main__":
    unittest.main()
