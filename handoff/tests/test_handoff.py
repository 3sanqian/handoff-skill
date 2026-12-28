"""端到端测试：用 CLI 入口模拟两个工具交错操作。"""
import io
import tempfile
import time
import unittest
from contextlib import redirect_stdout

from handoff.cli import main


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.run_ok("init")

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

    # ---- 基本流程 ----
    def test_init_and_empty_status(self):
        out = self.run_ok("status")
        self.assertIn("暂无任务", out)
        out = self.run_ok("doctor")
        self.assertIn("未发现问题", out)

    def test_claim_conflict_and_lease_guard(self):
        out = self.run_ok("claim", "t1", "--as", "workbuddy", "--text", "写第二章")
        self.assertIn("token=1", out)

        code, out = self.run_cli("claim", "t1", "--as", "dsh")
        self.assertEqual(code, 3)
        self.assertIn("workbuddy", out)

        code, out = self.run_cli("heartbeat", "t1", "--as", "dsh", "--token", "1")
        self.assertEqual(code, 4)
        code, out = self.run_cli("result", "t1", "--as", "dsh", "--token", "1", "--text", "乱交")
        self.assertEqual(code, 4)

        self.run_ok("heartbeat", "t1", "--as", "workbuddy", "--token", "1")
        self.run_ok("result", "t1", "--as", "workbuddy", "--token", "1",
                    "--text", "定价 99", "--artifact", "artifacts/pricing.md")
        out = self.run_ok("status")
        self.assertIn("定价 99", out)
        self.assertIn("artifacts/pricing.md", out)

        # 完成后可被其他工具重新认领，令牌继续递增
        out = self.run_ok("claim", "t1", "--as", "dsh")
        self.assertIn("token=2", out)

    # ---- 增量收件箱 ----
    def test_inbox_incremental(self):
        self.run_ok("claim", "t1", "--as", "workbuddy")
        self.run_ok("result", "t1", "--as", "workbuddy", "--token", "1", "--text", "完成")

        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("claim t1", out)
        self.assertIn("完成", out)

        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("没有新事件", out)

        self.run_ok("note", "--as", "workbuddy", "--text", "注意口径")
        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("注意口径", out)
        self.assertNotIn("claim t1", out)  # 旧事件不重复

    # ---- 租约过期可被抢，旧令牌作废 ----
    def test_expiry_takeover(self):
        self.run_ok("claim", "t2", "--as", "workbuddy", "--ttl", "1")
        time.sleep(1.2)
        code, out = self.run_cli("claim", "t2", "--as", "dsh", "--ttl", "60")
        self.assertEqual(code, 0, out)
        self.assertIn("token=2", out)

        code, out = self.run_cli("result", "t2", "--as", "workbuddy", "--token", "1", "--text", "x")
        self.assertEqual(code, 4)

        out = self.run_ok("status")
        self.assertIn("dsh", out)

    # ---- 压缩：状态不丢、旧游标仍有效、令牌计数不丢 ----
    def test_compress_preserves_state_and_cursors(self):
        for i in range(12):
            self.run_ok("claim", f"t{i}", "--as", "workbuddy")
            self.run_ok("heartbeat", f"t{i}", "--as", "workbuddy", "--token", "1")
            self.run_ok("result", f"t{i}", "--as", "workbuddy", "--token", "1", "--text", f"结论{i}")

        self.run_ok("inbox", "--as", "dsh")  # dsh 游标推进到当前

        out = self.run_ok("compress", "--as", "workbuddy", "--force")
        self.assertIn("checkpoint", out)

        # 状态还在
        out = self.run_ok("status")
        for i in range(12):
            self.assertIn(f"结论{i}", out)

        # dsh 下次 inbox 拿到压缩摘要（而不是一堆旧事件）
        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("压缩", out)
        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("没有新事件", out)

        # 压缩后的新事件正常追加，且旧游标不重复读
        self.run_ok("note", "--as", "workbuddy", "--text", "压缩后的新备注")
        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("压缩后的新备注", out)
        out = self.run_ok("inbox", "--as", "dsh")
        self.assertIn("没有新事件", out)

        # 压缩后令牌计数继续递增（token_max 扫归档，不会回到 1）
        out = self.run_ok("claim", "t3", "--as", "dsh")
        self.assertIn("token=2", out)

        out = self.run_ok("doctor")
        self.assertIn("未发现问题", out)

    def test_release_then_reclaim(self):
        self.run_ok("claim", "t9", "--as", "workbuddy")
        self.run_ok("release", "t9", "--as", "workbuddy", "--token", "1")
        out = self.run_ok("status")
        self.assertIn("已放弃", out)
        out = self.run_ok("claim", "t9", "--as", "dsh")
        self.assertIn("token=2", out)

    def test_doctor_catches_corruption(self):
        self.run_ok("claim", "tx", "--as", "workbuddy")
        p = self.root + "/.handoff/events/workbuddy.jsonl"
        with open(p, "a", encoding="utf-8") as f:
            f.write("这不是 json\n")
        code, out = self.run_cli("doctor")
        self.assertEqual(code, 1)
        self.assertIn("无法解析", out)


    def test_meta_pin_archive_delete_and_revive(self):
        import json

        self.run_ok("claim", "t1", "--as", "workbuddy")
        self.run_ok("claim", "t2", "--as", "workbuddy")

        # 置顶 / 取消置顶
        out = self.run_ok("pin", "t1", "--as", "workbuddy")
        self.assertIn("已置顶", out)
        state = json.loads(self.run_ok("status", "--json"))
        self.assertTrue(state["tasks"]["t1"]["pinned"])
        self.assertFalse(state["tasks"]["t2"]["pinned"])
        self.run_ok("unpin", "t1", "--as", "workbuddy")
        state = json.loads(self.run_ok("status", "--json"))
        self.assertFalse(state["tasks"]["t1"]["pinned"])

        # 归档：状态里带（已归档）
        self.run_ok("archive", "t2", "--as", "workbuddy")
        state = json.loads(self.run_ok("status", "--json"))
        self.assertTrue(state["tasks"]["t2"]["archived"])
        self.assertIn("t2", self.run_ok("status"))
        self.assertIn("（已归档）", self.run_ok("status"))

        # 删除：status 文本隐藏，但事件与 --json 状态仍在
        self.run_ok("delete", "t2", "--as", "workbuddy")
        state = json.loads(self.run_ok("status", "--json"))
        self.assertTrue(state["tasks"]["t2"]["deleted"])
        self.assertNotIn("t2", self.run_ok("status"))

        # 恢复 / 取消归档
        self.run_ok("restore", "t2", "--as", "workbuddy")
        self.run_ok("unarchive", "t2", "--as", "workbuddy")
        state = json.loads(self.run_ok("status", "--json"))
        self.assertFalse(state["tasks"]["t2"]["deleted"])
        self.assertFalse(state["tasks"]["t2"]["archived"])

        # 被隐藏/归档的任务重新认领时自动回到列表
        self.run_ok("claim", "t3", "--as", "workbuddy")
        self.run_ok("release", "t3", "--as", "workbuddy", "--token", "1")
        self.run_ok("archive", "t3", "--as", "workbuddy")
        self.run_ok("delete", "t3", "--as", "workbuddy")
        self.run_ok("claim", "t3", "--as", "dsh")
        state = json.loads(self.run_ok("status", "--json"))
        self.assertFalse(state["tasks"]["t3"]["deleted"])
        self.assertFalse(state["tasks"]["t3"]["archived"])

        # 整理事件会以 meta 形式出现在 inbox 里，不破坏 doctor
        out = self.run_ok("inbox", "--as", "others")
        self.assertIn("整理 t1: pin", out)
        self.assertIn("未发现问题", self.run_ok("doctor"))

        # 不存在的任务拒绝操作
        code, out = self.run_cli("pin", "no-such-task", "--as", "workbuddy")
        self.assertEqual(code, 2)
        self.assertIn("不存在", out)

    def test_meta_and_purge_guard_requires_participant_or_force(self):
        import json

        self.run_ok("claim", "g1", "--as", "workbuddy")
        # 非参与身份且无 --force：拒绝（退出码 4）
        code, out = self.run_cli("pin", "g1", "--as", "me")
        self.assertEqual(code, 4, out)
        self.assertIn("只能由参与过该任务的身份操作", out)
        self.assertIn("--force", out)
        code, out = self.run_cli("purge", "g1", "--as", "me")
        self.assertEqual(code, 4, out)
        self.assertIn("只能由参与过该任务的身份操作", out)
        self.assertIn("g1", json.loads(self.run_ok("status", "--json"))["tasks"])

        # 带 --force（GUI 确认弹窗会自动带）才允许
        self.assertIn("已置顶", self.run_ok("pin", "g1", "--as", "me", "--force"))
        self.assertIn("已彻底删除 g1", self.run_ok("purge", "g1", "--as", "me", "--force"))
        self.assertNotIn("g1", json.loads(self.run_ok("status", "--json"))["tasks"])

        # 参与过该任务的身份不需要 --force
        self.run_ok("claim", "g2", "--as", "workbuddy")
        self.assertIn("已归档", self.run_ok("archive", "g2", "--as", "workbuddy"))
        self.assertIn("已彻底删除 g2", self.run_ok("purge", "g2", "--as", "workbuddy"))

    def test_purge_is_mark_delete_keeps_event_rows_and_deletes_artifacts(self):
        import json
        from pathlib import Path

        root = Path(self.root)
        # solo 跑一个任务并产出独占产物；keep 是别的任务
        self.run_ok("claim", "p1", "--as", "solo")
        self.run_ok("result", "p1", "--as", "solo", "--token", "1", "--text", "做完",
                    "--artifact", "artifacts/p1-thread.md")
        self.run_ok("claim", "keep", "--as", "solo")
        (root / "artifacts" / "p1-thread.md").write_text("thread p1", encoding="utf-8")
        (root / "artifacts" / "shared.md").write_text("shared", encoding="utf-8")
        (root / "artifacts" / "other.md").write_text("other", encoding="utf-8")

        # others 推进游标到 solo 的最大 seq
        self.run_ok("inbox", "--as", "others")

        # 不存在任务报错
        code, out = self.run_cli("purge", "nope", "--as", "me")
        self.assertEqual(code, 2)
        self.assertIn("不存在", out)

        out = self.run_ok("purge", "p1", "--as", "solo")
        self.assertIn("已彻底删除 p1", out)
        self.assertIn("标记删除", out)
        state = json.loads(self.run_ok("status", "--json"))
        self.assertNotIn("p1", state["tasks"])
        self.assertIn("keep", state["tasks"])
        # 产物文件仍删掉独占的
        self.assertFalse((root / "artifacts" / "p1-thread.md").exists())
        self.assertTrue((root / "artifacts" / "other.md").exists())
        # 事件行全部保留（不再改写别人的/自己的事件文件），只追加一条 purge 标记
        solo_file = root / ".handoff" / "events" / "solo.jsonl"
        text = solo_file.read_text(encoding="utf-8")
        self.assertIn('"task":"p1"', text)
        self.assertIn('"type":"purge"', text)
        self.assertIn('"task":"keep"', text)
        self.assertIn("未发现问题", self.run_ok("doctor"))

        # 别的工具的收件箱能看到 purge 标记，看不到 p1 在状态里
        out = self.run_ok("inbox", "--as", "others")
        self.assertNotIn("- p1:", out)

        # 被 purge 的写入者事件文件保留（不删文件、不重排 seq）；同名任务重新 claim 拿到更大的 token
        self.run_ok("claim", "p2", "--as", "gone")
        self.run_ok("inbox", "--as", "others")
        self.run_ok("purge", "p2", "--as", "gone")
        gone_file = root / ".handoff" / "events" / "gone.jsonl"
        self.assertTrue(gone_file.is_file())
        self.assertIn('"type":"purge"', gone_file.read_text(encoding="utf-8"))
        out = self.run_ok("inbox", "--as", "others")
        self.assertIn("彻底删除 p2", out)

        # 同名再 claim：重新出现，token 继续递增（不回退，不跟旧记录撞号）
        out = self.run_ok("claim", "p2", "--as", "gone")
        self.assertIn("token=2", out)
        out = self.run_ok("inbox", "--as", "others")
        self.assertIn("p2", out)
        st = json.loads(self.run_ok("status", "--json"))["tasks"]["p2"]
        self.assertEqual(st["status"], "active")
        self.assertIsNone(st["result"], "purge 之前的结论不应复活")
        self.assertIn("未发现问题", self.run_ok("doctor"))

        # 被别的任务引用的产物不删
        self.run_ok("claim", "q1", "--as", "solo")
        self.run_ok("result", "q1", "--as", "solo", "--token", "1", "--text", "q",
                    "--artifact", "artifacts/shared.md")
        self.run_ok("claim", "q2", "--as", "solo")
        self.run_ok("result", "q2", "--as", "solo", "--token", "1", "--text", "q2",
                    "--artifact", "artifacts/shared.md")
        self.run_ok("purge", "q1", "--as", "solo")
        self.assertTrue((root / "artifacts" / "shared.md").exists())
        self.assertIn("未发现问题", self.run_ok("doctor"))

    def test_purge_keeps_archive_checkpoint_and_folds_out_of_state(self):
        import json
        from pathlib import Path

        root = Path(self.root)
        self.run_ok("claim", "p1", "--as", "wb")
        self.run_ok("result", "p1", "--as", "wb", "--token", "1", "--text", "p1 交付")
        self.run_ok("claim", "keep", "--as", "wb")
        self.run_ok("compress", "--as", "wb", "--force")
        arch = root / ".handoff" / "archive" / "wb.jsonl"
        evf = root / ".handoff" / "events" / "wb.jsonl"
        self.assertIn('"task":"p1"', arch.read_text(encoding="utf-8"))
        self.assertIn("p1", evf.read_text(encoding="utf-8"))  # checkpoint 的 summary 快照里提到
        arch_before = arch.read_text(encoding="utf-8")
        ev_before = evf.read_text(encoding="utf-8")

        out = self.run_ok("purge", "p1", "--as", "wb")
        self.assertIn("已彻底删除 p1", out)
        # 标记删除：归档、已有事件（含 checkpoint 摘要）一律原样保留，不改写
        self.assertEqual(arch.read_text(encoding="utf-8"), arch_before)
        ev_after = evf.read_text(encoding="utf-8")
        self.assertTrue(ev_after.startswith(ev_before.rstrip("\n")))
        self.assertIn('"type":"purge"', ev_after)
        self.assertIn('"task":"p1"', ev_after)  # purge 事件自己带着任务名
        state = json.loads(self.run_ok("status", "--json"))
        self.assertNotIn("p1", state["tasks"])
        self.assertIn("keep", state["tasks"])
        self.assertIn("未发现问题", self.run_ok("doctor"))

    def test_compress_keeps_meta_and_purge_events(self):
        import json

        self.run_ok("claim", "m1", "--as", "wb")
        self.run_ok("claim", "m2", "--as", "wb")
        self.run_ok("archive", "m1", "--as", "wb")
        self.run_ok("delete", "m2", "--as", "wb")
        self.run_ok("claim", "m3", "--as", "wb")
        self.run_ok("purge", "m3", "--as", "wb")
        self.run_ok("compress", "--as", "wb", "--force")
        state = json.loads(self.run_ok("status", "--json"))["tasks"]
        self.assertTrue(state["m1"]["archived"], "压缩后归档标记不能丢")
        self.assertTrue(state["m2"]["deleted"], "压缩后隐藏/删除标记不能丢")
        self.assertNotIn("m3", state, "压缩后 purge 标记不能丢")
        self.assertIn("未发现问题", self.run_ok("doctor"))


if __name__ == "__main__":
    unittest.main()
