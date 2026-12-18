"""使用临时凭据和模拟 SMTP，不访问真实邮箱或游戏。"""
from dataclasses import replace
import os
from pathlib import Path
import smtplib
import ssl
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from gui import Window
from mail_notify import Account, Delivery, compose
from notification_settings import NotificationSettings

ACCOUNT = Account("smtp.example.org", 465, False, "sender@example.org", "private-test-code")


class MailTests(unittest.TestCase):
    def test_ssl_and_starttls_before_login(self):
        for tls, port in ((False, 465), (True, 587)):
            account = replace(ACCOUNT, starttls=tls, port=port)
            message = compose(account, "刷取完成", "保留", None)
            with patch("mail_notify.smtplib.SMTP_SSL") as secure, patch("mail_notify.smtplib.SMTP") as plain:
                client = plain if tls else secure
                smtp = client.return_value
                task = Delivery(account, message)
                task.run()
                self.assertEqual(client.call_args.args, (account.host, port))
                self.assertEqual(client.call_args.kwargs["timeout"], 15)
                context = (smtp.starttls if tls else client).call_args.kwargs["context"]
                self.assertTrue(context.check_hostname)
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertEqual([call[0] for call in smtp.method_calls],
                                 (["starttls"] if tls else []) + ["login", "send_message"])
                smtp.login.assert_called_once_with(account.user, account.password)
                self.assertEqual(message["To"], ACCOUNT.user)

    def test_auth_failure_redacted(self):
        task = Delivery(ACCOUNT, compose(ACCOUNT, "测试", "内容", None))
        result = Mock()
        task.signals.finished.connect(result)
        with patch("mail_notify.smtplib.SMTP_SSL") as secure, self.assertLogs("cw.gui", "WARNING") as logs:
            secure.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, ACCOUNT.password.encode())
            task.run()
        self.assertFalse(result.call_args.args[0])
        self.assertIn("登录邮箱", logs.output[0])
        self.assertIn("535", logs.output[0])
        self.assertNotIn(ACCOUNT.password, str(logs.output) + str(result.call_args))
        secure.return_value.send_message.assert_not_called()

    def test_attachment_is_receipt_only(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            shot = directory / "2.png"
            shot.write_bytes(b"receipt")
            (directory / "3.png").write_bytes(b"other")
            with patch("mail_notify.SCREENSHOTS", directory):
                message = compose(ACCOUNT, "结果", "第 2 局", str(shot))
                self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), b"receipt")
                for path in ("", str(directory / "1.png"), str(directory.parent / "3.png")):
                    with self.assertLogs("cw.gui", "WARNING") as logs:
                        message = compose(ACCOUNT, "结果", "第 2 局", path)
                    self.assertIn("SMTP 附件", logs.output[0])
                    self.assertFalse(list(message.iter_attachments()))
                    self.assertIn("没有可用", message.get_content())

    def test_invalid_mail_addresses(self):
        for value in ("abc", "bad@example.com\nBcc: a@b", "one@a,two@b", "@test"):
            with self.assertRaises(ValueError):
                replace(ACCOUNT, recipient=value).validate()


class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        with patch.object(Window, "run_cli"):
            self.window = Window(workspace_root=self.root)
        self.addCleanup(self.window.close)
        self.settings = self.window.preferences
        self.dialog = NotificationSettings(self.window)
        self.dialog.host.setText(ACCOUNT.host)
        self.dialog.user.setText(ACCOUNT.user)
        self.dialog.password.setText(ACCOUNT.password)

    def test_save_reload_and_clear(self):
        d = self.dialog
        self.assertFalse(d.enabled.isChecked())
        self.assertFalse(d.attach.isChecked())
        d.enabled.setChecked(True)
        d.mode.setCurrentIndex(1)
        self.assertEqual(d.port.value(), 587)
        d.save()
        stored = Path(self.settings.fileName()).read_bytes()
        self.assertNotIn(ACCOUNT.password.encode(), stored)
        self.assertNotIn(ACCOUNT.user.encode(), stored)
        reopened = NotificationSettings(self.window)
        self.assertEqual(reopened.account(), replace(ACCOUNT, starttls=True, port=587))
        reopened.host.insert("x")
        self.assertEqual(reopened.password.text(), "")
        reopened.clear_mail()
        reopened.save()
        self.assertIsNone(Account.read(self.settings))
        self.assertFalse(self.settings.value("smtp/enabled", type=bool))

    def test_test_message_from_draft_background(self):
        d = self.dialog
        d.recipient.setText("test@example.org")
        d.attach.setChecked(True)
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if d.test.isEnabled() else None)
        with patch("mail_notify.smtplib.SMTP_SSL") as secure:
            d.test.click()
            self.assertFalse(d.test.isEnabled())
            timer.start(10)
            QTimer.singleShot(4000, loop, loop.quit)
            loop.exec()
            timer.stop()
            self.assertTrue(d.test.isEnabled())
            self.assertIn("接受", d.feedback.text())
            message = secure.return_value.send_message.call_args.args[0]
            self.assertEqual(message["To"], "test@example.org")
            self.assertFalse(list(message.iter_attachments()))
        self.assertIsNone(Account.read(self.settings))

    def test_independent_channels(self):
        self.settings.setValue("enabled", False)
        d = NotificationSettings(self.window)
        self.assertFalse(d.checks["sound"].isChecked())
        self.dialog.checks["sound"].setChecked(False)
        self.dialog.enabled.setChecked(True)
        self.dialog.save()
        with patch.object(self.window, "toast") as toast, patch.object(self.window, "beep") as beep, patch(
                "gui.QThreadPool") as pool:
            self.window.notify("刷取完成", "结果")
            toast.assert_called_once()
            beep.assert_not_called()
            self.settings.setValue("desktop", False)
            self.window.notify("刷取未完成", "失败", True)
            self.assertEqual(pool.globalInstance.return_value.start.call_count, 2)
            toast.assert_called_once()

    def test_run_receipt_attachment_and_stop(self):
        import json
        from flow.opening_stats import empty
        self.dialog.enabled.setChecked(True)
        self.dialog.attach.setChecked(True)
        self.dialog.checks["desktop"].setChecked(False)
        self.dialog.checks["sound"].setChecked(False)
        self.dialog.save()
        window = self.window
        window.run_editor_path = None
        window.run_paths = [None]
        window.run_name = "测试方案"
        batch = empty(window.opening_editor.plan)
        batch.update(attempts=1, kept=1)
        shot = self.root / "7.png"
        shot.write_bytes(b"run image")
        with patch("mail_notify.SCREENSHOTS", self.root), patch("gui.QThreadPool") as pool, patch(
                "gui.QMessageBox.information"):
            for data in (dict(result="success", statistics=[batch], screenshot=str(shot)),
                         dict(result="failed", reason="stopping")):
                process = Mock()
                process.readAllStandardOutput.return_value = json.dumps(data).encode()
                process.readAllStandardError.return_value = b""
                window.processes["opening-run"] = process
                window.finished("opening-run", 0)
            start = pool.globalInstance.return_value.start
            start.assert_called_once()
            mail = start.call_args.args[0].message
            self.assertEqual(next(mail.iter_attachments()).get_payload(decode=True), b"run image")
            self.assertIn("测试方案", mail.get_body().get_content())
            self.assertIn("本次 1 局", mail.get_body().get_content())
        window.opening_editor.dirty = False
        window.library.timer.stop()

    def test_encrypt_failure_prevents_save(self):
        self.dialog.enabled.setChecked(True)
        with patch("mail_notify.protect", side_effect=OSError("error")), self.assertLogs("cw.gui", "ERROR") as logs:
            self.dialog.save()
        self.assertIn("加密配置失败", logs.output[0])
        self.assertFalse(self.settings.contains("smtp/enabled"))

    def test_write_failure_keeps_settings_open(self):
        from PySide6.QtCore import QSettings
        self.settings.setValue("desktop", True)
        self.dialog.checks["desktop"].setChecked(False)
        previous = {key: self.settings.value(key) for key in self.settings.allKeys()}
        with patch.object(self.settings, "status", return_value=QSettings.Status.AccessError), self.assertLogs(
                "cw.gui", "ERROR") as logs:
            self.dialog.save()
        self.assertIn("写入失败", logs.output[0])
        self.assertEqual({key: self.settings.value(key) for key in self.settings.allKeys()}, previous)
        self.assertEqual(self.dialog.result(), 0)

    def test_invalid_credentials_report_without_breaking_result(self):
        self.settings.setValue("smtp/account", "broken!")
        self.settings.setValue("smtp/enabled", True)
        self.settings.setValue("enabled", False)
        with self.assertLogs("cw.gui", "ERROR") as logs:
            self.window.notify("刷取完成", "结果")
        self.assertIn("SMTP 读取配置失败", logs.output[0])
        self.assertIn("重新填写", self.window.opening_editor.status.text())
