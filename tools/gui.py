"""货币战争刷开局桌面界面。"""
import json
import logging
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QPointF, Qt, QProcess, QRectF
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from affix_menu import affix_menu
from flow.opening_rules import AFFIX_DIR, catalog
from game.nodes import ROUTES
from gui_style import DARK_STYLE

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "tools" / "cw.py"
CARDS = ROOT / "tools" / ".runtime" / "gui" / "affixes.json"
logger = logging.getLogger("cw.gui")


class AffixCard(QPushButton):
    def __init__(self, expression, image=None, exact=False, *, description=None):
        super().__init__()
        self.expression = expression
        self.image = QPixmap(str(image)) if image else None
        self.builtin = image is not None
        self.exact = exact
        self.description = description
        self.excluded = expression.startswith(("!", "！"))
        self.setCheckable(True)
        self.setFixedSize(136, 190)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("右键查看词条详情和筛选选项")

    def token(self):
        expression = self.expression
        if expression.startswith(("!", "！")):
            expression = expression[1:]
        if self.builtin and self.exact:
            expression = f"^{expression}$"
        return ("!" if self.excluded else "") + expression

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        selected = self.isChecked()
        accent = QColor("#f38a88" if self.excluded else "#70cfaa")
        border = accent if selected else QColor("#a5b0c1" if self.hasFocus() else "#566172")
        painter.setPen(QPen(border, 2 if selected or self.hasFocus() else 1))
        painter.setBrush(QColor("#3b4352" if self.underMouse() else "#303643"))
        painter.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 8, 8)
        if self.image is not None:
            size = self.image.size().scaled(72, 98, Qt.AspectRatioMode.KeepAspectRatio)
            artwork = QRectF((self.width() - size.width()) / 2, 13, size.width(), size.height())
            painter.drawPixmap(artwork, self.image, QRectF(self.image.rect()))
        else:
            painter.setPen(QPen(QColor("#aeb9c8"), 1.5))
            painter.setBrush(QColor("#424a58"))
            painter.drawRoundedRect(QRectF(39, 32, 58, 58), 14, 14)
            painter.drawPolygon(QPolygonF([QPointF(68, 47), QPointF(79, 61), QPointF(68, 75), QPointF(57, 61)]))
        painter.setPen(QColor("#f0f2f7"))
        painter.setFont(QFont("Microsoft YaHei", 10, QFont.Weight.DemiBold))
        name = self.expression[1:] if self.expression.startswith(("!", "！")) else self.expression
        painter.drawText(QRectF(7, 114, self.width() - 14, 44),
                         int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWrapAnywhere), name)
        if selected:
            painter.setPen(accent)
            painter.setFont(QFont("Microsoft YaHei", 9))
            painter.drawText(QRectF(0, 157, self.width(), 23), Qt.AlignmentFlag.AlignCenter,
                             "排除" if self.excluded else "需要")


class EquipmentCard(QPushButton):
    """武装箱装备卡片：图标加名称，点击切换是否优先选择。"""

    def __init__(self, key, name, image, selected=False):
        super().__init__()
        self.key = key
        self.name = name
        self.image = QPixmap(str(image)) if image is not None else None
        self.setCheckable(True)
        self.setChecked(selected)
        self.setFixedSize(104, 138)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{name}（{key}）")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        selected = self.isChecked()
        accent = QColor("#70cfaa")
        border = accent if selected else QColor("#a5b0c1" if self.hasFocus() else "#566172")
        painter.setPen(QPen(border, 2 if selected or self.hasFocus() else 1))
        painter.setBrush(QColor("#3b4352" if self.underMouse() else "#303643"))
        painter.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 8, 8)
        if self.image is not None:
            size = self.image.size().scaled(76, 76, Qt.AspectRatioMode.KeepAspectRatio)
            painter.drawPixmap(QRectF((self.width() - size.width()) / 2, 12, size.width(), size.height()),
                               self.image, QRectF(self.image.rect()))
        painter.setPen(QColor("#f0f2f7"))
        painter.setFont(QFont("Microsoft YaHei", 9, QFont.Weight.DemiBold))
        painter.drawText(QRectF(5, 92, self.width() - 10, 34),
                         int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWrapAnywhere), self.name)
        if selected:
            painter.setPen(accent)
            painter.setFont(QFont("Microsoft YaHei", 8))
            painter.drawText(QRectF(0, 118, self.width(), 16), Qt.AlignmentFlag.AlignCenter, "优先")


def equipment_label(key, names):
    """图鉴没有中文名时用素材 ID；特权版回落到基础装备名加「特权」。"""
    if key in names:
        return names[key]
    if key.endswith("_privilege") and key[:-len("_privilege")] in names:
        return names[key[:-len("_privilege")]] + "·特权"
    return key


class EquipmentDialog(QDialog):
    """已获得装备多选：图鉴装备排成卡片，可按中文名或素材 ID 搜索。"""

    def __init__(self, parent, selected=()):
        super().__init__(parent)
        from game.equipment import ASSETS, equipment_names
        names = equipment_names()
        self.setWindowTitle("已获得装备")
        self.resize(940, 720)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("点选想要的装备卡片；武装箱里有就直接选，没有就按默认优先级取一件。"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索名称或素材 ID")
        layout.addWidget(self.search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 4, 0, 4)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.cards = []
        for index, (key, name) in enumerate(sorted(
                ((key, equipment_label(key, names)) for key in names),
                key=lambda item: (item[1] == item[0], item[1].casefold()))):
            card = EquipmentCard(key, name, ASSETS / f"{key}.png", key in selected)
            grid.addWidget(card, index // 8, index % 8)
            self.cards.append(card)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self.filter_cards)

    def filter_cards(self, value):
        query = value.strip().casefold()
        for card in self.cards:
            card.setHidden(query not in card.name.casefold() and query not in card.key.casefold())

    def picked(self):
        return [card.key for card in self.cards if card.isChecked()]


class SettingsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("连接与设置")
        self.setMinimumWidth(520)
        self.parent_window = parent
        form = QFormLayout(self)
        self.environment = QLineEdit(parent.environment)
        self.windows = QComboBox()
        self.windows.setMinimumWidth(320)
        self.refresh = QPushButton("刷新窗口")
        self.refresh.clicked.connect(parent.refresh_windows)
        window = QHBoxLayout()
        window.addWidget(self.windows)
        window.addWidget(self.refresh)
        form.addRow("游戏窗口", window)
        form.addRow("投资环境", self.environment)
        connect = QPushButton("连接服务")
        connect.clicked.connect(self.connect_service)
        form.addRow(connect)
        done = QPushButton("完成")
        done.clicked.connect(self.accept)
        form.addRow(done)

    def connect_service(self):
        # 防：没有选择窗口时不能启动游戏服务。
        if self.windows.currentData() is None:
            QMessageBox.warning(self, "连接服务", "请选择游戏窗口")
            return
        self.save_fields()
        self.parent_window.connect_service(self.windows.currentData())

    def save_fields(self):
        self.parent_window.environment = self.environment.text().strip()

    def accept(self):
        self.save_fields()
        super().accept()

    def closeEvent(self, event):
        self.save_fields()
        super().closeEvent(event)


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CurrencyWarsKit · 刷取开局")
        self.logo = QPixmap(str(ROOT / "asset" / "logo.png"))
        self.setWindowIcon(QIcon(self.logo))
        self.resize(1280, 800)
        self.setMinimumSize(1160, 700)
        self.environment = ""
        self.processes = {}
        self.dialog = None
        self.cards = []
        self.opening_plan_path = None
        self.build_ui()
        self.load_catalog()
        self.load_cards()
        self.run_cli("status", ["status"])

    def build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(38, 22, 38, 26)
        layout.setSpacing(16)
        top = QHBoxLayout()
        logo = QLabel()
        logo.setObjectName("logo")
        logo.setPixmap(self.logo.scaled(44, 44, Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))
        top.addWidget(logo)
        brand = QLabel("CurrencyWarsKit")
        brand.setObjectName("brand")
        top.addWidget(brand)
        top.addSpacing(20)
        title = QLabel("刷取开局")
        title.setObjectName("title")
        top.addWidget(title)
        top.addStretch()
        self.status = QLabel("服务状态查询中")
        self.status.setObjectName("status")
        top.addWidget(self.status)
        self.opening_start = QPushButton("开始运行方案")
        self.opening_start.setProperty("primary", True)
        self.opening_start.clicked.connect(self.start_opening)
        top.addWidget(self.opening_start)
        quick = QPushButton("快捷刷局")
        quick.setToolTip("使用下方条件刷局；不执行当前节点方案")
        quick.clicked.connect(self.show_quick_reroll)
        top.addWidget(quick)
        self.settings = QPushButton("连接与设置")
        self.settings.clicked.connect(self.show_settings)
        top.addWidget(self.settings)
        self.stop_button = QPushButton("停止服务")
        self.stop_button.clicked.connect(lambda: self.run_cli("stop", ["stop"]))
        top.addWidget(self.stop_button)
        layout.addLayout(top)
        from opening_editor import Editor
        self.opening_editor = Editor(self)
        self.opening_editor.setWindowFlags(Qt.WindowType.Widget)
        layout.addWidget(self.opening_editor, 1)
        file_menu = self.menuBar().addMenu("文件(&F)")
        for label, shortcut, action in (
            ("新建方案", QKeySequence.StandardKey.New, self.opening_editor.new),
            ("打开方案…", QKeySequence.StandardKey.Open, self.opening_editor.open),
            ("保存", QKeySequence.StandardKey.Save, self.opening_editor.save),
            ("另存为…", QKeySequence.StandardKey.SaveAs, lambda: self.opening_editor.save(save_as=True)),
        ):
            item = file_menu.addAction(label)
            item.setShortcut(QKeySequence(shortcut))
            item.triggered.connect(action)
        edit_menu = self.menuBar().addMenu("编辑(&E)")
        undo_action = edit_menu.addAction("撤销\tCtrl+Z", self.opening_editor.undo)
        redo_action = edit_menu.addAction("重做\tCtrl+Y", self.opening_editor.redo)

        def update_edit_menu():
            undo_action.setEnabled(self.opening_editor.undo_button.isEnabled())
            redo_action.setEnabled(self.opening_editor.redo_button.isEnabled())

        edit_menu.aboutToShow.connect(update_edit_menu)

        self.quick_dialog = QDialog(self)
        self.quick_dialog.setWindowTitle("快捷刷局 · 条件")
        self.quick_dialog.resize(1100, 750)
        quick_layout = QVBoxLayout(self.quick_dialog)
        quick_layout.addWidget(QLabel("快捷刷局使用下方条件，不执行当前节点方案；词条缺席无法确认时停在现场。"))
        heading = QHBoxLayout()
        label = QLabel("首领词条")
        label.setObjectName("section")
        heading.addWidget(label)
        heading.addStretch()
        add = QPushButton("＋  添加词条")
        add.clicked.connect(self.add_card)
        heading.addWidget(add)
        quick_layout.addLayout(heading)
        scroll = QScrollArea()
        scroll.setObjectName("scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("cardArea")
        self.grid = QGridLayout(content)
        self.grid.setContentsMargins(0, 4, 0, 4)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(18)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(content)
        quick_layout.addWidget(scroll, 1)
        targets = QHBoxLayout()
        targets.addWidget(QLabel("目标角色"))
        self.character = QComboBox()
        from game.traits import roster
        self.character.addItem("不指定", "")
        for name in sorted(roster()[0]):
            self.character.addItem(name, name)
        targets.addWidget(self.character)
        targets.addWidget(QLabel("购买数量"))
        self.quantity = QSpinBox()
        self.quantity.setRange(1, 99)
        targets.addWidget(self.quantity)
        targets.addWidget(QLabel("刷新上限（含付费）"))
        self.refresh_limit = QSpinBox()
        self.refresh_limit.setRange(0, 999)
        targets.addWidget(self.refresh_limit)
        targets.addWidget(QLabel("已获得装备"))
        self.equipment = QPushButton("未指定")
        self.equipment.setToolTip("武装箱里出现这些装备时优先选择")
        self.equipment.setMaximumWidth(240)
        self.equipment.clicked.connect(self.pick_equipment)
        targets.addWidget(self.equipment)
        self.equipment_ids = []
        targets.addStretch()
        quick_layout.addLayout(targets)
        bottom = QFrame()
        bottom.setObjectName("bottom")
        bar = QHBoxLayout(bottom)
        bar.setContentsMargins(22, 16, 22, 16)
        bar.setSpacing(14)
        bar.addWidget(QLabel("目标节点"))
        self.node = QComboBox()
        self.node.addItems([f"{p}-{i}" for p, route in ROUTES.items() for i in range(1, len(route) + 1)])
        self.node.setCurrentText("2-3")
        bar.addWidget(self.node)
        bar.addWidget(QLabel("最低生命"))
        self.minimum = QSpinBox()
        self.minimum.setRange(0, 9999)
        bar.addWidget(self.minimum)
        bar.addWidget(QLabel("尝试次数"))
        self.attempts = QSpinBox()
        self.attempts.setRange(1, 999999)
        bar.addWidget(self.attempts)
        bar.addStretch()
        self.start_button = QPushButton("开始刷取")
        self.start_button.setProperty("primary", True)
        self.start_button.clicked.connect(self.start_reroll)
        bar.addWidget(self.start_button)
        quick_layout.addWidget(bottom)
        self.setStyleSheet(DARK_STYLE + """
        #root, #cardArea, #scroll, QScrollArea > QWidget > QWidget { background: #191c23; }
        #brand { font-size: 23px; font-weight: 700; }
        #title { font-size: 19px; font-weight: 600; }
        #section { font-size: 23px; font-weight: 600; }
        #status { color: #b6bfcc; }
        #bottom { background: #292e38; border: 1px solid #454d5a; border-radius: 8px; }
        QMenuBar { background: #20242c; color: #e6e9ef; padding: 2px 6px; }
        QMenuBar::item { background: transparent; padding: 4px 10px; }
        QMenuBar::item:selected { background: #3b4250; border-radius: 4px; }
        QPushButton[primary="true"] { font-size: 15px; padding: 10px 24px; }
        QComboBox, QSpinBox { min-width: 75px; }
        """)

    def show_settings(self):
        self.dialog = SettingsDialog(self)
        self.dialog.finished.connect(lambda: setattr(self, "dialog", None))
        self.dialog.open()
        self.refresh_windows()

    def show_opening_editor(self):
        self.show()
        self.opening_editor.canvas.setFocus()

    def show_quick_reroll(self):
        self.quick_dialog.show()
        self.quick_dialog.raise_()
        self.quick_dialog.activateWindow()

    def closeEvent(self, event):
        if not self.opening_editor.discard():
            event.ignore()
            return
        super().closeEvent(event)

    def refresh_windows(self):
        if "windows" not in self.processes:
            self.run_cli("windows", ["windows"])

    def connect_service(self, hwnd):
        if "start" not in self.processes:
            self.run_cli("start", ["start", "--hwnd", str(hwnd)])

    def load_cards(self):
        # 防：首次启动时尚未保存用户输入的词条。
        if not CARDS.exists():
            return
        try:
            expressions = json.loads(CARDS.read_text(encoding="utf-8"))
            for expression in expressions:
                self.insert_card(expression)
        except (OSError, ValueError, TypeError) as error:
            logger.error("读取词条失败: %s: %s", type(error).__name__, error)
            QMessageBox.warning(self, "读取词条失败", f"{type(error).__name__}: {error}")

    def save_cards(self):
        try:
            CARDS.parent.mkdir(parents=True, exist_ok=True)
            CARDS.write_text(json.dumps([card.token() for card in self.cards if not card.builtin], ensure_ascii=False), encoding="utf-8")
        except OSError as error:
            logger.error("保存词条失败: %s: %s", type(error).__name__, error)
            QMessageBox.warning(self, "保存词条失败", f"{type(error).__name__}: {error}")

    def add_card(self):
        expression, accepted = QInputDialog.getText(self, "添加词条", "词条正则表达式")
        expression = expression.strip()
        # 防：空排除表达式会匹配所有词缀；空格会分成多个表达式。
        if accepted and expression:
            if expression in {"!", "！"} or any(char.isspace() for char in expression):
                QMessageBox.warning(self, "添加词条", "请填写一个非空词条表达式")
                return
            self.insert_card(expression)
            self.save_cards()

    def load_catalog(self):
        entries = catalog()
        # 匹配前去掉中点等字符；包含其他词缀的短名称须保留完整匹配。
        names = [entry["name"].strip().replace("·", "").replace("•", "").replace("?", "").replace(" ", "")
                 for entry in entries]
        for entry, name in zip(entries, names):
            exact = any(name != other and name in other for other in names)
            self.insert_card(entry["name"], AFFIX_DIR / entry["image"], exact=exact,
                             description=entry["description"])

    def insert_card(self, expression, image=None, exact=False, *, description=None):
        card = AffixCard(expression, image, exact, description=description)
        card.clicked.connect(lambda checked, item=card: self.card_clicked(item, checked))
        card.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        card.customContextMenuRequested.connect(lambda pos, item=card: self.card_menu(item, pos))
        self.cards.append(card)
        index = len(self.cards) - 1
        self.grid.addWidget(card, index // 7, index % 7)

    def card_clicked(self, card, checked):
        if card.builtin and checked:
            card.excluded = False
            card.update()

    def card_menu(self, card, pos):
        description = card.description if card.builtin else "自定义筛选表达式，没有内置词条说明。"
        menu = affix_menu(self, card.expression, description)
        menu.addSeparator()
        required = menu.addAction("需要出现")
        excluded = menu.addAction("排除词条")
        clear = menu.addAction("取消选择")
        remove = menu.addAction("删除词条") if not card.builtin else None
        selected = menu.exec(card.mapToGlobal(pos))
        menu.deleteLater()
        if selected == required or selected == excluded:
            card.excluded = selected == excluded
            card.setChecked(True)
            card.update()
            if not card.builtin:
                self.save_cards()
        elif selected == clear:
            card.setChecked(False)
            if card.builtin:
                card.excluded = False
        elif remove is not None and selected == remove:
            self.cards.remove(card)
            card.deleteLater()
            for index, item in enumerate(self.cards):
                self.grid.addWidget(item, index // 7, index % 7)
            self.save_cards()

    def pick_equipment(self):
        from game.equipment import equipment_names
        dialog = EquipmentDialog(self, self.equipment_ids)
        if not dialog.exec():
            return
        self.equipment_ids = dialog.picked()
        names = equipment_names()
        chosen = [names.get(key, key) for key in self.equipment_ids]
        # 防：多选后文字过长会挤压同一行的其他控件。
        self.equipment.setText("、".join(chosen[:2]) + (f" 等 {len(chosen)} 件" if len(chosen) > 2 else "")
                               if chosen else "未指定")
        self.equipment.setToolTip("、".join(chosen) or "武装箱里出现这些装备时优先选择")

    def start_reroll(self):
        args = ["native-reroll", "--until-node", self.node.currentText(),
                "--min-hp", str(self.minimum.value()), "--attempts", str(self.attempts.value())]
        if self.character.currentData():
            args.extend(["--character", self.character.currentData(), "--quantity", str(self.quantity.value()),
                         "--refresh-limit", str(self.refresh_limit.value())])
        expressions = [card.token() for card in self.cards if card.isChecked()]
        if expressions:
            args.append("--affix=" + " ".join(expressions))
        if self.environment:
            args.append("--environment=" + self.environment)
        if self.equipment_ids:
            args.append("--equipment=" + ",".join(self.equipment_ids))
        self.start_button.setEnabled(False)
        self.settings.setEnabled(False)
        self.opening_start.setEnabled(False)
        self.run_cli("reroll", args)

    def start_opening(self):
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
        self.start_button.setEnabled(False)
        self.run_cli("opening-run", ["opening-run", str(self.opening_plan_path)])

    def run_cli(self, action, args):
        # 防：同时发起多个服务启停请求会让界面状态与完成顺序不一致。
        if action in {"start", "stop", "status"}:
            self.settings.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.start_button.setEnabled(False)
            self.opening_start.setEnabled(False)
        process = QProcess(self)
        process.setProgram(sys.executable)
        process.setArguments([str(CLI), *args])
        process.finished.connect(lambda code, status, name=action: self.finished(name, code))
        process.errorOccurred.connect(lambda error, name=action: self.process_error(name, error))
        self.processes[action] = process
        if action != "windows":
            self.status.setText("刷取中" if action in {"reroll", "opening-run"} else "处理中")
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
        if action == "opening-run" and self.opening_plan_path is not None:
            self.opening_plan_path.unlink(missing_ok=True)
            self.opening_plan_path = None
        service_busy = any(name in self.processes for name in ("start", "stop", "status"))
        running = any(name in self.processes for name in ("reroll", "opening-run"))
        self.stop_button.setEnabled(not service_busy)
        self.settings.setEnabled(not service_busy and not running)
        self.start_button.setEnabled(not service_busy and not running)
        self.opening_start.setEnabled(not service_busy and not running)

    def finished(self, action, code):
        process = self.processes.pop(action)
        stdout = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
        stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
        process.deleteLater()
        self.release_controls(action)
        # 防：CLI 参数错误或进程异常退出时可能没有 JSON 回执。
        try:
            result = json.loads(stdout)
        except ValueError as error:
            logger.error("操作=%s 回执无效: %s 退出码=%s stderr=%s", action, error, code, stderr)
            self.status.setText("操作失败")
            QMessageBox.warning(self, "操作失败", f"{action}: {type(error).__name__}，退出码 {code}\n{stderr}")
            return
        if action == "windows" and result["result"] == "success":
            if self.dialog is not None:
                self.dialog.windows.clear()
                for window in result["windows"]:
                    self.dialog.windows.addItem(window["title"], window["hwnd"])
            return
        if result["result"] != "success":
            logger.warning("操作=%s 结果=%s 原因=%s", action, result["result"], result.get("message", ""))
            self.status.setText("操作未完成")
            QMessageBox.warning(self, "操作未完成", result.get("message", json.dumps(result, ensure_ascii=False)))
            return
        if action in {"opening-partner", "opening-affix", "opening-judge"}:
            self.status.setText("节点判断完成")
            QMessageBox.information(self, "节点判断", result["message"])
        elif action in {"reroll", "opening-run"}:
            self.status.setText("刷取完成")
            QMessageBox.information(self, "刷取完成", result.get("message", "已完成"))
        else:
            self.status.setText("服务已停止" if result.get("status") == "stopped" else
                                "服务未连接" if result.get("connected") is False else "服务已连接")


if __name__ == "__main__":
    CARDS.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=CARDS.parent / "gui.log", encoding="utf-8", level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = QApplication(sys.argv)
    window = Window()
    window.show()
    sys.exit(app.exec())
