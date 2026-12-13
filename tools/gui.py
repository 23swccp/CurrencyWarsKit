"""货币战争刷开局桌面界面。"""
import ctypes
from ctypes import wintypes
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile

from PySide6.QtCore import QPointF, Qt, QProcess
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QDialog, QFileDialog, QListWidget,
                               QMainWindow, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from gui_style import DARK_STYLE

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
        self.build_ui(workspace_root)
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

    def show_opening_editor(self):
        self.show()
        self.opening_editor.canvas.setFocus()

    def closeEvent(self, event):
        if not self.opening_editor.discard():
            event.ignore()
            return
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
            self.run_cli("opening-run", args)

    def start_opening(self):
        if self.processes:
            return
        from flow.opening_rules import validate
        # 防：画布草稿可能缺少条件、出口或有不可达节点。
        try:
            validate(self.opening_editor.plan, set(self.opening_editor.icons))
            content = json.dumps(self.opening_editor.plan, ensure_ascii=False)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as file:
                self.opening_plan_path = Path(file.name)
                file.write(content)
        except (OSError, ValueError) as error:
            if self.opening_plan_path is not None:
                self.opening_plan_path.unlink(missing_ok=True)
                self.opening_plan_path = None
            logger.error("方案无法启动: %s: %s", type(error).__name__, error)
            QMessageBox.warning(self, "方案无法启动", str(error))
            return
        self.opening_start.setEnabled(False)
        self.settings.setEnabled(False)
        self.run_cli("opening-run", ["opening-run", str(self.opening_plan_path)])

    def run_cli(self, action, args):
        if action == "stop" and action in self.processes:
            return
        if action in GAME_ACTIONS:
            if self.processes:
                QMessageBox.information(self, "操作进行中", "请等待当前操作完成后再试。")
                return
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
            self.release_controls(action)
            QMessageBox.warning(self, "操作失败", process.errorString())
            process.deleteLater()

    def release_controls(self, action):
        if action == "connect-game" and self.pending_game_action is not None:
            action, _ = self.pending_game_action
            self.pending_game_action = None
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
                    self.launch_cli(*pending)
                    return
        except ValueError as error:
            logger.error("操作=%s 回执无效: %s 退出码=%s stderr=%s", action, error, code, stderr)
            self.release_controls(action)
            self.status.setText("操作失败")
            QMessageBox.warning(self, "操作失败", f"{action}: {type(error).__name__}，退出码 {code}\n{stderr}")
            return
        self.release_controls(action)
        if result["result"] != "success":
            logger.warning("操作=%s 结果=%s 原因=%s", action, result["result"], result.get("message", ""))
            self.status.setText("操作未完成")
            QMessageBox.warning(self, "操作未完成", result.get("message", json.dumps(result, ensure_ascii=False)))
            return
        if action in {"opening-partner", "opening-affix", "opening-judge"}:
            self.status.setText("节点判断完成")
            QMessageBox.information(self, "节点判断", result["message"])
        elif action == "opening-run":
            self.status.setText("刷取完成")
            QMessageBox.information(self, "刷取完成", result.get("message", "已完成"))
        else:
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
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
