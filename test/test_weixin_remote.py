"""使用临时方案、模拟微信和游戏服务验证远控，不操作游戏。"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QObject, Signal, QTimer, QEventLoop
from PySide6.QtNetwork import QNetworkReply
import service
from gui import Window
from weixin_remote import milliseconds, screenshot
from test.test_weixin_notify import SESSION


def message(text, key=1, **fields):
    return {"from_user_id": SESSION["user"], "message_type": 1, "message_id": key,
            "create_time_ms": milliseconds(), "context_token": "new-context",
            "item_list": [{"type": 1, "text_item": {"text": text}}], **fields}


class Reply(QObject):
    finished = Signal()

    def abort(self):
        self.finished.emit()

    def error(self):
        return QNetworkReply.NetworkError.NoError

    def attribute(self, key):
        return 200

    def readAll(self):
        return self.body


class RemoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.launch = self.enterContext(patch.object(Window, "launch_cli"))
        self.w = Window(workspace_root=self.root)
        self.addCleanup(self.w.close)
        self.wx = self.w.weixin
        self.wx.save(dict(SESSION, enabled=False))
        self.wx.render()
        self.listener = self.wx.listener
        self.response = Reply()
        self.post = self.enterContext(patch.object(self.listener.network, "post", return_value=self.response))
        self.send = self.enterContext(patch.object(self.wx, "start"))
        self.launch.reset_mock()
        self.plan = self.root / "plan/测试.json"
        self.plan.write_text(json.dumps(dict(version=1, name="测试", nodes={
            "start": dict(kind="start", next="keep"), "keep": dict(kind="keep")})), encoding="utf-8")
        self.assertFalse(self.wx.remote.isChecked())
        self.wx.remote.click()

    def answer(self, text):
        return self.w.remote.answer(text, milliseconds())

    def test_loopback_qt_poll_and_restore(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from urllib.request import Request
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"msgs": [message("状态")], "get_updates_buf": "done"}).encode())

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, args=(0.05,))
            worker.start()
            try:
                req = Request(f"http://127.0.0.1:{server.server_port}/", b'{"get_updates_buf":""}',
                              {"Content-Type": "application/json"})
                loop = QEventLoop()
                with patch("weixin_remote.build_request", return_value=req):
                    second = Window(workspace_root=self.root)
                    self.addCleanup(second.close)
                    with patch.object(second.weixin, "start") as send:
                        second.weixin.listener.command.connect(lambda *_: loop.quit())
                        QTimer.singleShot(3000, loop, loop.quit)
                        loop.exec()
                        self.assertEqual(received, [{"get_updates_buf": ""}])
                        self.assertIn("没有刷取任务", send.call_args.args[1])
                        self.assertEqual(second.weixin.account["cursor"], "done")
                        second.weixin.remote.click()
            finally:
                server.shutdown()
                worker.join()

    def test_shutdown_cancels_verification(self):
        self.wx.remote.click()
        with patch("weixin_notify.QThreadPool"):
            type(self.wx).start(self.wx, "刷新会话")
            task = self.wx.pending
            self.w.close()
        self.assertTrue(task.cancelled.is_set())
        self.assertIsNone(self.wx.pending)

    def test_shutdown_drains_notification_workers_before_qt_teardown(self):
        import gui
        with patch("gui.require_admin"), patch("gui.QApplication") as app, patch("gui.Window"), patch(
                "gui.ctypes.windll"), patch("gui.logging.basicConfig"), patch("gui.QThreadPool") as pool:
            app.return_value.exec.return_value = 0
            self.assertEqual(gui.main(), 0)
            pool.globalInstance.return_value.waitForDone.assert_called_once()

    def test_received_and_cancel(self):
        self.response.body = json.dumps({"msgs": [message("帮助")], "get_updates_buf": "new"}).encode()
        self.response.finished.emit()
        self.send.assert_called_once()
        self.assertIn("运行 1", self.send.call_args.args[1])
        self.assertEqual(self.wx.account["cursor"], "new")
        self.assertEqual(self.wx.account["context"], "new-context")
        self.assertTrue(self.listener.timer.isActive())
        self.wx.remote.click()
        self.assertFalse(self.listener.timer.isActive())
        self.assertFalse(self.wx.account["remote"])

    def test_clock_skew_and_reply_logging(self):
        from weixin_notify import Task
        now = milliseconds()
        with patch("weixin_remote.milliseconds", return_value=now), self.assertLogs("cw.gui.weixin", "INFO") as logs:
            self.listener.consume({"msgs": [
                message("帮助", create_time_ms=now + 860),
                message("方案", 2, create_time_ms=now + 3001)]})
            self.send.assert_called_once()
            with patch.object(Task, "deliver"):
                Task("回复", self.wx.account, "private").run()
        report = " ".join(logs.output)
        self.assertIn("-860ms", report)
        self.assertIn("时间超出监听范围", report)
        self.assertIn("已接受远控回复", report)
        for value in ("帮助", "方案", "private", "new-context"):
            self.assertNotIn(value, report)

    def test_ignore_late_replies_and_stale_messages(self):
        now = milliseconds()
        self.listener.consume({"msgs": [
            message("方案", from_user_id="other"), message("状态", group_id="group"),
            message("停止", message_type=2), message("停止", create_time_ms=now-91000),
            message("停止", delete_time_ms=now), message("停止", context_token=""),
            message("停止", create_time_ms=self.listener.since-1),
            message("方案"), message("运行 1")]})
        self.assertEqual(self.send.call_count, 1)
        self.listener.consume({"msgs": [message("运行 1")]})
        self.launch.assert_not_called()
        self.response.body = json.dumps({"msgs": [message("运行 1", 2)]}).encode()
        self.wx.remote.click()
        self.launch.assert_not_called()
        self.assertFalse(self.listener.active)

    def test_api_failure_stops_and_redacts(self):
        self.response.body = b'{"ret":-2,"errmsg":"secret"}'
        with self.assertLogs("cw.gui", "ERROR") as logs:
            self.response.finished.emit()
        self.assertIn("ret=-2", logs.output[0])
        self.assertNotIn("secret", logs.output[0])
        self.assertFalse(self.listener.active)
        self.assertFalse(self.wx.account["remote"])

    def test_cursor_failure_never_runs(self):
        self.answer("方案")
        self.response.body = json.dumps({"msgs": [message("运行 1")]}).encode()
        with patch.object(self.wx, "save", return_value=False), self.assertLogs("cw.gui", "ERROR"):
            self.response.finished.emit()
        self.launch.assert_not_called()
        self.assertFalse(self.listener.active)

    def test_run_stop_and_restart(self):
        self.assertIn("编号", self.answer("运行 1"))
        self.assertIn("1. 测试", self.answer("方案"))
        self.assertIn("已请求", self.answer("运行 1"))
        self.launch.assert_called_once_with("connect-game", ["connect-game"])
        self.assertTrue(self.w.opening_plan_path.exists())
        self.assertIn("测试", self.answer("状态"))
        self.assertIn("取消", self.answer("停止"))
        self.assertIsNone(self.w.opening_plan_path)
        self.answer("运行 1")
        self.w.pending_game_action = None
        self.w.processes["opening-run"] = Mock()
        self.assertIn("正在执行", self.answer("运行 1"))
        self.assertIn("没有可停止", self.w.remote.answer("停止", self.w.remote.started - 1))
        self.assertIn("请求停止", self.answer("停止"))
        self.launch.assert_called_with("stop", ["stop"])
        self.w.processes.clear()
        self.w.release_controls("opening-run")
        self.assertTrue(self.listener.active)
        self.answer("方案")
        self.assertIn("已请求", self.answer("运行1"))
        self.wx.remote.click()
        self.assertIsNone(self.w.pending_game_action)
        self.assertIsNone(self.w.opening_plan_path)

    def test_remote_completion_replies_once_without_modal(self):
        self.answer("方案")
        self.answer("运行 1")
        self.w.pending_game_action = None
        process = Mock()
        process.readAllStandardOutput.return_value = b'{"result":"success","message":"done"}'
        process.readAllStandardError.return_value = b""
        self.w.processes["opening-run"] = process
        with patch("gui.QMessageBox.information") as info, patch.object(self.w, "notify"):
            self.w.finished("opening-run", 0)
        info.assert_not_called()
        self.send.assert_called_once_with("回复", "刷取完成 · done")
        self.assertFalse(self.w.remote.from_chat)
        self.assertIsNone(self.w.opening_plan_path)

    def test_unfinished_plan_reports_node_before_connecting(self):
        plan = json.loads(self.plan.read_text(encoding="utf-8"))
        plan["nodes"]["start"]["next"] = None
        self.plan.write_text(json.dumps(plan), encoding="utf-8")
        self.answer("方案")
        with self.assertLogs("cw.gui", "WARNING") as logs:
            self.w.remote.handle("运行 1", milliseconds())
        self.assertIn("「测试」未启动", self.send.call_args.args[1])
        self.assertIn("下一步", self.send.call_args.args[1])
        self.assertIn("校验失败", logs.output[0])
        self.assertIn("未连接", logs.output[0])
        self.launch.assert_not_called()
        self.assertIsNone(self.w.opening_plan_path)

    def test_stats_invalid_command_changed_list(self):
        self.w.remote.stats = "本次 3 局"
        self.assertEqual(self.answer("统计"), "本次 3 局")
        self.answer("方案")
        self.answer("运行 ../x.json")
        (self.plan.parent / "a.json").write_text("{}")
        self.assertIn("变化", self.answer("运行 1"))
        self.launch.assert_not_called()

    def test_screen_from_current_run_and_idle(self):
        shot = self.root / "1.png"
        shot.write_bytes(b"image")
        with patch("mail_notify.SCREENSHOTS", self.root), patch.object(service, "status") as status, patch.object(
                service, "request", return_value={"result": "success", "screenshot": str(shot)}) as request:
            status.return_value = dict(connected=True, operation="opening-run")
            self.assertIsNone(screenshot()[1])
            status.return_value["opening_screenshot"] = str(shot)
            text, image = screenshot()
            self.assertIn("非实时", text)
            self.assertEqual(image, b"image")
            request.assert_not_called()
            status.return_value = dict(connected=True, operation=None)
            self.assertEqual(screenshot()[1], b"image")
            request.assert_called_once_with("screenshot")

    def test_session_discards_previous_picture(self):
        session = service.Session(1, "framepool")
        with patch.object(service, "RUNTIME", self.root), patch("PIL.Image.fromarray"):
            def run():
                self.assertNotIn("opening_screenshot", session.status())
                session.save_image(MockArray())
                self.assertIn("opening_screenshot", session.status())
                return {"result": "success"}
            session.run("opening-run", run)
            self.assertNotIn("opening_screenshot", session.status())


class MockArray:
    shape = (2, 2, 3)

    def __getitem__(self, key):
        return self
