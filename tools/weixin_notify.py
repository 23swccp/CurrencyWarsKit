"""微信通知绑定、凭据持久化和桌面设置。"""
import json
import logging

from PySide6.QtCore import QIODevice, QSaveFile, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

from mail_notify import protect, receipt_image
from weixin_probe import Link, failure
from weixin_remote import Listener, screenshot

logger = logging.getLogger("cw.gui")


class Task(Link):
    done = Signal(object, str)

    def __init__(self, action, account, text="", image=None):
        super().__init__()
        self.action = action
        self.account = account
        self.text = text
        self.image = image
        self.stage = action

    def run(self):
        try:
            if self.action == "绑定":
                result = self.bind()
            elif self.action == "刷新会话":
                result, _ = self.verify(self.account)
            else:
                if self.action == "远程截图":
                    self.stage = "获取游戏截图"
                    self.text, self.image = screenshot()
                    if self.cancelled.is_set():
                        raise InterruptedError
                self.deliver(self.account, self.text, self.image)
                if self.action in ("回复", "远程截图"):
                    logging.getLogger("cw.gui.weixin").info("微信接口已接受远控%s", self.action)
                result = None
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
            self.done.emit(None, failure(self.stage, error))
        else:
            self.done.emit(result, "")


class WeixinDialog(QDialog):
    failed = Signal(str)

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self.path = directory / "weixin.dat"
        self.account = None
        self.pending = None
        self.sending = set()
        self.tasks = set()
        self.listener = Listener(self)
        self.listener.stopped.connect(self.listener_failed)
        self.setWindowTitle("微信通知 · CurrencyWarsKit")
        self.setMinimumWidth(470)
        layout = QVBoxLayout(self)
        layout.setSpacing(13)
        self.state = QLabel()
        self.state.setStyleSheet("font-size: 17px; font-weight: bold; color: #70cfaa")
        layout.addWidget(self.state)
        layout.addWidget(QLabel("仅向绑定的本人推送。登录信息在这台电脑上加密保存。"))
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setStyleSheet("background: white; border-radius: 8px; padding: 6px")
        self.qr.hide()
        layout.addWidget(self.qr)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setStyleSheet("color: #b6c9f9")
        layout.addWidget(self.info)
        self.enabled = QCheckBox("刷到目标或异常中断时发送微信消息")
        self.attach = QCheckBox("附带本次游戏截图（可能包含 UID）")
        for check in (self.enabled, self.attach):
            layout.addWidget(check)
            check.clicked.connect(self.update_options)
        self.remote = QCheckBox("允许本人微信远控（含截图、运行和停止）")
        self.remote.clicked.connect(self.toggle_remote)
        layout.addWidget(self.remote)
        self.remote_status = QLabel()
        self.remote_status.setWordWrap(True)
        self.remote_status.setStyleSheet("color: #acb6c7; font-size: 13px")
        layout.addWidget(self.remote_status)
        note = QLabel("重新扫码可能替换原有 ClawBot（包括 Codex-Weixin）。\n会话过期可先刷新，无需重新扫码。")
        note.setStyleSheet("color: #edc887; font-size: 13px")
        layout.addWidget(note)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.bind = QPushButton()
        self.bind.setProperty("primary", True)
        self.refresh = QPushButton("刷新会话")
        self.test = QPushButton("发送测试")
        self.clear = QPushButton("清除本机绑定")
        for button in (self.bind, self.refresh, self.test, self.clear):
            button.setAutoDefault(False)
            row.addWidget(button)
        self.bind.clicked.connect(self.start_binding)
        self.refresh.clicked.connect(lambda: self.start("刷新会话"))
        self.test.clicked.connect(lambda: self.start("测试", "CurrencyWarsKit · 微信通知测试"))
        self.clear.clicked.connect(self.remove)
        self.info.setText("点击扫码绑定，确认后按提示发送六位口令。")
        self.render()

    def restore(self):
        if self.path.exists():
            try:
                self.account = json.loads(protect(self.path.read_bytes(), decrypt=True))
                self.info.setText("已恢复本机凭据，可发送测试确认会话是否有效。")
                if self.account.get("remote"):
                    self.listener.start()
            except (ValueError, OSError) as error:
                self.report(failure("读取绑定", error) + "，请重新绑定。")
        self.render()

    def toggle_remote(self):
        enabled = self.remote.isChecked()
        if not enabled:
            self.stop_remote()
        if self.save({**self.account, "remote": enabled}) and enabled:
            self.listener.start()
        self.render()

    def stop_remote(self):
        self.listener.stop()
        for task in self.sending:
            if task.action == "远程截图":
                task.cancelled.set()

    def listener_failed(self, reason):
        self.save({**self.account, "remote": False})
        self.report(reason + "，已停止监听。请检查网络或刷新会话。")
        self.render()

    def report(self, message):
        logger.error(message)
        self.info.setText(message)
        self.failed.emit(message)

    def render(self):
        account = self.account or {}
        ready = bool(account.get("context"))
        free = self.pending is None
        self.state.setText("已保存微信会话" if ready else "已登录 · 待验证会话" if account else "未绑定微信")
        self.enabled.setChecked(account.get("enabled", False))
        self.attach.setChecked(account.get("attach", False))
        self.enabled.setEnabled(free and ready)
        self.attach.setEnabled(free and ready and self.enabled.isChecked())
        self.bind.setText("停止等待" if not free else "重新绑定" if account else "扫码绑定")
        listening = self.listener.active
        self.remote.setChecked(listening)
        self.remote.setEnabled(free and ready)
        self.remote_status.setText("正在监听 · 发「帮助」查看指令。换绑或刷新前请关闭远控。" if listening else
                                   "只接收本人私聊。远程截图会发送游戏画面，与通知截图开关独立。")
        self.bind.setEnabled(not listening and (not free or not self.sending))
        self.refresh.setEnabled(free and not listening and bool(account) and not self.sending)
        self.test.setEnabled(free and ready and not self.sending)
        self.clear.setEnabled(free and not listening and not self.sending and self.path.exists())

    def save(self, account):
        try:
            data = protect(json.dumps(account).encode())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            file = QSaveFile(str(self.path))
            # 防：写入不完整时保留原凭据，不显示已保存。
            if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
                raise OSError(file.errorString())
        except OSError as error:
            self.report(failure("保存绑定", error))
            return False
        self.account = account
        return True

    def update_options(self):
        if self.save({**self.account, "enabled": self.enabled.isChecked(), "attach": self.attach.isChecked()}):
            self.info.setText("通知选项已保存。")
        self.render()

    def remove(self):
        if QMessageBox.question(self, "清除本机绑定", "仅删除本机凭据和通知选项，不会撤销微信端授权。继续吗？",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            self.path.unlink()
        except OSError as error:
            self.report(failure("清除绑定", error))
            return
        self.account = None
        self.info.setText("已清除本机绑定。")
        self.render()

    def start_binding(self):
        if self.pending is not None:
            self.cancel_wait()
            return
        self.start("绑定")

    def cancel_wait(self):
        if self.pending is not None:
            self.pending.cancelled.set()
            self.pending = None
            self.info.setText("已停止等待。已确认的微信端换绑不会自动撤销。")
            self.qr.hide()
            self.render()
            self.adjustSize()

    def reject(self):
        self.cancel_wait()
        super().reject()

    def notify(self, title, message, screenshot):
        if self.account and self.account.get("enabled"):
            path = (screenshot or "") if self.account["attach"] else None
            body, image = receipt_image(message, path, "微信")
            self.start("通知", f"CurrencyWarsKit · {title}\n{body}", image)

    def start(self, action, text="", image=None):
        task = Task(action, self.account, text, image)
        self.tasks.add(task)
        if action in ("绑定", "刷新会话"):
            self.pending = task
            self.info.setText("正在获取二维码…" if action == "绑定" else "正在准备会话验证…")
            task.display.connect(self.progress)
        else:
            self.sending.add(task)
            if self.pending is None:
                self.info.setText("正在发送微信消息…")
        self.render()
        task.done.connect(self.finished_task)
        QThreadPool.globalInstance().start(task.run)

    @Slot(bytes, str)
    def progress(self, data, message):
        if self.sender() is self.pending:
            if data:
                image = QPixmap()
                image.loadFromData(data)
                self.qr.setPixmap(image)
            self.qr.setVisible(bool(data))
            self.info.setText(message)
            self.adjustSize()

    @Slot(object, str)
    def finished_task(self, result, error):
        task = self.sender()
        # 防：停止等待后，尚未结束的长轮询可能返回旧账号或旧口令。
        self.tasks.remove(task)
        self.sending.discard(task)
        if task.cancelled.is_set():
            self.render()
            return
        if self.pending is task:
            self.pending = None
            self.qr.hide()
        if error:
            self.report(error + ("，请刷新会话或重新绑定。" if task.action != "绑定" else ""))
        elif task.action == "绑定":
            if self.save({**result, "enabled": False, "attach": False}):
                self.start("刷新会话")
        elif task.action == "刷新会话":
            if self.save(result):
                self.info.setText("会话验证成功。可发送测试或勾选微信通知。")
        elif self.pending is None:
            self.info.setText("微信接口已接受消息，请在手机上核对。")
        self.render()
        self.adjustSize()
