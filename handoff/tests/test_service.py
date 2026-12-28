# -*- coding: utf-8 -*-
"""统一服务层（service）：MCP / HTTP / await 共用的结构化操作与返回码。"""
import tempfile
import unittest

from handoff import service
from handoff.events import Store, load_all


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def test_claim_heartbeat_result_release_flow(self):
        st0 = service.status(self.store)
        self.assertEqual(st0["tasks"], {})
        self.assertEqual(st0["vetoes"], [])
        self.assertEqual(st0["actors"], {})

        r = service.claim(self.store, "t1", "wb-1", ttl=600, text="写第二章")
        self.assertTrue(r["ok"])
        self.assertEqual(r["code"], service.OK)
        self.assertEqual(r["token"], 1)
        self.assertEqual(r["ttl"], 600)
        self.assertIn("t1", r["out_dir"])
        self.assertIn("token=1", r["message"])

        # 别的身份来抢同一任务：409 冲突
        r2 = service.claim(self.store, "t1", "wb-2")
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["code"], service.CONFLICT)
        self.assertIn("wb-1", r2["message"])

        # 令牌不对 / 身份不对 / 没有租约
        self.assertEqual(service.heartbeat(self.store, "t1", "wb-2", 1)["code"], service.LEASE)
        self.assertEqual(service.heartbeat(self.store, "nope", "wb-1", 1)["code"], service.LEASE)
        self.assertEqual(service.heartbeat(self.store, "t1", "wb-1", 99)["code"], service.LEASE)

        hb = service.heartbeat(self.store, "t1", "wb-1", 1, ttl=900)
        self.assertTrue(hb["ok"])
        self.assertIn("续租", hb["message"])

        # 空结论被拒
        bad = service.result(self.store, "t1", "wb-1", 1, "   ")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["code"], service.ERR)

        res = service.result(self.store, "t1", "wb-1", 1, "已完成第二章", artifact="t1/out.md")
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], service.OK)
        st = service.task_state(self.store, "t1")
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["result"]["text"], "已完成第二章")
        self.assertEqual(st["result"]["actor"], "wb-1")
        self.assertEqual(st["result"]["artifact"], "t1/out.md")

        # 完成后没有租约：再 release 拒绝
        self.assertEqual(service.release(self.store, "t1", "wb-1", 1)["code"], service.LEASE)
        # 完成后别人可以接手，令牌递增
        r3 = service.claim(self.store, "t1", "wb-2")
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["token"], 2)
        rel = service.release(self.store, "t1", "wb-2", 2)
        self.assertTrue(rel["ok"])
        self.assertEqual(service.task_state(self.store, "t1")["status"], "released")

    def test_validation_errors(self):
        self.assertEqual(service.claim(self.store, "t", "bad actor")["code"], service.ERR)
        self.assertEqual(service.claim(self.store, "   ", "wb-1")["code"], service.ERR)
        self.assertEqual(service.claim(self.store, "t", "wb-1", ttl=5)["code"], service.ERR)
        self.assertEqual(service.claim(self.store, "t", "wb-1", ttl=999999)["code"], service.ERR)
        self.assertEqual(service.claim(self.store, "t", "wb-1", ttl="abc")["code"], service.ERR)
        self.assertEqual(service.heartbeat(self.store, "t", "wb-1", "abc")["code"], service.ERR)
        self.assertEqual(service.result(self.store, "t", "wb-1", "abc", "x")["code"], service.ERR)
        self.assertEqual(service.release(self.store, "t", "wb-1", "abc")["code"], service.ERR)
        self.assertEqual(service.note(self.store, "bad actor", "hi")["code"], service.ERR)
        self.assertEqual(service.veto(self.store, "bad actor", "no")["code"], service.ERR)
        self.assertEqual(service.meta(self.store, "t", "pin", "bad actor")["code"], service.ERR)
        self.assertEqual(service.meta(self.store, "t", "pin", "wb-1")["code"], service.ERR)  # 任务不存在
        self.assertTrue(service.claim(self.store, "t", "wb-1")["ok"])
        self.assertEqual(service.meta(self.store, "t", "乱来", "wb-1")["code"], service.ERR)

    def test_meta_guard_and_state_effects(self):
        service.claim(self.store, "t1", "wb-1")
        # 非参与者整理被拒；--force 可越过
        denied = service.meta(self.store, "t1", "pin", "wb-2")
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["code"], service.LEASE)
        self.assertIn("wb-1", denied["message"])
        ok = service.meta(self.store, "t1", "pin", "wb-2", force=True)
        self.assertTrue(ok["ok"])
        self.assertIn("已置顶", ok["message"])
        self.assertTrue(service.task_state(self.store, "t1")["pinned"])
        # 参与者自己可以操作
        self.assertTrue(service.meta(self.store, "t1", "unpin", "wb-1")["ok"])
        self.assertFalse(service.task_state(self.store, "t1").get("pinned"))
        service.meta(self.store, "t1", "archive", "wb-1")
        self.assertTrue(service.task_state(self.store, "t1")["archived"])
        service.meta(self.store, "t1", "delete", "wb-1")
        self.assertTrue(service.task_state(self.store, "t1").get("deleted"))
        service.meta(self.store, "t1", "restore", "wb-1")
        self.assertFalse(service.task_state(self.store, "t1").get("deleted"))

    def test_note_veto_and_inbox_cursor(self):
        n = service.note(self.store, "wb-1", "备注一条", task="t1")
        self.assertTrue(n["ok"])
        self.assertIn("seq=", n["message"])
        v = service.veto(self.store, "wb-2", "不要动 .handoff")
        self.assertTrue(v["ok"])
        self.assertEqual(len(service.status(self.store)["vetoes"]), 1)

        box = service.inbox(self.store, "wb-3")
        self.assertEqual(box["new_count"], 2)
        self.assertEqual(len(box["events"]), 2)
        text = box["text"]
        self.assertIn("备注一条", text)
        self.assertIn("不要动 .handoff", text)
        # 已经推进游标：再看没有新事件
        again = service.inbox(self.store, "wb-3")
        self.assertEqual(again["new_count"], 0)
        self.assertEqual(again["text"], "（没有新事件）")
        # advance=False 不推进游标
        first = service.inbox(self.store, "wb-4", advance=False)
        self.assertEqual(first["new_count"], 2)
        second = service.inbox(self.store, "wb-4", advance=False)
        self.assertEqual(second["new_count"], 2)
        self.assertEqual(service.inbox(self.store, "bad actor")["code"], service.ERR)

    def test_purge_is_mark_delete_and_hidden_from_status(self):
        service.claim(self.store, "t1", "wb-1")
        service.note(self.store, "wb-1", "保留在日志里", task="t1")
        r = service.purge(self.store, "t1", "wb-1")
        self.assertTrue(r["ok"])
        self.assertIn("标记删除", r["message"])
        self.assertIsNone(service.task_state(self.store, "t1"))
        self.assertNotIn("t1", service.status(self.store)["tasks"])
        # 事件行仍在（purge 标记 + 原来的 claim/note）
        evs = [e for es in load_all(self.store).values() for e in es]
        self.assertTrue(any(e.get("type") == "purge" and e.get("task") == "t1" for e in evs))
        self.assertTrue(any(e.get("type") == "claim" and e.get("task") == "t1" for e in evs))
        # 没参与过的身份不带 force 被拒
        service.claim(self.store, "t1", "wb-1")
        denied = service.purge(self.store, "t1", "wb-2")
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["code"], service.LEASE)


if __name__ == "__main__":
    unittest.main()
