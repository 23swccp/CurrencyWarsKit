"""微信设置集成测试，使用真实 DPAPI、临时工作区和模拟微信接口。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from gui import Window
from weixin_notify import WeixinDialog

ACCOUNT = dict(user="sample-owner", token="sample-access-token", base="https://ilinkai.weixin.qq.com",
               cursor="")
SESSION = dict(ACCOUNT, context="sample-context", enabled=True, attach=False)


class WeixinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(Window, "run_cli"))
        self.window = Window(workspace_root=self.root)
        self.addCleanup(self.window.close)
        self.dialog = self.window.weixin

    def wait(self):
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if not self.dialog.tasks else None)
        timer.start(10)
        QTimer.singleShot(3500, loop, loop.quit)
        loop.exec()
        self.assertFalse(self.dialog.tasks)

    def test_binding_restore_test_and_remove(self):
        d = self.dialog
        msg = {"from_user_id": ACCOUNT["user"], "message_type": 1, "context_token": SESSION["context"],
               "item_list": [{"type": 1, "text_item": {"text": "100000"}}]}
        responses = [{"qrcode": "qr-id", "qrcode_img_content": "qr-content"},
                     {"status": "confirmed", "ilink_user_id": ACCOUNT["user"], "bot_token": ACCOUNT["token"]},
                     {"msgs": [msg], "get_updates_buf": "cursor"}]
        with patch("weixin_probe.request", side_effect=responses), patch("weixin_probe.secrets.randbelow", return_value=0):
            d.bind.click()
            self.wait()
        self.assertTrue(d.test.isEnabled())
        self.assertFalse(d.enabled.isChecked())
        d.enabled.click()
        d.attach.click()
        for key in ("user", "token", "context"):
            self.assertNotIn(SESSION[key].encode(), d.path.read_bytes())
        with patch("weixin_probe.request", return_value={}) as api:
            second = Window(workspace_root=self.root)
            self.addCleanup(second.close)
            self.dialog = second.weixin
            api.assert_not_called()
            self.assertTrue(self.dialog.enabled.isChecked())
            self.assertTrue(self.dialog.attach.isChecked())
            self.dialog.test.click()
            self.wait()
            api.assert_called_once()
            self.assertEqual(api.call_args.args[2]["msg"]["context_token"], SESSION["context"])
            self.assertEqual(api.call_args.args[3], ACCOUNT["token"])
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                self.dialog.clear.click()
            self.assertFalse(d.path.exists())
            self.assertIsNone(self.dialog.account)

    def test_cancel_discards_late_login(self):
        d = self.dialog
        d.save(SESSION)
        with patch("weixin_notify.QThreadPool") as pool:
            d.bind.click()
            task = d.pending
            d.reject()
            task.done.emit(ACCOUNT, "")
            self.assertEqual(d.account, SESSION)
            self.assertEqual(pool.globalInstance.return_value.start.call_count, 1)

    def test_interrupted_verification_refresh_without_login(self):
        d = self.dialog
        with patch("weixin_notify.Task.bind", return_value=ACCOUNT), patch(
                "weixin_notify.Task.verify", side_effect=TimeoutError), self.assertLogs("cw.gui", "ERROR") as logs:
            d.bind.click()
            self.wait()
        self.assertIn("TimeoutError", logs.output[0])
        self.dialog = WeixinDialog(d.path.parent, self.window)
        self.dialog.restore()
        self.assertFalse(self.dialog.test.isEnabled())
        self.assertTrue(self.dialog.refresh.isEnabled())
        with patch("weixin_notify.Task.verify", return_value=(SESSION, "000000")), patch(
                "weixin_notify.Task.bind") as login:
            self.dialog.refresh.click()
            self.wait()
            login.assert_not_called()
        self.assertTrue(self.dialog.test.isEnabled())

    def test_receipt_delivery_and_independent_switch(self):
        d = self.dialog
        d.save(dict(SESSION, attach=True))
        d.render()
        self.window.preferences.setValue("enabled", False)
        shot = self.root / "1.png"
        shot.write_bytes(b"receipt")
        with patch("mail_notify.SCREENSHOTS", self.root), patch("weixin_notify.Task.deliver") as deliver:
            self.window.notify("刷取完成", "保留", screenshot=str(shot))
            self.wait()
            self.assertEqual(deliver.call_args.args[2], b"receipt")
            d.enabled.click()
            self.window.notify("刷取完成", "保留")
            deliver.assert_called_once()

    def test_unreadable_credentials_and_write_failure(self):
        d = self.dialog
        d.path.parent.mkdir(parents=True, exist_ok=True)
        d.path.write_bytes(b"damaged")
        with self.assertLogs("cw.gui", "ERROR") as logs:
            restored = WeixinDialog(d.path.parent, self.window)
            restored.restore()
        self.assertIn("读取绑定", logs.output[0])
        self.assertFalse(restored.enabled.isEnabled())
        with patch("weixin_notify.protect", side_effect=OSError), self.assertLogs("cw.gui", "ERROR") as logs:
            self.assertFalse(d.save(SESSION))
        self.assertIn("保存绑定", logs.output[0])
        self.assertEqual(d.path.read_bytes(), b"damaged")

    def test_delivery_failure_does_not_log_credentials(self):
        d = self.dialog
        d.save(SESSION)
        with patch("weixin_probe.request", side_effect=OSError(SESSION["token"])), self.assertLogs(
                "cw.gui", "ERROR") as logs:
            d.notify("完成", "测试", None)
            self.wait()
        self.assertIn("发送文字", logs.output[0])
        self.assertNotIn(SESSION["token"], logs.output[0])
