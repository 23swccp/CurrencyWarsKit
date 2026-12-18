"""货币战争刷开局桌面界面。"""
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
import winsound

from PySide6.QtCore import QPointF, Qt, QProcess, QSettings, QThreadPool, QTimer, QUrl, Slot
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkProxy, QNetworkReply
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QDialog, QFileDialog, QListWidget,
                               QMainWindow, QMessageBox, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget)

from flow import opening_stats
from flow.opening_rules import read_json
from gui_style import DARK_STYLE
from mail_notify import Delivery, compose
from weixin_notify import WeixinDialog
from weixin_remote import Commands, milliseconds
from notification_settings import NotificationSettings, load_account, local_enabled
from plan_library import write_json

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "tools" / "cw.py"
LOG_DIR = ROOT / "tools" / ".runtime" / "gui"
logger = logging.getLogger("cw.gui")


GAME_ACTIONS = {"opening-run", "opening-judge", "opening-partner", "opening-affix", "environment-priority"}


class ServiceStatus(QLabel):
    def paintEvent(self, event):
        super().paintEvent(event)
        color = {"服务已连接": "#70cfaa", "刷取中": "#b6a5ff", "处理中": "#edb76d",
                 "启动失败": "#ed9292", "操作失败": "#ed9292"}.get(self.text(), "#818c9e")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(5, self.height() / 2), 3.5, 3.5)


class Window(QMainWindow):
    def __init__(self, *, workspace_root=ROOT):
        super().__init__()
        self.setWindowTitle("CurrencyWarsKit · 刷取开局")
        self.logo = QPixmap(str(ROOT / "asset" / "logo.png"))
        self.setWindowIcon(QIcon(self.logo))
        self.resize(960, 620)
        self.setMinimumSize(760, 460)
        self.processes = {}
        self.pending_game_action = None
        self.opening_plan_path = None
        self.run_paths = []
        self.preferences = QSettings(str(workspace_root / "tools/.runtime/gui/notifications.ini"),
                                     QSettings.Format.IniFormat)
        self.network = QNetworkAccessManager(self)
        self.network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(3000)
        self.progress_timer.timeout.connect(self.poll_progress)
        self.progress_reply = None
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("CurrencyWarsKit")
        self.tray.messageClicked.connect(self.showNormal)
        self.build_ui(workspace_root)
        self.weixin = WeixinDialog(Path(self.preferences.fileName()).parent, self)
        self.weixin.failed.connect(self.opening_editor.status.setText)
        self.remote = Commands(self)
        self.weixin.listener.command.connect(self.remote.handle)
        self.weixin.listener.disabled.connect(self.remote.reset)
        self.weixin.restore()
        self.run_cli("status", ["status"])

    def build_ui(self, workspace_root):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        from opening_editor import Editor, tool_icon
        self.opening_editor = Editor(self)
        self.opening_editor.setWindowFlags(Qt.WindowType.Widget)
        layout.addWidget(self.opening_editor)

        corner = QWidget(self.menuBar())
        service = QHBoxLayout(corner)
        service.setContentsMargins(0, 0, 8, 0)
        self.status = ServiceStatus("服务状态查询中")
        self.status.setContentsMargins(15, 0, 0, 0)
        self.status.setObjectName("status")
        # 菜单栏不会随右上角的文字变化重新分配宽度，预留状态点和最长状态的空间。
        self.status.setMinimumWidth(self.status.fontMetrics().horizontalAdvance("服务状态查询中") + 20)
        service.addWidget(self.status)
        self.settings = QPushButton(tool_icon("connect"), "")
        self.settings.setObjectName("settings")
        self.settings.setAccessibleName("自动连接游戏")
        self.settings.setToolTip("自动连接游戏")
        self.settings.setFixedSize(30, 26)
        self.settings.clicked.connect(lambda: self.run_cli("connect-game", ["connect-game"]))
        service.addWidget(self.settings)
        self.menuBar().setCornerWidget(corner)

        self.opening_start = QPushButton(tool_icon("play"), "运行")
        self.opening_start.setToolTip("运行当前方案")
        self.opening_start.setProperty("primary", True)
        self.opening_start.clicked.connect(self.start_opening)
        self.stop_button = QPushButton(tool_icon("stop"), "停止")
        self.stop_button.setToolTip("停止服务并中断刷取")
        self.stop_button.setObjectName("stopRun")
        self.stop_button.clicked.connect(lambda: self.run_cli("stop", ["stop"]))
        for control in (self.opening_start, self.stop_button):
            control.setFixedSize(86, 32)
            self.opening_editor.run_controls.addWidget(control)
        self.stop_button.hide()
        from plan_library import PlanLibrary
        file_menu = self.menuBar().addMenu("文件(&F)")
        new = file_menu.addAction("新建方案", self.opening_editor.new)
        new.setShortcut(QKeySequence.StandardKey.New)
        self.library = PlanLibrary(self.opening_editor, file_menu, workspace_root)
        for label, shortcut, action in (
            ("保存", QKeySequence.StandardKey.Save, self.opening_editor.save),
            ("另存为…", QKeySequence.StandardKey.SaveAs, lambda: self.opening_editor.save(save_as=True)),
        ):
            item = file_menu.addAction(label)
            item.setShortcut(QKeySequence(shortcut))
            item.triggered.connect(action)
        file_menu.addAction("跨阶段判断示例", self.opening_editor.example)
        edit_menu = self.menuBar().addMenu("编辑(&E)")
        undo_action = edit_menu.addAction("撤销\tCtrl+Z", self.opening_editor.undo)
        redo_action = edit_menu.addAction("重做\tCtrl+Y", self.opening_editor.redo)

        def update_edit_menu():
            undo_action.setEnabled(self.opening_editor.undo_button.isEnabled())
            redo_action.setEnabled(self.opening_editor.redo_button.isEnabled())

        edit_menu.aboutToShow.connect(update_edit_menu)
        tools_menu = self.menuBar().addMenu("工具(&T)")
        tools_menu.addAction(self.opening_editor.preview_action)
        tools_menu.addAction("刷取统计…", self.show_statistics)
        tools_menu.addAction("通知设置…", self.notification_settings)
        tools_menu.addAction("微信通知…", lambda: self.weixin.exec())
        self.rotate_action = tools_menu.addAction("轮换运行…", self.rotate_openings)
        tools_menu.addSeparator()
        self.stop_action = tools_menu.addAction("停止服务", self.stop_button.click)

        self.setStyleSheet(DARK_STYLE + """
        #root { background: #191c23; }
        #settings { background: transparent; border: none; padding: 0; }
        #settings:hover, #settings:focus { background: #353b47; }
        #status { color: #acb6c7; font-size: 12px; }
        QMenuBar { background: #20242c; color: #e6e9ef; padding: 2px 6px; }
        QMenuBar::item { background: transparent; padding: 4px 10px; }
        QMenuBar::item:selected { background: #3b4250; border-radius: 4px; }
        """)

    def show_statistics(self):
        stats = self.opening_editor.current_stats()
        text = "当前方案还没有刷取记录。"
        if stats:
            text = "累计  " + opening_stats.summary(stats)
            if "last" in stats:
                last = stats["last"]
                text += f"\n\n最近一次 · {last['time']} · {last['result']}\n{last['summary']}"
        QMessageBox.information(self, "刷取统计", text)

    def notification_settings(self):
        dialog = NotificationSettings(self)
        dialog.exec()
        dialog.deleteLater()

    def notify(self, title, message, warning=False, screenshot=None):
        if local_enabled(self.preferences, "desktop"):
            self.toast(title, message, warning)
        if local_enabled(self.preferences, "sound"):
            self.beep(title, message, warning)
        self.weixin.notify(title, message, screenshot)
        if not self.preferences.value("smtp/enabled", False, type=bool):
            return
        try:
            account = load_account(self.preferences)
        except ValueError as error:
            self.mail_done(False, str(error))
            return
        if account is None:
            logger.error("SMTP 已开启但缺少邮箱配置")
            self.mail_done(False, "SMTP 缺少邮箱配置")
            return
        # 在下一次启动清理截图之前取出本轮回执附件。
        image = (screenshot or "") if self.preferences.value("smtp/attach", False, type=bool) else None
        task = Delivery(account, compose(account, title, message, image))
        task.signals.finished.connect(self.mail_done)
        QThreadPool.globalInstance().start(task)

    @Slot(bool, str)
    def mail_done(self, success, message):
        if not success:
            self.opening_editor.status.setText(message)

    def toast(self, title, message, warning=False):
        icon = QSystemTrayIcon.MessageIcon
        if QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages():
            self.tray.show()
            self.tray.showMessage(title, message, icon.Warning if warning else icon.Information)
            return "已请求 Windows 显示通知。"
        logger.warning("刷取通知：系统托盘或消息不可用")
        return "系统托盘或消息不可用。"

    def beep(self, title, message, warning=False):
        # 防：Windows 音频服务不可用时保留窗口回执。
        try:
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION if warning else winsound.MB_ICONASTERISK)
        except RuntimeError as error:
            logger.warning("刷取提示音失败：%s: %s", type(error).__name__, error)
            return "提示音播放失败。"
        return "已请求播放提示音。"

    def poll_progress(self):
        if self.progress_reply is not None:
            return
        request = QNetworkRequest(QUrl(f"http://127.0.0.1:{self.service_port}/status"))
        request.setTransferTimeout(2500)
        reply = self.network.post(request, b"{}")
        self.progress_reply = reply
        reply.finished.connect(self.read_progress)

    def read_progress(self):
        reply = self.progress_reply
        self.progress_reply = None
        reply.deleteLater()
        # 防：停止服务会关闭状态接口，结束时只采用运行命令的最终回执。
        if not self.progress_timer.isActive():
            return
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise OSError(reply.errorString())
            data = json.loads(bytes(reply.readAll()))
            if "opening_progress" in data:
                self.update_statistics(data["opening_progress"])
        except (ValueError, OSError) as error:
            self.progress_timer.stop()
            logger.warning("刷取统计实时刷新停止：%s: %s", type(error).__name__, error)

    def update_statistics(self, batches, outcome=None):
        editor = self.opening_editor
        grouped = {}
        for path, batch in zip(self.run_paths, batches):
            if batch["attempts"]:
                grouped[path] = opening_stats.merge(grouped.get(path), batch)
        editor.live_stats = None
        errors = []
        current = opening_stats.signature(editor.plan)
        for path, batch in grouped.items():
            matches = ((path if path is not None else self.run_editor_path) == editor.path
                       and batch["signature"] == current)
            if outcome is None:
                if matches:
                    editor.live_stats = opening_stats.merge(editor.statistics, batch)
                continue
            last = {"time": datetime.now().isoformat(timespec="seconds"),
                    "result": outcome if batch["attempts"] != batch["restarts"] else "重开",
                    "summary": opening_stats.summary(batch)}
            try:
                if path is None:
                    # 防：运行未保存的草稿时切换方案，不能把数据附到另一份草稿。
                    if not matches:
                        raise ValueError("未保存方案已切换")
                    total = opening_stats.merge(editor.statistics, batch)
                    total["last"] = last
                    editor.dirty = True
                    editor.draft_changed.emit()
                else:
                    plan = read_json(path)
                    # 防：运行时另存或修改了策略，不能把旧版本统计写入新图。
                    if opening_stats.signature(plan) != batch["signature"]:
                        raise ValueError("运行期间方案已改变")
                    total = opening_stats.merge(opening_stats.saved(plan), batch)
                    total["last"] = last
                    write_json(path, {**plan, "statistics": total})
                if matches:
                    editor.statistics = total
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                logger.error("刷取统计保存失败 %s：%s: %s", path, type(error).__name__, error)
                errors.append(f"{path or '草稿'}：{error}")
        editor.show_counts()
        attempts = sum(b["attempts"] for b in batches)
        elapsed = sum(b["elapsed_ms"] for b in batches)
        unknown = sum(b["unconfirmed_restarts"] for b in batches)
        text = (f"本次 {attempts} 局 · 重开 {sum(b['restarts'] for b in batches)}"
                f"（含未确认 {unknown}） · 耗时 {elapsed / 1000:.1f} 秒")
        kept = sum(batch["kept"] for batch in batches)
        self.remote.stats = f"{text}\n保留 {kept} 局 · 平均 {elapsed / 1000 / max(1, attempts):.1f} 秒/局"
        editor.status.setText(text)
        if errors:
            text += "\n统计未保存：" + "；".join(errors)
        return text

    def show_opening_editor(self):
        self.show()
        self.opening_editor.canvas.setFocus()

    def closeEvent(self, event):
        if not self.opening_editor.discard():
            event.ignore()
            return
        self.weixin.cancel_wait()
        self.weixin.stop_remote()
        super().closeEvent(event)

    def rotate_openings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("轮换运行已保存的方案")
        dialog.resize(570, 360)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("每个方案尝试一局。重开后轮到下一项，保留时结束。"))
        layout.addWidget(QLabel("拖动可排序，重复添加可连续尝试多局。使用磁盘上已保存的版本。"))
        files = QListWidget()
        files.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        layout.addWidget(files)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        add, remove, start = QPushButton("添加方案"), QPushButton("移除"), QPushButton("开始轮换")
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch()
        controls.addWidget(start)
        start.setEnabled(False)

        def append():
            paths, _ = QFileDialog.getOpenFileNames(dialog, "添加方案", str(self.opening_editor.plan_dir), "开局方案 (*.json)")
            files.addItems(paths)
            start.setEnabled(files.count() >= 2)

        def discard():
            if files.currentRow() >= 0:
                files.takeItem(files.currentRow())
                start.setEnabled(files.count() >= 2)

        add.clicked.connect(append)
        remove.clicked.connect(discard)
        start.clicked.connect(dialog.accept)
        if dialog.exec():
            args = ["opening-run", files.item(0).text()]
            for index in range(1, files.count()):
                args.extend(["--then", files.item(index).text()])
            self.run_paths = [Path(files.item(i).text()).resolve() for i in range(files.count())]
            self.run_cli("opening-run", args)

    def snapshot(self, plan):
        content = json.dumps(plan, ensure_ascii=False)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as file:
            self.opening_plan_path = Path(file.name)
            file.write(content)

    def start_opening(self):
        if self.processes:
            return
        from flow.opening_rules import validate
        # 防：画布草稿可能缺少条件、出口或有不可达节点。
        try:
            validate(self.opening_editor.plan, set(self.opening_editor.icons))
            self.snapshot(self.opening_editor.plan)
        except (OSError, ValueError) as error:
            if self.opening_plan_path is not None:
                self.opening_plan_path.unlink(missing_ok=True)
                self.opening_plan_path = None
            logger.error("方案无法启动: %s: %s", type(error).__name__, error)
            QMessageBox.warning(self, "方案无法启动", str(error))
            return
        self.opening_start.setEnabled(False)
        self.settings.setEnabled(False)
        editor = self.opening_editor
        saved = editor.saved_plan
        same = saved is not None and opening_stats.signature(saved) == opening_stats.signature(editor.plan)
        self.run_paths = [editor.path if same else None]
        self.run_editor_path = editor.path
        self.run_name = editor.plan["name"]
        self.run_cli("opening-run", ["opening-run", str(self.opening_plan_path)])

    def run_cli(self, action, args):
        if action == "stop":
            self.progress_timer.stop()
        if action == "stop" and action in self.processes:
            return
        if action in GAME_ACTIONS:
            if self.processes:
                QMessageBox.information(self, "操作进行中", "请等待当前操作完成后再试。")
                return
            if action == "opening-run":
                self.remote.stats = ""
                self.remote.started = milliseconds()
            self.pending_game_action = (action, args)
            action, args = "connect-game", ["connect-game"]
        self.launch_cli(action, args)

    def launch_cli(self, action, args):
        process = QProcess(self)
        process.setProgram(str(Path(sys.executable).with_name("python.exe")))
        process.setArguments([str(CLI), *args])
        process.finished.connect(lambda code, status, name=action: self.finished(name, code))
        process.errorOccurred.connect(lambda error, name=action: self.process_error(name, error))
        self.processes[action] = process
        self.update_controls()
        self.status.setText({"connect-game": "正在连接游戏", "opening-run": "刷取中"}.get(action, "处理中"))
        process.start()

    def process_error(self, action, error):
        if error == QProcess.ProcessError.FailedToStart:
            process = self.processes.pop(action)
            logger.error("操作=%s 启动失败: %s", action, process.errorString())
            self.status.setText("启动失败")
            remote = self.remote.owns(action)
            self.notify_failure(action, process.errorString())
            self.release_controls(action)
            if not remote:
                QMessageBox.warning(self, "操作失败", process.errorString())
            process.deleteLater()

    def notify_failure(self, action, message, screenshot=None):
        if action == "opening-run" or (action == "connect-game" and self.pending_game_action
                                       and self.pending_game_action[0] == "opening-run"):
            self.remote.outcome("刷取未完成", message)
            self.notify("刷取未完成", message, True, screenshot)
        elif action == "stop":
            self.remote.stop_result("停止失败：" + message)

    def release_controls(self, action):
        if action == "connect-game" and self.pending_game_action is not None:
            action, _ = self.pending_game_action
            self.pending_game_action = None
        if action == "opening-run":
            self.progress_timer.stop()
            if self.progress_reply is not None:
                self.progress_reply.abort()
            self.opening_editor.live_stats = None
            self.opening_editor.show_counts()
        if action == "opening-run" and self.opening_plan_path is not None:
            self.opening_plan_path.unlink(missing_ok=True)
            self.opening_plan_path = None
        self.update_controls()

    def update_controls(self):
        service_busy = any(name in self.processes for name in ("connect-game", "stop", "status"))
        running = "opening-run" in self.processes
        self.opening_start.setVisible(not running)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(not service_busy)
        self.stop_action.setEnabled(not service_busy)
        self.settings.setEnabled(not self.processes)
        self.opening_start.setEnabled(not self.processes)
        self.rotate_action.setEnabled(not self.processes)

    def finished(self, action, code):
        # 启动失败已处理，忽略重复或过期的完成信号。
        process = self.processes.get(action)
        if process is None or (self.sender() is not None and self.sender() is not process):
            return
        remote = self.remote.owns(action)
        del self.processes[action]
        stdout = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
        stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
        process.deleteLater()
        # 防：CLI 参数错误或进程异常退出时可能没有 JSON 回执。
        try:
            result = json.loads(stdout)
            if not isinstance(result, dict) or not isinstance(result.get("result"), str):
                raise ValueError("缺少操作结果")
            if action == "connect-game" and result["result"] == "success":
                if result.get("connected") is not True:
                    raise ValueError("未确认游戏已连接")
                if self.pending_game_action is not None:
                    pending, self.pending_game_action = self.pending_game_action, None
                    if pending[0] == "opening-run" and result.get("port"):
                        self.service_port = result["port"]
                        self.progress_timer.start()
                    self.launch_cli(*pending)
                    return
        except ValueError as error:
            logger.error("操作=%s 回执无效: %s 退出码=%s stderr=%s", action, error, code, stderr)
            self.notify_failure(action, f"{action} 回执无效，退出码 {code}")
            self.release_controls(action)
            self.status.setText("操作失败")
            if not remote:
                QMessageBox.warning(self, "操作失败", f"{action}: {type(error).__name__}，退出码 {code}\n{stderr}")
            return
        message = result.get("message") or ("已完成" if result["result"] == "success" else result["result"])
        stopped = action == "opening-run" and result.get("reason") == "stopping"
        if action == "opening-run" and "statistics" in result:
            outcome = "已停止" if stopped else "已保留" if result["result"] == "success" else "未完成"
            batches = result["statistics"]
            attempts = sum(batch["attempts"] for batch in batches)
            if attempts and self.run_paths:
                index = (attempts - 1) % len(self.run_paths)
                path = self.run_paths[index]
                name = path.stem if path else self.run_name
                message = f"{name} · {message}"
            message += "\n" + self.update_statistics(batches, outcome)
        if result["result"] != "success" and not stopped:
            self.notify_failure(action, message, result.get("screenshot"))
        self.release_controls(action)
        if stopped:
            self.remote.from_chat = False
            self.status.setText("刷取已停止")
            if not remote:
                QMessageBox.information(self, "刷取已停止", message)
            return
        if result["result"] != "success":
            logger.warning("操作=%s 结果=%s 原因=%s", action, result["result"], result.get("message", ""))
            self.status.setText("操作未完成")
            if not remote:
                QMessageBox.warning(self, "操作未完成", message)
            return
        if action in {"opening-partner", "opening-affix", "opening-judge"}:
            self.status.setText("节点判断完成")
            QMessageBox.information(self, "节点判断", result["message"])
        elif action == "opening-run":
            self.status.setText("刷取完成")
            self.remote.outcome("刷取完成", message)
            self.notify("刷取完成", message, screenshot=result.get("screenshot"))
            if not remote:
                QMessageBox.information(self, "刷取完成", message)
        else:
            if action == "stop":
                self.remote.stop_result("游戏服务已停止，微信远控仍可用。")
            self.status.setText("服务已停止" if result.get("status") == "stopped" else
                                "服务未连接" if result.get("connected") is False else "服务已连接")


def require_admin():
    """只在桌面入口申请管理员权限，原进程不创建主窗口。"""
    shell = ctypes.WinDLL("shell32")
    shell.IsUserAnAdmin.argtypes = ()
    shell.IsUserAnAdmin.restype = wintypes.BOOL
    marker = "--uac-relaunch"
    relaunched = sys.argv[1:2] == [marker]
    if shell.IsUserAnAdmin():
        if relaunched:
            del sys.argv[1]
        return
    # 防：系统策略未授予权限时，不能反复请求授权。
    if relaunched:
        raise SystemExit("未获得管理员权限，已停止启动。")

    launch = shell.ShellExecuteW
    launch.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                       wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int)
    launch.restype = ctypes.c_ssize_t
    args = subprocess.list2cmdline([str(Path(__file__).resolve()), marker, *sys.argv[1:]])
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    # 本项目 uv 环境的 pythonw 启动器仍会创建控制台，SW_HIDE 隐藏它，Qt 主窗口自行 show。
    result = launch(None, "runas", str(pythonw), args, str(ROOT), 0)
    if result <= 32:
        if result == 5:
            raise SystemExit("管理员授权已取消或被拒绝。")
        raise SystemExit(f"请求管理员权限失败（ShellExecuteW 返回 {result}）。")
    raise SystemExit(0)


def main():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=LOG_DIR / "gui.log", encoding="utf-8", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("cw.gui.weixin").setLevel(logging.INFO)
    # 防：隐藏控制台后，提权失败和窗口初始化异常无法从终端查看。
    try:
        require_admin()
        app = QApplication(sys.argv)
        window = Window()
        window.show()
        # 防：SW_HIDE 启动时 Windows 会忽略 Qt 首次显示请求，显式显示主窗口，保留隐藏的控制台。
        ctypes.windll.user32.ShowWindow(wintypes.HWND(int(window.winId())), 5)
    except SystemExit as error:
        if error.code:
            logger.error("桌面启动授权失败：%s", error)
        raise
    except Exception:
        logger.exception("桌面界面启动失败")
        raise
    code = app.exec()
    # 防：退出时长轮询或图片发送仍在收尾，Qt 销毁信号源后工作线程无法提交结果。
    QThreadPool.globalInstance().waitForDone()
    return code


if __name__ == "__main__":
    sys.exit(main())
