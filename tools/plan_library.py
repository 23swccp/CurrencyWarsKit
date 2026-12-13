"""本地方案菜单、工作区和异常退出后的草稿恢复。"""
import json
import logging
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QSaveFile, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut

from flow.opening_rules import read_json, validate

ROOT = Path(__file__).resolve().parent.parent
PLAN_DIR = ROOT / "plan"
logger = logging.getLogger("cw.gui")


def save_target(folder, name):
    # 防：方案名称可由外部 JSON 提供，不能让路径分隔符、盘符或设备名指定保存位置。
    stem = name.strip()
    if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in stem) or Path(stem + ".json").is_reserved():
        return None
    return folder / (stem + ".json")


def write_json(path, content):
    file = QSaveFile(str(path))
    data = (json.dumps(content, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    # 防：写入失败时保留原文件。
    if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
        raise OSError(f"{path}: {file.errorString()}")


class PlanLibrary(QObject):
    def __init__(self, editor, files, root):
        super().__init__(editor)
        self.editor = editor
        editor.plan_dir = root / "plan"
        self.workspace = root / ".runtime" / "editor" / "workspace.json"
        self.draft = self.workspace.parent / "drafts" / "current.json"
        self.menu = files.addMenu("打开方案…\tCtrl+O")
        shortcut = QShortcut(QKeySequence.StandardKey.Open, editor)
        shortcut.activated.connect(self.popup)
        self.timer = QTimer(self, singleShot=True, interval=1000)
        self.timer.timeout.connect(self.autosave)
        self.has_draft = False
        self.refresh()
        self.restore()
        editor.plan_loaded.connect(self.remember)
        editor.plan_saved.connect(self.saved)
        editor.draft_changed.connect(self.schedule)
        editor.draft_discarded.connect(self.clear_draft)

    def failure(self, operation, error):
        message = f"{operation}失败：{type(error).__name__} {error}"
        logger.error(message)
        self.editor.status.setText(message)

    def refresh(self):
        folder = self.editor.plan_dir
        self.menu.clear()
        self.paths = {}
        try:
            folder.mkdir(exist_ok=True)
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() == ".json" and path.is_file():
                    self.paths[path.name] = path
                    action = self.menu.addAction(path.stem.replace("&", "&&"))
                    action.triggered.connect(lambda checked=False, p=path: self.editor.open(p))
        except OSError as error:
            self.failure("读取方案目录", error)
        if not self.paths:
            self.menu.addAction("暂无方案").setEnabled(False)
        self.menu.addSeparator()
        self.menu.addAction("打开方案文件夹", self.open_folder)

    def popup(self):
        bar = self.editor.host.menuBar()
        self.menu.popup(bar.mapToGlobal(bar.actionGeometry(bar.actions()[0]).bottomLeft()))
        self.menu.setActiveAction(next(a for a in self.menu.actions() if a.isEnabled() and not a.isSeparator()))

    def open_folder(self):
        folder = self.editor.plan_dir
        # 防：系统无法用资源管理器打开目录时给出路径。
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self.failure("打开方案文件夹", OSError(str(folder)))

    def restore(self):
        path = self.workspace
        try:
            self.has_draft = self.draft.exists()
            if self.has_draft:
                path = self.draft
            elif self.workspace.exists():
                current = read_json(self.workspace)
                # 防：工作区文件缺少 current 或内容为数组时，记录错误并保留空白画布。
                try:
                    path = self.paths.get(current["current"])
                except (KeyError, TypeError) as error:
                    self.failure(f"恢复编辑工作区 {self.workspace}", error)
                    return
                if path is None:
                    return
            else:
                return
            plan = read_json(path)
            validate(plan, self.editor.icons, ready=False)
            self.editor.load_plan(plan, None if self.has_draft else path)
            if self.has_draft:
                self.editor.saved_plan = None
                self.editor.dirty = True
                self.editor.status.setText("已恢复草稿，按 Ctrl+S 保存副本")
        except (OSError, ValueError) as error:
            self.failure(f"恢复编辑工作区 {path}", error)

    def remember(self, path):
        self.clear_draft()
        name = path.name if path and path.parent == self.editor.plan_dir else None
        try:
            self.workspace.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.workspace, {"current": name})
        except OSError as error:
            self.failure("记录当前方案", error)

    def saved(self, path):
        self.remember(path)
        self.refresh()

    def schedule(self):
        if self.editor.dirty:
            self.timer.start()
        else:
            self.clear_draft()

    def autosave(self):
        # 防：重命名时暂时清空了名称，保留上次可恢复的草稿。
        if not self.editor.plan["name"].strip():
            return
        try:
            self.draft.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.draft, self.editor.plan)
            self.has_draft = True
        except OSError as error:
            self.failure("自动保存草稿", error)

    def clear_draft(self):
        self.timer.stop()
        if not self.has_draft:
            return
        try:
            self.draft.unlink(missing_ok=True)
            self.has_draft = False
        except OSError as error:
            self.failure("清除草稿", error)
