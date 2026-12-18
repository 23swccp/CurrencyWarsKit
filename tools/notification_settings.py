"""全局通知设置。测试使用未保存的表单，不触发游戏操作。"""
import logging

from PySide6.QtCore import QSettings, QThreadPool, Qt, Slot
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSpinBox, QVBoxLayout)

from mail_notify import Account, Delivery, compose

logger = logging.getLogger("cw.gui")


def local_enabled(settings, key):
    return settings.value(key, settings.value("enabled", True, type=bool), type=bool)


def load_account(settings):
    # 防：迁移电脑或用户后，原 Windows 凭据可能无法解密。
    try:
        return Account.read(settings)
    except (OSError, ValueError, TypeError) as error:
        logger.error("SMTP 读取配置失败：%s", type(error).__name__)
        raise ValueError("SMTP 配置读取失败，请重新填写或清空。") from error


class NotificationSettings(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.settings = window.preferences
        self.setWindowTitle("通知设置")
        self.setMinimumWidth(470)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(QLabel("刷到目标或异常中断时通知，手动停止不提醒。"))
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.checks = {}
        for key, name, action in (("desktop", "Windows 托盘通知", window.toast),
                                  ("sound", "提示音", window.beep)):
            row = QHBoxLayout()
            check = self.checks[key] = QCheckBox(name)
            check.setChecked(local_enabled(self.settings, key))
            row.addWidget(check, 1)
            test = QPushButton("测试")
            test.clicked.connect(lambda _, send=action: self.feedback.setText(send("通知测试", "本地通知测试")))
            row.addWidget(test)
            layout.addLayout(row)

        self.enabled = QCheckBox("SMTP 邮件通知")
        self.enabled.setChecked(self.settings.value("smtp/enabled", False, type=bool))
        layout.addWidget(self.enabled)
        form = QFormLayout()
        self.host = QLineEdit()
        self.host.setPlaceholderText("例如 smtp.qq.com")
        form.addRow("SMTP 服务器", self.host)
        self.mode = QComboBox()
        self.mode.addItems(["SSL / TLS", "STARTTLS"])
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(465)
        self.mode.currentIndexChanged.connect(lambda index: self.port.setValue(587 if index else 465))
        row = QHBoxLayout()
        row.addWidget(self.mode, 1)
        row.addWidget(QLabel("端口"))
        row.addWidget(self.port)
        form.addRow("加密方式", row)
        self.user = QLineEdit()
        self.user.setPlaceholderText("同时作为发件人")
        form.addRow("登录邮箱", self.user)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("填写邮箱服务商提供的 SMTP 授权码")
        form.addRow("授权码", self.password)
        self.recipient = QLineEdit()
        self.recipient.setPlaceholderText("留空发给自己")
        form.addRow("收件邮箱", self.recipient)
        layout.addLayout(form)
        self.attach = QCheckBox("附带本次游戏截图（可能包含 UID）")
        self.attach.setChecked(self.settings.value("smtp/attach", False, type=bool))
        layout.addWidget(self.attach)
        tip = QLabel("邮箱配置由当前 Windows 用户加密保存。测试邮件不附截图。")
        tip.setStyleSheet("color: #acb6c7; font-size: 12px")
        layout.addWidget(tip)
        layout.addWidget(self.feedback)
        row = QHBoxLayout()
        self.test = QPushButton("发送测试邮件")
        self.test.clicked.connect(self.test_mail)
        row.addWidget(self.test)
        clear = QPushButton("清空邮箱")
        clear.clicked.connect(self.clear_mail)
        row.addWidget(clear)
        row.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        save = QPushButton("保存")
        save.setProperty("primary", True)
        save.clicked.connect(self.save)
        row.addWidget(save)
        layout.addLayout(row)
        # 防：输入框回车不应误发测试邮件。
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        try:
            account = load_account(self.settings)
        except ValueError as error:
            self.feedback.setText(str(error))
        else:
            if account:
                self.host.setText(account.host)
                self.mode.setCurrentIndex(int(account.starttls))
                self.port.setValue(account.port)
                self.user.setText(account.user)
                self.password.setText(account.password)
                self.recipient.setText(account.recipient)
        # 防：切换到另一台 SMTP 服务器时不得自动沿用已保存的授权码。
        self.host.textEdited.connect(self.password.clear)

    def clear_mail(self):
        for edit in (self.host, self.user, self.password, self.recipient):
            edit.clear()
        self.enabled.setChecked(False)
        self.attach.setChecked(False)
        self.feedback.setText("保存后将移除本地邮箱配置。")

    def account(self):
        account = Account(self.host.text().strip(), self.port.value(), bool(self.mode.currentIndex()),
                          self.user.text().strip(), self.password.text(), self.recipient.text().strip())
        account.validate()
        return account

    def test_mail(self):
        try:
            account = self.account()
        except ValueError as error:
            self.feedback.setText(str(error))
            return
        task = Delivery(account, compose(account, "邮件测试", "这是一封来自 CurrencyWarsKit 的测试邮件。", None))
        task.signals.finished.connect(self.test_done)
        self.test.setEnabled(False)
        self.feedback.setText("正在发送测试邮件…")
        QThreadPool.globalInstance().start(task)

    @Slot(bool, str)
    def test_done(self, success, message):
        self.test.setEnabled(True)
        self.feedback.setText(message)

    def save(self):
        configured = self.enabled.isChecked() or any(edit.text() for edit in (
            self.host, self.user, self.password, self.recipient))
        try:
            encoded = self.account().encrypted() if configured else ""
        except ValueError as error:
            self.feedback.setText(str(error))
            return
        except OSError as error:
            logger.error("SMTP 加密配置失败：%s", type(error).__name__)
            self.feedback.setText("邮箱配置加密失败，未保存。")
            return
        changes = {key: check.isChecked() for key, check in self.checks.items()}
        changes.update({"smtp/enabled": self.enabled.isChecked(), "smtp/attach": self.attach.isChecked(),
                        "smtp/account": encoded})
        previous = {key: self.settings.value(key) for key in changes if self.settings.contains(key)}
        for key, value in changes.items():
            self.settings.setValue(key, value)
        self.settings.sync()
        # 防：配置目录不可写时，不能把内存中的更改当成已持久保存。
        if self.settings.status() != QSettings.Status.NoError:
            # 防：sync 失败后 QSettings 仍会把未保存的收件人和开关提供给通知任务。
            for key in changes:
                if key in previous:
                    self.settings.setValue(key, previous[key])
                else:
                    self.settings.remove(key)
            self.settings.sync()
            logger.error("通知设置写入失败：%s", self.settings.status())
            self.feedback.setText("通知设置写入失败，请检查配置目录权限。")
            return
        self.accept()
