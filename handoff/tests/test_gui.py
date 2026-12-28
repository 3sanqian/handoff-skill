"""图形界面冒烟测试：没有图形环境就跳过。"""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from handoff import cli


class GuiSmokeTest(unittest.TestCase):
    def test_gui_flow(self):
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:  # 无显示环境
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])

            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.root.update_idletasks()
                self.assertEqual(len(app.task_tree.get_children()), 0)

                # 认领
                app.task_var.set("t-gui")
                app.ttl_var.set("300")
                app.desc_var.set("界面测试")
                app.on_claim()
                app.root.update()
                self.assertEqual(app.desc_var.get(), "", "认领成功后应自动清空说明栏")
                self.assertIn("t-gui", app.task_tree.get_children())
                self.assertEqual(app.state["tasks"]["t-gui"]["status"], "active")
                label = app.task_tree.item("t-gui", "text")
                self.assertIn("进行中", label)
                self.assertIn("t-gui", label)
                self.assertIn("me", app.detail_meta_var.get())

                # 交结果
                app.result_var.set("界面上交了结果")
                app.on_result()
                app.root.update()
                self.assertEqual(app.state["tasks"]["t-gui"]["status"], "done")
                self.assertIn("已完成", app.task_tree.item("t-gui", "text"))
                self.assertEqual(app.detail_concl_var.get(), "界面上交了结果")
                # 默认产物文件夹：工作目录/任务名/，手动交结果写进 t-gui-result.md
                self.assertEqual(app.detail_artifact_var.get(), "t-gui/t-gui-result.md")
                self.assertTrue((Path(tmp) / "t-gui").is_dir())
                self.assertIn("界面上交了结果", (Path(tmp) / "t-gui" / "t-gui-result.md").read_text(encoding="utf-8"))

                # 视图切换：消息 / 收件箱
                app.show_view("log")
                self.assertEqual(app.view, "log")
                self.assertEqual(str(app.views_map["log"].winfo_manager()), "grid")

                # 另一个身份看 inbox
                app.actor_var.set("others")
                app.on_inbox()
                app.root.update()
                log_text = app.log.get("1.0", "end")
                self.assertIn("t-gui", log_text)
                self.assertIn("界面上交了结果", log_text)

                # 备注与禁区
                app.show_view("notes")
                app.note_var.set("界面备注")
                app.on_note()
                app.veto_var.set("不做直播")
                app.on_veto()
                app.root.update()
                self.assertIn("不做直播", " ".join(app.veto_list.get(0, "end")))

                # 工具页
                app.show_view("tools")
                app.refresh()
                app.root.update()
                self.assertIn("workbuddy", app.tools_text.get("1.0", "end"))

                # 新任务：清空表单并回到任务页
                app.show_view("notes")
                app.task_var.set("t-gui")
                app.desc_var.set("残留")
                app.new_task()
                app.root.update()
                self.assertEqual(app.view, "tasks")
                self.assertEqual(app.task_var.get(), "")
                self.assertEqual(app.desc_var.get(), "")
            finally:
                app.root.destroy()

    def test_placeholders_and_theme_toggle(self):
        import json
        from pathlib import Path
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            state_file = Path(tmp) / "gui_state.json"
            with mock.patch.object(gui, "_state_path", return_value=state_file):
                app = gui.App(tk, initial_dir=tmp)
                try:
                    app.root.update()
                    # 所有输入框都有占位提示，且提示确实显示在界面上；输入后消失、清空后恢复
                    for key in ("desc", "task", "outdir", "result", "note", "notetask", "veto", "actor"):
                        self.assertIn(key, app.hints)
                        self.assertTrue(app.hints[key].hint, key)
                    self.assertTrue(app.hints["desc"].shown)
                    self.assertTrue(app.hints["desc"].label.winfo_ismapped())
                    self.assertIn("任务说明", app.hints["desc"].hint)
                    app.desc_var.set("有内容")
                    app.root.update()
                    self.assertFalse(app.hints["desc"].shown)
                    self.assertFalse(app.hints["desc"].label.winfo_ismapped())
                    app.desc_var.set("")
                    app.root.update()
                    self.assertTrue(app.hints["desc"].shown)
                    self.assertTrue(app.hints["desc"].label.winfo_ismapped())

                    # 深色 → 浅色：主题变了、身份保留、界面仍可用
                    app.actor_var.set("me")
                    app.refresh()
                    self.assertEqual(app.theme, "dark")
                    app.on_toggle_theme()
                    app.root.update()
                    self.assertEqual(app.theme, "light")
                    self.assertEqual(app.P["bg"], gui.LIGHT["bg"])
                    self.assertEqual(app.actor_var.get(), "me")
                    self.assertTrue(app.hints["desc"].shown)

                    app.task_var.set("t-light")
                    app.ttl_var.set("300")
                    app.desc_var.set("浅色模式测试")
                    app.on_claim()
                    app.root.update()
                    self.assertEqual(app.state["tasks"]["t-light"]["status"], "active")
                    self.assertEqual(app.P["bg"], gui.LIGHT["bg"])

                    # 浅色 → 深色：状态保留、偏好写盘
                    app.on_toggle_theme()
                    app.root.update()
                    self.assertEqual(app.theme, "dark")
                    self.assertEqual(app.P["bg"], gui.PALETTE["bg"])
                    self.assertEqual(app.state["tasks"]["t-light"]["status"], "active")
                    saved = json.loads(state_file.read_text(encoding="utf-8"))
                    self.assertEqual(saved.get("theme"), "dark")
                finally:
                    app.root.destroy()

    def test_auto_refresh_does_not_switch_view(self):
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.task_var.set("t-view")
                app.ttl_var.set("300")
                app.desc_var.set("视图测试")
                app.on_claim()
                app.root.update()
                self.assertIn("t-view", app.task_tree.selection())

                # 切到其它页签后，自动刷新（树未变化 / 树有变化）都不能跳回任务页
                for view in ("log", "notes", "tools"):
                    app.show_view(view)
                    app._tick()
                    app.root.update()
                    self.assertEqual(app.view, view, f"刷新后不该跳回任务页（当前 {app.view}）")
                with redirect_stdout(io.StringIO()):
                    cli.main(["--dir", tmp, "claim", "t-other", "--as", "other", "--ttl", "300"])
                app.show_view("tools")
                app._tick()
                app.root.update()
                self.assertEqual(app.view, "tools")
                self.assertEqual(app.state["tasks"]["t-other"]["status"], "active")
                self.assertIn("t-view", app.task_tree.selection())

                # 用户手动点左侧任务行，仍然切回任务页
                app._suppress_select = False
                app.show_view("notes")
                app.task_tree.selection_set("t-other")
                app.root.update()
                self.assertEqual(app.view, "tasks")
            finally:
                app.root.destroy()

    def test_first_run_requires_directory_and_remembers_it(self):
        import json
        import os
        from pathlib import Path
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            project.mkdir()
            state_file = Path(tmp) / "gui_state.json"
            calls = []

            def fake_ask(**kw):
                calls.append(kw)
                return str(project)

            with mock.patch.object(gui, "_state_path", return_value=state_file), mock.patch.object(
                gui, "_is_temp_dir", lambda d: False
            ), mock.patch("tkinter.filedialog.askdirectory", side_effect=fake_ask), mock.patch.dict(
                os.environ, {}, clear=False
            ):
                os.environ.pop("HANDOFF_DIR", None)
                # 首次打开：没指定目录 → 弹窗选目录，选定后立即记住
                app = gui.App(tk, initial_dir=None)
                try:
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(app.dir_var.get(), str(project))
                    saved = json.loads(state_file.read_text(encoding="utf-8"))
                    self.assertEqual(saved.get("last_dir"), str(project))
                finally:
                    app.root.destroy()

                # 再次打开：沿用指定目录，不再弹窗
                app2 = gui.App(tk, initial_dir=None)
                try:
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(app2.dir_var.get(), str(project))
                finally:
                    app2.root.destroy()

            # 取消选择：确认后退出，不进入主界面
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "empty.json"), mock.patch.object(
                gui, "_is_temp_dir", lambda d: False
            ), mock.patch("tkinter.filedialog.askdirectory", return_value=""), mock.patch(
                "tkinter.messagebox.askyesno", return_value=False
            ) as yn, mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HANDOFF_DIR", None)
                app3 = gui.App(tk, initial_dir=None)
                self.assertTrue(app3.aborted)
                self.assertTrue(yn.called)

    def test_add_tool_dialog_writes_runner(self):
        import json
        import sys

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                self.assertIsNotNone(dlg)
                app.root.update()
                # 对话框不抢全局输入（不卡主窗口），且尺寸不超出屏幕
                self.assertIsNone(dlg.top.grab_current())
                self.assertLessEqual(dlg.top.winfo_height(), dlg.top.winfo_screenheight() - 80)
                self.assertLessEqual(dlg.top.winfo_width(), dlg.top.winfo_screenwidth() - 20)
                # 多行输入框的占位提示确实显示；输入后消失
                self.assertTrue(dlg.argv_hint.shown)
                self.assertTrue(dlg.argv_hint.label.winfo_ismapped())
                self.assertTrue(dlg.env_hint.shown)
                self.assertTrue(dlg.env_hint.label.winfo_ismapped())
                dlg.name_var.set("echo2")
                dlg.display_var.set("回声工具")
                dlg.type_var.set("command")
                dlg._on_type()
                dlg.argv_text.insert("1.0", f"{sys.executable}\n-c\nimport sys; sys.stdin.read(); print('【结论】ok')\n")
                dlg.prompt_var.set("stdin")
                dlg.timeout_var.set("30")
                dlg.env_text.insert("1.0", "FOO=1\n")
                app.root.update()
                self.assertFalse(dlg.argv_hint.shown)
                self.assertFalse(dlg.env_hint.shown)
                dlg.on_save()
                app.root.update()

                self.assertIsNone(app.tool_dialog)
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    cfg = json.load(f)["runners"]["echo2"]
                self.assertEqual(cfg["argv"][0], sys.executable)
                self.assertEqual(cfg["prompt_via"], "stdin")
                self.assertEqual(cfg["timeout"], 30)
                self.assertEqual(cfg["env"], {"FOO": "1"})
                self.assertEqual(cfg["name"], "回声工具")
                self.assertIn("echo2", app.runner_box["values"])
                self.assertIn("echo2", app.tools_text.get("1.0", "end"))
                self.assertEqual(app.view, "tools")

                # 非法工具名：错误显示在窗口内，窗口不关
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                dlg.name_var.set("中文名")
                dlg.argv_text.insert("1.0", "claude\n-p\n")
                dlg.on_save()
                self.assertIsNotNone(app.tool_dialog)
                self.assertIn("工具名", dlg.error_var.get())
                dlg.close()
                self.assertIsNone(app.tool_dialog)
            finally:
                app.root.destroy()

    def test_add_openai_tool_dialog_preset_and_validation(self):
        import json
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                app.root.update()
                dlg.apply_preset("openai")
                app.root.update()
                self.assertEqual(dlg.type_var.get(), "openai")
                self.assertEqual(dlg.name_var.get(), "deepseek")
                self.assertEqual(dlg.oa_base_var.get(), "https://api.deepseek.com")
                self.assertEqual(dlg.oa_model_var.get(), "deepseek-chat")
                self.assertEqual(dlg.oa_keyenv_var.get(), "DEEPSEEK_API_KEY")
                self.assertTrue(dlg.oa_frame.winfo_ismapped(), "选 openai 时应显示接口表单")
                self.assertFalse(dlg.cmd_frame.winfo_ismapped())
                dlg.on_save()
                app.root.update()
                self.assertIsNone(app.tool_dialog)
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    cfg = json.load(f)["runners"]["deepseek"]
                self.assertEqual(cfg["type"], "openai")
                self.assertEqual(cfg["base_url"], "https://api.deepseek.com")
                self.assertEqual(cfg["model"], "deepseek-chat")
                self.assertEqual(cfg["api_key_env"], "DEEPSEEK_API_KEY")
                self.assertNotIn("api_key", cfg)
                self.assertIn("base_url", app.tools_text.get("1.0", "end"))

                # 非法接口地址：窗口内报错、不保存、窗口不关
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                dlg.apply_preset("openai")
                dlg.name_var.set("ds_bad")
                dlg.oa_base_var.set("api.deepseek.com")
                dlg.on_save()
                app.root.update()
                self.assertIsNotNone(app.tool_dialog)
                self.assertIn("接口地址", dlg.error_var.get())
                dlg.oa_base_var.set("https://api.deepseek.com")
                dlg.oa_keyenv_var.set("BAD-ENV")
                dlg.on_save()
                self.assertIsNotNone(app.tool_dialog)
                self.assertIn("环境变量", dlg.error_var.get())
                dlg.close()
            finally:
                app.root.destroy()

    def test_task_search_filters_tree(self):
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
                cli.main(["--dir", tmp, "claim", "年度总结", "--as", "me", "--text", "写总结"])
                cli.main(["--dir", tmp, "claim", "其他任务", "--as", "me", "--text", "做别的"])
                cli.main(["--dir", tmp, "result", "其他任务", "--as", "me", "--token", "1", "--text", "别的结论"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.root.update()
                self.assertEqual(set(app.task_tree.get_children()), {"年度总结", "其他任务"})
                app.task_search_var.set("年度")
                app.root.update()
                self.assertEqual(app.task_tree.get_children(), ("年度总结",))
                app.task_search_var.set("别的结论")
                app.root.update()
                self.assertEqual(app.task_tree.get_children(), ("其他任务",))
                app.task_search_var.set("不存在的词zzz")
                app.root.update()
                self.assertEqual(app.task_tree.get_children(), ())
                app.task_search_var.set("")
                app.root.update()
                self.assertEqual(set(app.task_tree.get_children()), {"年度总结", "其他任务"})
            finally:
                app.root.destroy()

    def test_add_tool_dialog_keep_session_toggle(self):
        import json

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                dlg.apply_preset("workbuddy")
                app.root.update()
                self.assertFalse(dlg._keep_on())
                self.assertIn("关", dlg.keep_session_btn.cget("text"))
                dlg.on_toggle_keep_session()
                self.assertTrue(dlg._keep_on())
                self.assertIn("开", dlg.keep_session_btn.cget("text"))
                name = dlg.name_var.get()
                dlg.on_save()
                app.root.update()
                self.assertIsNone(app.tool_dialog)
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    cfg = json.load(f)["runners"][name]
                self.assertTrue(cfg.get("keep_session"))
                self.assertIn("keep_session: True", app.tools_text.get("1.0", "end"))
            finally:
                app.root.destroy()

    def test_add_tool_browse_picks_local_folder_and_program(self):
        import os
        import sys as _sys
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                self.assertIsNotNone(dlg)
                # workbuddy：点「浏览…」选文件夹（不是手输）
                dlg.type_var.set("workbuddy")
                dlg._on_type()
                app.root.update()
                with mock.patch("tkinter.filedialog.askdirectory", return_value=tmp) as ad:
                    dlg.on_pick_home()
                    self.assertTrue(ad.called)
                    self.assertEqual(ad.call_args.kwargs.get("parent"), dlg.top)
                self.assertEqual(dlg.home_var.get(), os.path.normpath(tmp))
                # 取消选择不改原值
                dlg.home_var.set("原目录")
                with mock.patch("tkinter.filedialog.askdirectory", return_value=""):
                    dlg.on_pick_home()
                self.assertEqual(dlg.home_var.get(), "原目录")
                # command：点「选择程序文件…」只替换第 1 行，保留后面的参数行
                dlg.type_var.set("command")
                dlg._on_type()
                with mock.patch("handoff.gui.find_dsh_cli", return_value=""):
                    dlg.apply_preset("dsh")
                self.assertIn("没有自动找到 dsh.cmd", dlg.error_var.get())
                picked = str(Path(tmp) / "dsh.cmd")
                with mock.patch("tkinter.filedialog.askopenfilename", return_value=picked) as af:
                    dlg.on_pick_program()
                    self.assertTrue(af.called)
                    self.assertIn(".cmd", str(af.call_args.kwargs.get("filetypes")))
                argv = [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()]
                self.assertEqual(argv, [os.path.normpath(picked), "headless", "-"])
                self.assertEqual(dlg.error_var.get(), "")
                # 取消选择不改命令
                with mock.patch("tkinter.filedialog.askopenfilename", return_value=""):
                    dlg.on_pick_program()
                argv2 = [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()]
                self.assertEqual(argv2, argv)
                # 只有一行空命令时选程序：只填程序路径
                dlg.argv_text.delete("1.0", "end")
                with mock.patch("tkinter.filedialog.askopenfilename", return_value=picked):
                    dlg.on_pick_program()
                argv3 = [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()]
                self.assertEqual(argv3, [os.path.normpath(picked)])
                dlg.close()
                self.assertIsNotNone(_sys.executable)
            finally:
                app.root.destroy()

    def test_workbuddy_home_auto_detect_from_parent_folder(self):
        import json
        import os
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            # 造一个假的 WorkBuddy 安装：rough/WorkBuddy/versions/5.13.2/WorkBuddy-app.exe + resources/app.asar
            rough = Path(tmp) / "部署目录"
            home = rough / "WorkBuddy"
            ver = home / "versions" / "5.13.2"
            (ver / "resources" / "cli" / "bin").mkdir(parents=True)
            (ver / "WorkBuddy-app.exe").write_bytes(b"stub")
            (ver / "resources" / "app.asar").write_bytes(b"stub")
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                self.assertIsNotNone(dlg)
                dlg.type_var.set("workbuddy")
                dlg._on_type()
                app.root.update()
                # 只选“大概的文件夹”：自动在子目录里找到 WorkBuddy 安装目录
                with mock.patch("tkinter.filedialog.askdirectory", return_value=str(rough)):
                    dlg.on_pick_home()
                self.assertEqual(dlg.home_var.get(), os.path.normpath(str(home)))
                self.assertIn("已自动找到 WorkBuddy 安装目录", dlg.home_info_var.get())
                self.assertEqual(dlg.error_var.get(), "")
                # 手动输入大文件夹后保存：也会自动定位并写入真实安装目录
                dlg.name_var.set("wbauto")
                dlg.display_var.set("自动定位")
                dlg.home_var.set(str(rough))
                dlg.on_save()
                app.root.update()
                self.assertIsNone(app.tool_dialog)
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    cfg = json.load(f)["runners"]["wbauto"]
                self.assertEqual(cfg["home"], os.path.normpath(str(home)))
                # 选到完全没有 WorkBuddy 的文件夹：当场红字提示，保存被拦、窗口不关
                bad = Path(tmp) / "空目录"
                bad.mkdir()
                app.open_add_tool_dialog()
                dlg2 = app.tool_dialog
                dlg2.type_var.set("workbuddy")
                dlg2._on_type()
                dlg2.name_var.set("wbbad")
                with mock.patch("tkinter.filedialog.askdirectory", return_value=str(bad)):
                    dlg2.on_pick_home()
                self.assertEqual(dlg2.home_var.get(), os.path.normpath(str(bad)))
                self.assertIn("没找到 WorkBuddy 安装", dlg2.error_var.get())
                dlg2.on_save()
                self.assertIsNotNone(app.tool_dialog)
                self.assertIn("没找到 WorkBuddy 安装", dlg2.error_var.get())
                dlg2.close()
            finally:
                app.root.destroy()

    def test_command_program_auto_find_and_uninstaller_guard(self):
        import os
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            dsh_root = Path(tmp) / "DSH"
            dsh = dsh_root / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd"
            dsh.parent.mkdir(parents=True)
            dsh.write_bytes(b"stub")
            bad = Path(tmp) / "bad"
            bad.mkdir()
            (bad / "Uninstall WorkBuddy.exe").write_bytes(b"stub")
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.open_add_tool_dialog()
                dlg = app.tool_dialog
                dlg.type_var.set("command")
                dlg._on_type()
                dlg.argv_text.insert("1.0", "old\nheadless\n-\n")
                # 只选大文件夹：自动找到 dsh.cmd，保留后面的参数行
                with mock.patch("tkinter.filedialog.askdirectory", return_value=str(dsh_root)):
                    dlg.on_pick_program_folder()
                argv = [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()]
                self.assertEqual(argv, [os.path.normpath(str(dsh)), "headless", "-"])
                self.assertIn("已自动找到程序", dlg.cmd_info_var.get())
                self.assertEqual(dlg.error_var.get(), "")
                # 目录里只有卸载/修复/更新程序：找不到，不改命令，红字提示
                with mock.patch("tkinter.filedialog.askdirectory", return_value=str(bad)):
                    dlg.on_pick_program_folder()
                self.assertIn("没找到可调用的程序", dlg.error_var.get())
                self.assertEqual(
                    [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()], argv
                )
                # 直接选文件选到卸载程序：拒绝填入
                with mock.patch(
                    "tkinter.filedialog.askopenfilename", return_value=str(bad / "Uninstall WorkBuddy.exe")
                ):
                    dlg.on_pick_program()
                self.assertIn("卸载", dlg.error_var.get())
                self.assertEqual(
                    [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()], argv
                )
                # 手填卸载程序保存：拒绝保存，窗口不关
                dlg.name_var.set("badcmd")
                dlg.argv_text.delete("1.0", "end")
                dlg.argv_text.insert("1.0", str(bad / "Uninstall WorkBuddy.exe") + "\n")
                dlg.on_save()
                self.assertIsNotNone(app.tool_dialog)
                self.assertIn("卸载", dlg.error_var.get())
                # 选到 WorkBuddy 安装目录：提示改用 workbuddy 类型
                wb = Path(tmp) / "wbroot" / "WorkBuddy"
                ver = wb / "versions" / "5.13.2"
                (ver / "resources").mkdir(parents=True)
                (ver / "WorkBuddy-app.exe").write_bytes(b"stub")
                (ver / "resources" / "app.asar").write_bytes(b"stub")
                dlg.argv_text.delete("1.0", "end")
                with mock.patch("tkinter.filedialog.askdirectory", return_value=str(Path(tmp) / "wbroot")):
                    dlg.on_pick_program_folder()
                self.assertIn("workbuddy", dlg.error_var.get().lower())
                dlg.close()
            finally:
                app.root.destroy()

    def test_workbuddy_model_picker_dropdown(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        fake_models = [
            {"id": "custom-local:deepseek-flash", "name": "DeepSeek-V4.1-Flash", "credits": "", "local": True},
            {"id": "hy4.1-flash", "name": "Hy4.1 flash", "credits": "x0.00", "local": False},
            {"id": "kimi-k3.2-flash", "name": "Kimi-K3.2-Flash", "credits": "x0.10", "local": False},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                with mock.patch("handoff.gui.list_workbuddy_models", return_value=fake_models):
                    app.open_add_tool_dialog()
                    dlg = app.tool_dialog
                    dlg.type_var.set("workbuddy")
                    dlg._on_type()
                    app.root.update()
                    # 默认留空自动
                    self.assertEqual(dlg.model_var.get(), "")
                    self.assertIn("自动", dlg.model_display_var.get())
                    choices = dlg._model_choices()
                    labels = [c[0] for c in choices]
                    self.assertTrue(labels[0].startswith("自动"))
                    self.assertIn("DeepSeek-V4.1-Flash（本地自定义）", labels)
                    self.assertIn("Hy4.1 flash（x0.00，云端·需登录）", labels)
                    self.assertIn("Kimi-K3.2-Flash（x0.10，云端·需登录）", labels)
                    # 云端模型未登录的原始报错会被翻译成可操作提示
                    from handoff.gui import friendly_error

                    hint = friendly_error("Authentication required. Please use /login command to sign in to your account")
                    self.assertIn("云端模型", hint)
                    self.assertIn("自动", hint)
                    self.assertIn("本地自定义", hint)
                    self.assertEqual(choices[1][1], "custom-local:deepseek-flash")
                    # 菜单可以弹出（mock tkinter.Menu 避免真的阻塞弹窗）
                    with mock.patch("tkinter.Menu") as MM:
                        dlg.on_pick_model()
                        self.assertTrue(MM.called)
                        self.assertTrue(MM.return_value.add_command.called)
                        self.assertTrue(MM.return_value.tk_popup.called)
                    # 选中 hy4.1-flash：显示名、id 提示、保存写入 model
                    dlg._set_model_choice("hy4.1-flash", "Hy4.1 flash（x0.00）")
                    self.assertEqual(dlg.model_var.get(), "hy4.1-flash")
                    self.assertIn("Hy4.1 flash", dlg.model_display_var.get())
                    self.assertIn("hy4.1-flash", dlg.model_info_var.get())
                    dlg.name_var.set("wbmodel")
                    dlg.on_save()
                    app.root.update()
                    self.assertIsNone(app.tool_dialog)
                    with open(tmp + "/runners.json", encoding="utf-8") as f:
                        cfg = json.load(f)["runners"]["wbmodel"]
                    self.assertEqual(cfg["model"], "hy4.1-flash")
                    self.assertEqual(cfg["type"], "workbuddy")
                    self.assertEqual(cfg["home"], "")
                    # 再开一个：可改回自动，也可填自定义 id
                    app.open_add_tool_dialog()
                    dlg2 = app.tool_dialog
                    dlg2.type_var.set("workbuddy")
                    dlg2._on_type()
                    dlg2._set_model_choice("hy4.1-flash", "Hy4.1 flash（x0.00）")
                    dlg2._set_model_choice("", "")
                    self.assertEqual(dlg2.model_var.get(), "")
                    self.assertIn("自动", dlg2.model_display_var.get())
                    dlg2._set_model_choice("my-custom-id", "my-custom-id")
                    self.assertEqual(dlg2.model_var.get(), "my-custom-id")
                    self.assertEqual(dlg2.model_display_var.get(), "my-custom-id")
                    dlg2.close()
            finally:
                app.root.destroy()

    def test_quick_model_switch_in_main_window(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        fake_models = [
            {"id": "custom-local:deepseek-flash", "name": "DeepSeek-V4.1-Flash", "credits": "", "local": True},
            {"id": "hy4.1-flash", "name": "Hy4.1 flash", "credits": "x0.00", "local": False},
            {"id": "kimi-k3.2-flash", "name": "Kimi-K3.2-Flash", "credits": "x0.10", "local": False},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                with mock.patch("handoff.gui.list_workbuddy_models", return_value=fake_models):
                    app.refresh()
                    app.runner_var.set("workbuddy")
                    app._update_model_button()
                    self.assertEqual(str(app.model_btn.cget("state")), "normal")
                    self.assertIn("模型：", app.model_btn.cget("text"))
                    self.assertIn("自动", app.model_btn.cget("text"))
                    # 菜单能弹出：条目 = 自动 + 本地 + 云端（带倍率）
                    with mock.patch("tkinter.Menu") as MM:
                        app.on_pick_model_quick()
                        self.assertTrue(MM.called)
                        labels = [c.kwargs.get("label", "") for c in MM.return_value.add_command.call_args_list]
                        joined = "\n".join(labels)
                        self.assertIn("自动", joined)
                        self.assertIn("DeepSeek-V4.1-Flash（本地自定义）", joined)
                        self.assertIn("Hy4.1 flash（x0.00，云端·需登录）", joined)
                        self.assertTrue(MM.return_value.tk_popup.called)
                    # 手动选一个云端模型：立即写回 runners.json 并更新按钮文字
                    self.assertTrue(app.set_workbuddy_model("hy4.1-flash"))
                    with open(tmp + "/runners.json", encoding="utf-8") as f:
                        self.assertEqual(json.load(f)["runners"]["workbuddy"]["model"], "hy4.1-flash")
                    self.assertIn("Hy4.1 flash", app.model_btn.cget("text"))
                    self.assertIn("已切换 workbuddy 模型", app.log.get("1.0", "end"))
                    # 选本地自定义模型
                    self.assertTrue(app.set_workbuddy_model("custom-local:deepseek-flash"))
                    self.assertIn("DeepSeek-V4.1-Flash", app.model_btn.cget("text"))
                    self.assertIn("本地", app.model_btn.cget("text"))
                    # 切回自动（空）：按钮显示自动
                    self.assertTrue(app.set_workbuddy_model(""))
                    with open(tmp + "/runners.json", encoding="utf-8") as f:
                        self.assertEqual(json.load(f)["runners"]["workbuddy"]["model"], "")
                    self.assertIn("自动", app.model_btn.cget("text"))
                    # 非 WorkBuddy 工具：按钮禁用
                    app.runner_var.set("no-such-runner")
                    app._update_model_button()
                    self.assertEqual(str(app.model_btn.cget("state")), "disabled")
            finally:
                app.root.destroy()

    def test_dsh_preset_and_auto_fix_prompt_via(self):
        import json
        import sys
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui
        from handoff.gui import App, friendly_error

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                # 报错翻译
                self.assertIn("DEEPSEEK_API_KEY", friendly_error("error: MISSING_CREDENTIAL: llm-deepseek: no API key"))
                self.assertIn("stdin", friendly_error("error: `-` must be the only task argument"))
                self.assertIn("完整路径", friendly_error("无法启动命令 nope：找不到"))
                self.assertIn("超时", friendly_error("命令超时（300 秒）"))
                self.assertIn("超时", friendly_error("WorkBuddy 调用超时（300 秒）"))
                # run 日志里的“（超时 300s）”不能把 EPERM 误判成超时
                eperm_out = (
                    "已认领 检查联合工具：token=1，租约 900 秒；派给 workbuddy（超时 300s）…\n"
                    "调度失败：EPERM: operation not permitted, open 'C:\\Users\\user\\.workbuddy\\projects\\x\\a.jsonl'"
                )
                hint = friendly_error(eperm_out)
                self.assertIn("EPERM", hint)
                self.assertIn("WorkBuddy", hint)
                self.assertIn("完整性", hint)
                self.assertIn("setintegritylevel", hint)
                self.assertNotIn("执行超时了", hint)
                self.assertNotIn("检查安全软件是否拦截", hint)
                self.assertNotIn("已验证可用", hint)
                self.assertEqual(friendly_error("完全无关的内容"), "")

                with mock.patch("handoff.gui.find_dsh_cli", return_value=sys.executable):
                    app.open_add_tool_dialog()
                    dlg = app.tool_dialog
                    dlg.apply_preset("dsh")
                    app.root.update()
                    self.assertEqual(dlg.name_var.get(), "dsh")
                    self.assertEqual(dlg.display_var.get(), "DeepSeek Harness")
                    self.assertEqual(dlg.type_var.get(), "command")
                    self.assertEqual(dlg.timeout_var.get(), "600")
                    self.assertEqual(dlg.prompt_var.get(), "stdin")
                    argv = [x.strip() for x in dlg.argv_text.get("1.0", "end").splitlines() if x.strip()]
                    self.assertEqual(argv, [sys.executable, "headless", "-"])
                    self.assertEqual(dlg.error_var.get(), "")

                    # 就算新手手动把提示词传入改回 arg，保存时也会自动纠正成 stdin
                    dlg.prompt_var.set("arg")
                    dlg.on_save()
                    app.root.update()
                    self.assertIsNone(app.tool_dialog)
                    with open(tmp + "/runners.json", encoding="utf-8") as f:
                        cfg = json.load(f)["runners"]["dsh"]
                    self.assertEqual(cfg["prompt_via"], "stdin")
                    self.assertEqual(cfg["argv"][1:], ["headless", "-"])

                    # 再点一次预设，名称自动避让重名
                    app.open_add_tool_dialog()
                    dlg2 = app.tool_dialog
                    dlg2.apply_preset("dsh")
                    self.assertEqual(dlg2.name_var.get(), "dsh2")
                    dlg2.close()
            finally:
                app.root.destroy()

    def test_ensure_dsh_env_flow(self):
        import os
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                asked = []

                class FakeBox:
                    def showinfo(self, *a, **k):
                        asked.append(("info", a))

                    def askyesno(self, *a, **k):
                        asked.append(("yesno", a))
                        return True

                    def showwarning(self, *a, **k):
                        asked.append(("warn", a))

                app.messagebox = FakeBox()
                env = os.environ.copy()
                env.pop("DEEPSEEK_API_KEY", None)
                with mock.patch.dict(os.environ, env, clear=True):
                    # 没有可读的 DSH Key：提示去配置，返回 False
                    with mock.patch("handoff.gui.read_dsh_api_key", return_value=""):
                        self.assertFalse(app.ensure_dsh_env())
                    self.assertTrue(any(k == "info" for k, _ in asked))
                    asked.clear()
                    # 有 Key 且用户同意：调用 set_user_env_var，返回 True
                    with mock.patch("handoff.gui.read_dsh_api_key", return_value="sk-test-not-real"), mock.patch(
                        "handoff.gui.set_user_env_var", return_value=True
                    ) as setter:
                        self.assertTrue(app.ensure_dsh_env())
                        setter.assert_called_once_with("DEEPSEEK_API_KEY", "sk-test-not-real")
                    self.assertTrue(any(k == "yesno" for k, _ in asked))
            finally:
                app.root.destroy()

    def test_gui_handoff_releases_own_lease(self):
        import json
        import sys
        import time

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            with open(tmp + "/runners.json", "r", encoding="utf-8") as f:
                data = json.load(f)
            data["runners"]["echo"] = {
                "type": "command",
                "argv": [sys.executable, "-c", "import sys;sys.stdin.read();print('【结论】工具接手完成')"],
                "prompt_via": "stdin",
                "timeout": 20,
            }
            with open(tmp + "/runners.json", "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)

            app = App(tk, initial_dir=tmp)
            try:
                asked = []

                class FakeBox:
                    def showinfo(self, *a, **k):
                        asked.append(("info", a))

                    def askyesno(self, *a, **k):
                        asked.append(("yesno", a))
                        return True

                app.messagebox = FakeBox()
                app.actor_var.set("me")
                app.task_var.set("t-hand")
                app.desc_var.set("交给工具跑")
                app.ttl_var.set("300")
                app.on_claim()
                app.refresh()
                self.assertEqual(app.state["tasks"]["t-hand"]["status"], "active")

                app.runner_var.set("echo")
                app.on_run_tool()  # 规则估时 → 自己持有租约的弹窗确认（FakeBox 回 True）→ release → 派给工具
                self.assertTrue(any(kind == "yesno" for kind, _ in asked), asked)
                deadline = time.time() + 15
                while time.time() < deadline:
                    jobs = list(app._running.values())
                    if jobs and all(j.get("slot") is not None for j in jobs):
                        break
                    time.sleep(0.05)
                self.assertEqual(list(app._running), ["t-hand"])
                self.assertIsNotNone(app._running["t-hand"]["slot"])
                app._tick()
                app.root.update()
                st = app.state["tasks"]["t-hand"]
                self.assertEqual(st["status"], "done")
                self.assertEqual(st["result"]["text"], "工具接手完成")
                self.assertIn("已完成", app.task_tree.item("t-hand", "text"))
                self.assertEqual(app.task_tree.item("t-hand", "text").find("已完成") >= 0, True)
                self.assertEqual(app.detail_concl_var.get(), "工具接手完成")
                self.assertEqual(app.desc_var.get(), "", "执行成功后说明栏应为空")
                self.assertEqual(app.ttl_var.get(), "900")  # 用户确认后表单租约同步为本次估时值
                log = app.log.get("1.0", "end")
                self.assertIn("【时长估算】", log)
                self.assertIn("规则估算", log)
                self.assertIn("自动续租", log)
                self.assertNotIn("后台估算", log)
                # 估时不再弹确认框：唯一一次 yesno 是“自己持有租约要交给工具”的确认
                yesnos = [a for k, a in asked if k == "yesno"]
                self.assertEqual(len(yesnos), 1, yesnos)
                self.assertNotIn("估算时长", str(yesnos[0]))
            finally:
                app.root.destroy()

    def test_controller_selector_and_estimate_fallback(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App, NO_CONTROLLER

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                # 默认：未设置主控 → 自动用 workbuddy
                self.assertIn("workbuddy", app.controller_box["values"])
                self.assertIn(NO_CONTROLLER, app.controller_box["values"])
                self.assertIn("当前：未指定，默认用 workbuddy", app.controller_hint_var.get())
                # 设为关闭：写 runners.json controller=off，resolve 为空
                app.show_view("tools")
                app.controller_var.set(NO_CONTROLLER)
                app.on_set_controller()
                app.root.update()
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["controller"], "off")
                self.assertIn("已关闭", app.controller_hint_var.get())
                from handoff.runners import resolve_controller
                from handoff.events import Store

                self.assertEqual(resolve_controller(Store(tmp)), "")
                # 重新设回 workbuddy
                app.controller_var.set("workbuddy")
                app.on_set_controller()
                app.root.update()
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["controller"], "workbuddy")
                self.assertIn("当前主控：workbuddy", app.controller_hint_var.get())
                # 估算失败自动降级为规则估算
                desc = "写一段产品介绍" * 10
                with mock.patch("handoff.runners.execute_runner", side_effect=RuntimeError("主控没响应")):
                    from handoff.runners import estimate_task

                    est = estimate_task(Store(tmp), desc, "workbuddy")
                self.assertEqual(est["source"], "rule")
                self.assertIn("规则估算", est["reason"])
                self.assertGreaterEqual(est["ttl"], est["timeout"] + 120)
            finally:
                app.root.destroy()

    def test_run_tool_never_calls_ai_estimator(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            with open(tmp + "/runners.json", encoding="utf-8") as f:
                data = json.load(f)
            data["runners"]["dshsim"] = {
                "type": "command",
                "argv": ["dsh.cmd", "headless", "-"],
                "prompt_via": "stdin",
                "timeout": 300,
            }
            data["controller"] = "dshsim"
            with open(tmp + "/runners.json", "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.task_var.set("t-ctl")
                app.desc_var.set("测试主控缺 Key")
                app.runner_var.set("workbuddy")
                calls = []
                with mock.patch(
                    "handoff.runners.estimate_task", side_effect=AssertionError("执行链路不该再调用 AI 估时")
                ) as est, mock.patch.object(
                    app, "ensure_dsh_env", side_effect=AssertionError("workbuddy 任务不该检查 DSH Key")
                ), mock.patch.object(app, "_start_run_tool", side_effect=lambda *a, **k: calls.append((a, k))):
                    app.on_run_tool()
                self.assertFalse(est.called)
                self.assertEqual(len(calls), 1)
                args, kw = calls[0]
                self.assertEqual(args[0], "t-ctl")
                self.assertEqual(args[1], "workbuddy")
                self.assertIsNotNone(args[4])
                self.assertGreaterEqual(args[4], 300)
                self.assertIsNotNone(args[5])
                self.assertEqual(kw.get("idle_timeout"), 120)  # 非 DSH：空闲 120 秒无输出判死
                self.assertEqual(app._running, {})
                log = app.log.get("1.0", "end")
                self.assertIn("【时长估算】", log)
                self.assertIn("规则估算", log)
                self.assertNotIn("AI 估时", log)
            finally:
                app.root.destroy()

    def test_delete_tool_dialog_removes_runner(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                # 工具页有“删除工具”快捷入口
                self.assertIn("删除工具", [w.cget("text") for w in app.view_tools.winfo_children()[0].winfo_children() if isinstance(w, tk.Button)])
                app.open_delete_tool_dialog()
                dlg = app.delete_dialog
                self.assertIsNotNone(dlg)
                self.assertEqual(dlg._names, ["workbuddy"])
                self.assertIn("workbuddy", dlg.listbox.get(0))
                self.assertIsNone(dlg.top.grab_current())
                # 取消确认：不删
                with mock.patch.object(app.messagebox, "askyesno", return_value=False) as yn:
                    dlg.on_delete()
                    self.assertTrue(yn.called)
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertIn("workbuddy", json.load(f)["runners"])
                # 确认删除：从 runners.json 移除、下拉框同步、写日志
                with mock.patch.object(app.messagebox, "askyesno", return_value=True):
                    dlg.on_delete()
                app.root.update()
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["runners"], {})
                self.assertEqual(dlg._names, [])
                self.assertEqual(str(dlg.delete_btn.cget("state")), "disabled")
                self.assertNotIn("workbuddy", list(app.runner_box["values"]))
                self.assertIn("已删除工具 workbuddy", app.log.get("1.0", "end"))
                self.assertIn("全部工具都删掉了", dlg.msg_var.get())
                dlg.close()
                self.assertIsNone(app.delete_dialog)
            finally:
                app.root.destroy()

    def test_task_thread_appends_in_detail_and_keeps_old_turns(self):
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.events import Store
        from handoff.gui import App
        from handoff.runners import run_task

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            store = Store(tmp)
            with mock.patch(
                "handoff.runners.execute_runner",
                return_value="【结论】第一轮结论\n\n第一轮完整答复 ALPHA-111",
            ):
                run_task(store, "T-gui", "workbuddy", desc="第一轮要求", actor="workbuddy", log=lambda *a: None)
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app._select_task("T-gui")
                app.root.update()
                txt1 = app.detail_thread_text.get("1.0", "end")
                self.assertIn("共 1 轮", app.detail_thread_title_var.get())
                self.assertIn("第 1 轮 · workbuddy", txt1)
                self.assertIn("第一轮完整答复 ALPHA-111", txt1)
                self.assertEqual(app.detail_artifact_var.get(), "T-gui/T-gui-thread.md")

                with mock.patch(
                    "handoff.runners.execute_runner",
                    return_value="【结论】第二轮结论\n\n第二轮完整答复 BETA-222",
                ):
                    run_task(store, "T-gui", "workbuddy", desc="第二轮要求", actor="workbuddy", log=lambda *a: None)
                app.refresh()
                app.root.update()
                txt2 = app.detail_thread_text.get("1.0", "end")
                self.assertIn("共 2 轮", app.detail_thread_title_var.get())
                # 追加显示：旧内容原样保留，新轮次接在末尾
                self.assertTrue(txt2.startswith(txt1.rstrip("\n")), "旧轮次显示内容不应被重写/清掉")
                self.assertIn("第二轮完整答复 BETA-222", txt2)
                self.assertLess(txt2.index("第一轮完整答复 ALPHA-111"), txt2.index("第二轮完整答复 BETA-222"))
            finally:
                app.root.destroy()


    def test_task_context_menu_pin_archive_delete(self):
        from pathlib import Path
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import GROUP_ARCHIVED, App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                for t in ("t-a", "t-b", "t-c"):
                    app.task_var.set(t)
                    app.desc_var.set("测试")
                    app.on_claim()
                app.root.update()
                self.assertEqual(list(app.task_tree.get_children()), ["t-a", "t-b", "t-c"])
                # 右键绑定已挂上
                self.assertTrue(app.task_tree.bind("<Button-3>"))
                # 归档分组节点不是真实任务，不能被当成任务选中
                self.assertNotIn(GROUP_ARCHIVED, app.state["tasks"])

                # 置顶：排到最前并带 ★ 标记
                app.do_task_meta("t-c", "pin")
                app.root.update()
                self.assertEqual(list(app.task_tree.get_children()), ["t-c", "t-a", "t-b"])
                self.assertIn("★", app.task_tree.item("t-c", "text"))
                app.do_task_meta("t-c", "unpin")
                app.root.update()
                self.assertEqual(list(app.task_tree.get_children()), ["t-a", "t-b", "t-c"])

                # 归档：进“已归档”分组，顶层不再显示
                app.do_task_meta("t-b", "archive")
                app.root.update()
                top = list(app.task_tree.get_children())
                self.assertNotIn("t-b", top)
                self.assertIn(GROUP_ARCHIVED, top)
                self.assertEqual(list(app.task_tree.get_children(GROUP_ARCHIVED)), ["t-b"])
                self.assertIn("已归档（1）", app.task_tree.item(GROUP_ARCHIVED, "text"))
                # 取消归档：回到顶层
                app.do_task_meta("t-b", "unarchive")
                app.root.update()
                self.assertIn("t-b", list(app.task_tree.get_children()))
                self.assertNotIn(GROUP_ARCHIVED, list(app.task_tree.get_children()))

                # 删除弹窗点“取消” -> 不动
                with mock.patch.object(app.messagebox, "askyesnocancel", return_value=None) as yn:
                    app.do_task_meta("t-a", "delete")
                    self.assertTrue(yn.called)
                app.root.update()
                self.assertIn("t-a", app.task_tree.get_children())
                self.assertFalse(app.state["tasks"]["t-a"]["deleted"])
                # 点“否” -> 只隐藏：事件记录保留
                with mock.patch.object(app.messagebox, "askyesnocancel", return_value=False):
                    app.do_task_meta("t-a", "delete")
                app.root.update()
                self.assertNotIn("t-a", app.task_tree.get_children())
                self.assertTrue(app.state["tasks"]["t-a"]["deleted"])
                self.assertTrue((app._store().events / "me.jsonl").exists(), "只隐藏不应删事件")
                # 再次认领同名任务会自动恢复显示
                app.task_var.set("t-a")
                app.desc_var.set("重做")
                app.on_claim()
                app.root.update()
                self.assertIn("t-a", app.task_tree.get_children())
                self.assertFalse(app.state["tasks"]["t-a"]["deleted"])
                # 点“是” -> 彻底删除（标记删除）：独占产物文件删掉，但事件行保留，只追加一条 purge 标记
                art_dir = Path(tmp) / "artifacts"
                (art_dir / "t-a-thread.md").write_text("a", encoding="utf-8")
                (art_dir / "t-b-thread.md").write_text("b", encoding="utf-8")
                with mock.patch.object(app.messagebox, "askyesnocancel", return_value=True):
                    app.do_task_meta("t-a", "delete")
                app.root.update()
                self.assertNotIn("t-a", app.task_tree.get_children())
                self.assertNotIn("t-a", app.state["tasks"])
                self.assertFalse((art_dir / "t-a-thread.md").exists())
                self.assertTrue((art_dir / "t-b-thread.md").exists())
                ev_text = (app._store().events / "me.jsonl").read_text(encoding="utf-8")
                self.assertIn('"type":"purge"', ev_text)
                self.assertIn('"task":"t-a"', ev_text)
            finally:
                app.root.destroy()


    def test_outdir_picker_remembers_folder_and_writes_there(self):
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            tmp = str(Path(tmp).resolve())
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                state = {}
                with mock.patch("handoff.gui._load_state", side_effect=lambda: dict(state)), \
                        mock.patch("handoff.gui._save_state", side_effect=lambda **kw: state.update(kw)):
                    app.actor_var.set("me")
                    app.task_var.set("t-pick")
                    app.desc_var.set("选定目录")
                    app.outdir_var.set("")
                    app.on_claim()
                    app.root.update()
                    # claim 自动建任务同名文件夹，且默认位置填进表单
                    self.assertTrue((Path(tmp) / "t-pick").is_dir())
                    self.assertEqual(app.outdir_var.get(), str(Path(tmp) / "t-pick"))

                    chosen = str(Path(tmp) / "我的成果")
                    with mock.patch.object(app.filedialog, "askdirectory", return_value=chosen):
                        app.on_pick_outdir()
                    self.assertTrue(Path(chosen).is_dir())
                    self.assertEqual(app.outdir_var.get(), chosen)
                    # 产物位置记在工作目录任务元数据里（跨工具/窗口共享），不再写进本机 gui_state.json
                    from handoff import taskmeta
                    from handoff.events import Store

                    self.assertEqual(taskmeta.get_out_dir(Store(tmp), "t-pick"), chosen)
                    self.assertNotIn("out_dirs", state)
                    meta_file = Path(tmp) / ".handoff" / "taskmeta" / "t-pick.json"
                    self.assertTrue(meta_file.is_file())
                    self.assertIn(chosen.replace("\\", "\\\\"), meta_file.read_text(encoding="utf-8"))

                    # 手动交结果：结果文件写进所选文件夹，记住的位置下次还在
                    app.result_var.set("写进所选文件夹的结论")
                    app.on_result()
                    app.root.update()
                    fp = Path(chosen) / "t-pick-result.md"
                    self.assertTrue(fp.is_file())
                    self.assertIn("写进所选文件夹的结论", fp.read_text(encoding="utf-8"))
                    self.assertTrue(app.state["tasks"]["t-pick"]["result"]["artifact"].endswith("t-pick-result.md"))
                    self.assertEqual(app.outdir_var.get(), chosen)

                    # 恢复默认位置
                    app.on_reset_outdir()
                    self.assertEqual(app.outdir_var.get(), str(Path(tmp) / "t-pick"))
                    self.assertNotIn("t-pick", state.get("out_dirs", {}))
                    self.assertEqual(taskmeta.get_out_dir(Store(tmp), "t-pick"), "")
                    self.assertFalse(meta_file.exists())
            finally:
                app.root.destroy()


    def test_rule_estimate_and_history_calibration(self):
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App
        from handoff.runners import estimate_for_run, record_actual_elapsed
        from handoff.events import Store

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                asked = []

                class FakeBox:
                    def showinfo(self, *a, **k):
                        asked.append(("info", a))

                    def askyesno(self, *a, **k):
                        asked.append(("yesno", a))
                        return True

                app.messagebox = FakeBox()
                app.actor_var.set("me")
                app.task_var.set("t-silent")
                desc = "后台静默估时"
                app.desc_var.set(desc)
                app.runner_var.set("workbuddy")
                started = []
                with mock.patch(
                    "handoff.runners.estimate_task", side_effect=AssertionError("不该调用 AI 估时")
                ), mock.patch.object(
                    app, "_start_run_tool", side_effect=lambda *a, **k: started.append((a, k))
                ):
                    app.on_run_tool()
                    self.assertEqual(len(started), 1)
                    args, kw = started[0]
                    task, runner, _desc, _dir, t_out, ttl = args
                    self.assertEqual((task, runner), ("t-silent", "workbuddy"))
                    est0 = estimate_for_run(
                        Store(tmp), "t-silent", "workbuddy", desc, runner_cfg={"type": "workbuddy"}
                    )
                    self.assertEqual((t_out, ttl), (est0["timeout"], est0["ttl"]))
                    self.assertGreaterEqual(t_out, 300)
                    self.assertGreaterEqual(ttl, 900)
                    self.assertEqual(kw.get("idle_timeout"), 120)
                    self.assertEqual(asked, [])
                    log = app.log.get("1.0", "end")
                    self.assertIn("【时长估算】", log)
                    self.assertIn("规则估算", log)
                    self.assertIn("开始执行 t-silent", log)
                    self.assertIn("自动续租", log)

                    # 真实耗时写进本地历史：下次同一说明按 max(规则, 上次×1.5) 放宽
                    record_actual_elapsed(
                        Store(tmp), "workbuddy", "t-silent", desc, 700.0, timeout=t_out, ok=True
                    )
                    app.on_run_tool()
                    self.assertEqual(len(started), 2)
                    args2, _ = started[1]
                    self.assertEqual(args2[4], 1050, "700×1.5=1050 应大于规则值")
                    self.assertEqual(args2[5], 1230)  # ttl=max(900, timeout+180)
                    log2 = app.log.get("1.0", "end")
                    self.assertIn("历史校准", log2)
                    self.assertIn("700", log2)
                    self.assertTrue((Path(tmp) / ".handoff" / "estimate_history.json").is_file())

                    # 新建 App（模拟重启）：历史文件仍在，估时照样生效
                    record_actual_elapsed(
                        Store(tmp), "workbuddy", "t-silent", desc, 900.0, timeout=t_out, ok=True
                    )
                    app2 = App(tk, initial_dir=tmp)
                    try:
                        est2 = app2._estimate_run("t-silent", "workbuddy", desc, {"type": "workbuddy"})
                        self.assertEqual(est2["timeout"], 1350)
                        self.assertEqual(est2["ttl"], 1530)
                        self.assertIn("历史校准", est2["reason"])
                    finally:
                        app2.root.destroy()
            finally:
                app.root.destroy()


    def test_quick_permission_toggle_paste_and_enter_shortcuts(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                # 快捷权限切换：两个模式——需要确认(default) / 自动修改不需要确认(acceptEdits)
                app.runner_var.set("workbuddy")
                app._update_perm_button()
                self.assertIn("需确认", app.perm_btn.cget("text"))
                self.assertEqual(str(app.perm_btn.cget("state")), "normal")
                app.on_toggle_permission()
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["runners"]["workbuddy"]["permission_mode"], "acceptEdits")
                self.assertIn("自动修改", app.perm_btn.cget("text"))
                self.assertIn("免确认", app.perm_btn.cget("text"))
                self.assertIn("不需要确认", app.log.get("1.0", "end"))
                app.on_toggle_permission()
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["runners"]["workbuddy"]["permission_mode"], "default")
                self.assertIn("需确认", app.perm_btn.cget("text"))
                self.assertIn("需要确认", app.log.get("1.0", "end"))
                # 直接设置模式（菜单项走同一个函数）
                self.assertTrue(app.set_permission_mode("acceptEdits"))
                with open(tmp + "/runners.json", encoding="utf-8") as f:
                    self.assertEqual(json.load(f)["runners"]["workbuddy"]["permission_mode"], "acceptEdits")
                app.set_permission_mode("default")
                # 非 WorkBuddy 工具：按钮禁用
                app.runner_var.set("no-such-runner")
                app._update_perm_button()
                self.assertEqual(str(app.perm_btn.cget("state")), "disabled")

                # 右键粘贴/复制菜单已挂到 Entry/Text 类上
                for cls in ("Entry", "TEntry", "Text"):
                    self.assertTrue(app.root.bind_class(cls, "<Button-3>"), cls)
                entry = app.hints["desc"].entry
                if isinstance(entry, app.tk.Text):
                    entry.delete("1.0", "end")
                else:
                    entry.delete(0, "end")
                with mock.patch.object(app.root, "clipboard_get", return_value="粘贴进来的任务说明"):
                    app._edit_action(entry, "paste")
                app.root.update()
                self.assertEqual(app.desc_var.get(), "粘贴进来的任务说明")
                # 全选后粘贴 = 覆盖整个输入框
                app._edit_action(entry, "select_all")
                with mock.patch.object(app.root, "clipboard_get", return_value="覆盖后"):
                    app._edit_action(entry, "paste")
                app.root.update()
                self.assertEqual(app.desc_var.get(), "覆盖后")

                # 回车触发：说明/任务→执行，结论→交结果，备注→备注，禁区→禁区
                self.assertTrue(entry.bind("<Return>"))
                with mock.patch.object(app, "on_run_tool") as run, mock.patch.object(app, "on_result") as res, \
                        mock.patch.object(app, "on_note") as note, mock.patch.object(app, "on_veto") as veto:
                    self.assertEqual(app._enter_submit("desc"), "break")
                    self.assertEqual(app._enter_submit("task"), "break")
                    self.assertEqual(app._enter_submit("result"), "break")
                    self.assertEqual(app._enter_submit("note"), "break")
                    self.assertEqual(app._enter_submit("veto"), "break")
                    self.assertEqual(run.call_count, 2)
                    self.assertTrue(res.called)
                    self.assertTrue(note.called)
                    self.assertTrue(veto.called)
            finally:
                app.root.destroy()

    def test_workbuddy_login_button_and_dialog(self):
        import json
        import time
        from pathlib import Path
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App, WorkBuddyLoginDialog

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.actor_var.set("me")
                app.refresh()
                app.runner_var.set("workbuddy")
                app._on_runner_changed()
                self.assertEqual(str(app.login_btn.cget("state")), "normal")
                self.assertEqual(app.login_btn.cget("text"), "登录 WorkBuddy")
                # 非 workbuddy：按钮禁用
                app.runner_var.set("no-such-runner")
                app._on_runner_changed()
                self.assertEqual(str(app.login_btn.cget("state")), "disabled")
                app.runner_var.set("workbuddy")
                app._on_runner_changed()

                auth_file = Path(tmp) / "handoff-workbuddy.info"
                login_url = "https://www.workbuddy.cn/login?platform=workbuddy&state=abc&version=2.185.0"

                def fake_acp(exe, script, env, cwd=".", on_url=None, stop_event=None, timeout=None, **kw):
                    on_url(login_url)
                    time.sleep(0.6)  # 留时间让测试检查弹窗里的链接操作
                    p = Path(env["CODEBUDDY_AUTH_FILE_PATH"])
                    p.parent.mkdir(parents=True, exist_ok=True)
                    now_ms = int(time.time() * 1000)
                    p.write_text(json.dumps({
                        "auth": {
                            "accessToken": "t", "refreshToken": "r",
                            "expiresAt": now_ms + 86400000, "refreshExpiresAt": now_ms + 86400000 * 2,
                        },
                        "account": {"nickname": "测试用户"},
                    }, ensure_ascii=False), encoding="utf-8")
                    return {"userinfo": {"nickname": "测试用户"}, "auth_file": str(p)}

                with mock.patch("handoff.gui._find_workbuddy", return_value=("wb.exe", "cli.js")), \
                        mock.patch("handoff.gui._wb_config_dir", return_value=Path(tmp)), \
                        mock.patch("handoff.gui.workbuddy_handoff_auth_file", return_value=auth_file), \
                        mock.patch("handoff.gui.acp_login", side_effect=fake_acp):
                    dlg = app.on_workbuddy_login()
                    self.assertIsInstance(dlg, WorkBuddyLoginDialog)
                    self.assertIs(app.login_dialog, dlg)
                    self.assertIn("未登录", dlg.status_var.get())
                    dlg.start_login()
                    # 先等登录链接出现（弹窗还开着）
                    deadline = time.time() + 6
                    while time.time() < deadline:
                        app.root.update()
                        if dlg.url_var.get():
                            break
                        time.sleep(0.02)
                    self.assertEqual(dlg.url_var.get(), login_url)
                    self.assertEqual(str(dlg.copy_btn.cget("state")), "normal")
                    self.assertEqual(str(dlg.open_btn.cget("state")), "normal")
                    # 复制链接 / 打开浏览器
                    with mock.patch.object(dlg.top, "clipboard_clear") as cc, \
                            mock.patch.object(dlg.top, "clipboard_append") as ca:
                        dlg.on_copy_url()
                        cc.assert_called()
                        ca.assert_called_with(login_url)
                    self.assertIn("已复制", dlg.hint_var.get())
                    with mock.patch("webbrowser.open", return_value=True) as wo:
                        dlg.on_open_browser()
                        wo.assert_called_with(login_url)
                    # 登录成功：小窗口自动关闭 + 弹出成功提示 + 写日志
                    with mock.patch.object(app.messagebox, "showinfo") as show:
                        deadline = time.time() + 8
                        while time.time() < deadline:
                            app.root.update()
                            if app.login_dialog is None and show.called:
                                break
                            time.sleep(0.02)
                        self.assertIsNone(app.login_dialog)
                        self.assertTrue(show.called, "登录成功后应弹出成功提示")
                        title, msg = show.call_args.args[0], show.call_args.args[1]
                        self.assertEqual(title, "登录成功")
                        self.assertIn("测试用户", msg)
                        self.assertIn(str(auth_file), msg)
                    log_text = app.log.get("1.0", "end")
                    self.assertIn("WorkBuddy 已登录", log_text)
                    self.assertIn("测试用户", log_text)
                    self.assertIn(str(auth_file), log_text)

                    # 失败路径：错误显示在窗口里
                    def boom(*a, **kw):
                        raise RuntimeError("登录服务不可用")

                    with mock.patch("handoff.gui.acp_login", side_effect=boom):
                        dlg2 = WorkBuddyLoginDialog(app, app.root, "workbuddy", app._runner_cfg("workbuddy"))
                        app.login_dialog = dlg2
                        dlg2.start_login()
                        deadline = time.time() + 6
                        while time.time() < deadline:
                            app.root.update()
                            if "登录失败" in dlg2.status_var.get():
                                break
                            time.sleep(0.02)
                        self.assertIn("登录失败", dlg2.status_var.get())
                        self.assertIn("登录服务不可用", dlg2.status_var.get())
                        self.assertEqual(dlg2.login_btn.cget("text"), "重试登录")
                        dlg2.close()
            finally:
                app.root.destroy()


    def test_parallel_two_tasks_and_finish_callback_isolation(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                asked = []

                class FakeBox:
                    def showinfo(self, *a, **k):
                        asked.append(("info", a))

                    def showwarning(self, *a, **k):
                        asked.append(("warning", a))

                    def askyesno(self, *a, **k):
                        asked.append(("yesno", a))
                        return True

                app.messagebox = FakeBox()
                app.actor_var.set("me")
                app.refresh()
                app.runner_var.set("workbuddy")

                gates = {"t-a": threading.Event(), "t-b": threading.Event()}
                lock = threading.Lock()
                state = {"active": 0, "peak": 0, "started": []}

                def fake_main(cmd):
                    task = cmd[cmd.index("run") + 1]
                    with lock:
                        state["active"] += 1
                        state["peak"] = max(state["peak"], state["active"])
                        state["started"].append(task)
                    gates[task].wait(15)
                    with lock:
                        state["active"] -= 1
                    print("工具执行完成：" + task)
                    return 0

                def wait_started(task):
                    deadline = time.time() + 5
                    while time.time() < deadline and task not in state["started"]:
                        time.sleep(0.02)
                    self.assertIn(task, state["started"])

                with mock.patch("handoff.gui.cli.main", side_effect=fake_main):
                    # 任务 A 开始跑
                    app.task_var.set("t-a")
                    app.outdir_var.set("")
                    app.desc_var.set("A 的问题")
                    app.on_run_tool()
                    wait_started("t-a")
                    self.assertEqual(set(app._running), {"t-a"})
                    self.assertEqual(app.run_btn.cget("text"), "执行中…")
                    self.assertEqual(str(app.run_btn.cget("state")), "disabled")

                    # 正在跑的任务：说明框为空时点执行 → 提示写要排队的问题，不弹「该任务正在执行」拒绝框
                    app.desc_var.set("")
                    app.on_run_tool()
                    self.assertFalse(any("该任务正在执行" in str(a) for _, a in asked), asked)
                    self.assertEqual(set(app._running), {"t-a"})
                    self.assertEqual(app._running["t-a"].get("queue"), [])
                    self.assertEqual(app.run_btn.cget("text"), "执行中…")

                    # 切到任务 B：按钮可用，照常派单（与 A 并行）
                    app.task_var.set("t-b")
                    app.outdir_var.set("")
                    app.desc_var.set("B 的问题")
                    app._update_run_button()
                    self.assertEqual(app.run_btn.cget("text"), "认领并执行")
                    self.assertEqual(str(app.run_btn.cget("state")), "normal")
                    app.on_run_tool()
                    wait_started("t-b")
                    self.assertEqual(set(app._running), {"t-a", "t-b"})
                    self.assertEqual(state["peak"], 2, "两个任务应同时在跑")
                    self.assertEqual(app.run_btn.cget("text"), "执行中…")

                    # 只放行 A：A 的完成回调不能清掉当前选中任务 B 的说明草稿
                    gates["t-a"].set()
                    deadline = time.time() + 5
                    while time.time() < deadline and app._running["t-a"].get("slot") is None:
                        time.sleep(0.02)
                    app._tick()
                    self.assertEqual(set(app._running), {"t-b"})
                    self.assertEqual(app.desc_var.get(), "B 的问题", "别的任务完成不能清掉 B 的草稿")
                    self.assertEqual(app.run_btn.cget("text"), "执行中…")
                    self.assertEqual(str(app.run_btn.cget("state")), "disabled")
                    log = app.log.get("1.0", "end")
                    self.assertIn("[任务 t-a]", log)
                    self.assertIn("工具执行完成：t-a", log)

                    # 放行 B：当前选中的就是 B 且说明没改过 → 清空说明、按钮恢复
                    gates["t-b"].set()
                    deadline = time.time() + 5
                    while time.time() < deadline and app._running["t-b"].get("slot") is None:
                        time.sleep(0.02)
                    app._tick()
                    self.assertEqual(app._running, {})
                    self.assertEqual(app.desc_var.get(), "")
                    self.assertEqual(app.run_btn.cget("text"), "认领并执行")
                    self.assertEqual(str(app.run_btn.cget("state")), "normal")
                    self.assertEqual([k for k, _ in asked if k == "warning"], [])
            finally:
                app.root.destroy()

    def test_parallel_limit_rejects_fourth_task(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import MAX_PARALLEL, App

        self.assertEqual(MAX_PARALLEL, 3)

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                asked = []

                class FakeBox:
                    def showinfo(self, *a, **k):
                        asked.append(("info", a))

                    def showwarning(self, *a, **k):
                        asked.append(("warning", a))

                    def askyesno(self, *a, **k):
                        asked.append(("yesno", a))
                        return True

                app.messagebox = FakeBox()
                app.actor_var.set("me")
                app.refresh()
                app.runner_var.set("workbuddy")

                gates = {}
                started = []
                lock = threading.Lock()

                def fake_main(cmd):
                    task = cmd[cmd.index("run") + 1]
                    gate = gates.setdefault(task, threading.Event())
                    with lock:
                        started.append(task)
                    gate.wait(15)
                    print("工具执行完成：" + task)
                    return 0

                with mock.patch("handoff.gui.cli.main", side_effect=fake_main):
                    for name in ("t-1", "t-2", "t-3"):
                        app.task_var.set(name)
                        app.outdir_var.set("")
                        app.desc_var.set(name + " 的问题")
                        app.on_run_tool()
                        deadline = time.time() + 5
                        while time.time() < deadline and name not in started:
                            time.sleep(0.02)
                        self.assertIn(name, started)
                    self.assertEqual(set(app._running), {"t-1", "t-2", "t-3"})

                    # 第 4 个任务：达到并行上限，被拒
                    app.task_var.set("t-4")
                    app.outdir_var.set("")
                    app.desc_var.set("d4 草稿")
                    app.on_run_tool()
                    self.assertTrue(
                        any(
                            k == "info" and "并行已满" in str(a[0]) and "最多同时执行 3 个任务" in str(a[1])
                            for k, a in asked
                        ),
                        asked,
                    )
                    self.assertNotIn("t-4", app._running)
                    self.assertNotIn("t-4", started)

                    for g in gates.values():
                        g.set()
                    deadline = time.time() + 10
                    while time.time() < deadline:
                        if all(j.get("slot") is not None for j in app._running.values()):
                            break
                        time.sleep(0.02)
                    app._tick()
                    self.assertEqual(app._running, {})
                    # 当前填的是被拒的 t-4 的草稿：完成回调不能动它
                    self.assertEqual(app.desc_var.get(), "d4 草稿")
                    self.assertEqual(str(app.run_btn.cget("state")), "normal")
            finally:
                app.root.destroy()

    def test_run_button_shows_append_question_for_history(self):
        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                app.task_var.set("t-hist")
                app._turns_task = "t-hist"
                app._turns_n = 2
                app._update_run_button()
                self.assertEqual(app.run_btn.cget("text"), "追加提问（第 3 轮）")
                self.assertEqual(str(app.run_btn.cget("state")), "normal")

                # 正在执行时优先显示「执行中…」并禁用
                app._running["t-hist"] = {"task": "t-hist", "runner": "workbuddy", "desc": "x", "slot": None}
                app._update_run_button()
                self.assertEqual(app.run_btn.cget("text"), "执行中…")
                self.assertEqual(str(app.run_btn.cget("state")), "disabled")
                app._running.clear()

                # 换成没有历史轮次的任务：回到「认领并执行」
                app.task_var.set("t-other")
                app._update_run_button()
                self.assertEqual(app.run_btn.cget("text"), "认领并执行")
                self.assertEqual(str(app.run_btn.cget("state")), "normal")
            finally:
                app.root.destroy()


    def test_running_task_queues_followups_and_auto_runs(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            app = App(tk, initial_dir=tmp)
            try:
                asked = []

                class FakeBox:
                    def showinfo(self, *a, **k):
                        asked.append(("info", a))

                    def showwarning(self, *a, **k):
                        asked.append(("warning", a))

                    def askyesno(self, *a, **k):
                        asked.append(("yesno", a))
                        return True

                app.messagebox = FakeBox()
                app.actor_var.set("me")
                app.refresh()
                app.runner_var.set("workbuddy")

                lock = threading.Lock()
                calls = []

                def fake_main(cmd):
                    task = cmd[cmd.index("run") + 1]
                    text = cmd[cmd.index("--text") + 1] if "--text" in cmd else ""
                    gate = threading.Event()
                    with lock:
                        calls.append({"task": task, "text": text, "gate": gate})
                    gate.wait(15)
                    print(f"工具执行完成：{task}：{text}")
                    return 0

                def wait_calls(n):
                    deadline = time.time() + 6
                    while time.time() < deadline:
                        with lock:
                            if len(calls) >= n:
                                return calls[n - 1]
                        time.sleep(0.02)
                    self.fail(f"等待第 {n} 次执行超时（当前 {len(calls)} 次）")

                def wait_slot(task):
                    deadline = time.time() + 6
                    while time.time() < deadline and app._running.get(task, {}).get("slot") is None:
                        time.sleep(0.02)
                    self.assertIsNotNone(app._running[task]["slot"])

                with mock.patch("handoff.gui.cli.main", side_effect=fake_main):
                    app.task_var.set("t-q")
                    app.outdir_var.set("")
                    app.desc_var.set("第一问")
                    app.on_run_tool()
                    first = wait_calls(1)
                    self.assertEqual(first["text"], "第一问")
                    self.assertEqual(app._running["t-q"]["queue"], [])

                    # 运行中再输入：不弹框拒绝，排进队列 + 输入栏立即清空
                    app.desc_var.set("追问A")
                    app.on_run_tool()
                    self.assertEqual(app.desc_var.get(), "", "排进队列后输入栏应立即清空")
                    self.assertEqual([x["desc"] for x in app._running["t-q"]["queue"]], ["追问A"])
                    self.assertEqual(app.run_btn.cget("text"), "执行中…（队列 1）")
                    self.assertEqual(str(app.run_btn.cget("state")), "disabled")
                    log = app.log.get("1.0", "end")
                    self.assertIn("【排队】", log)
                    self.assertIn("追问A", log)
                    self.assertEqual([k for k, _ in asked if k == "info"], [], asked)

                    # 再排一条
                    app.desc_var.set("追问B")
                    app.on_run_tool()
                    self.assertEqual(app.desc_var.get(), "")
                    self.assertEqual([x["desc"] for x in app._running["t-q"]["queue"]], ["追问A", "追问B"])
                    self.assertEqual(app.run_btn.cget("text"), "执行中…（队列 2）")

                    # 放行第一轮 → _tick 自动开始队列里的「追问A」
                    first["gate"].set()
                    wait_slot("t-q")
                    app._tick()
                    second = wait_calls(2)
                    self.assertEqual(second["text"], "追问A")
                    self.assertEqual([x["desc"] for x in app._running["t-q"]["queue"]], ["追问B"])
                    self.assertEqual(app.run_btn.cget("text"), "执行中…（队列 1）")
                    self.assertIn("自动开始队列下一条", app.log.get("1.0", "end"))

                    # 放行第二轮 → 自动开始「追问B」
                    second["gate"].set()
                    wait_slot("t-q")
                    app._tick()
                    third = wait_calls(3)
                    self.assertEqual(third["text"], "追问B")
                    self.assertEqual(app._running["t-q"]["queue"], [])
                    self.assertEqual(app.run_btn.cget("text"), "执行中…")

                    # 放行第三轮 → 全部结束，按钮恢复
                    third["gate"].set()
                    wait_slot("t-q")
                    app._tick()
                    self.assertEqual(app._running, {})
                    self.assertEqual(str(app.run_btn.cget("state")), "normal")
                    self.assertEqual(app.run_btn.cget("text"), "认领并执行")
                    self.assertEqual([k for k, _ in asked if k in ("warning", "info")], [], asked)
            finally:
                app.root.destroy()


    def test_thread_display_uses_remembered_outdir(self):
        import json
        import sys
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            rj = Path(tmp) / "runners.json"
            data = json.loads(rj.read_text(encoding="utf-8"))
            data["runners"]["echo"] = {
                "type": "command",
                "argv": [sys.executable, "-c", "import sys;sys.stdin.read();print('【结论】工具接手完成')"],
                "prompt_via": "stdin",
                "timeout": 20,
            }
            rj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(["--dir", tmp, "run", "t-od", "--with", "echo", "--text", "第一问", "--out-dir", tmp])
            self.assertEqual(code, 0, out.getvalue())
            # 手动把产物位置设成工作目录根：thread 在根目录，不在默认 <任务名>/ 文件夹里
            self.assertTrue((Path(tmp) / "t-od-thread.md").is_file())
            self.assertFalse((Path(tmp) / "t-od" / "t-od-thread.md").exists())

            with mock.patch("handoff.gui._load_out_dirs", return_value={"t-od": tmp}):
                app = App(tk, initial_dir=tmp)
                try:
                    app.actor_var.set("me")
                    app.refresh()
                    app._select_task("t-od")
                    app.refresh()
                    self.assertIn("共 1 轮", app.detail_thread_title_var.get())
                    self.assertIn("第一问", app.detail_thread_text.get("1.0", "end"))
                    self.assertEqual(app.run_btn.cget("text"), "追加提问（第 2 轮）")
                finally:
                    app.root.destroy()


    def test_permission_request_shows_dialog_and_allows_once(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui, runners
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    seen = {}
                    got = {}

                    def worker():
                        got["ans"] = runners._ask_permission({
                            "task": "t-perm", "runner": "WorkBuddy", "tool": "Write",
                            "detail": "文件：C:/x/out.txt\n写入内容（5 字）：\nhello",
                        })

                    def auto_click():
                        # 由弹窗自己的模态事件循环回调：找到弹窗、记下内容、点「允许一次」
                        top = app._perm_top
                        if top is None:
                            try:
                                app.root.after(30, auto_click)
                            except Exception:
                                pass
                            return
                        try:
                            def descendants(w):
                                for c in w.winfo_children():
                                    yield c
                                    yield from descendants(c)

                            kids = list(descendants(top))
                            seen["labels"] = " ".join(
                                str(w.cget("text")) for w in kids if isinstance(w, tk.Label)
                            )
                            seen["texts"] = [w.get("1.0", "end") for w in kids if isinstance(w, tk.Text)]
                            btns = {str(w.cget("text")): w for w in kids if isinstance(w, tk.Button)}
                            seen["buttons"] = sorted(btns)
                            seen["title"] = str(top.title())
                            btns["允许一次"].invoke()
                        except Exception as ex:
                            seen["error"] = repr(ex)

                    app.root.after(30, auto_click)
                    th = threading.Thread(target=worker, daemon=True)
                    th.start()
                    deadline = time.time() + 8
                    while th.is_alive() and time.time() < deadline:
                        app.root.update()
                        time.sleep(0.02)
                    th.join(timeout=2)
                    self.assertFalse(th.is_alive(), f"等待权限确认超时 seen={seen}")
                    self.assertNotIn("error", seen, seen.get("error"))
                    self.assertEqual(got.get("ans"), "allow")
                    self.assertEqual(set(seen.get("buttons") or []), {"拒绝", "本次会话始终允许", "允许一次"})
                    self.assertIn("任务 t-perm", seen.get("labels", ""))
                    self.assertIn("WorkBuddy", seen.get("labels", ""))
                    self.assertIn("Write", seen.get("labels", ""))
                    self.assertTrue(any("文件：C:/x/out.txt" in t for t in seen.get("texts", [])))
                    self.assertTrue(any("hello" in t for t in seen.get("texts", [])))
                    self.assertIsNone(app._perm_top)
                    # 结果写进日志
                    log = app.log.get("1.0", "end")
                    self.assertIn("【权限确认】任务 t-perm · WorkBuddy 请求「Write」", log)
                    self.assertIn("已允许（仅这一次）", log)
                finally:
                    app.root.destroy()

    def test_permission_reject_logged_and_window_close_denies(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui, runners
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    # 1) 用户拒绝：回调返回 reject，日志记「已拒绝」并带命令摘要
                    app._ask_permission = lambda req: "reject"
                    got = {}
                    th = threading.Thread(
                        target=lambda: got.update(ans=runners._ask_permission({
                            "task": "t-r", "runner": "WorkBuddy", "tool": "Bash",
                            "detail": "命令：rm -rf build\n更多",
                        })),
                        daemon=True,
                    )
                    th.start()
                    deadline = time.time() + 8
                    while th.is_alive() and time.time() < deadline:
                        app.root.update()
                        time.sleep(0.02)
                    th.join(timeout=2)
                    self.assertEqual(got.get("ans"), "reject")
                    log = app.log.get("1.0", "end")
                    self.assertIn("【权限确认】任务 t-r · WorkBuddy 请求「Bash」", log)
                    self.assertIn("命令：rm -rf build", log)
                    self.assertIn("已拒绝", log)

                    # 2) 「始终允许」决定原样透传
                    app._ask_permission = lambda req: "allow_always"
                    got.clear()
                    th = threading.Thread(
                        target=lambda: got.update(ans=runners._ask_permission({"task": "t-a", "tool": "Edit"})),
                        daemon=True,
                    )
                    th.start()
                    deadline = time.time() + 8
                    while th.is_alive() and time.time() < deadline:
                        app.root.update()
                        time.sleep(0.02)
                    th.join(timeout=2)
                    self.assertEqual(got.get("ans"), "allow_always")
                    self.assertIn("本次会话始终允许", app.log.get("1.0", "end"))

                    # 3) 窗口关闭/销毁：排队中还没弹窗的请求一律按拒绝放行，之后的新请求直接拒绝
                    app._ask_permission = lambda req: "allow"  # 不让弹窗出现，模拟窗口关闭时请求还在排队
                    got.clear()
                    th = threading.Thread(
                        target=lambda: got.update(ans=runners._ask_permission({"task": "t-c", "tool": "Write"})),
                        daemon=True,
                    )
                    th.start()
                    for _ in range(200):
                        if not app._perm_queue.empty():
                            break
                        time.sleep(0.01)
                    self.assertTrue(th.is_alive(), "请求应还在排队等待弹窗")
                    app._shutdown_permissions()
                    th.join(timeout=3)
                    self.assertFalse(th.is_alive(), "关闭窗口应唤醒等待中的权限请求")
                    self.assertEqual(got.get("ans"), "reject")
                    self.assertEqual(runners._ask_permission({"task": "t-x", "tool": "Write"}), "reject")
                finally:
                    app.root.destroy()


    def test_tools_page_compress_turns_setting_can_be_changed(self):
        import json
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            rj_path = Path(tmp) / "runners.json"
            data = json.loads(rj_path.read_text(encoding="utf-8"))
            self.assertEqual(data.get("thread_max_turns"), 12)
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    app.show_view("tools")
                    app.refresh()
                    self.assertEqual(app.compress_turns_var.get(), "12")
                    self.assertIn("超过 12 轮", app.compress_turns_hint_var.get())
                    self.assertIn("thread_max_turns：12", app.tools_text.get("1.0", "end"))

                    # 改成 5：写入 runners.json、提示更新、记日志，下一轮执行生效
                    app.compress_turns_var.set("5")
                    app.on_save_compress_turns()
                    data = json.loads(rj_path.read_text(encoding="utf-8"))
                    self.assertEqual(data.get("thread_max_turns"), 5)
                    self.assertIn("workbuddy", data.get("runners") or {})
                    self.assertIn("超过 5 轮", app.compress_turns_hint_var.get())
                    self.assertIn("下一轮执行生效", app.compress_turns_hint_var.get())
                    self.assertIn("thread_max_turns：5", app.tools_text.get("1.0", "end"))
                    log = app.log.get("1.0", "end")
                    self.assertIn("已把轮数压缩阈值设为 5 轮", log)
                    self.assertIn("下一轮执行开始生效", log)

                    # 非法值：弹窗提示、不改文件
                    app.messagebox = mock.Mock()
                    app.compress_turns_var.set("abc")
                    app.on_save_compress_turns()
                    self.assertTrue(app.messagebox.showinfo.called)
                    self.assertEqual(json.loads(rj_path.read_text(encoding="utf-8")).get("thread_max_turns"), 5)

                    app.messagebox = mock.Mock()
                    app.compress_turns_var.set("501")
                    app.on_save_compress_turns()
                    self.assertTrue(app.messagebox.showinfo.called)
                    self.assertEqual(json.loads(rj_path.read_text(encoding="utf-8")).get("thread_max_turns"), 5)

                    # 0 = 关闭按轮数压缩（仍按字数预算）
                    app.messagebox = mock.Mock()
                    app.compress_turns_var.set("0")
                    app.on_save_compress_turns()
                    self.assertFalse(app.messagebox.showinfo.called)
                    self.assertEqual(json.loads(rj_path.read_text(encoding="utf-8")).get("thread_max_turns"), 0)
                    self.assertIn("已关闭按轮数压缩", app.compress_turns_hint_var.get())
                    self.assertIn("已关闭按轮数压缩", app.log.get("1.0", "end"))
                    self.assertIn("thread_max_turns：0", app.tools_text.get("1.0", "end"))
                finally:
                    app.root.destroy()


    def test_desc_multiline_long_text_and_file_documents(self):
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui
        from handoff.attachments import attachments_dir
        from handoff.doc_extract import MAX_DOC_CHARS, MAX_TOTAL_DOC_CHARS
        from handoff.gui import App, HintTextArea
        from handoff.tests.test_doc_extract import _make_pdf

        class FakeEvent:
            def __init__(self, state=0, widget=None):
                self.state = state
                self.widget = widget

        with tempfile.TemporaryDirectory() as tmp:
            tmp = str(Path(tmp).resolve())
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    app.root.update()
                    # 说明框是多行输入框，仍提供 hint/entry/shown，还有「添加文件/文档…」按钮
                    h = app.hints["desc"]
                    self.assertIsInstance(h, HintTextArea)
                    self.assertIsInstance(h.entry, tk.Text)
                    self.assertIn("任务说明", h.hint)
                    self.assertTrue(h.shown)
                    self.assertTrue(app.hints["desc"].label.winfo_ismapped())
                    self.assertTrue(app.add_docs_btn.winfo_exists())
                    self.assertTrue(h.entry.bind("<Return>"))

                    # 多行长文本：StringVar ↔ Text 双向同步
                    long_text = "第一行：背景说明\n第二行：要求\n" + ("很长的一段文字，" * 300)
                    app.desc_var.set(long_text)
                    app.root.update()
                    self.assertEqual(h.entry.get("1.0", "end-1c"), long_text)
                    self.assertFalse(h.shown)
                    h.entry.insert("end", "\n追加一行")
                    app.root.update()
                    self.assertEqual(app.desc_var.get(), long_text + "\n追加一行")

                    # Enter 执行，Shift+Enter 换行（不触发执行）
                    with mock.patch.object(app, "on_run_tool") as run:
                        self.assertEqual(app._textarea_enter(FakeEvent(0, h.entry), "desc"), "break")
                        self.assertEqual(run.call_count, 1)
                        before = h.entry.get("1.0", "end-1c")
                        h.entry.mark_set("insert", "end-1c")
                        self.assertEqual(app._textarea_enter(FakeEvent(0x0001, h.entry), "desc"), "break")
                        self.assertEqual(run.call_count, 1)
                        self.assertEqual(h.entry.get("1.0", "end-1c"), before + "\n")
                        app.root.update()
                        self.assertTrue(app.desc_var.get().endswith("\n"))

                    # 点「添加文件/文档…」选文件：原件原样复制到 任务文件夹/attachments/，说明里写原件路径+正文
                    app.task_var.set("t-doc")
                    task_dir = Path(tmp) / "t-doc"
                    att_dir = attachments_dir(task_dir)
                    doc = Path(tmp) / "资料.txt"
                    doc_src = "这是文档正文的第一段。\n第二段内容。"
                    doc.write_text(doc_src, encoding="utf-8")
                    app.desc_var.set("请根据附件写摘要")
                    app.messagebox = mock.Mock()
                    with mock.patch.object(app.filedialog, "askopenfilenames", return_value=(str(doc),)):
                        app.on_add_docs()
                    self._pump_attach(app)
                    desc = app.desc_var.get()
                    saved_doc = att_dir / "资料.txt"
                    self.assertTrue(saved_doc.is_file(), f"原件应保存到 {saved_doc}")
                    self.assertEqual(saved_doc.read_text(encoding="utf-8"), doc_src)
                    # 输入框保持干净（像 WorkBuddy 的附件卡片），正文只在待发送块里
                    self.assertEqual(desc, "请根据附件写摘要")
                    app.root.update()
                    self.assertEqual(h.entry.get("1.0", "end-1c"), desc)
                    self.assertEqual([p["name"] for p in app._pending_attach], ["资料.txt"])
                    self.assertEqual(str(app.pending_bar.winfo_manager()), "pack", "有附件时应显示附件卡片栏")
                    block = app._pending_blocks_text()
                    self.assertTrue(
                        block.startswith(f"【附件：资料.txt】\n原件路径：{saved_doc}\n内容：\n"), block[:200]
                    )
                    self.assertIn("这是文档正文的第一段。", block)
                    log_text = app.log.get("1.0", "end")
                    self.assertIn("已保存原件「资料.txt」", log_text)
                    self.assertIn("已把文档「资料.txt」内容加入待发送附件", log_text)
                    self.assertFalse(app.messagebox.showinfo.called)

                    # 取消选择：什么都不改
                    before = app.desc_var.get()
                    before_pending = [p["name"] for p in app._pending_attach]
                    with mock.patch.object(app.filedialog, "askopenfilenames", return_value=()):
                        app.on_add_docs()
                    self.assertEqual(app.desc_var.get(), before)
                    self.assertEqual([p["name"] for p in app._pending_attach], before_pending)

                    # 点卡片上的 ×：只移出本条输入，原件仍在附件夹里
                    app.on_remove_pending_attach(0)
                    self.assertEqual(app._pending_attach, [])
                    self.assertEqual(str(app.pending_bar.winfo_manager()), "", "附件卡片栏应隐藏")
                    self.assertEqual(app.desc_var.get(), before, "移出附件不该改输入框文字")
                    self.assertIn("已从本条输入移出附件「资料.txt」", app.log.get("1.0", "end"))
                    self.assertTrue(saved_doc.is_file())

                    # 拖入多个文件：有效 PDF/md 提取正文；坏 PDF 也存原件并生成附件卡片；缺失文件弹窗汇总
                    doc2 = Path(tmp) / "补充.md"
                    doc2.write_text("# 补充要求\n——用表格对比三个套餐", encoding="utf-8")
                    good_pdf = Path(tmp) / "报告.pdf"
                    good_pdf.write_bytes(_make_pdf("Hello GUI PDF"))
                    bad_pdf = Path(tmp) / "扫描件.pdf"
                    bad_pdf.write_bytes(b"%PDF-1.4 broken")
                    missing = Path(tmp) / "缺失.txt"
                    app.desc_var.set("")
                    app.messagebox = mock.Mock()
                    app._on_files_dropped([str(doc2), str(good_pdf), str(bad_pdf), str(missing)])
                    self._pump_attach(app)
                    self.assertEqual(app.desc_var.get(), "", "拖入附件不应把正文倒进输入框")
                    blocks = app._pending_blocks_text()
                    self.assertIn("【附件：补充.md】", blocks)
                    self.assertIn("# 补充要求", blocks)
                    self.assertIn("【附件：报告.pdf】", blocks)
                    self.assertIn("Hello GUI PDF", blocks)
                    self.assertIn("【附件：扫描件.pdf】", blocks)
                    self.assertIn("原件已原样保存", blocks)
                    self.assertNotIn("缺失.txt】", blocks)
                    self.assertEqual(
                        [p["name"] for p in app._pending_attach],
                        ["补充.md", "报告.pdf", "扫描件.pdf"],
                    )
                    # 所有存在的文件（含读不出文字的坏 PDF）原件都原样存进 attachments
                    self.assertEqual((att_dir / "补充.md").read_text(encoding="utf-8"), doc2.read_text(encoding="utf-8"))
                    self.assertEqual((att_dir / "报告.pdf").read_bytes(), good_pdf.read_bytes())
                    self.assertEqual((att_dir / "扫描件.pdf").read_bytes(), b"%PDF-1.4 broken")
                    self.assertTrue(app.messagebox.showinfo.called)
                    msg = app.messagebox.showinfo.call_args[0]
                    self.assertEqual(msg[0], "部分文件没加成")
                    self.assertIn("缺失.txt", msg[1])
                    self.assertIn("文件不存在", msg[1])
                    self.assertNotIn("扫描件.pdf", msg[1])
                    log_text = app.log.get("1.0", "end")
                    self.assertIn("有文件没加成", log_text)
                    self.assertIn("暂未提取文字", log_text)
                    # 每条附件都带原件路径且指向真实文件
                    for line in blocks.splitlines():
                        if line.startswith("原件路径："):
                            self.assertTrue(Path(line[len("原件路径："):]).is_file(), line)

                    # 再次拖入相同内容：复用已存原件，不重复复制，也不重复显示卡片
                    app.desc_var.set("")
                    app.messagebox = mock.Mock()
                    app._on_files_dropped([str(doc2)])
                    self._pump_attach(app)
                    self.assertIn("直接复用", app.log.get("1.0", "end"))
                    self.assertEqual(len(list(att_dir.glob("补充*.md"))), 1)
                    self.assertEqual(
                        [p["name"] for p in app._pending_attach],
                        ["补充.md", "报告.pdf", "扫描件.pdf"],
                        "同一文件重复拖入应替换卡片而不是重复追加",
                    )

                    # 空列表 / 空路径：安全忽略
                    app.desc_var.set("保持原样")
                    self._on_files_dropped_before = [p["name"] for p in app._pending_attach]
                    app._on_files_dropped([])
                    app._on_files_dropped(None)
                    self.assertEqual(app.desc_var.get(), "保持原样")
                    self.assertEqual(
                        [p["name"] for p in app._pending_attach], self._on_files_dropped_before
                    )

                    # 单个文档过长：原件完整保存，附件块正文按 MAX_DOC_CHARS 截断并标注原文总字数
                    huge = Path(tmp) / "超长.txt"
                    huge_src = "字" * (MAX_DOC_CHARS + 321)
                    huge.write_text(huge_src, encoding="utf-8")
                    app.desc_var.set("")
                    app.messagebox = mock.Mock()
                    app._on_files_dropped([str(huge)])
                    self._pump_attach(app)
                    self.assertEqual(app.desc_var.get(), "")
                    huge_item = [p for p in app._pending_attach if p["name"] == "超长.txt"][0]
                    huge_block = huge_item["block"]
                    self.assertIn("【附件：超长.txt】", huge_block)
                    self.assertIn(f"已截断，原文共 {MAX_DOC_CHARS + 321} 字", huge_block)
                    self.assertIn("原文较长已截断", app.log.get("1.0", "end"))
                    self.assertLess(len(huge_block), MAX_DOC_CHARS + 600)
                    self.assertEqual((att_dir / "超长.txt").read_text(encoding="utf-8"), huge_src)

                    # 附件总字数接近上限：不再加入新附件块，但原件照样保存，弹窗并记日志
                    before_files = len(list(att_dir.iterdir()))
                    app.desc_var.set("x" * (MAX_TOTAL_DOC_CHARS - 5))
                    app.messagebox = mock.Mock()
                    app._on_files_dropped([str(bad_pdf)])
                    self._pump_attach(app)
                    self.assertEqual(app.desc_var.get(), "x" * (MAX_TOTAL_DOC_CHARS - 5))
                    self.assertTrue(app.messagebox.showinfo.called)
                    self.assertIn(str(MAX_TOTAL_DOC_CHARS), app.messagebox.showinfo.call_args[0][1])
                    self.assertIn("原件已存到", app.messagebox.showinfo.call_args[0][1])
                    self.assertEqual(len(list(att_dir.iterdir())), before_files, "已达上限也应保存原件")
                    self.assertIn(str(MAX_TOTAL_DOC_CHARS), app.log.get("1.0", "end"))

                    # 没填任务名就拖文件：自动起一个 t-时间 任务名并回填表单，附件卡片归到新任务
                    app.task_var.set("")
                    app.desc_var.set("")
                    app.messagebox = mock.Mock()
                    auto_doc = Path(tmp) / "自动任务.txt"
                    auto_doc.write_text("自动任务附件", encoding="utf-8")
                    app._on_files_dropped([str(auto_doc)])
                    self._pump_attach(app)
                    auto_task = app.task_var.get().strip()
                    self.assertTrue(auto_task.startswith("t-"), auto_task)
                    auto_saved = attachments_dir(Path(tmp) / auto_task) / "自动任务.txt"
                    self.assertTrue(auto_saved.is_file())
                    self.assertEqual(auto_saved.read_text(encoding="utf-8"), "自动任务附件")
                    self.assertEqual([p["name"] for p in app._pending_attach], ["自动任务.txt"])
                    self.assertIn(str(auto_saved), app._pending_blocks_text())
                    self.assertEqual(app.desc_var.get(), "", "自动任务附件也不应倒进输入框")
                    self.assertIn("未填任务名，已自动使用", app.log.get("1.0", "end"))

                    # 拖放目标注册（Windows 下启用；非 Windows 静默跳过），调用不抛异常
                    app._enable_drop_target()
                    app._enable_drop_target()
                finally:
                    app.root.destroy()

    @staticmethod
    def _pump_attach(app, timeout=10.0):
        """等后台附件处理批（复制 + 解析 + 拼说明）跑完并让主线程轮询到 done。"""
        import time

        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                app.root.update()
            except Exception:
                break
            b = getattr(app, "_attach_batch", None)
            if b is None:
                break
            time.sleep(0.02)
        try:
            app.root.update()
        except Exception:
            pass

    @staticmethod
    def _add_sleeper_runner(tmp):
        import json
        import sys

        p = Path(tmp) / "runners.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["runners"]["sleeper"] = {
            "type": "command",
            "argv": [sys.executable, "-c", "import time; time.sleep(60)"],
            "prompt_via": "stdin",
            "timeout": 60,
        }
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_stop_button_stops_running_task_and_releases_lease(self):
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui, runners
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            self._add_sleeper_runner(tmp)
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    app.refresh()
                    app.messagebox = mock.Mock()
                    app.messagebox.askyesno.return_value = True
                    app.task_var.set("t-gstop")
                    app._start_run_tool("t-gstop", "sleeper", "长任务", tmp, None, None)
                    deadline = time.time() + 10
                    while time.time() < deadline:
                        app.root.update()
                        app.refresh()
                        st = (app.state or {}).get("tasks", {}).get("t-gstop") or {}
                        if "t-gstop" in runners.active_task_names() and st.get("status") == "active":
                            break
                        time.sleep(0.05)
                    self.assertIn("t-gstop", runners.active_task_names())
                    self.assertEqual(app.state["tasks"]["t-gstop"]["status"], "active")
                    app.task_var.set("t-gstop")
                    app._update_run_button()
                    self.assertEqual(str(app.stop_btn["state"]), "normal")
                    self.assertEqual(str(app.run_btn["state"]), "disabled")

                    app.stop_btn.invoke()
                    app.messagebox.askyesno.assert_called()
                    deadline = time.time() + 10
                    while time.time() < deadline:
                        app.root.update()
                        job = app._running.get("t-gstop")
                        if job is None or job.get("slot") is not None:
                            app._tick()
                            app.root.update()
                        if not app._running:
                            break
                        time.sleep(0.05)
                    self.assertFalse(app._running, "停止后任务应从运行列表移除")
                    log = app.log.get("1.0", "end")
                    self.assertIn("【停止】正在停止任务 t-gstop", log)
                    self.assertIn("已手动停止", log)
                    self.assertNotIn("t-gstop", runners.active_task_names())
                    app.refresh()
                    st = app.state["tasks"]["t-gstop"]
                    self.assertNotEqual(st.get("status"), "active", "停止后租约应已释放")
                    self.assertEqual(str(app.stop_btn["state"]), "disabled")
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_close_window_when_running_confirms_and_stops(self):
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui, runners
        from handoff.derive import fold
        from handoff.events import Store, load_all
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            self._add_sleeper_runner(tmp)
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    app.refresh()
                    app.messagebox = mock.Mock()
                    app._start_run_tool("t-close", "sleeper", "关窗口测试", tmp, None, None)
                    deadline = time.time() + 10
                    while time.time() < deadline:
                        app.root.update()
                        app.refresh()
                        st = (app.state or {}).get("tasks", {}).get("t-close") or {}
                        if "t-close" in runners.active_task_names() and st.get("status") == "active":
                            break
                        time.sleep(0.05)
                    self.assertIn("t-close", runners.active_task_names())

                    # 1) 选“不关闭”：窗口不关、任务继续跑
                    app.messagebox.askyesno.return_value = False
                    app._on_close()
                    self.assertTrue(app.messagebox.askyesno.called)
                    self.assertIn("还有 1 个任务在执行", app.messagebox.askyesno.call_args[0][1])
                    self.assertIn("t-close", app._running)
                    self.assertIn("t-close", runners.active_task_names())
                    self.assertFalse(app._closed)
                    self.assertTrue(app.root.winfo_exists())

                    # 2) 选“关闭”：终止进程树、释放租约、销毁窗口
                    app.messagebox.askyesno.return_value = True
                    app._on_close()
                    self.assertFalse(app._running)
                    self.assertNotIn("t-close", runners.active_task_names())
                    st = fold(load_all(Store(tmp)))["tasks"].get("t-close") or {}
                    self.assertNotEqual(st.get("status"), "active", "关闭窗口后租约应已释放")
                    with self.assertRaises(Exception):
                        app.root.winfo_exists()
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_permission_dialog_lists_files_and_auto_backups_before_allow(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui, runners
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            src = Path(tmp) / "src" / "a.txt"
            src.parent.mkdir()
            src.write_text("原始内容", encoding="utf-8")
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    seen = {}
                    got = {}

                    def worker():
                        got["ans"] = runners._ask_permission({
                            "task": "t-bak", "runner": "WorkBuddy", "tool": "Write",
                            "detail": f"文件：{src}\n写入内容（3 字）：\n新内容",
                            "files": [str(src)],
                        })

                    def auto_click():
                        top = app._perm_top
                        if top is None:
                            try:
                                app.root.after(30, auto_click)
                            except Exception:
                                pass
                            return
                        try:
                            def descendants(w):
                                for c in w.winfo_children():
                                    yield c
                                    yield from descendants(c)

                            kids = list(descendants(top))
                            seen["labels"] = " ".join(
                                str(w.cget("text")) for w in kids if isinstance(w, tk.Label)
                            )
                            btns = {str(w.cget("text")): w for w in kids if isinstance(w, tk.Button)}
                            btns["允许一次"].invoke()
                        except Exception as ex:
                            seen["error"] = repr(ex)

                    app.root.after(30, auto_click)
                    th = threading.Thread(target=worker, daemon=True)
                    th.start()
                    deadline = time.time() + 8
                    while th.is_alive() and time.time() < deadline:
                        app.root.update()
                        time.sleep(0.02)
                    th.join(timeout=2)
                    self.assertFalse(th.is_alive(), f"等弹窗超时 seen={seen}")
                    self.assertNotIn("error", seen, seen.get("error"))
                    self.assertEqual(got.get("ans"), "allow")
                    labels = seen.get("labels", "")
                    self.assertIn("将改动的文件（1 个）", labels)
                    self.assertIn(str(src), labels)
                    self.assertIn("自动备份", labels)
                    self.assertIn("git", labels)
                    backups = list((Path(tmp) / ".handoff" / "backups").rglob("a.txt"))
                    self.assertEqual(len(backups), 1, backups)
                    self.assertEqual(backups[0].read_text(encoding="utf-8"), "原始内容")
                    self.assertEqual(src.read_text(encoding="utf-8"), "原始内容")
                    log = app.log.get("1.0", "end")
                    self.assertIn("【自动备份】已备份 1 个将被改动的文件", log)
                    self.assertIn("要还原就把备份文件复制回原路径", log)

                    # 文件很多时只列前 12 个并说明剩余数量
                    block = App._permission_file_block({"files": [f"f{i}.txt" for i in range(14)]})
                    self.assertIn("将改动的文件（14 个）", block)
                    self.assertIn("f11.txt", block)
                    self.assertNotIn("f12.txt", block)
                    self.assertIn("还有 2 个", block)
                    # 没有文件信息（如 Bash 命令）：不显示清单，不备份
                    self.assertEqual(App._permission_file_block({"files": []}), "")
                    self.assertEqual(App._permission_files({"files": ["a", "a", " ", None, "b"]}), ["a", "b"])
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_attachment_processing_runs_in_background_with_progress(self):
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import attach_batch, gui
        from handoff.attachments import list_attachments
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            src = Path(tmp) / "src"
            src.mkdir()
            a = src / "甲.txt"
            a.write_text("甲的内容", encoding="utf-8")
            b = src / "乙.md"
            b.write_text("乙的内容", encoding="utf-8")
            real_extract = attach_batch.extract_document_text
            calls = []

            def slow_extract(path, *args, **kw):
                calls.append(Path(path).name)
                time.sleep(0.35)
                return real_extract(path, *args, **kw)

            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"), \
                    mock.patch.object(attach_batch, "extract_document_text", side_effect=slow_extract):
                app = App(tk, initial_dir=tmp)
                try:
                    app.messagebox = mock.Mock()
                    app.task_var.set("t-att")
                    app.desc_var.set("已有说明")
                    t0 = time.time()
                    app._on_files_dropped([str(a)])
                    elapsed = time.time() - t0
                    self.assertLess(elapsed, 0.3, "拖入文件应立即返回，复制/解析在后台线程做")
                    batch = app._attach_batch
                    self.assertIsNotNone(batch)
                    self.assertEqual(str(app.attach_bar.winfo_manager()), "pack", "处理中应显示进度条")
                    self.assertIn("附件处理中", app.attach_status_var.get())
                    self.assertEqual(str(app.cancel_attach_btn["state"]), "normal")
                    self.assertEqual(str(app.cancel_attach_btn["text"]), "取消附件处理")
                    self.assertIn("【附件】开始处理 1 个文件", app.log.get("1.0", "end"))
                    self.assertNotIn("甲的内容", app.desc_var.get(), "提取未完成前说明栏不应被阻塞写入")

                    # 处理中还能继续拖入：排进同一个队列尾部，不另起批
                    app._on_files_dropped([str(b)])
                    self.assertIn("已把 1 个文件排进正在处理的队列", app.log.get("1.0", "end"))
                    self.assertIs(app._attach_batch, batch)
                    app.root.update()

                    self._pump_attach(app, timeout=15.0)
                    self.assertIsNone(app._attach_batch)
                    self.assertEqual(str(app.attach_bar.winfo_manager()), "", "处理完应隐藏进度条")
                    self.assertEqual(app.attach_status_var.get(), "")
                    self.assertEqual(app.desc_var.get(), "已有说明", "附件正文不应倒进输入框")
                    self.assertEqual([p["name"] for p in app._pending_attach], ["甲.txt", "乙.md"])
                    blocks = app._pending_blocks_text()
                    self.assertIn("【附件：甲.txt】", blocks)
                    self.assertIn("甲的内容", blocks)
                    self.assertIn("【附件：乙.md】", blocks)
                    self.assertIn("乙的内容", blocks)
                    self.assertLess(blocks.index("【附件：甲.txt】"), blocks.index("【附件：乙.md】"))
                    log = app.log.get("1.0", "end")
                    self.assertIn("【附件】处理完成：共 2 个文件，2 个附件已就绪", log)
                    self.assertEqual(calls, ["甲.txt", "乙.md"])
                    self.assertEqual(
                        sorted(it["name"] for it in list_attachments(Path(tmp) / "t-att")),
                        ["乙.md", "甲.txt"],
                    )
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_cancel_attachment_processing_keeps_finished_results(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import attach_batch, gui
        from handoff.attachments import list_attachments
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            src = Path(tmp) / "src"
            src.mkdir()
            files = []
            for n in ("甲.txt", "乙.txt", "丙.txt"):
                p = src / n
                p.write_text(n + "的内容", encoding="utf-8")
                files.append(str(p))
            entered = threading.Event()

            def cancelable_extract(path, *args, **kw):
                cancel = kw.get("cancel")
                entered.set()
                deadline = time.time() + 8
                while time.time() < deadline:
                    if cancel and cancel():
                        return {"ok": False, "text": "", "error": "已取消", "cancelled": True, "total_chars": 0}
                    time.sleep(0.02)
                return {"ok": False, "text": "", "error": "超时", "cancelled": False, "total_chars": 0}

            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"), \
                    mock.patch.object(attach_batch, "extract_document_text", side_effect=cancelable_extract):
                app = App(tk, initial_dir=tmp)
                try:
                    app.messagebox = mock.Mock()
                    app.task_var.set("t-cancel")
                    app.desc_var.set("原说明")
                    app._on_files_dropped(files)
                    self.assertTrue(entered.wait(5), "后台应开始处理第一个文件")
                    deadline = time.time() + 4
                    while time.time() < deadline and "1/3" not in app.attach_status_var.get():
                        app.root.update()
                        time.sleep(0.02)
                    self.assertIn("1/3", app.attach_status_var.get(), "进度文字应显示当前第几个/共几个")

                    app.on_cancel_attach()
                    log = app.log.get("1.0", "end")
                    self.assertIn("【附件】正在取消", log)
                    self.assertEqual(str(app.cancel_attach_btn["state"]), "disabled")
                    self.assertEqual(str(app.cancel_attach_btn["text"]), "正在取消…")
                    self.assertIn("正在取消", app.attach_status_var.get())

                    self._pump_attach(app, timeout=15.0)
                    self.assertIsNone(app._attach_batch)
                    self.assertEqual(str(app.attach_bar.winfo_manager()), "")
                    log = app.log.get("1.0", "end")
                    self.assertIn("【附件】已取消：已处理 1/3 个文件，0 个附件已就绪；未处理的 2 个已跳过", log)
                    self.assertIn("已取消提取", log)
                    self.assertEqual(app.desc_var.get(), "原说明", "取消后不应改输入框")
                    self.assertEqual(app._pending_attach, [], "取消后不应出现附件卡片")
                    self.assertEqual(
                        [it["name"] for it in list_attachments(Path(tmp) / "t-cancel")],
                        ["甲.txt"],
                        "已复制好的原件保留，未轮到的文件不再复制",
                    )
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_attachment_dialog_view_open_add_and_delete(self):
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui
        from handoff.attachments import list_attachments, save_attachment
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            task_dir = Path(tmp) / "t-dlg"
            src = Path(tmp) / "src"
            src.mkdir()
            s1 = src / "甲.txt"
            s1.write_text("甲的原文", encoding="utf-8")
            s2 = src / "乙.txt"
            s2.write_text("乙的原文", encoding="utf-8")
            self.assertTrue(save_attachment(task_dir, s1)["ok"])
            self.assertTrue(save_attachment(task_dir, s2)["ok"])
            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    app.refresh()
                    app.messagebox = mock.Mock()
                    app.messagebox.askyesno.return_value = True
                    app.task_var.set("t-dlg")
                    app.on_open_attachments()
                    dlg = app.attach_dialog
                    self.assertIsNotNone(dlg)
                    self.assertEqual(dlg.task, "t-dlg")
                    self.assertEqual(int(dlg.listbox.size()), 2)
                    # 按文件名排序：乙(U+4E59) 排在 甲(U+7532) 前
                    self.assertIn("乙.txt", dlg.listbox.get(0))
                    self.assertIn("甲.txt", dlg.listbox.get(1))
                    idx_jia = [i for i, it in enumerate(dlg._items) if it["name"] == "甲.txt"][0]
                    self.assertIn("共 2 个附件", dlg.msg_var.get())
                    self.assertTrue(dlg.top.winfo_exists())
                    # 同一任务再点一次复用同一窗口
                    app.on_open_attachments()
                    self.assertIs(app.attach_dialog, dlg)

                    # 打开文件 / 打开文件夹
                    with mock.patch.object(gui.os, "startfile", create=True) as startfile:
                        dlg.listbox.selection_clear(0, "end")
                        dlg.listbox.selection_set(idx_jia)
                        dlg.on_open_file()
                        self.assertEqual(Path(startfile.call_args[0][0]).name, "甲.txt")
                        dlg.on_open_folder()
                        self.assertEqual(Path(startfile.call_args[0][0]), dlg.folder)
                    log = app.log.get("1.0", "end")
                    self.assertIn("【附件】已打开任务 t-dlg 的附件「甲.txt」。", log)
                    self.assertIn("已打开任务 t-dlg 的附件文件夹", log)

                    # 引用到本条输入：原件已在附件夹里直接复用，不重复复制，显示成附件卡片而不是塞进输入框
                    dlg.listbox.selection_clear(0, "end")
                    dlg.listbox.selection_set(idx_jia)
                    app.desc_var.set("")
                    dlg.on_add_to_desc()
                    self.assertIn("已把选中的 1 个附件作为待发送附件排进后台", dlg.msg_var.get())
                    self._pump_attach(app)
                    self.assertEqual(app.desc_var.get(), "", "附件正文不应倒进输入框")
                    self.assertIn("【附件：甲.txt】", app._pending_blocks_text())
                    self.assertIn("甲的原文", app._pending_blocks_text())
                    self.assertEqual([p["name"] for p in app._pending_attach], ["甲.txt"])
                    self.assertIn("直接复用", app.log.get("1.0", "end"))
                    self.assertEqual(len(list_attachments(task_dir)), 2)

                    # 删除所选：只删附件文件，不改输入框或待发送附件卡片
                    dlg.reload()
                    self.assertEqual(int(dlg.listbox.size()), 2)
                    dlg.listbox.selection_clear(0, "end")
                    dlg.listbox.selection_set(idx_jia)
                    dlg.on_delete()
                    app.messagebox.askyesno.assert_called()
                    self.assertIn("只删附件文件本身", app.messagebox.askyesno.call_args[0][1])
                    self.assertEqual([it["name"] for it in list_attachments(task_dir)], ["乙.txt"])
                    self.assertFalse((dlg.folder / "甲.txt").exists())
                    self.assertIn("【附件：甲.txt】", app._pending_blocks_text())
                    self.assertIn("已删除任务 t-dlg 的附件「甲.txt」", app.log.get("1.0", "end"))
                    self.assertIn("已删除 1 个附件", dlg.msg_var.get())
                    dlg.close()
                    self.assertIsNone(app.attach_dialog)
                    self.assertEqual(dlg.top.winfo_exists(), 0, "附件管理窗口应已关闭")

                    # 没填任务名时提示先选任务，不打开窗口
                    app.messagebox.reset_mock()
                    app.task_var.set("")
                    app.on_open_attachments()
                    self.assertIsNone(app.attach_dialog)
                    app.messagebox.showinfo.assert_called()
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_close_window_cancels_attachment_batch(self):
        import threading
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import attach_batch, gui
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            src = Path(tmp) / "src"
            src.mkdir()
            a = src / "甲.txt"
            a.write_text("关闭时正在处理", encoding="utf-8")
            b = src / "乙.txt"
            b.write_text("还没轮到", encoding="utf-8")
            entered = threading.Event()

            def blocked_extract(path, *args, **kw):
                cancel = kw.get("cancel")
                entered.set()
                deadline = time.time() + 10
                while time.time() < deadline:
                    if cancel and cancel():
                        return {"ok": False, "text": "", "error": "已取消", "cancelled": True, "total_chars": 0}
                    time.sleep(0.02)
                return {"ok": False, "text": "", "error": "超时", "cancelled": False, "total_chars": 0}

            with mock.patch.object(gui, "_state_path", return_value=Path(tmp) / "gui_state.json"), \
                    mock.patch.object(attach_batch, "extract_document_text", side_effect=blocked_extract):
                app = App(tk, initial_dir=tmp)
                try:
                    app.messagebox = mock.Mock()
                    app.task_var.set("t-close-att")
                    app._on_files_dropped([str(a), str(b)])
                    self.assertTrue(entered.wait(5))
                    batch = app._attach_batch
                    self.assertIsNotNone(batch)
                    t0 = time.time()
                    app._on_close()
                    self.assertLess(time.time() - t0, 8.0, "关窗不应被后台附件线程卡住")
                    self.assertTrue(batch.is_cancelled())
                    deadline = time.time() + 3
                    while batch.alive() and time.time() < deadline:
                        time.sleep(0.02)
                    self.assertFalse(batch.alive(), "关窗后后台附件线程应尽快停下")
                    self.assertIsNone(app._attach_batch)
                    self.assertFalse(app.messagebox.askyesno.called, "没有运行中的工具任务时关窗无需确认")
                    with self.assertRaises(Exception):
                        app.root.winfo_exists()
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

    def test_gui_state_merge_lock_and_legacy_outdir_migration(self):
        import json
        import threading
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui, taskmeta
        from handoff.events import Store
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            state_file = Path(tmp) / "appdata" / "gui_state.json"
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps({
                "theme": "light",
                "last_dir": tmp,
                "out_dirs": {"t-old": str(Path(tmp) / "旧成果")},
            }, ensure_ascii=False), encoding="utf-8")

            # 1) 并发写本机偏好：写不同键，加锁合并后不互相覆盖
            with mock.patch.object(gui, "_state_path", return_value=state_file):
                errs = []

                def w_theme():
                    try:
                        for i in range(15):
                            gui._save_state(theme="dark" if i % 2 else "light")
                    except Exception as ex:
                        errs.append(repr(ex))

                def w_last():
                    try:
                        for i in range(15):
                            gui._save_state(last_dir=str(Path(tmp) / f"d{i}"))
                    except Exception as ex:
                        errs.append(repr(ex))

                ts = [threading.Thread(target=w_theme), threading.Thread(target=w_last)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(15)
                self.assertEqual(errs, [])
                data = json.loads(state_file.read_text(encoding="utf-8"))
                self.assertIn("theme", data)
                self.assertEqual(data["last_dir"], str(Path(tmp) / "d14"), "两个线程写不同键不应互相丢")
                self.assertIn("out_dirs", data)  # 旧数据等启动时迁移

            # 2) 启动迁移：gui_state.out_dirs → 工作目录 .handoff/taskmeta/，gui_state 只留本机偏好
            with mock.patch.object(gui, "_state_path", return_value=state_file):
                app = App(tk, initial_dir=tmp)
                try:
                    store = Store(tmp)
                    self.assertEqual(taskmeta.get_out_dir(store, "t-old"), str(Path(tmp) / "旧成果"))
                    self.assertTrue(taskmeta.meta_path(store, "t-old").is_file())
                    data = json.loads(state_file.read_text(encoding="utf-8"))
                    self.assertNotIn("out_dirs", data, "迁完应从 gui_state 删掉 out_dirs")
                    self.assertEqual(data["theme"], "light")
                    self.assertEqual(app.theme, "light")
                    self.assertEqual(data["last_dir"], str(Path(tmp) / "d14"))
                    app.task_var.set("t-old")
                    self.assertEqual(app._task_outdir("t-old"), str(Path(tmp) / "旧成果"))
                    # 表单里没填产物位置时，取任务元数据里记的自定义位置（其它工具/窗口读写同一份）
                    app.outdir_var.set("")
                    self.assertEqual(app._use_outdir("t-old"), str(Path(tmp) / "旧成果"))
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass

            # 3) 偏好文件损坏不崩，读写都能恢复
            state_file.write_text("{broken", encoding="utf-8")
            with mock.patch.object(gui, "_state_path", return_value=state_file):
                self.assertEqual(gui._load_state(), {})
                gui._save_state(theme="light")
                self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["theme"], "light")

    def test_attachment_cards_hide_text_from_input_and_send_to_tool(self):
        """拖入文档只显示附件卡片：输入框保持干净，发送任务时把附件正文悄悄拼进提示词，发完清卡片。"""
        import json
        import sys
        import time
        from unittest import mock

        try:
            import tkinter as tk

            probe = tk.Tk()
            probe.destroy()
        except Exception as ex:
            self.skipTest(f"无图形环境: {ex}")

        from handoff import gui as gui_mod
        from handoff.gui import App

        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["--dir", tmp, "init"])
            with open(tmp + "/runners.json", "r", encoding="utf-8") as f:
                data = json.load(f)
            data["runners"]["sink"] = {
                "type": "command",
                "argv": [
                    sys.executable, "-c",
                    "import pathlib,sys; pathlib.Path('prompt.txt').write_text(sys.stdin.read(), encoding='utf-8'); print('SINK-DONE')",
                ],
                "prompt_via": "stdin",
                "timeout": 30,
            }
            with open(tmp + "/runners.json", "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)

            with mock.patch.object(gui_mod, "_state_path", return_value=Path(tmp) / "gui_state.json"):
                app = App(tk, initial_dir=tmp)
                try:
                    app.messagebox = mock.Mock()
                    app.actor_var.set("me")
                    app.task_var.set("t-card")
                    doc = Path(tmp) / "数据.txt"
                    doc.write_text("表格正文ABC\n第二行", encoding="utf-8")
                    app._on_files_dropped([str(doc)])
                    self._pump_attach(app)
                    self.assertEqual(app.desc_var.get(), "")
                    self.assertEqual([p["name"] for p in app._pending_attach], ["数据.txt"])

                    app.desc_var.set("请根据附件求平均值")
                    app.runner_var.set("sink")
                    with mock.patch.object(gui_mod, "resolve_controller", return_value=""):
                        app.on_run_tool()
                    # 卡片已随任务发出并清空；输入框里只剩用户自己写的字
                    self.assertEqual(app._pending_attach, [])
                    self.assertEqual(str(app.pending_bar.winfo_manager()), "")
                    self.assertEqual(app.desc_var.get(), "请根据附件求平均值")
                    self.assertNotIn("表格正文ABC", app.desc_var.get(), "正文不应出现在输入框")
                    deadline = time.time() + 15
                    while time.time() < deadline:
                        jobs = list(app._running.values())
                        if jobs and all(j.get("slot") is not None for j in jobs):
                            break
                        app.root.update()
                        time.sleep(0.03)
                    self.assertTrue(app._running, "任务应已进入后台执行")
                    app._tick()
                    inp = Path(tmp) / "prompt.txt"
                    self.assertTrue(inp.is_file(), "工具应被执行")
                    sent = inp.read_text(encoding="utf-8")
                    self.assertIn("请根据附件求平均值", sent)
                    self.assertIn("【附件：数据.txt】", sent)
                    self.assertIn("表格正文ABC", sent)
                    self.assertIn("原件路径：", sent)
                    self.assertEqual(app.desc_var.get(), "", "执行成功后输入框清空")
                    self.assertEqual(app.state["tasks"]["t-card"]["status"], "done")

                    # 运行中追加（带附件卡片）：队列项带隐藏正文、展示文字只有用户写的那句，卡片清空
                    app._running["t-card"] = {"runner": "sink", "dir": tmp, "queue": []}
                    extra = Path(tmp) / "追加.txt"
                    extra.write_text("追加正文XYZ", encoding="utf-8")
                    app.task_var.set("t-card")
                    app._on_files_dropped([str(extra)])
                    self._pump_attach(app)
                    app.desc_var.set("再看这份")
                    with mock.patch.object(gui_mod, "resolve_controller", return_value=""):
                        app.on_run_tool()
                    q = app._running["t-card"]["queue"]
                    self.assertEqual(len(q), 1)
                    self.assertEqual(q[0]["display"], "再看这份")
                    self.assertEqual(q[0]["desc"], "再看这份", "附件不再拼进说明文字，改走结构化 files")
                    self.assertEqual(len(q[0]["files"]), 1)
                    f0 = q[0]["files"][0]
                    self.assertEqual(f0["name"], "追加.txt")
                    self.assertTrue(Path(f0["path"]).is_file(), "files 里应是已存原件的绝对路径")
                    self.assertIn("追加正文XYZ", f0.get("text") or "")
                    self.assertEqual(app.desc_var.get(), "")
                    self.assertEqual(app._pending_attach, [])
                    self.assertIn("再看这份（+1 个附件）", app.log.get("1.0", "end"))
                    app._running.pop("t-card", None)
                finally:
                    try:
                        app.root.destroy()
                    except Exception:
                        pass


if __name__ == "__main__":
    unittest.main()
