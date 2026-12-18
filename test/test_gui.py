import json
import os
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QMessageBox
from gui import Window


class StartupTests(unittest.TestCase):
    def test_application_is_not_initialized_before_authorization(self):
        import gui
        with patch("gui.require_admin", side_effect=SystemExit("未获得管理员权限")), patch("gui.QApplication") as app, \
                patch("gui.Window") as window, patch("gui.logging.basicConfig"), self.assertLogs("cw.gui") as logs:
            with self.assertRaises(SystemExit):
                gui.main()
            app.assert_not_called()
            window.assert_not_called()
            self.assertIn("桌面启动授权失败：未获得管理员权限", logs.output[0])

    def test_hidden_startup_logs_window_failure(self):
        import gui
        with patch("gui.require_admin"), patch("gui.QApplication"), patch("gui.logging.basicConfig"), \
                patch("gui.Window", side_effect=RuntimeError("窗口初始化异常")), self.assertLogs("cw.gui") as logs:
            with self.assertRaises(RuntimeError):
                gui.main()
        self.assertIn("桌面界面启动失败", logs.output[0])
        self.assertIn("RuntimeError: 窗口初始化异常", logs.output[0])

    def test_hidden_launch_shows_only_the_main_window(self):
        import gui
        with patch("gui.require_admin"), patch("gui.QApplication"), patch("gui.logging.basicConfig"), \
                patch("gui.Window") as window, patch("gui.ctypes.windll") as dll:
            window.return_value.winId.return_value = 123
            gui.main()
        window.return_value.show.assert_called_once()
        handle, mode = dll.user32.ShowWindow.call_args.args
        self.assertEqual((handle.value, mode), (123, 5))

    def test_launch_failure_stops_startup(self):
        import gui
        with patch("gui.ctypes.WinDLL") as library, patch("gui.sys.argv", ["gui.py"]):
            shell = library.return_value
            shell.IsUserAnAdmin.return_value = False
            shell.ShellExecuteW.return_value = 2
            with self.assertRaisesRegex(SystemExit, "请求管理员权限失败"):
                gui.require_admin()

    def test_normal_start_requests_uac_once_and_exits_parent(self):
        import gui
        import subprocess
        from pathlib import Path
        with patch("gui.ctypes.WinDLL") as library, patch("gui.sys.argv", ["gui.py", "含 空格"]), \
                patch("gui.sys.executable", "C:/测试 目录/python.exe"):
            shell = library.return_value
            shell.IsUserAnAdmin.return_value = False
            shell.ShellExecuteW.return_value = 42
            with self.assertRaises(SystemExit) as stopped:
                gui.require_admin()
            self.assertEqual(stopped.exception.code, 0)
            args = subprocess.list2cmdline([str(Path(gui.__file__).resolve()), "--uac-relaunch", "含 空格"])
            shell.ShellExecuteW.assert_called_once_with(None, "runas", str(Path(gui.sys.executable).with_name("pythonw.exe")),
                                                       args, str(gui.ROOT), 0)

    def test_admin_starts_without_prompt_and_marker_is_removed(self):
        import gui
        for argv in (["gui.py", "arg"], ["gui.py", "--uac-relaunch", "arg"]):
            with patch("gui.ctypes.WinDLL") as library, patch("gui.sys.argv", argv):
                shell = library.return_value
                shell.IsUserAnAdmin.return_value = True
                gui.require_admin()
                self.assertEqual(gui.sys.argv, ["gui.py", "arg"])
                shell.ShellExecuteW.assert_not_called()

    def test_cancel_and_failed_elevation_never_reprompt(self):
        import gui
        with patch("gui.ctypes.WinDLL") as library, patch("gui.sys.argv", ["gui.py"]):
            shell = library.return_value
            shell.IsUserAnAdmin.return_value = False
            shell.ShellExecuteW.return_value = 5
            with self.assertRaisesRegex(SystemExit, "取消或被拒绝"):
                gui.require_admin()
            gui.sys.argv.append("--uac-relaunch")
            with self.assertRaisesRegex(SystemExit, "未获得管理员权限"):
                gui.require_admin()
            shell.ShellExecuteW.assert_called_once()


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.cli_patch = patch.object(Window, "run_cli")
        self.cli = self.cli_patch.start()
        from pathlib import Path
        from tempfile import TemporaryDirectory
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.window = Window(workspace_root=self.root)

    def tearDown(self):
        if self.window.opening_editor is not None:
            self.window.opening_editor.dirty = False
        self.window.close()
        self.window.library.timer.stop()
        patch.stopall()

    def load_legacy_affix_plan(self):
        self.window.opening_editor.load_plan({"version": 1, "name": "新开局方案", "nodes": {
            "start": {"kind": "start", "next": "affix"},
            "affix": {"kind": "affix", "branches": [], "otherwise": None},
        }}, None)

    def test_startup_is_blank_until_example_is_requested(self):
        editor = self.window.opening_editor
        self.assertEqual(set(editor.nodes), {"start"})
        self.assertEqual(set(editor.cards), set(editor.nodes))
        self.assertFalse(editor.edges)
        self.assertEqual(editor.name.text(), "新开局方案")
        self.assertIsNone(editor.path)
        self.assertFalse(editor.undo_states)
        self.assertFalse(editor.redo_states)
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertFalse(editor.dirty)
        files = next(a.menu() for a in self.window.menuBar().actions() if a.text().startswith("文件"))
        action = next(a for a in files.actions() if a.text() == "跨阶段判断示例")
        action.trigger()
        nodes = editor.nodes
        self.assertEqual(nodes["branch"]["inputs"], ["gate"])
        self.assertEqual(nodes["gate"]["kind"], "and")
        self.assertEqual([(nodes[k]["target"], nodes[k].get("stage")) for k in nodes["gate"]["inputs"]],
                         [("后台熄火", None), ("roller_skates", "1-2"), ("白露", "1-3")])
        self.assertEqual(len(editor.edges), 5)
        cards = [editor.cards[k].sceneBoundingRect() for k in nodes["gate"]["inputs"]]
        self.assertTrue(all(a.bottom() < b.top() for a, b in zip(cards, cards[1:])))
        for source in nodes["gate"]["inputs"]:
            self.assertIn((source, ("value", "gate")), editor.edges)
            self.assertLess(editor.cards[source].sceneBoundingRect().right(), editor.cards["gate"].sceneBoundingRect().left())
        self.assertLess(editor.cards["gate"].sceneBoundingRect().right(), editor.cards["branch"].sceneBoundingRect().left())
        self.assertFalse(editor.dirty)

    def test_arranging_chained_gates_keeps_center_line(self):
        editor = self.window.opening_editor
        editor.example()
        editor.nodes["invert"] = {"kind": "not", "inputs": ["gate"]}
        editor.nodes["branch"]["inputs"] = ["invert"]
        editor.place_cards(all_cards=True)
        editor.rebuild()
        centers = [editor.cards[k].sceneBoundingRect().center() for k in ("skates", "gate", "invert")]
        self.assertEqual(len({p.y() for p in centers}), 1)
        self.assertTrue(all(a.x() < b.x() for a, b in zip(centers, centers[1:])))

    def test_new_plan_starts_alone_and_keeps_logic_controls(self):
        from PySide6.QtWidgets import QPushButton
        editor = self.window.opening_editor
        editor.new()
        self.assertIsNone(editor.nodes["start"]["next"])
        buttons = {b.text(): b for b in editor.findChildren(QPushButton)}
        with patch("opening_editor.settings", return_value=None):
            buttons["条件"].click()
        self.assertFalse(editor.dirty)
        self.assertEqual(set(editor.nodes), {"start"})
        with patch("opening_editor.settings", return_value=dict(field="affix", target="后台熄火")):
            buttons["条件"].click()
        menu = buttons["逻辑门"].menu()
        from flow import logic
        self.assertCountEqual([a.text() for a in menu.actions()], [logic.LABELS[k] for k in logic.INPUTS])
        next(a for a in menu.actions() if a.text() == logic.LABELS["xor"]).trigger()
        self.assertCountEqual([n["kind"] for n in editor.nodes.values()], ["start", "condition", "xor"])
        editor.undo()
        self.assertCountEqual([n["kind"] for n in editor.nodes.values()], ["start", "condition"])

    def test_compact_toolbar_keeps_brand_in_title_bar(self):
        from PySide6.QtWidgets import QLabel
        self.assertIsNone(self.window.findChild(QLabel, "logo"))
        self.assertIsNone(self.window.findChild(QLabel, "brand"))
        self.assertIn("CurrencyWarsKit", self.window.windowTitle())
        self.assertFalse(self.window.windowIcon().isNull())
        self.assertFalse(self.window.settings.icon().isNull())
        self.assertEqual(self.window.settings.accessibleName(), "自动连接游戏")

    def test_toolbar_run_stop_and_service_menu(self):
        window = self.window
        window.show_opening_editor()
        self.app.processEvents()
        self.assertTrue(window.opening_start.isVisible())
        self.assertFalse(window.stop_button.isVisible())
        for request in ("status", "connect-game", "stop"):
            window.processes[request] = object()
            window.update_controls()
            self.cli.reset_mock()
            window.opening_start.click()
            window.stop_action.trigger()
            self.cli.assert_not_called()
            self.assertFalse(window.opening_start.isEnabled())
            del window.processes[request]
            window.release_controls(request)
        window.stop_action.trigger()
        self.cli.assert_called_with("stop", ["stop"])
        action = "opening-run"
        window.processes[action] = object()
        window.update_controls()
        self.assertTrue(window.stop_button.isVisible())
        self.assertFalse(window.opening_start.isVisible())
        self.cli.reset_mock()
        window.stop_button.click()
        self.cli.assert_called_once_with("stop", ["stop"])
        window.processes["stop"] = object()
        window.update_controls()
        self.assertFalse(window.stop_action.isEnabled())
        self.assertFalse(window.stop_button.isEnabled())
        del window.processes[action]
        window.release_controls(action)
        self.assertFalse(window.opening_start.isEnabled())
        del window.processes["stop"]
        window.release_controls("stop")
        self.assertTrue(window.opening_start.isEnabled())
        self.assertTrue(window.opening_start.isVisible())

    def test_toolbar_rename_zoom_and_delete(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.app.processEvents()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        QTest.mouseDClick(editor.name, Qt.MouseButton.LeftButton)
        self.assertEqual(editor.name.selectedText(), "新开局方案")
        QTest.keyClick(editor.name, Qt.Key.Key_Delete)
        self.assertIn("affix", editor.nodes)
        self.assertEqual(editor.name.text(), "")
        self.assertIn("名称", editor.status.text())
        QTest.keyClicks(editor.name, "demo")
        QTest.keyClick(editor.name, Qt.Key.Key_Return)
        self.assertEqual(editor.plan["name"], "demo")
        editor.canvas.zoom(0.7)
        self.assertEqual(editor.zoom_label.text(), f"{editor.canvas.transform().m11():.0%}")
        editor.zoom_label.click()
        self.assertAlmostEqual(editor.canvas.transform().m11(), 1)
        editor.canvas.setFocus()
        editor.scene.clearSelection()
        editor.cards["start"].setSelected(True)
        QTest.keyClick(editor.canvas, Qt.Key.Key_Delete)
        self.assertIn("start", editor.nodes)
        editor.scene.clearSelection()
        editor.cards["affix"].setSelected(True)
        QTest.keyClick(editor.canvas, Qt.Key.Key_Delete)
        self.assertNotIn("affix", editor.nodes)
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "affix")

    def test_start_opening_uses_current_plan_snapshot(self):
        from pathlib import Path
        plan = {"version": 1, "name": "当前方案", "nodes": {
            "start": {"kind": "start", "next": "keep"}, "keep": {"kind": "keep"}}}
        self.window.opening_editor.load_plan(plan, None)
        self.window.start_opening()
        action, args = self.cli.call_args.args
        self.assertEqual((action, args[0]), ("opening-run", "opening-run"))
        path = Path(args[1])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), plan)
        self.window.opening_editor.plan["name"] = "修改后"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["name"], "当前方案")
        self.window.release_controls("opening-run")
        self.assertFalse(path.exists())

    def stats_setup(self):
        from flow.opening_stats import empty, record
        from plan_library import write_json
        editor = self.window.opening_editor
        path = self.root / "demo.json"
        plan = {"version": 1, "name": "测试", "nodes": {
            "start": {"kind": "start", "next": "keep"}, "keep": {"kind": "keep"}}}
        write_json(path, plan)
        editor.open(path)
        self.window.run_paths = [path]
        batch = empty(plan)
        batch.update(attempts=1, kept=1, elapsed_ms=1250)
        record(batch, "start", 1250, ["next"])
        return editor, path, batch

    def test_saved_statistics_reject_invalid_counts_and_ignore_changed_plan(self):
        from flow.opening_stats import empty, saved
        plan = {"nodes": {"start": {"kind": "start"}}}
        stats = empty(plan)
        for change in ({"attempts": True}, {"last": {}},
                       {"nodes": {"start": {"visits": 0, "elapsed_ms": 0, "exits": {}}}}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "刷取统计格式错误"):
                saved(dict(plan, statistics={**stats, **change}))
        self.assertIsNone(saved(dict(plan, statistics=dict(stats, signature="old"))))

    def test_stats_poll_merge_rotation_and_save(self):
        from unittest.mock import Mock
        from PySide6.QtNetwork import QNetworkReply
        from flow.opening_rules import read_json
        editor, path, batch = self.stats_setup()
        self.window.run_paths = [path, path]
        reply = Mock()
        reply.error.return_value = QNetworkReply.NetworkError.NoError
        reply.readAll.return_value = json.dumps({"opening_progress": [batch, batch]}).encode()
        self.window.progress_timer.start()
        self.window.progress_reply = reply
        self.window.read_progress()
        self.window.progress_timer.stop()
        self.assertIn("2 次 · 1.25s", editor.cards["start"].badge.text())
        self.assertNotIn("statistics", read_json(path))
        self.window.update_statistics([batch, batch], "已保留")
        self.assertFalse(editor.dirty)
        editor.open(path)
        self.assertEqual(editor.statistics["attempts"], 2)
        editor.name.setText("新名字")
        editor.nodes["start"]["position"] = [33, 44]
        self.assertTrue(editor.save())
        self.assertEqual(read_json(path)["statistics"]["attempts"], 2)
        editor.nodes["keep"]["kind"] = "restart"
        editor.changed()
        self.assertEqual(editor.cards["start"].badge.text(), "")
        self.assertTrue(editor.save())
        self.assertNotIn("statistics", read_json(path))

    def test_live_http_poll_does_not_count_snapshot_twice(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from PySide6.QtCore import QEventLoop, QTimer
        editor, path, batch = self.stats_setup()
        batch.update(kept=0, restarts=1)
        calls = []

        class Status(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append(self.path)
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"opening_progress": [batch]}).encode())

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Status) as server:
            worker = Thread(target=server.serve_forever, args=(0.05,))
            worker.start()
            self.window.service_port = server.server_port
            self.window.progress_timer.start(10000)
            try:
                for _ in range(2):
                    loop = QEventLoop()
                    self.window.poll_progress()
                    self.window.progress_reply.finished.connect(loop.quit)
                    QTimer.singleShot(3000, loop, loop.quit)
                    loop.exec()
                    self.assertEqual(editor.live_stats["attempts"], 1)
            finally:
                self.window.progress_timer.stop()
                server.shutdown()
                worker.join()
        self.assertEqual(calls, ["/status", "/status"])
        self.window.update_statistics([batch], "已停止")
        self.assertEqual(editor.statistics["attempts"], 1)

    def test_stats_draft_saved_and_write_error_reported(self):
        from flow.opening_rules import read_json
        editor, path, batch = self.stats_setup()
        original = path.read_bytes()
        with patch("gui.write_json", side_effect=OSError("只读")), self.assertLogs("cw.gui", "ERROR") as logs:
            message = self.window.update_statistics([batch], "已保留")
        self.assertIn("统计未保存", message)
        self.assertIn("只读", logs.output[0])
        self.assertEqual(original, path.read_bytes())
        editor.load_plan(editor.plan, None)
        self.window.start_opening()
        self.window.update_statistics([batch], "已保留")
        self.window.release_controls("opening-run")
        self.assertTrue(editor.dirty)
        self.assertTrue(editor.save())
        self.assertEqual(read_json(editor.path)["statistics"]["kept"], 1)

    def test_notify_success_error_stop_and_mute(self):
        from unittest.mock import Mock
        editor, path, batch = self.stats_setup()
        with patch("gui.QSystemTrayIcon.isSystemTrayAvailable", return_value=True), patch(
                "gui.QSystemTrayIcon.supportsMessages", return_value=True), patch.object(
                self.window.tray, "show"), patch.object(self.window.tray, "showMessage") as toast, patch(
                "gui.winsound.MessageBeep") as beep, patch("gui.QMessageBox.information"), patch(
                "gui.QMessageBox.warning"), self.assertLogs("cw.gui", "WARNING"):
            for data in (dict(result="success", statistics=[batch]), dict(result="uncertain", message="未读全"),
                         dict(result="failed", reason="stopping")):
                process = Mock()
                process.readAllStandardOutput.return_value = json.dumps(data).encode()
                process.readAllStandardError.return_value = b""
                self.window.processes["opening-run"] = process
                self.window.finished("opening-run", 0)
            self.window.preferences.setValue("desktop", False)
            self.window.preferences.setValue("sound", False)
            self.window.notify("刷取完成", "静音")
            self.assertEqual([call.args[0] for call in toast.call_args_list], ["刷取完成", "刷取未完成"])
            self.assertEqual(beep.call_count, 2)

    def test_stats_branch_counts_and_unknown_values(self):
        from test_logic import plan
        from flow.opening_stats import empty, record
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        stats = empty(editor.plan)
        record(stats, "check", 2400, ["unknown"])
        record(stats, "gate", 0, ["unknown"])
        editor.statistics = stats
        editor.show_counts()
        self.assertIn("1 次", editor.cards["check"].rows["unknown"][0].text())
        self.assertIn("100.0%", editor.cards["check"].toolTip())
        self.assertIn("？1", editor.cards["gate"].badge.text())

    def test_notification_failure_logs_reason(self):
        with patch("gui.QSystemTrayIcon.isSystemTrayAvailable", return_value=False), patch(
                "gui.winsound.MessageBeep", side_effect=RuntimeError("音频不可用")), self.assertLogs(
                "cw.gui", "WARNING") as logs:
            self.window.notify("刷取完成", "测试")
        self.assertIn("系统托盘", logs.output[0])
        self.assertIn("音频不可用", logs.output[1])

    def test_start_opening_rejects_unconnected_plan(self):
        with patch("gui.QMessageBox.warning") as warning:
            self.window.start_opening()
        warning.assert_called_once()
        self.assertNotEqual(self.cli.call_args.args[0], "opening-run")

    def test_connect_button_finds_game_without_window_picker(self):
        self.window.settings.click()
        self.cli.assert_called_with("connect-game", ["connect-game"])

    def test_connect_without_running_plan(self):
        from unittest.mock import Mock
        for reply in ({"result": "failed", "message": "未找到游戏"}, {"result": "success", "connected": True}):
            process = Mock()
            process.readAllStandardOutput.return_value = json.dumps(reply).encode()
            process.readAllStandardError.return_value = b""
            self.window.processes["connect-game"] = process
            with patch.object(self.window, "launch_cli") as launch, patch("gui.QMessageBox.warning") as warning:
                self.window.finished("connect-game", 0)
                launch.assert_not_called()
                self.assertEqual(warning.called, reply["result"] == "failed")
            self.assertTrue(self.window.settings.isEnabled())
        self.assertEqual(self.window.status.text(), "服务已连接")

    def test_automatic_connection_resumes_requested_action_only_on_success(self):
        from unittest.mock import Mock
        self.cli_patch.stop()
        for action in ("opening-run", "opening-judge", "opening-partner", "opening-affix", "environment-priority"):
            with patch.object(self.window, "launch_cli") as launch:
                self.window.run_cli(action, ["example"])
                launch.assert_called_once_with("connect-game", ["connect-game"])
                process = Mock()
                process.readAllStandardOutput.return_value = b'{"result":"success","connected":true}'
                process.readAllStandardError.return_value = b""
                self.window.processes["connect-game"] = process
                self.window.finished("connect-game", 0)
                launch.assert_called_with(action, ["example"])
                self.assertIsNone(self.window.pending_game_action)

    def test_failed_auto_connect_clears_snapshot_and_allows_retry(self):
        from unittest.mock import Mock
        from test_opening_rules import plan
        self.cli_patch.stop()
        self.window.opening_editor.load_plan(plan(), None)
        for reply in ({"result": "failed", "message": "未找到游戏"}, {"result": "success", "connected": False}, []):
            with patch.object(self.window, "launch_cli") as launch, patch("gui.QMessageBox.warning") as warning:
                self.window.start_opening()
                snapshot = self.window.opening_plan_path
                self.assertTrue(snapshot.exists())
                process = Mock()
                process.readAllStandardOutput.return_value = json.dumps(reply).encode()
                process.readAllStandardError.return_value = b""
                self.window.processes["connect-game"] = process
                with self.assertLogs("cw.gui", level="WARNING"):
                    self.window.finished("connect-game", 1)
                warning.assert_called_once()
                launch.assert_called_once_with("connect-game", ["connect-game"])
                self.assertFalse(snapshot.exists())
                self.assertIsNone(self.window.pending_game_action)
                self.assertTrue(self.window.opening_start.isEnabled())

    def test_service_status_fits_corner_after_updates(self):
        self.window.resize(760, 460)
        self.window.show()
        status = self.window.status
        for text in ("刷取中", "服务已停止", "服务状态查询中"):
            status.setText(text)
            self.app.processEvents()
            self.assertGreaterEqual(status.contentsRect().width(), status.fontMetrics().horizontalAdvance(text))
            self.assertLess(status.geometry().right(), self.window.settings.x())

    def test_invalid_response_logs_operation_and_error(self):
        from unittest.mock import Mock
        process = Mock()
        process.readAllStandardOutput.return_value = b"bad"
        process.readAllStandardError.return_value = b"broken"
        self.window.processes["opening-run"] = process
        with patch("gui.QMessageBox.warning"), self.assertLogs("cw.gui", level="ERROR") as logs:
            self.window.finished("opening-run", 1)
        self.assertIn("opening-run", logs.output[0])
        self.assertIn("broken", logs.output[0])

    def test_controls_wait_for_both_stop_and_opening_run(self):
        from unittest.mock import Mock
        stop = Mock()
        stop.readAllStandardOutput.return_value = b'{"result":"success","status":"stopped"}'
        stop.readAllStandardError.return_value = b""
        self.window.processes.update({"opening-run": Mock(), "stop": stop})
        self.window.finished("stop", 0)
        self.assertFalse(self.window.opening_start.isEnabled())
        self.assertFalse(self.window.settings.isEnabled())
        self.assertTrue(self.window.stop_button.isEnabled())

    def test_right_clicking_node_choice_previews_without_changing_selection(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
        from PySide6.QtGui import QContextMenuEvent, QMouseEvent
        from PySide6.QtWidgets import QDialog, QLabel
        from affix_menu import AffixList

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        descriptions = []
        selected_rows = []

        def read_popup():
            menu = self.app.activePopupWidget()
            try:
                descriptions.append(menu.findChild(QLabel, "affixDescription").text())
            finally:
                menu.close()

        def inspect():
            dialog = editor.findChild(QDialog)
            try:
                choices = dialog.findChild(AffixList)
                choices.setCurrentRow(0)
                pos = choices.visualItemRect(choices.item(1)).center()
                viewport = choices.viewport()
                screen = viewport.mapToGlobal(pos)
                right = Qt.MouseButton.RightButton
                press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(pos), QPointF(screen),
                                    right, right, Qt.KeyboardModifier.NoModifier)
                self.app.sendEvent(viewport, press)
                QTimer.singleShot(0, read_popup)
                self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, screen))
                selected_rows.append(choices.currentRow())
            finally:
                dialog.reject()

        QTimer.singleShot(0, inspect)
        editor.add_branch()
        self.assertEqual(selected_rows, [0])
        self.assertIn("精英敌人", descriptions[0])
        self.assertIn("30%", descriptions[0])
        self.assertEqual(editor.nodes["affix"]["branches"], [])

    def test_opening_editor_round_trip_and_path(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from flow.opening_rules import read_json
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        from PySide6.QtCore import QModelIndex
        self.assertTrue(editor.conditions.model().moveRow(QModelIndex(), 0, QModelIndex(), 2))
        self.app.processEvents()
        self.assertEqual(editor.nodes["boss"]["branches"][1]["next"], "keep")
        result = editor.preview({"observed": ["能量逃逸", "后台熄火"], "complete": True})
        self.assertEqual(result["decision"], "restart")
        editor.connect_port("boss", 0, "boss")
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "restart")
        self.assertIn("循环", editor.status.text())
        with self.assertLogs("cw.gui", level="WARNING") as logs:
            editor.preview({"observed": ["后台熄火"], "complete": False})
        self.assertEqual(editor.pending, "boss")
        self.assertIn("能量逃逸", logs.output[0])
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "方案.json"
            self.assertTrue(editor.save())
            self.assertFalse(editor.dirty)
            self.assertEqual(read_json(editor.path), editor.plan)
            editor.rename("同一文件的新名称")
            with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Save):
                editor.open(editor.path)
            self.assertEqual(editor.plan["name"], "同一文件的新名称")
            editor.rename("仅在内存中")
            with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
                editor.open(editor.path)
            self.assertEqual(editor.plan["name"], "同一文件的新名称")

    def test_stage_nodes_from_next_menu_and_insert_on_edge(self):
        from PySide6.QtCore import QPoint, QPointF
        from opening_editor import NextMenu, muted_next_kinds
        from test_opening_rules import plan
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)

        def choose(menu, position):
            return next(a for a in menu.actions() if a.text() == "新建 打到 1-3")

        with patch.object(NextMenu, "exec", choose):
            editor.port_menu("boss", 0, QPoint())
        three = editor.nodes["boss"]["branches"][0]["next"]
        self.assertEqual(set(editor.cards[three].ports), {"next"})
        editor.connect_port(three, "next", "keep")
        editor.insert_node("boss", 0, "advance_1_2", QPointF(100, 300))
        two = editor.nodes["boss"]["branches"][0]["next"]
        self.assertEqual(editor.nodes[two]["next"], three)
        self.assertIn("advance_1_2", muted_next_kinds("advance_1_3", "next"))
        editor.preview({"observed": ["后台熄火"], "complete": True})
        self.assertEqual([step["node"] for step in editor.trace], ["start", "boss", two, three, "keep"])
        editor.undo()
        self.assertNotIn(two, editor.nodes)

    def test_new_opening_nodes_can_be_created_and_round_trip(self):
        from opening_editor import Editor, JUDGMENTS_MENU
        from PySide6.QtCore import QPointF
        editor = Editor()
        self.assertIn(editor.preview_action, editor.menuBar().actions()[0].menu().actions())
        for kind in JUDGMENTS_MENU:
            key = editor.create_node(kind, QPointF(10, 10))
            self.assertEqual(editor.nodes[key]["kind"], kind)
            self.assertEqual(editor.nodes[key]["branches"], [])
        editor.rebuild()
        self.assertEqual(len(editor.cards), len(editor.nodes))
        editor.close()

    def test_right_click_opens_details_without_shrinking_canvas(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QGraphicsSimpleTextItem
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        card = editor.cards["boss"]
        card.setSelected(True)
        self.app.processEvents()
        self.assertFalse(editor.inspector.isVisible())
        size = editor.canvas.size()
        self.assertGreater(size.width(), self.window.width() - 50)
        viewport = editor.canvas.viewport()
        point = editor.canvas.mapFromScene(card.sceneBoundingRect().center())
        self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point)))
        self.app.processEvents()
        self.assertEqual(editor.canvas.size(), size)
        description = editor.node_description
        self.assertEqual(description.text(), "检查首领信息页显示的开局词条")
        self.assertIs(description.parentWidget(), editor.condition_pages.parentWidget())
        self.assertTrue(description.isVisible())
        self.assertTrue(editor.conditions.isVisible())
        self.assertNotIn(description.text(), [item.text() for item in card.childItems()
                                               if isinstance(item, QGraphicsSimpleTextItem)])

        QTest.keyClick(viewport, Qt.Key.Key_Escape)
        self.assertFalse(editor.inspector.isVisible())
        editor.open_inspector("keep")
        self.assertEqual(description.text(), "保留本局，停止刷取")
        self.assertTrue(description.isVisible())
        self.assertFalse(editor.condition_pages.isVisible())
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
        self.assertFalse(editor.inspector.isVisible())
        editor.scene.clearSelection()
        editor.edges["start", "next"][1].setSelected(True)
        self.assertFalse(description.isVisible())

    def test_inspector_keyboard_menu_and_close_button(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QToolButton
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        viewport = editor.canvas.viewport()
        self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(),
                                                      viewport.mapToGlobal(QPoint())))
        self.assertTrue(editor.inspector.isVisible())
        editor.inspector.findChild(QToolButton, "closeInspector").click()
        self.assertFalse(editor.inspector.isVisible())

    def test_compact_window_places_details_opposite_node_and_closes_after_delete(self):
        from test_opening_rules import plan
        self.window.resize(760, 460)
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        self.app.processEvents()
        editor.arrange()
        self.app.processEvents()
        size = editor.canvas.size()
        editor.open_inspector("keep")
        self.app.processEvents()
        self.assertGreater(editor.inspector.x(), size.width() / 2)
        editor.open_inspector("restart")
        self.app.processEvents()
        self.assertLess(editor.inspector.x(), size.width() / 2)
        self.assertEqual(editor.canvas.size(), size)
        editor.delete_button.click()
        self.assertNotIn("restart", editor.nodes)
        self.assertFalse(editor.inspector.isVisible())

    def test_old_supply_plan_round_trips_and_cannot_start(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from test_opening_rules import plan

        editor = self.window.opening_editor
        stored = plan()
        stored["nodes"]["boss"]["kind"] = "character_candidate"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "旧方案.json"
            path.write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")
            editor.open(path)
            self.assertEqual(editor.nodes["boss"]["kind"], "character_candidate")
            self.assertIn("草稿暂不能运行", self.preview_text())
            self.assertTrue(editor.save())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), editor.plan)
            self.assertEqual(editor.nodes["boss"]["branches"], stored["nodes"]["boss"]["branches"])
            self.cli.reset_mock()
            with patch("gui.QMessageBox.warning") as warning, self.assertLogs("cw.gui", level="ERROR") as logs:
                self.window.start_opening()
            self.assertIn("刷开局截至 1-3 备战，请移除节点 boss", warning.call_args.args[2])
            self.assertIn("方案无法启动", logs.output[0])
            self.cli.assert_not_called()

    def test_character_node_passes_kind_and_conditions(self):
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "角色", "nodes": {
            "start": {"kind": "start", "next": "node"},
            "node": {"kind": "character_owned", "branches": [
                {"mode": "present", "target": "角色", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["node"].setSelected(True)
        with patch.object(self.window, "run_cli") as run:
            editor.run_judge()
        action, args = run.call_args.args
        self.assertEqual(action, "opening-judge")
        self.assertEqual(args[2], "character_owned")
        self.assertEqual(json.loads(args[3][len("--branch="):])["target"], "角色")

    def test_owned_conditions_search_and_save_recognition_values(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QDialogButtonBox, QLineEdit, QListWidget
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        for kind, query, label, target in (
            ("character_owned", "银狼", "银狼LV.999", "银狼LV.999"),
            ("equipment_owned", "生命之花", "生命之花", "flower_of_life"),
            ("equipment_owned", "flower_of_life", "生命之花", "flower_of_life"),
        ):
            with self.subTest(kind=kind):
                data = plan()
                data["nodes"]["boss"].update(kind=kind, branches=[])
                editor.load_plan(data, None)
                editor.cards["boss"].setSelected(True)
                shown = []

                def choose():
                    dialog = self.app.activeModalWidget()
                    try:
                        search = dialog.findChild(QLineEdit, "ownedSearch")
                        search.setText(query)
                        entries = dialog.findChild(QListWidget, "ownedChoices")
                        matches = [entries.item(i) for i in range(entries.count()) if not entries.item(i).isHidden()]
                        shown.extend((item.text(), item.data(Qt.ItemDataRole.UserRole), item.icon().isNull())
                                     for item in matches)
                        chosen = next(item for item in matches if item.text() == label)
                        entries.setCurrentItem(chosen)
                        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
                        search.setText("no_matching_item")
                        shown.append(ok.isEnabled())
                        search.setText(query)
                        ok.click()
                    finally:
                        if dialog.isVisible():
                            dialog.reject()

                QTimer.singleShot(0, choose)
                editor.add_branch()
                self.assertIn((label, target, kind == "character_owned"), shown)
                self.assertIs(shown.pop(), kind == "equipment_owned")
                self.assertTrue(all(query in name or query in key for name, key, _ in shown))
                self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], target)
                self.assertIn(label, editor.conditions.item(0).text())

    def test_multi_add_cards_keep_click_order_and_connect_independently(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QLabel, QLineEdit, QListWidget
        from test_opening_rules import plan

        editor = self.window.opening_editor
        for kind, widget, first, second in (
            ("equipment_owned", "ownedChoices", "solar_battery", "folding_knife"),
            ("affix", "affixChoices", "后台熄火", "能量逃逸"),
        ):
            with self.subTest(kind=kind):
                data = plan()
                existing = {"mode": "present", "target": "flower_of_life" if kind == "equipment_owned" else "随从强化",
                            "next": "keep"}
                data["nodes"]["boss"].update(kind=kind, branches=[existing.copy()])
                editor.load_plan(data, None)
                editor.cards["boss"].setSelected(True)
                states = []
                hints = []

                def choose():
                    dialog = self.app.activeModalWidget()
                    try:
                        grid = dialog.findChild(QListWidget, widget)
                        search = dialog.findChild(QLineEdit, "ownedSearch")
                        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
                        dialog.findChild(QComboBox).setCurrentIndex(1)
                        cards = {}
                        for i in range(grid.count()):
                            item = grid.item(i)
                            cards[item.data(Qt.ItemDataRole.UserRole) if search else item.text()] = item
                        states.append(ok.isEnabled())
                        for key in (first, first, second, first, second, second):
                            if search:
                                search.setText(key)
                                grid.doItemsLayout()
                            grid.scrollToItem(cards[key])
                            pos = grid.visualItemRect(cards[key]).center()
                            QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=pos)
                            states.append(ok.isEnabled())
                        if search:
                            hints.extend(label.text() for label in dialog.findChildren(QLabel))
                        ok.click()
                    finally:
                        if dialog.isVisible():
                            dialog.reject()

                QTimer.singleShot(0, choose)
                editor.add_branch()
                self.assertEqual(states, [False, True, False, True, True, True, True])
                if kind == "equipment_owned":
                    self.assertTrue(any("筛选隐藏 1 项" in text for text in hints))
                expected = [existing, {"mode": "absent", "target": first, "next": None},
                            {"mode": "absent", "target": second, "next": None}]
                self.assertEqual(editor.nodes["boss"]["branches"], expected)
                self.assertEqual(set(editor.cards["boss"].ports), {0, 1, 2, "otherwise"})
                editor.undo()
                self.assertEqual(editor.nodes["boss"]["branches"], [existing])
                editor.redo()
                self.assertEqual(editor.nodes["boss"]["branches"], expected)
                editor.connect_port("boss", 1, "keep")
                editor.connect_port("boss", 2, "restart")
                self.assertEqual([b["next"] for b in editor.nodes["boss"]["branches"]], ["keep", "keep", "restart"])

    def test_cancel_multi_add_keeps_existing_conditions(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QListWidget
        from test_opening_rules import plan

        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)

        def cancel():
            dialog = self.app.activeModalWidget()
            try:
                grid = dialog.findChild(QListWidget, "affixChoices")
                grid.item(0).setSelected(True)
                grid.item(1).setSelected(True)
            finally:
                dialog.reject()

        QTimer.singleShot(0, cancel)
        editor.add_branch()
        self.assertEqual(editor.nodes["boss"]["branches"], plan()["nodes"]["boss"]["branches"])

    def test_equipment_condition_grid_edits_one_card_and_keeps_branch(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialogButtonBox, QListWidget
        from test_opening_rules import plan

        editor = self.window.opening_editor
        data = plan()
        condition = {"mode": "absent", "target": "flower_of_life", "next": "keep"}
        data["nodes"]["boss"].update(kind="equipment_owned", branches=[condition])
        editor.load_plan(data, None)
        editor.cards["boss"].setSelected(True)
        seen = {}

        def pick_card():
            dialog = self.app.activeModalWidget()
            try:
                grid = dialog.findChild(QListWidget, "ownedChoices")
                seen["mode"] = grid.viewMode()
                seen["current"] = grid.currentItem().data(Qt.ItemDataRole.UserRole)
                seen["visible"] = grid.viewport().rect().intersects(grid.visualItemRect(grid.currentItem()))
                cards = {grid.item(i).data(Qt.ItemDataRole.UserRole): grid.item(i) for i in range(grid.count())}
                seen["labels"] = [item.text() for item in cards.values()]
                seen["icons"] = all(not item.icon().pixmap(64, 64).isNull() for item in cards.values())
                seen["all_visible"] = all(grid.viewport().rect().contains(grid.visualItemRect(item))
                                          for item in cards.values())
                target = cards["folding_knife"]
                grid.scrollToItem(target)
                QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=grid.visualItemRect(target).center())
                seen["selected"] = [item.text() for item in grid.selectedItems()]
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, pick_card)
        editor.edit_condition(0)
        self.assertEqual(seen["mode"], QListWidget.ViewMode.IconMode)
        self.assertEqual(seen["current"], "flower_of_life")
        self.assertTrue(seen["visible"])
        self.assertEqual(seen["labels"], ["轮滑鞋", "折叠小刀", "和平手枪", "幸运星",
                                          "生命之花", "量产型装甲", "以太钻头", "光能电池"])
        self.assertTrue(seen["icons"])
        self.assertTrue(seen["all_visible"])
        self.assertEqual(seen["selected"], ["折叠小刀"])
        self.assertEqual(editor.nodes["boss"]["branches"], [{**condition, "target": "folding_knife"}])

    def test_replace_old_equipment_with_basic_card_preserves_mode_and_link(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialogButtonBox, QLabel, QListWidget
        from test_opening_rules import plan

        editor = self.window.opening_editor
        data = plan()
        original = {"mode": "absent", "target": "absolute_heat", "next": "keep"}
        data["nodes"]["boss"].update(kind="equipment_owned", branches=[original])
        editor.load_plan(data, None)
        editor.cards["boss"].setSelected(True)
        hints = []

        def replace():
            dialog = self.app.activeModalWidget()
            try:
                grid = dialog.findChild(QListWidget, "ownedChoices")
                hints.extend(label.text() for label in dialog.findChildren(QLabel))
                item = grid.findItems("光能电池", Qt.MatchFlag.MatchExactly)[0]
                QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=grid.visualItemRect(item).center())
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, replace)
        editor.edit_condition(0)
        self.assertTrue(any("非基础装备" in text for text in hints))
        self.assertEqual(editor.nodes["boss"]["branches"], [{**original, "target": "solar_battery"}])

    def test_old_equipment_never_appears_in_basic_grid_and_cancel_preserves_it(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox, QLineEdit, QListWidget
        from test_opening_rules import plan

        editor = self.window.opening_editor
        data = plan()

        def inspect_grid():
            dialog = self.app.activeModalWidget()
            try:
                grid = dialog.findChild(QListWidget, "ownedChoices")
                ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
                seen.append((grid.count(), ok.isEnabled()))
                dialog.findChild(QLineEdit, "ownedSearch").setText(target)
                seen.append(any(not grid.item(i).isHidden() for i in range(grid.count())))
            finally:
                dialog.reject()

        for target in ("absolute_heat", "absolute_heat_privilege", "legacy_equipment_id"):
            with self.subTest(target=target):
                condition = {"mode": "absent", "target": target, "next": "keep"}
                data["nodes"]["boss"].update(kind="equipment_owned", branches=[condition])
                editor.load_plan(data, None)
                editor.cards["boss"].setSelected(True)
                seen = []
                QTimer.singleShot(0, inspect_grid)
                editor.edit_condition(0)
                self.assertEqual(seen, [(8, False), False])
                self.assertEqual(editor.nodes["boss"]["branches"], [condition])

    def test_partner_node_passes_ordered_conditions(self):
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "伙伴", "nodes": {
            "start": {"kind": "start", "next": "partner"},
            "partner": {"kind": "partner", "branches": [
                {"mode": "present", "target": "珠珠鱼", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["partner"].setSelected(True)
        with patch.object(self.window, "run_cli") as run:
            editor.run_partner()
        action, args = run.call_args.args
        self.assertEqual(action, "opening-partner")
        self.assertEqual(json.loads(args[1][len("--branch="):]), {"mode": "present", "target": "珠珠鱼"})

    def test_condition_toolbar_uses_symbols_without_affix_test_button(self):
        from PySide6.QtWidgets import QPushButton
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.open_inspector("boss")
        self.assertFalse(any("判断当前首领词条" in item.text() for item in editor.findChildren(QPushButton)))
        buttons = {item.accessibleName(): item for item in editor.branch_controls.findChildren(QPushButton) if item.isVisible()}
        self.assertEqual(set(buttons), {"添加条件", "删除条件"})
        for label, control in buttons.items():
            self.assertEqual(control.toolTip(), label)
            self.assertFalse(control.icon().isNull())
        with patch.object(editor, "edit_condition") as edit:
            buttons["添加条件"].click()
            edit.assert_called_once_with()
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.app.processEvents()
        point = editor.conditions.visualItemRect(editor.conditions.item(0)).center()
        with patch.object(editor, "edit_condition") as edit:
            QTest.mouseClick(editor.conditions.viewport(), Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseDClick(editor.conditions.viewport(), Qt.MouseButton.LeftButton, pos=point)
            edit.assert_called_once_with(0)
        buttons["删除条件"].click()
        self.assertEqual([item["target"] for item in editor.nodes["boss"]["branches"]], ["能量逃逸"])

    def test_environment_node_runs_targets_in_order(self):
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "选择", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment_select", "branches": [
                {"mode": "present", "target": "经济过热", "next": "keep"},
                {"mode": "present", "target": "-h", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["env"].setSelected(True)
        with patch.object(self.window, "run_cli") as run:
            editor.run_environment()
        run.assert_called_once_with("environment-priority", ["act", "environment-priority", "--target=经济过热", "--target=-h"])

    def test_condition_labels_distinguish_affixes_and_environment_candidates(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards['boss'].setSelected(True)
        self.assertIn('词条包含 后台熄火', editor.conditions.item(0).text())
        labels = []

        def inspect_mode():
            dialog = self.app.activeModalWidget()
            mode = dialog.findChild(QComboBox)
            labels.append([(mode.itemText(i), mode.itemData(i)) for i in range(mode.count())])
            dialog.reject()

        QTimer.singleShot(0, inspect_mode)
        editor.edit_condition()
        editor.load_plan({'version': 1, 'name': '环境', 'nodes': {
            'start': {'kind': 'start', 'next': 'env'},
            'env': {'kind': 'environment', 'branches': [
                {'mode': 'absent', 'target': '示例环境', 'next': None}], 'otherwise': None}}}, None)
        editor.cards['env'].setSelected(True)
        self.assertIn('候选不含 示例环境', editor.conditions.item(0).text())
        QTimer.singleShot(0, inspect_mode)
        editor.edit_condition()
        self.assertEqual(labels, [[('词条包含', 'present'), ('词条不含', 'absent')],
                                  [('候选包含', 'present'), ('候选不含', 'absent')]])

    def test_environment_cards_choose_target_and_show_recorded_detail(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QLabel, QListWidget, QScrollArea
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "环境", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment", "branches": [], "otherwise": None}}}, None)
        observed = {}

        def choose():
            dialog = self.app.activeModalWidget()
            choices = dialog.findChild(QListWidget, "environmentChoices")
            detail = dialog.findChild(QLabel, "environmentDetail")
            observed["initial_detail"] = detail.text()
            item = choices.findItems("开拓银轨概念股", Qt.MatchFlag.MatchExactly)[0]
            choices.setCurrentItem(item)
            detail_area = dialog.findChild(QScrollArea, "environmentDetailArea")
            dialog.resize(900, 360)
            self.app.processEvents()
            observed["background"] = detail.palette().window().color().name()
            scrollbar = detail_area.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())
            observed.update(count=choices.count(), icon=item.icon().isNull(),
                            detail=detail.pixmap().isNull(), height=detail.pixmap().height(),
                            scroll_max=scrollbar.maximum(), scroll_value=scrollbar.value())
            choices.setCurrentItem(choices.findItems("连击概念股", Qt.MatchFlag.MatchExactly)[0])
            self.app.processEvents()
            observed["after_switch"] = scrollbar.value()
            dialog.accept()

        QTimer.singleShot(0, choose)
        editor.edit_environment("env", None, None)
        self.assertEqual(observed["count"], len(editor.environments))
        self.assertEqual(observed["initial_detail"], "")
        self.assertEqual(observed["background"], "#242933")
        self.assertFalse(observed["icon"])
        self.assertFalse(observed["detail"])
        self.assertGreater(observed["height"], 400)
        self.assertGreater(observed["scroll_max"], 0)
        self.assertEqual(observed["scroll_value"], observed["scroll_max"])
        self.assertEqual(observed["after_switch"], 0)
        self.assertEqual(editor.nodes["env"]["branches"][0]["target"], "连击概念股")
        self.assertFalse(editor.environment_thumbnails["开拓银轨概念股"].isNull())

    def test_dimmed_environment_cards_are_brightened_for_display(self):
        from PySide6.QtGui import QPixmap
        from flow.opening_rules import ENVIRONMENT_DIR
        editor = self.window.opening_editor
        entry = editor.environments["增发货币"]
        original = QPixmap(str(ENVIRONMENT_DIR / entry["image"])).toImage()
        displayed = editor.environment_icons["增发货币"].toImage()
        x, y = original.width() // 2, original.height() // 2
        self.assertGreater(displayed.pixelColor(x, y).value(), original.pixelColor(x, y).value())
        entry = editor.environments["反击概念股"]
        original = QPixmap(str(ENVIRONMENT_DIR / entry["image"])).toImage()
        self.assertEqual(editor.environment_icons["反击概念股"].toImage(), original)
        def average_value(image):
            values = [image.pixelColor(x, y).value()
                      for y in range(10, image.height() - 10, 8)
                      for x in range(10, image.width() - 10, 8)]
            return sum(values) / len(values)

        normal = average_value(original)
        darker = next(entry for entry in editor.environments.values() if entry["image"] == "57.png")
        corrected = editor.environment_icons[darker["name"]].toImage()
        self.assertLess(abs(average_value(corrected) - normal), 30)

    def test_manual_environment_name_clears_previous_card_detail(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "环境", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment", "branches": [], "otherwise": None}}}, None)
        seen = {}

        def choose():
            dialog = self.app.activeModalWidget()
            choices = dialog.findChild(QListWidget, "environmentChoices")
            choices.setCurrentRow(0)
            name = dialog.findChild(QLineEdit)
            name.selectAll()
            QTest.keyClicks(name, "custom")
            detail = dialog.findChild(QLabel, "environmentDetail")
            seen["selection"] = choices.currentItem()
            seen["text"] = detail.text()
            seen["pixmap"] = detail.pixmap().isNull()
            dialog.accept()

        QTimer.singleShot(0, choose)
        editor.edit_environment("env", None, None)
        self.assertIsNone(seen["selection"])
        self.assertEqual(seen["text"], "")
        self.assertTrue(seen["pixmap"])
        self.assertEqual(editor.nodes["env"]["branches"][0]["target"], "custom")

    def test_affix_condition_shows_selected_card_details(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLabel, QScrollArea
        from affix_menu import AffixList
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        seen = {}

        def choose():
            dialog = self.app.activeModalWidget()
            choices = dialog.findChild(AffixList, "affixChoices")
            title = dialog.findChild(QLabel, "affixDetailTitle")
            description = dialog.findChild(QLabel, "affixDetailDescription")
            seen["initial"] = (title.text(), description.text())
            choices.setCurrentRow(1)
            seen["selected"] = (title.text(), description.text())
            area = dialog.findChild(QScrollArea, "affixDetailArea")
            seen["background"] = area.widget().grab().toImage().pixelColor(5, 5).name()
            for key, label in (("title", title), ("text", description)):
                image = label.grab().toImage()
                seen[key] = max(image.pixelColor(x, y).lightness()
                                for y in range(image.height()) for x in range(image.width()))
            dialog.accept()

        QTimer.singleShot(0, choose)
        editor.add_branch()
        self.assertEqual(seen["initial"], ("", ""))
        self.assertEqual(seen["selected"], ("随从强化", editor.descriptions["随从强化"]))
        self.assertEqual(seen["background"], "#242933")
        self.assertGreater(seen["title"], 160)
        self.assertGreater(seen["text"], 190)
        self.assertEqual(editor.nodes["affix"]["branches"][0]["target"], "随从强化")
    def test_canvas_condition_icons_and_next_buttons_keep_hover_labels(self):
        from PySide6.QtWidgets import QGraphicsSimpleTextItem
        from opening_editor import AddNext, ConditionIcon
        from test_opening_rules import plan

        editor = self.window.opening_editor
        for kind, prefix in (("affix", "词条"), ("environment", "候选")):
            with self.subTest(kind=kind):
                data = plan()
                node = data["nodes"]["boss"]
                node["kind"] = kind
                node["branches"][0]["next"] = None
                node["branches"][1]["mode"] = "absent"
                editor.load_plan(data, None)
                card = editor.cards["boss"]
                card.setSelected(True)
                children = card.childItems()
                labels = [i.text() for i in children if isinstance(i, QGraphicsSimpleTextItem)]
                self.assertIn("后台熄火", labels)
                self.assertFalse(any("包含" in s or "不含" in s or "添加下一步" in s for s in labels))
                icons = {i.included: i for i in children if isinstance(i, ConditionIcon)}
                self.assertIn(prefix + "包含 后台熄火", icons[True].toolTip())
                self.assertIn(prefix + "不含 能量逃逸", icons[False].toolTip())
                self.assertIn(prefix + "包含 后台熄火", editor.conditions.item(0).text())
                buttons = [i for i in children if isinstance(i, AddNext)]
                self.assertEqual([i.port for i in buttons], [0])
                self.assertIn("添加下一步", buttons[0].toolTip())
                self.assertFalse(buttons[0].sceneBoundingRect().intersects(card.ports[0].sceneBoundingRect()))

    def test_canvas_icon_tooltips_display_on_viewport_help_event(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QToolTip
        from opening_editor import AddNext, ConditionIcon
        from test_opening_rules import plan

        editor = self.window.opening_editor
        data = plan()
        node = data["nodes"]["boss"]
        node.update(kind="environment", branches=[{"mode": "present", "target": "<b>A&B</b>", "next": None}])
        editor.load_plan(data, None)
        self.window.show_opening_editor()
        self.window.show()
        self.app.processEvents()
        card = editor.cards["boss"]
        canvas = editor.canvas
        canvas.centerOn(card)
        viewport = canvas.viewport()
        self.addCleanup(QToolTip.hideText)
        for cls, expected in [(ConditionIcon, "候选包含 &lt;b&gt;A&amp;B&lt;/b&gt;"), (AddNext, "添加下一步")]:
            item = next(i for i in card.childItems() if isinstance(i, cls))
            pos = canvas.mapFromScene(item.mapToScene(item.boundingRect().center()))
            self.app.sendEvent(viewport, QHelpEvent(QEvent.Type.ToolTip, pos, viewport.mapToGlobal(pos)))
            self.assertTrue(QToolTip.isVisible())
            self.assertIn(expected, QToolTip.text())

    def test_add_next_releases_mouse_before_opening_menu(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        from opening_editor import AddNext
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        action = next(item for item in editor.cards['affix'].childItems() if isinstance(item, AddNext))
        point = editor.canvas.mapFromScene(action.mapToScene(action.boundingRect().center()))
        viewport = editor.canvas.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertIsNone(self.app.activePopupWidget())

        def dismiss():
            self.assertIsNone(editor.scene.mouseGrabberItem())
            QTest.keyClick(self.app.activePopupWidget(), Qt.Key.Key_Escape)

        QTimer.singleShot(50, dismiss)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertIsNone(editor.scene.mouseGrabberItem())
        with patch.object(editor, 'port_menu') as menu:
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=viewport.rect().bottomRight() - QPoint(20, 20))
            self.app.processEvents()
        menu.assert_not_called()

    def test_grey_next_affix_is_clickable_and_connected(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QStyle, QStyleOptionMenuItem
        editor = self.window.opening_editor
        states = []

        def choose():
            menu = self.app.activePopupWidget()
            try:
                repeat, other = menu.actions()[:2]
                menu.setActiveAction(other)
                for action in (repeat, other, repeat):
                    option = QStyleOptionMenuItem()
                    menu.initStyleOption(option, action)
                    states.append((action.isEnabled(), bool(option.state & QStyle.StateFlag.State_Enabled)))
                    if action is other:
                        menu.setActiveAction(repeat)
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(repeat).center())
            finally:
                menu.close()

        QTimer.singleShot(50, choose)
        editor.port_menu("affix", "otherwise", QPoint(100, 100))
        self.assertEqual(states, [(True, False), (True, True), (True, True)])
        target = editor.nodes["affix"]["otherwise"]
        self.assertEqual(editor.nodes[target]["kind"], "affix")
        editor.undo()
        self.assertNotIn(target, editor.nodes)
        self.assertIsNone(editor.nodes["affix"]["otherwise"])

        def keyboard():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(menu.actions()[0])
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(50, keyboard)
        editor.port_menu("affix", "otherwise", QPoint(100, 100))
        self.assertEqual(editor.nodes[editor.nodes["affix"]["otherwise"]]["kind"], "affix")

    def test_next_menu_can_connect_existing_node_that_skips_recognition(self):
        from PySide6.QtCore import QPoint
        from opening_editor import NextMenu
        from test_opening_rules import plan
        editor = self.window.opening_editor
        data = plan()
        data["nodes"]["partner"] = {"kind": "partner", "branches": [
            {"mode": "present", "target": "珠珠鱼", "next": "restart"}], "otherwise": "restart"}
        data["nodes"]["empty"] = {"kind": "partner", "branches": [], "otherwise": None}
        editor.load_plan(data, None)

        def choose(menu, position):
            links = next(a.menu() for a in menu.actions() if a.text() == "连接已有节点")
            target = next(a for a in links.actions() if a.text().endswith(" · partner"))
            self.assertTrue(target.property("muted"))
            self.assertTrue(target.isEnabled())
            self.assertFalse(next(a for a in links.actions() if a.text().endswith(" · empty")).property("muted"))
            self.assertFalse(next(a for a in links.actions() if a.text().endswith(" · keep")).property("muted"))
            return target

        with patch.object(NextMenu, "exec", choose):
            editor.port_menu("boss", 0, QPoint())
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "partner")

    def test_next_menu_stars_only_suggested_new_steps(self):
        from PySide6.QtCore import QPoint
        from opening_editor import LABELS, NEXT_KINDS, NextMenu, exits
        self.load_legacy_affix_plan()
        editor = self.window.opening_editor

        def inspect(menu, position):
            items = menu.actions()[:len(NEXT_KINDS)]
            self.assertEqual([a.text() for a in items],
                             ["新建 " + LABELS[k] + ("  ★" if k in expected else "") for k in NEXT_KINDS])
            self.assertFalse(any(a.property("muted") and "★" in a.text() for a in items))
            links = next(a.menu() for a in menu.actions() if a.menu())
            self.assertFalse(any("★" in a.text() for a in links.actions()))

        with patch.object(NextMenu, "exec", inspect):
            for source, expected in [
                ("start", ["affix"]), ("affix", ["partner"]), ("partner", ["environment_select"]),
                ("environment", ["environment_select"]),
                ("environment_select", ["shop", "character_owned", "equipment_owned"]),
                ("advance_1_2", ["shop", "character_owned", "equipment_owned"]),
                ("shop", ["character_owned", "equipment_owned"]),
                ("character_owned", ["equipment_owned"]), ("equipment_owned", []), ("branch", []),
            ]:
                key = editor.create_node(source, QPoint()) if source != "start" else "start"
                editor.port_menu(key, exits(editor.nodes[key])[0][0], QPoint())

    def test_next_menu_marks_previous_pages_and_respects_environment_exit(self):
        from opening_editor import muted_next_kinds
        self.assertFalse(muted_next_kinds("start", "next"))
        self.assertEqual(muted_next_kinds("affix", 0), {"affix"})
        self.assertEqual(muted_next_kinds("environment", 0), {"affix", "partner", "environment"})
        self.assertNotIn("environment", muted_next_kinds("environment_select", "otherwise"))
        self.assertIn("environment", muted_next_kinds("environment_select", 0))
        self.assertEqual(muted_next_kinds("equipment_owned", 0),
                         {"affix", "partner", "environment", "environment_select", "equipment_owned"})

    def test_add_next_creates_and_connects_in_one_undo_step(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from opening_editor import AddNext
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        action = next(item for item in editor.cards['affix'].childItems() if isinstance(item, AddNext))
        point = editor.canvas.mapFromScene(action.mapToScene(action.boundingRect().center()))

        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(item for item in menu.actions() if item.text() == '新建 保留开局'))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(50, choose)
        QTest.mouseClick(editor.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        target = editor.nodes['affix']['otherwise']
        self.assertEqual(editor.nodes[target]['kind'], 'keep')
        editor.undo()
        self.assertIsNone(editor.nodes['affix']['otherwise'])
        self.assertNotIn(target, editor.nodes)
        editor.redo()
        self.assertEqual(editor.nodes['affix']['otherwise'], target)

    def completion_editor(self):
        from test_opening_rules import plan
        editor = self.window.opening_editor
        data = plan()
        del data["nodes"]["restart"]
        node = data["nodes"]["boss"]
        node["branches"] = [{"mode": "present", "target": text, "next": None}
                            for text in ("后台熄火", "能量逃逸", "第三位面强化")]
        node["otherwise"] = None
        editor.load_plan(data, None)
        self.window.show_opening_editor()
        self.app.processEvents()
        editor.connect_port("boss", 0, "keep")
        editor.fit()
        self.app.processEvents()
        return editor

    def test_completion_tab_creates_end_and_undo_preserves_manual_edge(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from flow.opening_rules import validate
        editor = self.completion_editor()
        self.assertEqual(set(editor.completions.lines), {1, 2, "otherwise"})
        self.assertEqual(editor.completions.end.kind, "restart")
        self.assertEqual(self.preview_text().count("→ 未连接"), 3)
        QTest.keyClick(editor.canvas, Qt.Key.Key_Tab)
        node = editor.nodes["boss"]
        self.assertEqual([b["next"] for b in node["branches"]], ["keep"] * 3)
        end = node["otherwise"]
        self.assertEqual(editor.nodes[end]["kind"], "restart")
        self.assertFalse(editor.completions.lines)
        validate(editor.plan, editor.icons)
        editor.undo()
        self.assertNotIn(end, editor.nodes)
        self.assertEqual([b["next"] for b in editor.nodes["boss"]["branches"]], ["keep", None, None])
        editor.redo()
        self.assertEqual(editor.nodes["boss"]["otherwise"], end)

    def test_completion_mouse_hover_click_and_escape(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        editor = self.completion_editor()
        line = editor.completions.lines[1]
        from PySide6.QtGui import QColor
        from opening_editor import CARD_BACKGROUND, WIRE
        end = editor.completions.end
        self.assertEqual(line.pen().style(), Qt.PenStyle.SolidLine)
        self.assertEqual(end.pen().style(), Qt.PenStyle.SolidLine)
        self.assertEqual(end.opacity(), 1)
        self.assertLess(line.zValue(), end.zValue())
        self.assertLess(end.zValue(), editor.cards["keep"].zValue())
        self.assertIn("暗色连线", editor.hint.toolTip())
        self.assertLess(line.pen().color().lightness(), QColor(WIRE).lightness())
        self.assertLess(end.brush().color().lightness(), QColor(CARD_BACKGROUND).lightness())
        self.assertGreater(end.brush().color().lightness(), editor.scene.backgroundBrush().color().lightness())
        self.assertIn("同类条件", line.toolTip())
        viewport = editor.canvas.viewport()
        point = editor.canvas.mapFromScene(line.path().pointAtPercent(0.15))
        QTest.mouseMove(viewport, point)
        self.app.processEvents()
        self.assertEqual(line.pen().color().name(), "#c0a6ff")
        self.assertEqual(line.pen().style(), Qt.PenStyle.SolidLine)
        self.assertLess(line.zValue(), end.zValue())
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(set(editor.completions.lines), {2, "otherwise"})
        self.assertEqual([b["next"] for b in editor.nodes["boss"]["branches"]], ["keep", "keep", None])
        QTest.keyClick(editor.canvas, Qt.Key.Key_Escape)
        self.assertFalse(editor.completions.lines)
        self.assertIsNone(editor.completions.end)
        self.assertIsNone(editor.nodes["boss"]["otherwise"])
        editor.undo()
        self.assertIsNone(editor.nodes["boss"]["branches"][1]["next"])

    def test_completion_click_end_release_outside_and_cancel_press(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        editor = self.completion_editor()
        canvas = editor.canvas
        viewport = canvas.viewport()
        point = canvas.mapFromScene(editor.completions.end.sceneBoundingRect().center())
        left = Qt.MouseButton.LeftButton
        QTest.mousePress(viewport, left, pos=point)
        QTest.mouseRelease(viewport, left, pos=QPoint(5, 5))
        self.assertIsNone(editor.nodes["boss"]["otherwise"])
        QTest.mouseClick(viewport, left, pos=point)
        self.assertEqual(editor.nodes[editor.nodes["boss"]["otherwise"]]["kind"], "restart")
        self.assertEqual(set(editor.completions.lines), {1, 2})
        point = canvas.mapFromScene(editor.completions.lines[1].path().pointAtPercent(0.15))
        QTest.mousePress(viewport, left, pos=point)
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        QTest.mouseRelease(viewport, left, pos=point)
        self.assertFalse(editor.completions.lines)
        self.assertIsNone(editor.nodes["boss"]["branches"][1]["next"])

    def test_completion_rollback_on_validation_failure(self):
        from unittest.mock import patch
        from copy import deepcopy
        editor = self.completion_editor()
        before = deepcopy(editor.nodes)
        with patch("opening_completion.layers", side_effect=ValueError("存在循环")):
            editor.completions.accept()
        self.assertEqual(editor.nodes, before)
        self.assertEqual(editor.status.text(), "存在循环")
        self.assertFalse(editor.completions.lines)

    def test_completion_excluded_from_save_and_tab_in_name(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        editor = self.completion_editor()
        expected = json.loads(json.dumps(editor.plan))
        editor.name.setFocus()
        QTest.keyClick(editor.name, Qt.Key.Key_Tab)
        with TemporaryDirectory() as folder:
            editor.path = Path(folder) / "test.json"
            self.assertTrue(editor.save())
            self.assertEqual(json.loads(editor.path.read_text(encoding="utf-8")), expected)
        self.assertEqual(editor.plan, expected)
        editor.open_inspector("keep")
        self.assertFalse(editor.completions.lines)

    def test_completion_separates_modes_avoids_conflicts_and_reuses_terminal(self):
        from opening_completion import suggest
        from test_opening_rules import plan
        nodes = plan()["nodes"]
        node = nodes["boss"]
        node["otherwise"] = None
        branches = node["branches"]
        branches.append({"mode": "present", "target": "第三位面强化", "next": None})
        self.assertEqual(suggest(nodes, "boss", set()), {})
        branches[1]["mode"] = "absent"
        self.assertEqual(set(suggest(nodes, "boss", set())), {2})
        branches[1]["next"] = None
        self.assertEqual(set(suggest(nodes, "boss", set())), {2})
        branches[1]["mode"] = "present"
        self.assertEqual(suggest(nodes, "boss", set())["otherwise"].target, "restart")
        branches[0]["next"] = "restart"
        self.assertEqual(suggest(nodes, "boss", set())["otherwise"].target, "keep")
        nodes["repeat"] = {"kind": "affix"}
        branches[0]["next"] = "repeat"
        self.assertEqual(suggest(nodes, "boss", {"affix"}), {})
        del nodes["repeat"]
        self.assertEqual(suggest(nodes, "boss", set()), {})

    def test_right_click_empty_canvas_creates_independent_node_at_zoomed_position(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.app.processEvents()
        editor = self.window.opening_editor
        canvas = editor.canvas
        canvas.zoom(0.7)
        viewport = canvas.viewport()
        point = QPoint(25, 35)
        self.assertIsNone(canvas.itemAt(point))
        target = canvas.mapToScene(point)
        editor.open_inspector("affix")

        def choose():
            menu = self.app.activePopupWidget()
            try:
                action = next(a for a in menu.actions() if a.text() == "打到 1-2")
                QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
            finally:
                menu.close()

        QTimer.singleShot(0, choose)
        self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point)))
        added = editor.selected()
        self.assertFalse(editor.inspector.isVisible())
        self.assertEqual(editor.nodes[added]["kind"], "advance_1_2")
        self.assertEqual(editor.nodes[added]["position"], [target.x(), target.y()])
        self.assertIsNone(editor.nodes["affix"]["otherwise"])
        editor.undo()
        self.assertNotIn(added, editor.nodes)

    def test_next_menu_only_creates_environment_selection_and_keeps_old_links(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import QPoint
        from opening_editor import NextMenu
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "候选检查", "nodes": {
            "start": {"kind": "start", "next": None},
            "env": {"kind": "environment", "branches": [
                {"mode": "absent", "target": "旧目标", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)

        def choose(menu, position):
            labels = [a.text() for a in menu.actions() if a.text().startswith("新建 投资环境")]
            self.assertEqual(labels, ["新建 投资环境选择"])
            links = next(a.menu() for a in menu.actions() if a.text() == "连接已有节点")
            return next(a for a in links.actions() if a.text() == "投资环境 · env")

        with patch.object(NextMenu, "exec", choose):
            editor.port_menu("start", "next", QPoint())
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "旧方案.json"
            self.assertTrue(editor.save())
            editor.open(editor.path)
        self.assertEqual(editor.nodes["env"]["branches"], [
            {"mode": "absent", "target": "旧目标", "next": "keep"}])
        self.assertEqual(editor.nodes["start"]["next"], "env")
        self.assertEqual(editor.nodes["env"]["kind"], "environment")

    def test_add_independent_node_and_undo(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor

        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(item for item in menu.actions() if item.text() == '投资环境选择'))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(0, choose)
        editor.add_node_menu(QPoint(100, 100))
        new = next(key for key, node in editor.nodes.items() if node['kind'] == 'environment_select')
        self.assertIsNone(editor.nodes[new]['otherwise'])
        editor.undo()
        self.assertNotIn(new, editor.nodes)

    def test_drag_to_empty_creates_node_near_drop_and_undoes_together(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        canvas = editor.canvas
        self.app.processEvents()
        start = canvas.mapFromScene(editor.cards['affix'].ports['otherwise'].scenePos())
        end = canvas.viewport().rect().bottomRight() - QPoint(20, 20)
        dropped = canvas.mapToScene(end)
        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(action for action in menu.actions() if action.text() == '新建 重开'))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(50, choose)
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas.viewport(), end)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
        target = editor.nodes['affix']['otherwise']
        self.assertEqual(editor.nodes[target]['kind'], 'restart')
        self.assertAlmostEqual(editor.nodes[target]['position'][1], dropped.y())
        editor.undo()
        self.assertIsNone(editor.nodes['affix']['otherwise'])
        self.assertNotIn(target, editor.nodes)

    def test_empty_conditions_offer_add_and_restore_list(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.open_inspector("boss")
        self.assertIs(editor.condition_pages.currentWidget(), editor.conditions)
        editor.conditions.setCurrentRow(0)
        editor.remove_branch()
        editor.conditions.setCurrentRow(0)
        editor.remove_branch()
        self.assertTrue(editor.add_empty_condition.isVisible())
        self.assertFalse(editor.branch_controls.isVisible())
        with patch.object(editor, "edit_condition") as edit:
            editor.add_empty_condition.click()
            edit.assert_called_once_with()
        editor.nodes["boss"]["branches"].append({"mode": "present", "target": "后台熄火", "next": "keep"})
        editor.changed("boss")
        self.assertIs(editor.condition_pages.currentWidget(), editor.conditions)
        self.assertEqual(editor.conditions.count(), 1)
        self.assertTrue(editor.branch_controls.isVisible())

    def test_toolbar_places_logic_to_left_and_drag_only_highlights_valid_inputs(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from opening_editor import NextMenu
        from logic_editor import BLUE
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.new()

        def choose_branch(menu, position):
            return next(a for a in menu.actions() if a.text() == "新建 条件分支")

        with patch.object(NextMenu, "exec", choose_branch):
            editor.port_menu("start", "next", QPoint())
        self.app.processEvents()
        branch_id = editor.nodes["start"]["next"]
        self.assertEqual(editor.nodes[branch_id]["kind"], "branch")
        self.assertEqual(editor.nodes[branch_id]["inputs"], [])
        branch = editor.cards[branch_id].pos()
        with patch("opening_editor.settings", return_value=dict(field="affix", target="后台熄火")):
            editor.add_node("condition")
            editor.add_node("condition")
        editor.add_node("and")
        a, b, gate = list(editor.nodes)[-3:]
        self.assertEqual(editor.cards[branch_id].pos(), branch)
        self.assertLess(editor.cards[a].sceneBoundingRect().bottom(), editor.cards[b].y())
        self.assertLess(editor.cards[a].sceneBoundingRect().right(), editor.cards[gate].x())
        self.assertLess(editor.cards[gate].sceneBoundingRect().right(), branch.x())
        canvas = editor.canvas
        source = canvas.mapFromScene(editor.cards[a].ports["value"].scenePos())
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=source)
        for target in [gate, b, gate]:
            point = canvas.mapFromScene(editor.cards[target].sceneBoundingRect().center())
            QTest.mouseMove(canvas.viewport(), point)
            self.assertEqual(editor.cards[gate].drop_highlight, target == gate)
            self.assertFalse(editor.cards[b].drop_highlight)
        self.assertEqual(canvas.preview.pen().color().name(), BLUE)
        path = canvas.preview.path()
        self.assertEqual(editor.nodes[gate]["inputs"], [])
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(editor.edges[a, ("value", gate)][1].path(), path)
        self.assertEqual(editor.nodes[gate]["inputs"], [a])
        editor.connect_port(a, "value", gate)
        self.assertEqual(editor.nodes[gate]["inputs"], [a])

    def test_reverse_logic_wire_routes_outside_both_cards(self):
        editor = self.window.opening_editor
        editor.example()
        source, gate = editor.cards["skates"], editor.cards["gate"]
        source.setPos(gate.x() + 400, gate.y())
        path = editor.edges["skates", ("value", "gate")][1].shape()
        for card in (source, gate):
            self.assertFalse(path.intersects(card.sceneBoundingRect().adjusted(12, 12, -12, -12)))

    def test_opening_editor_drag_connects_to_existing_target(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        self.app.processEvents()
        canvas = editor.canvas
        source = canvas.mapFromScene(editor.cards["boss"].ports[0].scenePos())
        target = canvas.mapFromScene(editor.cards["restart"].scenePos()) + QPoint(50, 15)
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=source)
        QTest.mouseMove(canvas.viewport(), target)
        self.assertTrue(editor.cards["restart"].drop_highlight)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=target)
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "restart")
        self.assertFalse(editor.cards["restart"].drop_highlight)
        self.assertIn("无法到达", self.preview_text())
        editor.undo()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")

    def drag_wire(self, key, target, *, cancel=False):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        editor = self.window.opening_editor
        self.app.processEvents()
        canvas = editor.canvas
        edge = editor.edges[key][1]
        start = canvas.mapFromScene(edge.path().pointAtPercent(0.5))
        self.assertIs(canvas.itemAt(start), edge)
        end = canvas.mapFromScene(editor.cards[target].sceneBoundingRect().center()) if target else QPoint(5, 5)
        view = canvas.viewport()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(view, end)
        self.assertLess(edge.opacity(), 1)
        highlighted = target and editor.cards[target].drop_highlight
        if cancel:
            QTest.keyClick(view, Qt.Key.Key_Escape)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=end)
        self.assertIsNone(canvas.preview)
        self.assertIsNone(canvas.source)
        self.assertIsNone(canvas.drag_edge)
        self.assertIsNone(canvas.drop_target)
        return highlighted

    def test_drag_wire_changes_only_one_exit_and_undoes_once(self):
        from test_opening_rules import plan
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        self.assertTrue(self.drag_wire(("boss", 0), "restart"))
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "restart")
        editor.undo()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")
        self.assertFalse(editor.undo_states)

    def test_drag_wire_cancel_and_invalid_target_preserve_connection(self):
        from test_opening_rules import plan
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        key = ("boss", 0)
        with patch.object(editor, "port_menu") as menu:
            self.drag_wire(key, None)
            self.drag_wire(key, "keep")
            self.assertTrue(self.drag_wire(key, "restart", cancel=True))
            self.assertFalse(self.drag_wire(key, "boss"))
            self.assertIn("循环", editor.status.text())
            self.assertFalse(self.drag_wire(key, "start"))
            menu.assert_not_called()
        self.assertIn("开始节点", editor.status.text())
        self.assertEqual(editor.edges[key][1].opacity(), 1)
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")
        self.assertFalse(editor.undo_states)

    def test_drag_blue_wire_preserves_other_targets_and_rejects_full_input(self):
        editor = self.window.opening_editor
        editor.example()
        editor.add_node("or")
        other = list(editor.nodes)[-1]
        editor.connect_port("skates", "value", other)
        editor.add_node("not")
        new_target = list(editor.nodes)[-1]
        key = ("skates", ("value", "gate"))
        self.assertFalse(self.drag_wire(key, "branch"))
        self.assertIn("恰好", editor.status.text())
        self.assertIn("skates", editor.nodes["gate"]["inputs"])
        self.assertTrue(self.drag_wire(key, new_target))
        self.assertEqual(editor.nodes[other]["inputs"], ["skates"])
        self.assertEqual(editor.nodes[new_target]["inputs"], ["skates"])
        self.assertEqual(editor.nodes["gate"]["inputs"], ["boss", "bailu"])
        self.assertNotIn(key, editor.edges)
        self.assertIn(("skates", ("value", new_target)), editor.edges)
        editor.undo()
        self.assertIn(key, editor.edges)
        self.assertEqual(editor.nodes["gate"]["inputs"], ["boss", "skates", "bailu"])
        self.assertEqual(editor.nodes[new_target]["inputs"], [])

    def test_drag_last_blue_input_leaves_editable_empty_branch(self):
        editor = self.window.opening_editor
        editor.example()
        editor.add_node("or")
        other = list(editor.nodes)[-1]
        key = ("gate", ("value", "branch"))
        self.assertTrue(self.drag_wire(key, other))
        self.assertEqual(editor.nodes["branch"]["inputs"], [])
        self.assertEqual(editor.nodes[other]["inputs"], ["gate"])
        editor.undo()
        self.assertIn(key, editor.edges)
        self.assertEqual(editor.nodes["branch"]["inputs"], ["gate"])

    def test_selecting_wire_and_delete_disconnects_without_deleting_nodes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.dirty = False
        self.app.processEvents()
        edge = editor.edges["start", "next"][1]
        point = editor.canvas.mapFromScene(edge.path().pointAtPercent(0.5))
        QTest.mouseClick(editor.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertIs(editor.selected_edge(), edge)
        self.assertIn("连接线", editor.selection.text())
        self.assertFalse(editor.hint.isVisible())
        for action in (editor.disconnect_button, editor.reconnect_button, editor.insert_button):
            self.assertTrue(action.isVisible())
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Delete)
        self.assertTrue(editor.hint.isVisible())
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertIn("boss", editor.nodes)
        self.assertTrue(editor.dirty)
        self.assertNotIn(("start", "next"), editor.edges)

    def test_wire_disconnect_button_preserves_branch(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.edges["boss", 0][1].setSelected(True)
        self.assertIn("后台熄火", editor.selection.text())
        self.assertIn("[boss]", editor.selection.text())
        self.assertIn("[keep]", editor.selection.text())
        editor.disconnect_button.click()
        self.assertIsNone(editor.nodes["boss"]["branches"][0]["next"])
        self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], "后台熄火")
        self.assertIn("keep", editor.nodes)

    def test_history_keeps_more_edits_and_new_edit_clears_redo(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        self.assertFalse(editor.undo_button.isEnabled())
        for target in (None, "boss", None, "boss"):
            editor.connect_port("start", "next", target)
        self.assertEqual(len(editor.undo_states), 4)
        for expected in (None, "boss", None, "boss"):
            editor.undo_button.click()
            self.assertEqual(editor.nodes["start"]["next"], expected)
        self.assertFalse(editor.undo_button.isEnabled())
        editor.redo_button.click()
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.connect_port("boss", "otherwise", "keep")
        self.assertFalse(editor.redo_button.isEnabled())
        self.assertEqual(editor.redo_states, [])

    def test_insert_judgment_on_wire_and_undo(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.edges["start", "next"][1].setSelected(True)

        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(action for action in menu.actions() if action.text().startswith("投资环境选择（")))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(0, choose)
        editor.insert_button.click()
        inserted = editor.nodes["start"]["next"]
        self.assertEqual(editor.nodes[inserted]["kind"], "environment_select")
        self.assertEqual(editor.nodes[inserted]["otherwise"], "boss")
        self.assertEqual(editor.nodes[inserted]["branches"], [])
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "boss")
        self.assertNotIn(inserted, editor.nodes)
        editor.redo()
        self.assertEqual(editor.nodes[inserted]["otherwise"], "boss")

    def test_history_restores_saved_state_and_resets_on_load(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "方案.json"
            self.assertTrue(editor.save())
            editor.connect_port("start", "next", None)
            self.assertTrue(editor.dirty)
            editor.undo()
            self.assertFalse(editor.dirty)
            editor.redo()
            self.assertTrue(editor.dirty)
            self.assertTrue(editor.save())
            editor.undo()
            self.assertTrue(editor.dirty)
            editor.redo()
            self.assertFalse(editor.dirty)
            editor.load_plan(plan(), None)
            self.assertFalse(editor.undo_button.isEnabled())
            self.assertFalse(editor.redo_button.isEnabled())

    def test_library_empty_shortcut_and_save_on_close(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.window.activateWindow()
        self.app.processEvents()
        editor = self.window.opening_editor
        QTest.keyClick(editor.canvas, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
        menu = self.window.library.menu
        self.assertIs(self.app.activePopupWidget(), menu)
        self.assertEqual(menu.activeAction().text(), "打开方案文件夹")
        QTest.keyClick(menu, Qt.Key.Key_Escape)
        editor.rename("关闭保存")
        with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Save):
            self.assertTrue(self.window.close())
        self.assertTrue((self.root / "plan" / "关闭保存.json").is_file())
        self.assertFalse(self.window.library.timer.isActive())

    def test_library_bad_workspace_or_draft_does_not_block_startup(self):
        library = self.window.library
        library.draft.parent.mkdir(parents=True)
        for path, content, reason in ((library.workspace, "{}", "KeyError"),
                                      (library.workspace, "[]", "TypeError"),
                                      (library.draft, "{", "JSONDecodeError")):
            path.write_text(content, encoding="utf-8")
            with self.assertLogs("cw.gui", level="ERROR") as logs:
                window = Window(workspace_root=self.root)
            self.assertIn(reason, logs.output[0])
            self.assertIn(path.name, logs.output[0])
            self.assertIsNone(window.opening_editor.path)
            self.assertTrue(window.opening_editor.save())
            self.assertFalse(library.draft.exists())
            window.close()
            window.opening_editor.path.unlink()

    def test_library_scans_files_on_startup_and_only_opens_selected_plan(self):
        from test_opening_rules import plan
        folder = self.root / "plan"
        self.assertFalse(self.window.library.menu.actions()[0].isEnabled())
        (folder / "A&B.JSON").write_text(json.dumps(plan()), encoding="utf-8")
        (folder / "错误.json").write_text("{", encoding="utf-8")
        (folder / "笔记.txt").touch()
        (folder / "目录.json").mkdir()
        window = Window(workspace_root=self.root)
        self.addCleanup(window.close)
        files = window.menuBar().actions()[0].menu()
        menu = files.actions()[1].menu()
        self.assertEqual([a.text() for a in menu.actions()], ["A&&B", "错误", "", "打开方案文件夹"])
        menu.actions()[0].trigger()
        editor = window.opening_editor
        self.assertEqual(editor.plan["name"], "词条方案")
        with patch("opening_editor.QMessageBox.exec"), self.assertLogs("cw.gui", level="ERROR") as logs:
            menu.actions()[1].trigger()
        self.assertIn("打开方案 错误.json", logs.output[0])
        self.assertIn("JSONDecodeError", logs.output[0])
        self.assertEqual(editor.path, folder / "A&B.JSON")
        with patch("plan_library.QDesktopServices.openUrl", return_value=True) as show:
            menu.actions()[-1].trigger()
            self.assertEqual(show.call_args.args[0].toLocalFile(), folder.as_posix())

    def test_library_save_does_not_overwrite_existing_or_escape_folder(self):
        editor = self.window.opening_editor
        existing = editor.plan_dir / "原方案.json"
        existing.write_text("原内容", encoding="utf-8")
        for name in ("原方案", "../越界", "C:越界", "CON"):
            editor.rename(name)
            with patch("opening_editor.QFileDialog.getSaveFileName", return_value=("", "")) as choose:
                self.assertFalse(editor.save())
                choose.assert_called_once()
        with patch("opening_editor.QFileDialog.getSaveFileName", return_value=(str(existing.with_suffix("")), "")), \
                patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            self.assertFalse(editor.save(save_as=True))
        self.assertEqual(existing.read_text(encoding="utf-8"), "原内容")
        self.assertFalse((self.root / "越界.json").exists())

    def test_library_restores_last_plan_and_recovers_draft_separately(self):
        from PySide6.QtTest import QTest
        editor = self.window.opening_editor
        library = self.window.library
        editor.rename("原方案")
        self.assertTrue(editor.save())
        saved = editor.path.read_bytes()
        reopened = Window(workspace_root=self.root)
        self.assertEqual(reopened.opening_editor.path, editor.path)
        reopened.close()
        editor.rename("新草稿")
        library.timer.setInterval(10)
        QTest.qWait(60)
        self.assertTrue(library.draft.exists())
        self.assertEqual(editor.path.read_bytes(), saved)
        recovered = Window(workspace_root=self.root)
        copy = recovered.opening_editor
        self.assertTrue(copy.dirty)
        self.assertIsNone(copy.path)
        self.assertEqual(copy.plan["name"], "新草稿")
        self.assertTrue(copy.save())
        self.assertFalse(library.draft.exists())
        self.assertEqual(editor.path.read_bytes(), saved)
        recovered.close()

    def test_library_discards_and_undoes_drafts_and_logs_write_failure(self):
        editor = self.window.opening_editor
        library = self.window.library
        editor.rename("草稿")
        editor.record_change()
        library.autosave()
        editor.undo()
        self.assertFalse(library.draft.exists())
        editor.redo()
        with patch("plan_library.write_json", side_effect=OSError("磁盘已满")), self.assertLogs("cw.gui") as logs:
            library.autosave()
        self.assertIn("自动保存草稿失败：OSError 磁盘已满", logs.output[0])
        self.assertTrue(editor.dirty)
        library.autosave()
        with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
            editor.new()
        self.assertFalse(library.draft.exists())
        self.assertFalse(library.timer.isActive())

    def test_file_menu_shortcuts_create_save_and_open_plans(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.window.activateWindow()
        editor = self.window.opening_editor
        editor.canvas.setFocus()
        self.app.processEvents()
        viewport = editor.canvas.viewport()
        with TemporaryDirectory() as directory:
            first = editor.plan_dir / "保存方案.json"
            second = Path(directory) / "second.json"
            editor.rename("保存方案")
            QTest.keyClick(viewport, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["name"], "保存方案")
            editor.name.setFocus()
            editor.name.selectAll()
            QTest.keyClicks(editor.name, "renamed")
            with patch("opening_editor.QFileDialog.getSaveFileName") as save_dialog:
                QTest.keyClick(editor.name, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
                save_dialog.assert_not_called()
            self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["name"], "renamed")
            editor.canvas.setFocus()
            self.app.processEvents()
            self.assertFalse(editor.dirty)
            editor.rename("另存方案")
            with patch("opening_editor.QFileDialog.getSaveFileName", return_value=(str(second), "")):
                QTest.keyClick(viewport, Qt.Key.Key_S,
                               Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(json.loads(second.read_text(encoding="utf-8"))["name"], "另存方案")
            self.assertEqual(editor.path, second)
            editor.rename("未保存")
            with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
                QTest.keyClick(viewport, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(editor.plan["name"], "未保存")
            with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
                QTest.keyClick(viewport, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(editor.plan["name"], "新开局方案")
            self.assertEqual(set(editor.nodes), {"start"})
            self.assertFalse(editor.edges)
            self.assertFalse(editor.dirty)
            self.assertFalse(editor.undo_states)
            self.assertFalse(editor.redo_states)
            self.assertIsNone(editor.path)
            QTest.keyClick(viewport, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
            menu = self.window.library.menu
            self.assertIs(self.app.activePopupWidget(), menu)
            self.assertEqual(menu.activeAction().text(), "保存方案")
            QTest.keyClick(menu, Qt.Key.Key_Return)
            self.assertEqual(editor.plan["name"], "renamed")
            self.assertEqual(editor.path, first)

    def test_edit_menu_reflects_history_and_undoes_changes(self):
        self.load_legacy_affix_plan()
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        menu = self.window.menuBar().actions()[1].menu()
        undo, redo = menu.actions()
        menu.aboutToShow.emit()
        self.assertFalse(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        editor.connect_port("start", "next", None)
        menu.aboutToShow.emit()
        self.assertTrue(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        undo.trigger()
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        menu.aboutToShow.emit()
        self.assertTrue(redo.isEnabled())
        redo.trigger()
        self.assertIsNone(editor.nodes["start"]["next"])

    def test_history_shortcuts_work_in_canvas_without_stealing_text_undo(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.window.activateWindow()
        self.app.processEvents()
        editor.connect_port("start", "next", None)
        editor.canvas.setFocus()
        self.app.processEvents()
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(editor.nodes["start"]["next"])
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Z,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.name.setFocus()
        editor.name.selectAll()
        QTest.keyClicks(editor.name, "abc")
        QTest.keyClick(editor.name, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.name.text(), "新开局方案")
        self.assertIsNone(editor.nodes["start"]["next"])

    def test_node_move_preserves_content_history_and_saved_layout(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.window.activateWindow()
        self.app.processEvents()
        editor.connect_port("start", "next", None)
        original = editor.nodes["affix"]["position"][:]
        card = editor.cards["affix"]
        canvas = editor.canvas
        point = canvas.mapFromScene(card.scenePos()) + QPoint(90, 30)
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseMove(canvas.viewport(), point + QPoint(30, 15), delay=10)
        QTest.mouseMove(canvas.viewport(), point + QPoint(70, 35), delay=10)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=point + QPoint(70, 35))
        moved = editor.nodes["affix"]["position"][:]
        self.assertNotEqual(moved, original)
        self.assertEqual(len(editor.undo_states), 1)
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        self.assertEqual(editor.nodes["affix"]["position"], moved)
        editor.redo()
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertEqual(editor.nodes["affix"]["position"], moved)
        self.assertTrue(editor.dirty)

    def test_move_after_undo_keeps_redo_and_deleted_node_position(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPointF
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.connect_port("start", "next", None)
        editor.undo()
        editor.cards["affix"].setPos(editor.cards["affix"].pos() + QPointF(55, 30))
        editor.record_change()
        moved = editor.nodes["affix"]["position"][:]
        self.assertTrue(editor.redo_button.isEnabled())
        editor.redo()
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertEqual(editor.nodes["affix"]["position"], moved)
        editor.scene.clearSelection()
        editor.cards["affix"].setSelected(True)
        editor.delete_node()
        editor.undo()
        self.assertEqual(editor.nodes["affix"]["position"], moved)

    def test_automatic_arrangement_does_not_create_history(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QPointF
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setPos(editor.cards["affix"].pos() + QPointF(80, 30))
        editor.record_change()
        editor.arrange()
        self.assertEqual(editor.undo_states, [])
        self.assertFalse(editor.undo_button.isEnabled())

    def test_layout_move_is_saved_without_an_undo_step(self):
        self.load_legacy_affix_plan()
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import QPointF
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setPos(editor.cards["affix"].pos() + QPointF(40, 25))
        editor.record_change()
        self.assertFalse(editor.undo_button.isEnabled())
        self.assertTrue(editor.dirty)
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "layout.json"
            self.assertTrue(editor.save())
            saved = json.loads(editor.path.read_text(encoding="utf-8"))
            self.assertEqual(saved["nodes"]["affix"]["position"], editor.nodes["affix"]["position"])
            self.assertFalse(editor.dirty)

    def test_history_buttons_use_compact_icons(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.assertFalse(editor.undo_button.icon().isNull())
        self.assertFalse(editor.redo_button.icon().isNull())
        self.assertEqual(editor.undo_button.width(), 26)
        self.assertEqual(editor.redo_button.width(), 26)

    def test_history_icons_dim_when_unavailable(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        for button in (editor.undo_button, editor.redo_button):
            normal = button.icon().pixmap(QSize(16, 16), QIcon.Mode.Normal).toImage()
            disabled = button.icon().pixmap(QSize(16, 16), QIcon.Mode.Disabled).toImage()
            def brightest(image):
                return max(image.pixelColor(x, y).value() for x in range(image.width())
                           for y in range(image.height()) if image.pixelColor(x, y).alpha())
            self.assertLess(brightest(disabled), brightest(normal))
            self.assertFalse(button.isEnabled())
        editor.add_node("keep")
        self.assertTrue(editor.undo_button.isEnabled())
        self.assertFalse(editor.redo_button.isEnabled())
        editor.undo()
        self.assertFalse(editor.undo_button.isEnabled())
        self.assertTrue(editor.redo_button.isEnabled())

    def test_deleted_node_and_its_connections_can_be_restored(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        editor.delete_node()
        self.assertNotIn("boss", editor.nodes)
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "boss")
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")
        editor.redo()
        self.assertNotIn("boss", editor.nodes)

    def test_reorder_and_name_edits_can_be_undone(self):
        from PySide6.QtCore import QModelIndex
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        self.assertTrue(editor.conditions.model().moveRow(QModelIndex(), 0, QModelIndex(), 2))
        self.app.processEvents()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], "能量逃逸")
        editor.undo()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], "后台熄火")
        editor.rename("新的方案名")
        editor.undo()
        self.assertEqual(editor.plan["name"], "词条方案")
        self.assertEqual(editor.name.text(), "词条方案")

    def test_right_click_wire_offers_disconnect(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        edge = editor.edges["start", "next"][1]
        point = editor.canvas.mapFromScene(edge.path().pointAtPercent(0.5))
        viewport = editor.canvas.viewport()

        def choose():
            menu = self.app.activePopupWidget()
            try:
                menu.setActiveAction(next(action for action in menu.actions() if action.text() == "断开连接"))
                QTest.keyClick(menu, Qt.Key.Key_Return)
            finally:
                menu.close()

        QTimer.singleShot(0, choose)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        self.app.sendEvent(viewport, event)
        self.app.processEvents()
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertIn("affix", editor.nodes)

    def test_wire_inspector_treats_environment_name_as_plain_text(self):
        from PySide6.QtCore import Qt
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "环境", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment", "branches": [
                {"mode": "present", "target": "<b>自定义</b>", "next": "keep"}], "otherwise": None},
            "keep": {"kind": "keep"}}}, None)
        editor.edges["env", 0][1].setSelected(True)
        self.assertEqual(editor.selection.textFormat(), Qt.TextFormat.PlainText)
        self.assertIn("<b>自定义</b>", editor.selection.text())

    def test_empty_condition_node_add_link_opens_branch_editor(self):
        self.load_legacy_affix_plan()
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from opening_editor import AddCondition
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        item = next(child for child in editor.cards["affix"].childItems() if isinstance(child, AddCondition))
        point = editor.canvas.mapFromScene(item.mapToScene(item.boundingRect().center()))
        with patch.object(editor, "add_branch") as add:
            QTest.mouseClick(editor.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.app.processEvents()
        add.assert_called_once_with()
        self.assertEqual(editor.selected(), "affix")

    def test_closing_after_adding_starred_step_still_asks_after_autosave(self):
        from PySide6.QtCore import QPoint, QTimer
        from PySide6.QtTest import QSignalSpy
        from opening_editor import NextMenu
        self.window.show_opening_editor()
        editor = self.window.opening_editor

        def choose(menu, position):
            return next(a for a in menu.actions() if a.text().endswith("★"))

        timer = self.window.library.timer
        timer.setInterval(50)
        with patch.object(NextMenu, "exec", choose):
            editor.port_menu("start", "next", QPoint())
        self.assertEqual(editor.nodes[editor.nodes["start"]["next"]]["kind"], "affix")
        self.assertTrue(timer.isActive())
        self.assertTrue(QSignalSpy(timer.timeout).wait(2500))
        self.assertTrue(self.window.library.draft.exists())
        prompts = []

        def cancel():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                prompts.append(dialog.text())
                dialog.button(QMessageBox.StandardButton.Cancel).click()

        QTimer.singleShot(0, self.window, cancel)
        self.assertFalse(self.window.close())
        self.assertEqual(prompts, ["要保存当前方案吗？"])
        self.assertTrue(self.window.library.draft.exists())
        editor.undo()
        with patch("opening_editor.QMessageBox.question") as question:
            self.assertTrue(self.window.close())
            question.assert_not_called()

    def test_closing_main_window_honors_editor_draft(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.rename("未保存")
        with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.window.close())
            self.assertEqual(editor.plan["name"], "未保存")
        with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.window.close())

    def preview_text(self):
        from PySide6.QtWidgets import QDialog, QTextBrowser
        editor = self.window.opening_editor
        dialogs = []
        with patch.object(QDialog, "exec", lambda dialog: dialogs.append(dialog)):
            editor.preview_action.trigger()
        dialog, = dialogs
        self.assertEqual(dialog.windowTitle(), "方案预览")
        view = dialog.findChild(QTextBrowser, "allSteps")
        self.assertTrue(view.isReadOnly())
        return view.toPlainText()

    def test_new_shop_modes_in_canvas_and_preview(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QComboBox, QDialog, QListWidget
        from opening_preview import route_html
        from flow.opening_rules import validate
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "买白露", "nodes": {
            "start": {"kind": "start", "next": "shop"},
            "shop": {"kind": "shop", "branches": [], "otherwise": None},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["shop"].setSelected(True)

        def choose(dialog):
            box = dialog.findChild(QComboBox, "purchasePolicy")
            self.assertEqual(box.currentText(), "必须买够")
            box.setCurrentIndex(box.findData(policy))
            choices = dialog.findChild(QListWidget, "ownedChoices")
            choices.setCurrentItem(choices.findItems("白露", Qt.MatchFlag.MatchExactly)[0])
            return True

        for policy in ("required", "best_effort"):
            with patch.object(QDialog, "exec", choose):
                if policy == "required":
                    editor.add_branch()
                    editor.connect_port("shop", 0, "keep")
                else:
                    editor.edit_condition(0)
            validate(editor.plan, editor.icons)
            self.assertEqual(set(editor.cards["shop"].ports), {0})
            html, links = route_html(editor.plan, editor.icons, editor.branch_label, {})
            self.assertEqual(("shop", "restart") in links, policy == "required")
            self.assertIn("必须买够" if policy == "required" else "尽量购买", html)
            if policy == "required":
                html, _ = route_html(editor.plan, editor.icons, editor.branch_label, {"shop": "restart"})
                self.assertIn("放弃本局", html)

    def test_shop_legacy_wiring_survives_cancel_switch_and_undo(self):
        from PySide6.QtWidgets import QComboBox, QDialog
        from flow.opening_rules import validate
        from test_opening_rules import plan
        editor = self.window.opening_editor
        data = plan()
        data["nodes"]["boss"].update(kind="shop", branches=[
            dict(target="白露", mode="present", quantity=10, refresh_limit=3, next="keep")])
        editor.load_plan(data, None)
        editor.cards["boss"].setSelected(True)

        def switch(dialog):
            box = dialog.findChild(QComboBox, "purchasePolicy")
            self.assertEqual(box.currentData(), "wired")
            box.setCurrentIndex(box.findData("best_effort"))
            return accept

        with patch.object(QDialog, "exec", switch):
            accept = False
            editor.edit_condition(0)
            self.assertEqual(editor.nodes["boss"]["otherwise"], "restart")
            self.assertFalse(editor.dirty)
            accept = True
            editor.edit_condition(0)
        self.assertNotIn("restart", editor.nodes)
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")
        validate(editor.plan, editor.icons)
        editor.undo()
        self.assertEqual(editor.nodes["boss"]["otherwise"], "restart")
        validate(editor.plan, editor.icons)

    def test_shop_editor_and_simulated_route(self):
        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtWidgets import QDialog, QListWidget, QSpinBox
        from opening_preview import route_view
        from test_opening_rules import plan

        editor = self.window.opening_editor
        data = plan()
        data["nodes"]["boss"].update(kind="shop", branches=[])
        editor.load_plan(data, None)
        editor.cards["boss"].setSelected(True)

        def choose(dialog):
            choices = dialog.findChild(QListWidget, "ownedChoices")
            choices.setCurrentItem(choices.findItems("白露", Qt.MatchFlag.MatchExactly)[0])
            quantity = dialog.findChild(QSpinBox, "quantity")
            limit = dialog.findChild(QSpinBox, "refreshLimit")
            self.assertEqual((quantity.value(), limit.value()), (1, 0))
            quantity.setValue(2)
            limit.setValue(3)
            return True

        with patch.object(QDialog, "exec", choose):
            editor.add_branch()
        order, = editor.nodes["boss"]["branches"]
        self.assertEqual((order["target"], order["quantity"], order["refresh_limit"]), ("白露", 2, 3))
        order["next"] = "keep"
        self.assertIn("买够 白露 × 2", self.preview_text())
        view = route_view(editor.plan, editor.icons, editor.branch_label)
        self.assertIn("程序会选择当前列表的第一项", view.toPlainText())
        self.assertIn("停在1-1 备战", view.toPlainText())
        self.assertIn("最多刷新 3 次，免费和付费刷新都计次", view.toPlainText())
        view.anchorClicked.emit(QUrl("route:1"))
        self.assertIn("放弃本局", view.toPlainText())
        self.assertNotIn("停在1-1", view.toPlainText())
        view.deleteLater()
        self.assertTrue(editor.add_condition.isHidden())
        self.assertFalse(editor.edit_purchase.isHidden())
        editor.remove_branch()
        self.assertEqual(editor.nodes["boss"]["branches"], [])
        self.assertIn("设置购买目标", editor.add_empty_condition.text())

    def test_route_environment_only_when_needed(self):
        from opening_preview import route_html
        from test_opening_rules import plan
        editor = self.window.opening_editor
        data = plan()
        data["nodes"]["boss"].update(kind="environment_select", branches=[
            {"target": "蓝海", "mode": "present", "next": "keep"}])
        for selection, default in ((0, False), ("otherwise", True)):
            html, _ = route_html(data, editor.icons, editor.branch_label, {"boss": selection})
            self.assertEqual("程序会选择当前列表的第一项" in html, default)
        data = plan()
        html, _ = route_html(data, editor.icons, editor.branch_label, {})
        self.assertIn("停在首领信息页", html)
        self.assertNotIn("程序会选择当前列表的第一项", html)

    def test_preview_describes_actions_before_battle_and_on_each_exit(self):
        from opening_preview import route_html, render_plan
        from test_opening_rules import plan
        editor = self.window.opening_editor
        data = plan()
        nodes = data["nodes"]
        nodes["boss"].update(kind="environment", branches=[
            {"target": "蓝海", "mode": "present", "next": "battle"}], otherwise="keep")
        nodes["battle"] = {"kind": "advance_1_3", "next": "keep"}
        del nodes["restart"]
        html, _ = route_html(data, editor.icons, editor.branch_label, {})
        self.assertLess(html.index("只检查了候选"), html.index("确认入场"))
        self.assertLess(html.index("确认入场"), html.index("1-1 → 1-2 → 1-3"))
        self.assertIn("投资策略，选第 2 项", html)
        self.assertIn("不自动合成装备", html)
        other, _ = route_html(data, editor.icons, editor.branch_label, {"boss": "otherwise"})
        self.assertIn("停在投资环境页，不选择投资环境", other)
        self.assertNotIn("确认入场", other)
        overview = render_plan(data, editor.icons, editor.branch_label)
        self.assertEqual(overview.count("当前列表的第一项"), 1)
        self.assertIn("停在投资环境页，不选择投资环境", overview)

    def test_default_environment_is_explained_once_at_first_board_action(self):
        from opening_preview import route_html, render_plan
        from test_opening_rules import plan
        editor = self.window.opening_editor
        data = plan()
        nodes = data["nodes"]
        nodes["boss"].update(kind="shop", branches=[
            dict(target="白露", mode="present", quantity=2, refresh_limit=0, next="battle")])
        nodes["battle"] = {"kind": "advance_1_2", "next": "keep"}
        for text in (route_html(data, editor.icons, editor.branch_label, {})[0],
                     render_plan(data, editor.icons, editor.branch_label)):
            self.assertEqual(text.count("当前列表的第一项"), 1)
            self.assertIn("未指定投资环境", text)
            self.assertIn("只看当前货架，不刷新", text)
        nodes["boss"].update(kind="environment_select", branches=[
            dict(target="蓝海", mode="present", next="battle")])
        hit, _ = route_html(data, editor.icons, editor.branch_label, {})
        self.assertIn("先点中央卡片", hit)
        self.assertNotIn("当前列表的第一项", hit)
        miss, _ = route_html(data, editor.icons, editor.branch_label, {"boss": "otherwise"})
        self.assertIn("刷新次数已用尽", miss)
        self.assertIn("放弃本局前要先进入备战", miss)
        self.assertNotIn("先点中央卡片", miss)
        overview = render_plan(data, editor.icons, editor.branch_label)
        self.assertLess(overview.index("先点中央卡片"), overview.index("刷新次数用尽仍未命中"))
        self.assertEqual(overview.count("当前列表的第一项"), 1)
        self.assertIn("走这条路线时，刷新次数已用尽", overview)
        nodes["boss"]["branches"][0]["target"] = "<b>新环境</b>"
        self.assertIn("&lt;b&gt;新环境&lt;/b&gt;", route_html(data, editor.icons, editor.branch_label, {})[0])

    def test_direct_restart_enters_board_before_withdrawal(self):
        from opening_preview import route_html, render_plan
        editor = self.window.opening_editor
        data = {"name": "重开", "version": 1, "nodes": {
            "start": {"kind": "start", "next": "again"}, "again": {"kind": "restart"}}}
        for text in (route_html(data, editor.icons, editor.branch_label, {})[0],
                     render_plan(data, editor.icons, editor.branch_label)):
            self.assertIn("放弃本局前要先进入备战", text)
            self.assertNotIn("跳过此判断", text)

    def test_preview_reads_unsaved_plan_without_input_or_changes(self):
        from copy import deepcopy
        from test_opening_rules import plan
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.name.setText("<b>当前草稿</b>")
        editor.rename(editor.name.text())
        before = deepcopy(editor.plan)
        self.cli.reset_mock()
        text = self.preview_text()
        self.assertIn("<b>当前草稿</b>", text)
        self.assertLess(text.index("后台熄火"), text.index("能量逃逸"))
        self.assertIn("如果词条包含「后台熄火」 → 保留开局", text)
        self.assertIn("其他情况 → 重开", text)
        self.assertEqual(editor.plan, before)
        self.cli.assert_not_called()

    def test_preview_shared_steps_refresh_and_equipment(self):
        from test_opening_rules import plan
        data = plan()
        nodes = data["nodes"]
        for branch in nodes["boss"]["branches"]:
            branch["next"] = "choose"
        nodes["choose"] = {"kind": "environment_select", "branches": [
            {"target": "<经济过热>", "mode": "present", "next": "two"}], "otherwise": "restart"}
        nodes["two"] = {"kind": "advance_1_2", "next": "gear"}
        nodes["gear"] = {"kind": "equipment_owned", "branches": [
            {"target": "roller_skates", "mode": "absent", "next": "restart"}], "otherwise": "keep"}
        self.window.opening_editor.load_plan(data, None)
        text = self.preview_text()
        self.assertEqual(text.count("转到第 3 步"), 2)
        self.assertEqual(text.count("选中「<经济过热>」"), 1)
        self.assertIn("刷新次数用尽仍未命中 → 重开", text)
        self.assertIn("到达 1-2 备战后", text)
        self.assertIn("未获得「轮滑鞋」", text)

    def test_preview_invalid_graph_reports_error(self):
        from opening_preview import render_plan
        from test_opening_rules import plan
        editor = self.window.opening_editor
        for missing in ("start", "keep"):
            data = plan()
            del data["nodes"][missing]
            self.assertIn("草稿暂不能运行", render_plan(data, editor.icons, editor.branch_label))

    def test_preview_all_restart_skips_judgment(self):
        from test_opening_rules import plan
        data = plan()
        data["nodes"]["boss"]["branches"][0]["next"] = "restart"
        data["nodes"]["boss"]["otherwise"] = "keep"
        self.window.opening_editor.load_plan(data, None)
        self.assertIn("其他情况 → 保留开局", self.preview_text())
        del data["nodes"]["keep"]
        data["nodes"]["boss"]["otherwise"] = "restart"
        self.window.opening_editor.load_plan(data, None)
        text = self.preview_text()
        self.assertIn("跳过此判断", text)
        self.assertNotIn("后台熄火", text)

    def test_node_editor_is_initial_view_without_quick_reroll(self):
        from PySide6.QtWidgets import QDialog, QPushButton
        from test_opening_rules import plan
        self.window.show()
        self.app.processEvents()
        self.assertTrue(self.window.opening_editor.isVisible())
        self.assertTrue(self.window.opening_editor.canvas.isVisible())
        self.assertFalse(hasattr(self.window, "quick_dialog"))
        labels = {button.text().rstrip("….") for button in self.window.centralWidget().findChildren(QPushButton)}
        self.assertFalse({"快捷刷局", "离线演练"} & labels)
        menu = next(a.menu() for a in self.window.menuBar().actions() if a.text().startswith("工具"))
        actions = {a.text(): a for a in menu.actions()}
        self.assertNotIn("快捷刷局…", actions)
        self.window.opening_editor.load_plan(plan(), None)
        self.assertTrue(actions["预览"].isEnabled())
        with patch.object(QDialog, "exec", return_value=0) as dialog:
            actions["预览"].trigger()
            dialog.assert_called_once()

    def test_opening_editor_multiple_selection_disables_node_actions(self):
        self.load_legacy_affix_plan()
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.open_inspector("affix")
        self.assertTrue(editor.delete_button.isVisible())
        editor.cards["start"].setSelected(True)
        self.assertFalse(editor.delete_button.isVisible())
        self.assertFalse(editor.branch_controls.isVisible())

    def test_dragging_empty_canvas_pans_at_fit_and_minimum_zoom(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.app.processEvents()
        editor = self.window.opening_editor
        canvas = editor.canvas
        viewport = canvas.viewport()
        positions = {key: node["position"][:] for key, node in editor.nodes.items()}

        for factor in (1, 0.01):
            canvas.zoom(factor)
            self.app.processEvents()
            point = QPoint(20, 20)
            self.assertIsNone(canvas.itemAt(point))
            before = canvas.mapToScene(viewport.rect().center())
            for _ in range(12):
                QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=point)
                QTest.mouseMove(viewport, point + QPoint(100, 80), delay=10)
                QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=point + QPoint(100, 80))
            after = canvas.mapToScene(viewport.rect().center())
            self.assertLess(after.x(), before.x() - 800 / canvas.transform().m11())
            self.assertLess(after.y(), before.y() - 600 / canvas.transform().m11())
        self.assertEqual(positions, {key: node["position"] for key, node in editor.nodes.items()})
        self.assertFalse(editor.dirty)

    def test_mouse_wheel_zooms_canvas_without_control_key(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        self.window.show_opening_editor()
        self.app.processEvents()
        canvas = self.window.opening_editor.canvas
        viewport = canvas.viewport()
        position = QPointF(viewport.rect().center())
        global_position = QPointF(viewport.mapToGlobal(position.toPoint()))

        def wheel(delta):
            event = QWheelEvent(position, global_position, QPoint(), QPoint(0, delta),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            self.app.sendEvent(viewport, event)

        initial = canvas.transform().m11()
        wheel(120)
        self.assertAlmostEqual(canvas.transform().m11(), initial * 1.2)
        wheel(-120)
        self.assertAlmostEqual(canvas.transform().m11(), initial)
        for _ in range(8):
            wheel(15)
        self.assertAlmostEqual(canvas.transform().m11(), initial * 1.2)
        wheel(-240)
        self.assertAlmostEqual(canvas.transform().m11(), initial / 1.2)
        wheel(120)
        wheel(0)
        self.assertAlmostEqual(canvas.transform().m11(), initial)
        for _ in range(50):
            wheel(120)
        self.assertAlmostEqual(canvas.transform().m11(), 2.5)
        for _ in range(100):
            wheel(-120)
        self.assertAlmostEqual(canvas.transform().m11(), canvas.minimum_scale)

    def test_overview_enlarges_text_without_moving_ports_or_covering_stats(self):
        from test_logic import plan
        from flow.opening_stats import empty, record
        editor = self.window.opening_editor
        scheme = plan()
        scheme["nodes"]["gate"].update(kind="count", threshold=1, op="ge")
        editor.load_plan(scheme, None)
        stats = empty(editor.plan)
        record(stats, "check", 3100, ["yes"])
        editor.statistics = stats
        editor.show_counts()
        canvas = editor.canvas
        canvas.zoom(1 / canvas.transform().m11())
        card = editor.cards["check"]
        row = card.rows["yes"][0]
        original = row.sceneBoundingRect()
        port = card.ports["yes"].scenePos()
        canvas.zoom(0.4)
        self.assertGreater(row.sceneBoundingRect().height(), original.height() * 1.4)
        self.assertEqual(port, card.ports["yes"].scenePos())
        gate = editor.cards["gate"]
        self.assertFalse(gate.caption.sceneBoundingRect().intersects(gate.badge.sceneBoundingRect()))
        self.assertLess(row.sceneBoundingRect().bottom(), card.rows["no"][0].sceneBoundingRect().top())
        for item in editor.cards.values():
            self.assertFalse(item.heading.sceneBoundingRect().intersects(item.badge.sceneBoundingRect()))
        editor.rebuild()
        row = editor.cards["check"].rows["yes"][0]
        self.assertGreater(row.scale(), 1)
        editor.zoom_label.click()
        self.assertEqual(row.sceneBoundingRect(), original)
        self.assertFalse(editor.dirty)

    def test_fit_keeps_wide_plan_inside_the_viewport(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        editor.nodes.update({f"keep-{i}": {"kind": "keep"} for i in range(35)})
        editor.arrange()
        width = editor.canvas.mapFromScene(editor.scene.itemsBoundingRect()).boundingRect().width()
        self.assertLessEqual(width, editor.canvas.viewport().width())
        fitted = editor.canvas.transform().m11()
        editor.canvas.zoom(3)
        editor.canvas.zoom(0.1)
        self.assertAlmostEqual(editor.canvas.transform().m11(), fitted)

    def test_growing_a_node_expands_the_scrollable_canvas(self):
        self.load_legacy_affix_plan()
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.nodes["affix"]["branches"].extend(
            {"mode": "present", "target": "后台熄火", "next": None} for _ in range(8))
        editor.changed("affix")
        self.assertTrue(editor.scene.sceneRect().contains(editor.cards["affix"].sceneBoundingRect()))
