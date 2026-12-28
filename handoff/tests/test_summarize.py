# -*- coding: utf-8 -*-
"""结构化摘要 / token 预算 / 搜索 / summary·search 命令。"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from handoff import runners, service, summarize, taskmeta
from handoff.cli import main
from handoff.derive import fold
from handoff.events import Store, load_all


class SummarizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.store.init_layout()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--dir", str(self.root), *argv])
        return code, buf.getvalue()

    def test_estimate_and_trim_tokens(self):
        self.assertEqual(summarize.estimate_tokens(""), 0)
        self.assertEqual(summarize.estimate_tokens("abcd"), 1)
        self.assertEqual(summarize.estimate_tokens("中文"), 2)
        self.assertEqual(summarize.estimate_tokens("中文abcd"), 3)
        self.assertEqual(summarize.trim_to_tokens("hello", 10), "hello")
        self.assertEqual(summarize.trim_to_tokens("hello", 0), "")

        text = "\n".join(f"第 {i} 行：" + "内容" * 40 for i in range(20))
        out = summarize.trim_to_tokens(text, 80)
        self.assertLessEqual(summarize.estimate_tokens(out), 80)
        self.assertIn("按 token 预算截断", out)
        self.assertTrue(out.startswith("第 0 行"))
        # 预算特别小也不崩，输出近似受控
        tiny = summarize.trim_to_tokens("中文" * 100, 5)
        self.assertLessEqual(len(tiny), 20)
        self.assertLessEqual(summarize.estimate_tokens(tiny), 5)

    def test_summarize_pure_state(self):
        state = {
            "tasks": {
                "t1": {"status": "active", "deleted": False, "expires_in": 600,
                       "lease": {"actor": "a", "token": 1, "ttl": 900, "expires_at": ""},
                       "result": None},
                "t2": {"status": "done", "deleted": False,
                       "result": {"actor": "b", "text": "采用方案A", "artifact": "t2/out.md", "ts": ""}},
                "t3": {"status": "released", "deleted": False, "result": None},
                "t4": {"status": "done", "deleted": True},
            },
            "vetoes": [{"actor": "c", "text": "别动生产库", "ts": ""}],
            "actors": {},
        }
        s = summarize.summarize(state)
        self.assertEqual(s["decisions"][0], {"task": "t2", "kind": "结果", "actor": "b", "text": "采用方案A", "ts": ""})
        self.assertTrue(any(d["kind"] == "禁区/否决" and d["text"] == "别动生产库" for d in s["decisions"]))
        self.assertEqual(s["files"], [{"task": "t2", "path": "t2/out.md", "source": "result.artifact"}])
        todos = [t["text"] for t in s["todos"]]
        self.assertTrue(any("a 进行中" in t for t in todos))
        self.assertTrue(any("等待接棒" in t for t in todos))
        self.assertFalse(any(t["task"] == "t4" for t in s["todos"]))
        md = summarize.render_summary(s)
        self.assertIn("## 结构化摘要（决策 / 文件 / 待办）", md)
        self.assertIn("### 决策", md)
        self.assertIn("采用方案A", md)
        self.assertIn("t2/out.md", md)
        empty_md = summarize.render_summary({"decisions": [], "files": [], "todos": []})
        self.assertEqual(empty_md.count("（无）"), 3)

    def test_summarize_with_store_thread_notes_and_meta(self):
        service.claim(self.store, "t1", "a", text="写文档")
        service.note(self.store, "a", "决定：用方案 B", task="t1")
        service.note(self.store, "a", "- 待办：补测试", task="t1")
        out = self.root / "成果"
        taskmeta.set_out_dir(self.store, "t1", str(out))
        runners.append_thread_turn(
            self.store, "t1", "wb", "第一轮要求",
            reply="参考 docs/spec.md\n- TODO: 补图表", conclusion="已搞定", ok=True,
            out_dir=str(out),
        )
        runners.append_thread_turn(
            self.store, "t1", "wb", "第二轮", reply="", conclusion="", ok=False, error="超时了",
            out_dir=str(out),
        )
        state = fold(load_all(self.store))
        s = summarize.summarize(state, self.store, task="t1")
        texts = [d["text"] for d in s["decisions"]]
        self.assertIn("用方案 B", texts)
        self.assertIn("已搞定", texts)
        paths = [f["path"] for f in s["files"]]
        self.assertIn(str(out), paths)
        self.assertTrue(any("docs/spec.md" in p for p in paths), paths)
        todo_texts = " ".join(t["text"] for t in s["todos"])
        self.assertIn("补测试", todo_texts)
        self.assertIn("补图表", todo_texts)
        self.assertIn("第 2 轮失败", todo_texts)
        self.assertIn("结构化摘要", summarize.render_summary(s))

    def test_search_finds_by_name_result_note_thread_and_deleted(self):
        service.claim(self.store, "t-alpha", "a", text="写年度总结")
        service.result(self.store, "t-alpha", "a", 1, "年度总结已完成", artifact="t-alpha/report.md")
        service.note(self.store, "b", "补充说明：待补图表", task="t-alpha")
        service.claim(self.store, "t-beta", "b", text="做数据")
        runners.append_thread_turn(self.store, "t-beta", "tool", "分析", reply="见 docs/spec.md 第3节",
                                   conclusion="分析完毕", ok=True)
        service.claim(self.store, "t-gamma", "c", text="无关")

        hits = summarize.search_tasks(self.store, "年度总结")
        self.assertEqual(hits[0]["task"], "t-alpha")
        self.assertGreater(hits[0]["score"], 0)
        self.assertIn("年度总结", hits[0]["snippet"])
        self.assertIn("结论", hits[0]["matched"])
        by_name = summarize.search_tasks(self.store, "t-alpha")
        self.assertTrue(any("任务名" in h["matched"] for h in by_name), by_name)
        self.assertTrue(summarize.search_tasks(self.store, "report.md")[0]["task"] == "t-alpha")
        self.assertEqual(summarize.search_tasks(self.store, "docs/spec.md")[0]["task"], "t-beta")
        self.assertEqual(summarize.search_tasks(self.store, "待补图表")[0]["task"], "t-alpha")
        self.assertEqual(summarize.search_tasks(self.store, "不存在的词zzz"), [])
        self.assertEqual(summarize.search_tasks(self.store, "   "), [])
        # 多个词需全部命中
        self.assertEqual(len(summarize.search_tasks(self.store, "年度总结 report.md")), 1)
        self.assertEqual(summarize.search_tasks(self.store, "年度总结 docs/spec.md"), [])
        # limit
        self.assertEqual(len(summarize.search_tasks(self.store, "t-", limit=1)), 1)
        # 已删除任务默认不出现，include_deleted 才出现
        service.meta(self.store, "t-gamma", "delete", "c")
        names = [h["task"] for h in summarize.search_tasks(self.store, "t-gamma")]
        self.assertEqual(names, [])
        names = [h["task"] for h in summarize.search_tasks(self.store, "t-gamma", include_deleted=True)]
        self.assertEqual(names, ["t-gamma"])
        self.assertTrue(summarize.search_tasks(self.store, "t-gamma", include_deleted=True)[0]["deleted"])

    def test_cli_summary_and_search(self):
        service.claim(self.store, "t-alpha", "a", text="写年度总结")
        service.result(self.store, "t-alpha", "a", 1, "年度总结已完成", artifact="t-alpha/report.md")
        code, out = self.run_cli("summary")
        self.assertEqual(code, 0, out)
        self.assertIn("结构化摘要", out)
        self.assertIn("年度总结已完成", out)
        code, out = self.run_cli("summary", "t-alpha", "--json")
        self.assertEqual(code, 0, out)
        data = json.loads(out)
        self.assertIn("decisions", data)
        self.assertIn("files", data)
        self.assertIn("todos", data)
        code, out = self.run_cli("summary", "t-none")
        self.assertEqual(code, 0, out)
        self.assertIn("（无）", out)

        code, out = self.run_cli("search", "年度总结")
        self.assertEqual(code, 0, out)
        self.assertIn("找到", out)
        self.assertIn("t-alpha", out)
        code, out = self.run_cli("search", "年度总结", "--json")
        self.assertEqual(code, 0, out)
        data = json.loads(out)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["task"], "t-alpha")
        code, out = self.run_cli("search", "不存在zzz")
        self.assertEqual(code, 1, out)
        self.assertIn("没找到", out)

    def test_prompt_token_budget_and_summary_injection(self):
        self.assertEqual(runners.get_prompt_token_budget(self.store), runners.PROMPT_TOKEN_BUDGET_DEFAULT)
        self.assertEqual(runners.set_prompt_token_budget(self.store, 4000), 4000)
        self.assertEqual(runners.get_prompt_token_budget(self.store), 4000)
        self.assertEqual(runners.set_prompt_token_budget(self.store, 0), 0)
        self.assertEqual(runners.get_prompt_token_budget(self.store), 0)
        for bad in (-1, 99999999, "abc", True, 1.5):
            with self.assertRaises(runners.RunnerError):
                runners.set_prompt_token_budget(self.store, bad)
        # 写入 runners.json 的顶层，不影响 runner 配置
        data = json.loads((self.root / "runners.json").read_text(encoding="utf-8"))
        self.assertEqual(data["prompt_token_budget"], 0)

        # _prompt_for：无预算时原样带历史；有预算时按 token 裁剪并保留摘要
        long_hist = "历史内容" * 400
        p = runners._prompt_for(
            "a", "t1", "做点事", "- 其他任务", self.root, long_hist, 3,
            summary_md="## 结构化摘要\n- 决策A", token_budget=0,
        )
        self.assertIn(long_hist, p)
        self.assertIn("结构化摘要", p)
        p2 = runners._prompt_for(
            "a", "t1", "做点事", "- 其他任务", self.root, long_hist, 3,
            summary_md="## 结构化摘要\n- 决策A", token_budget=400,
        )
        self.assertIn("决策A", p2)
        self.assertLess(len(p2), len(p))
        self.assertTrue("token 预算" in p2 or "已省略" in p2)
        # 预算极小：固定部分都放不下时省略历史和摘要，但描述/约束仍在
        p3 = runners._prompt_for(
            "a", "t1", "做点事", "- 其他任务", self.root, long_hist, 3,
            summary_md="## 结构化摘要\n- 决策A", token_budget=10,
        )
        self.assertIn("本轮要求：做点事", p3)
        self.assertNotIn("历史内容历史内容", p3)

    def test_run_task_prompt_contains_structured_summary(self):
        service.claim(self.store, "t-run", "a", text="第一轮")
        service.result(self.store, "t-run", "a", 1, "第一轮做完", artifact="t-run/out.md")
        runners.append_thread_turn(self.store, "t-run", "a", "第一轮", reply="完成",
                                   conclusion="第一轮做完", ok=True)
        (self.root / "runners.json").write_text(json.dumps({"runners": {
            "echo": {"type": "command", "argv": [sys.executable], "prompt_via": "stdin", "timeout": 20},
        }}, ensure_ascii=False), encoding="utf-8")
        captured = []

        def fake_exec(cfg, prompt, cwd, timeout, **kw):
            captured.append(prompt)
            return "【结论】第二轮完成"

        with mock.patch.object(runners, "execute_runner", side_effect=fake_exec):
            info = runners.run_task(self.store, "t-run", "echo", desc="接着做", actor="echo",
                                    log=lambda *a: None)
        self.assertEqual(info["conclusion"], "第二轮完成")
        prompt = captured[0]
        self.assertIn("结构化摘要", prompt)
        self.assertIn("第一轮做完", prompt)
        self.assertIn("t-run/out.md", prompt)
        self.assertIn("本任务共享上下文（共 1 轮", prompt)


if __name__ == "__main__":
    unittest.main()
