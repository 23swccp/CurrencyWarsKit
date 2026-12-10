"""节点式开局的桌面编辑器与离线演练入口。"""
from collections import defaultdict
from copy import deepcopy
from html import escape
import json
import logging
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QIODevice, QPointF, QRectF, QSaveFile, QSize, QTimer, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QIcon, QKeySequence, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGraphicsEllipseItem,
                               QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QToolButton, QVBoxLayout, QWidget)

from affix_menu import AffixList
from flow.opening_rules import (AFFIX_DIR, ENVIRONMENT_DIR, JUDGMENTS, LABELS, catalog, environment_catalog,
                                evaluate, exits, layers, read_json, validate)
from game.equipment import equipment_names
from game.traits import roster
from gui_style import DARK_STYLE


logger = logging.getLogger("cw.gui")
WIDTH, HEADER, ROW = 400, 48, 42
WIRE = "#9ba6b7"
ACTIVE = "#70cfaa"
PENDING = "#edb76d"
SELECTED = "#b6a5ff"
CARD_BACKGROUND = "#303643"
JUDGMENTS_MENU = ("affix", "environment", "environment_select", "partner", "character_owned", "equipment_owned")
NODE_DESCRIPTIONS = {
    "start": "沿连线开始筛选",
    "affix": "检查首领信息页显示的开局词条",
    "partner": "检查首领信息页显示的奇遇伙伴",
    "environment": "检查投资环境页的三个候选",
    "environment_select": "按条件选择投资环境，未命中时尝试刷新",
    "character_owned": "检查备战槽位里是否已有目标角色",
    "equipment_owned": "检查可见库存里是否有目标装备",
    "character_candidate": "旧方案的补给角色条件，刷局时不可用",
    "equipment_candidate": "旧方案的补给装备条件，刷局时不可用",
    "keep": "保留本局，停止刷取",
    "restart": "放弃本局，开始下一局",
}
MODE_LABELS = {
    "affix": {"present": "词条包含", "absent": "词条不含"},
    "environment": {"present": "候选包含", "absent": "候选不含"},
    "environment_select": {"present": "选择目标"},
    "partner": {"present": "伙伴是", "absent": "伙伴不是"},
    "character_candidate": {"present": "候选包含", "absent": "候选不含"},
    "character_owned": {"present": "拥有", "absent": "未拥有"},
    "equipment_candidate": {"present": "候选包含", "absent": "候选不含"},
    "equipment_owned": {"present": "已获得", "absent": "未获得"},
}


def card_size(node):
    if node["kind"] == "start":
        return 310, 68
    if node["kind"] in ("keep", "restart"):
        return 210, 68
    return WIDTH, HEADER + ROW * len(exits(node)) + (30 if not node["branches"] else 0)


def button(layout, label, action):
    widget = QPushButton(label)
    widget.clicked.connect(action)
    layout.addWidget(widget)
    return widget


def wire(start, end, lower_edge):
    curve = QPainterPath(start)
    # 向左回接时先绕过源卡片右侧，保留每个出口的线头。
    if end.x() < start.x() and end.y() > lower_edge + 20:
        lane = start.x() + 20 + (lower_edge - start.y()) * 0.2
        curve.quadTo(lane, start.y(), lane, start.y() + 13)
        curve.lineTo(lane, lower_edge + 10)
        curve.cubicTo(QPointF(lane, end.y() - 12), end - QPointF(0, 30), end)
    else:
        bend = max(35, abs(end.y() - start.y()) * 0.55)
        curve.cubicTo(start + QPointF(45, 0), end - QPointF(0, bend), end)
    return curve


def set_exit(node, port, target):
    if isinstance(port, int):
        node["branches"][port]["next"] = target
    else:
        node[port] = target


def history_content(plan):
    return {**plan, "nodes": {key: {name: value for name, value in node.items() if name != "position"}
                               for key, node in plan["nodes"].items()}}


def history_icon(direction):
    icon = QIcon(str(AFFIX_DIR.parent / f"arrow-{direction}.svg"))
    icon.addFile(str(AFFIX_DIR.parent / f"arrow-{direction}-disabled.svg"), QSize(), QIcon.Mode.Disabled)
    return icon


def environment_icon(entry):
    image = QPixmap(str(ENVIRONMENT_DIR / entry["image"]))
    if entry.get("dimmed", False):
        bright = QPixmap(image.size())
        bright.fill(Qt.GlobalColor.transparent)
        painter = QPainter(bright)
        painter.drawPixmap(0, 0, image)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for _ in range(entry.get("brightness_gain", 2) - 1):
            painter.drawPixmap(0, 0, image)
        painter.end()
        return bright
    return image


class Port(QGraphicsEllipseItem):
    def __init__(self, card, key, y, connected):
        super().__init__(-10, -10, 20, 20, card)
        self.key = key
        self.setPos(card.rect().width(), y)
        self.setBrush(QColor(CARD_BACKGROUND))
        self.setPen(QPen(QColor(WIRE if connected else PENDING), 2))
        self.setToolTip("拖到目标节点连接，或单击查看出口选项" if connected else "未连接：拖到目标节点，或单击查看出口选项")
        self.setCursor(Qt.CursorShape.CrossCursor)


class AddCondition(QGraphicsSimpleTextItem):
    def __init__(self, card):
        super().__init__("＋ 添加条件", card)
        self.card = card
        self.setPos(16, HEADER + 2)
        self.setBrush(QColor(SELECTED))
        self.setFont(QFont("Microsoft YaHei", 10))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.card.scene().clearSelection()
            self.card.setSelected(True)
            QTimer.singleShot(0, self.card.editor.add_branch)
            event.accept()
        else:
            super().mousePressEvent(event)


class AddNext(QGraphicsSimpleTextItem):
    def __init__(self, card, port, y):
        super().__init__("＋ 添加下一步", card)
        self.card, self.port = card, port
        self.setPos(card.rect().width() - 118, y)
        self.setBrush(QColor(SELECTED))
        self.setFont(QFont("Microsoft YaHei", 9))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("新建或连接已有节点")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if not self.contains(event.pos()):
                event.accept()
                return
            editor, node_id, port, position = self.card.editor, self.card.node_id, self.port, event.screenPos()
            QTimer.singleShot(0, editor, lambda: editor.port_menu(node_id, port, position))
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class Edge(QGraphicsPathItem):
    def __init__(self, editor, source, port, target, active):
        super().__init__()
        self.editor, self.source, self.port, self.target = editor, source, port, target
        self.active = active
        self.hovered = False
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("单击选择连线，右键或 Delete 断开")
        self.update_pen()

    def shape(self):
        stroker = QPainterPathStroker()
        stroker.setWidth(16)
        return stroker.createStroke(self.path())

    def update_pen(self):
        highlighted = self.isSelected() or self.hovered
        self.setPen(QPen(QColor(SELECTED if highlighted else ACTIVE if self.active else WIRE),
                         3 if highlighted else 3 if self.active else 2))

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.pen())
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self.path())

    def itemChange(self, change, value):
        result = super().itemChange(change, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.update_pen()
        return result

    def hoverEnterEvent(self, event):
        self.hovered = True
        self.update_pen()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.hovered = False
        self.update_pen()
        super().hoverLeaveEvent(event)

    def contextMenuEvent(self, event):
        self.scene().clearSelection()
        self.setSelected(True)
        menu = QMenu(self.editor)
        disconnect = menu.addAction("断开连接")
        if menu.exec(event.screenPos()) == disconnect:
            editor, source, port = self.editor, self.source, self.port
            QTimer.singleShot(0, lambda: editor.connect_port(source, port, None))



class Card(QGraphicsRectItem):
    def __init__(self, editor, node_id, node, position, trace, pending):
        width, height = card_size(node)
        super().__init__(0, 0, width, height)
        self.editor, self.node_id = editor, node_id
        self.kind, self.trace, self.pending = node["kind"], trace, pending
        self.drop_highlight = False
        self.ports = {}
        self.setPos(*position)
        accent = {"keep": ACTIVE, "restart": "#f38a88"}.get(node["kind"], SELECTED)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
                      QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setZValue(1)
        self.setToolTip(f"<span>节点 {escape(node_id)}</span>")
        if node["kind"] != "start":
            inlet = QGraphicsEllipseItem(width / 2 - 5, -5, 10, 10, self)
            inlet.setBrush(QColor(WIRE))
            inlet.setPen(QPen(Qt.PenStyle.NoPen))
        marker = {"start": "●", "keep": "■", "restart": "↻"}.get(node["kind"], "◇")
        self.text(marker, 15, 14, color=accent)
        title = self.text(LABELS[node["kind"]], 37, 12, color="#f0f2f7")
        title.setFont(QFont("Microsoft YaHei", 12, QFont.Weight.DemiBold))
        if node["kind"] in ("keep", "restart"):
            self.text("保留当前现场" if node["kind"] == "keep" else "放弃本局并重新开始", 37, 40, color="#bac2cf")
        if node["kind"] == "start":
            self.text("开始刷取", 37, 40, color="#bac2cf")
        if node["kind"] in JUDGMENTS and not node["branches"]:
            AddCondition(self)
        for i, (port, target) in enumerate(exits(node)):
            if node["kind"] == "start":
                self.ports[port] = Port(self, port, height / 2, target is not None)
                if target is None:
                    AddNext(self, port, 40)
                continue
            y = HEADER + i * ROW + (30 if not node["branches"] else 0)
            if isinstance(port, int):
                branch = node["branches"][port]
                label = editor.branch_label(node["kind"], branch)
                displayed = QFontMetricsF(QFont("Microsoft YaHei", 10)).elidedText(
                    label, Qt.TextElideMode.ElideRight, width - (150 if target is None else 40))
                item = self.text(displayed, 15, y + 6)
                if displayed != label:
                    item.setToolTip(label)
            else:
                self.text("进入流程" if port == "next" else "其他情况", 15, y + 6)
            self.ports[port] = Port(self, port, y + 15, target is not None)
            if target is None:
                AddNext(self, port, y + 6)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        border = ACTIVE if self.drop_highlight else SELECTED if self.isSelected() else PENDING if self.pending else ACTIVE if self.trace else "#566172"
        painter.setPen(QPen(QColor(border), 3 if self.drop_highlight else 2 if self.isSelected() or self.pending or self.trace else 1))
        painter.setBrush(QColor("#394152" if self.isSelected() else CARD_BACKGROUND))
        painter.drawRoundedRect(self.rect(), 8, 8)
        painter.setPen(QPen(QColor("#566172"), 1))
        divider = 37 if self.kind in ("start", "keep", "restart") else HEADER - 4
        painter.drawLine(QPointF(15, divider), QPointF(self.rect().width() - 15, divider))

    def text(self, label, x, y, color="#e6e9ef", parent=None):
        item = QGraphicsSimpleTextItem(label, self if parent is None else parent)
        item.setBrush(QColor(color))
        item.setFont(QFont("Microsoft YaHei", 10))
        item.setPos(x, y)
        return item

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.editor.move_card(self)
        return super().itemChange(change, value)


class Canvas(QGraphicsView):
    def __init__(self, editor):
        super().__init__(editor.scene)
        self.editor = editor
        self.source = self.preview = None
        self.drop_target = None
        self.panning = False
        self.minimum_scale = 0.15
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Windows 下局部重绘会留下拖动卡片的旧边框。
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def item_at(self, event, item_type):
        for item in self.items(event.position().toPoint()):
            while item is not None:
                if isinstance(item, item_type):
                    return item
                item = item.parentItem()
        return None

    def mousePressEvent(self, event):
        port = self.item_at(event, Port)
        if port is not None and event.button() == Qt.MouseButton.LeftButton:
            self.source = port
            self.press_point = event.position()
            return
        if event.button() == Qt.MouseButton.LeftButton and self.itemAt(event.position().toPoint()) is None:
            self.panning = True
            self.expand_pan_space()
        super().mousePressEvent(event)

    def expand_pan_space(self):
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        width, height = visible.width(), visible.height()
        required = visible.adjusted(-width / 2, -height / 2, width / 2, height / 2)
        bounds = self.scene().sceneRect()
        if not bounds.contains(required):
            center = visible.center()
            self.scene().setSceneRect(bounds.united(visible.adjusted(-2 * width, -2 * height,
                                                                       2 * width, 2 * height)))
            self.centerOn(center)

    def mouseMoveEvent(self, event):
        if self.source is None:
            if self.panning:
                self.expand_pan_space()
            super().mouseMoveEvent(event)
            return
        if self.preview is None:
            if (event.position() - self.press_point).manhattanLength() < QApplication.startDragDistance():
                return
            self.preview = self.scene().addPath(QPainterPath(), QPen(QColor(ACTIVE), 3))
        target = self.item_at(event, Card)
        if target is not None and (target.kind == "start" or target is self.source.parentItem()):
            target = None
        if target is not self.drop_target:
            if self.drop_target is not None:
                self.drop_target.drop_highlight = False
                self.drop_target.update()
            self.drop_target = target
            if target is not None:
                target.drop_highlight = True
                target.update()
        self.preview.setPath(wire(self.source.scenePos(), self.mapToScene(event.position().toPoint()),
                                  self.source.parentItem().sceneBoundingRect().bottom()))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.panning = False
        if self.source is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            if event.button() == Qt.MouseButton.LeftButton:
                self.editor.record_change()
            self.editor.expand_canvas()
            return
        source, self.source = self.source, None
        if self.drop_target is not None:
            self.drop_target.drop_highlight = False
            self.drop_target.update()
            self.drop_target = None
        node_id, port = source.parentItem().node_id, source.key
        if self.preview is None:
            self.editor.port_menu(node_id, port, event.globalPosition().toPoint())
        else:
            self.scene().removeItem(self.preview)
            self.preview = None
            target = self.item_at(event, Card)
            if target is not None:
                self.editor.connect_port(node_id, port, target.node_id)
            else:
                self.editor.port_menu(node_id, port, event.globalPosition().toPoint(),
                                      self.mapToScene(event.position().toPoint()))

    def zoom(self, factor):
        current = self.transform().m11()
        factor = max(self.minimum_scale, min(2.5, current * factor)) / current
        self.scale(factor, factor)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.zoom(1.2 ** (delta / 120))
        event.accept()


class Editor(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.host = parent
        self.setWindowTitle("节点式开局 · 方案编辑器")
        self.resize(1150, 740)
        entries = catalog()
        self.icons = {entry["name"]: QPixmap(str(AFFIX_DIR / entry["image"])) for entry in entries}
        self.descriptions = {entry["name"]: entry["description"] for entry in entries}
        self.thumbnails = {name: pixmap.scaledToHeight(31, Qt.TransformationMode.SmoothTransformation)
                           for name, pixmap in self.icons.items()}
        self.environments = {entry["name"]: entry for entry in environment_catalog()}
        self.environment_icons = {name: environment_icon(entry) for name, entry in self.environments.items()}
        self.environment_thumbnails = {name: pixmap.scaledToHeight(31, Qt.TransformationMode.SmoothTransformation)
                                       for name, pixmap in self.environment_icons.items()}
        self.equipment_names = equipment_names()
        self.scene = QGraphicsScene(self)
        self.scene.setBackgroundBrush(QBrush(QColor("#20242c")))
        self.canvas = Canvas(self)
        self.cards = {}
        self.edges = {}
        self.trace = []
        self.pending = None
        self.path = None
        self.dirty = False
        self.create_ui()
        self.reset()
        QTimer.singleShot(0, self, self.fit)

    def create_ui(self):
        base = QWidget()
        self.setCentralWidget(base)
        layout = QVBoxLayout(base)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        history_buttons = QHBoxLayout()
        history_buttons.setSpacing(2)
        bar.addLayout(history_buttons)
        self.undo_button = QToolButton()
        self.undo_button.setIcon(history_icon("left"))
        self.undo_button.setIconSize(QSize(16, 16))
        self.undo_button.setFixedSize(26, 26)
        self.undo_button.setToolTip("撤销 (Ctrl+Z)")
        self.undo_button.setAccessibleName("撤销")
        self.undo_button.setAutoRaise(True)
        self.undo_button.clicked.connect(self.undo)
        history_buttons.addWidget(self.undo_button)
        self.redo_button = QToolButton()
        self.redo_button.setIcon(history_icon("right"))
        self.redo_button.setIconSize(QSize(16, 16))
        self.redo_button.setFixedSize(26, 26)
        self.redo_button.setToolTip("重做 (Ctrl+Y / Ctrl+Shift+Z)")
        self.redo_button.setAccessibleName("重做")
        self.redo_button.setAutoRaise(True)
        self.redo_button.clicked.connect(self.redo)
        history_buttons.addWidget(self.redo_button)
        bar.addSpacing(8)
        add_node = QPushButton("＋ 添加节点")
        add_node.clicked.connect(lambda: self.add_node_menu(add_node.mapToGlobal(add_node.rect().bottomLeft())))
        bar.addWidget(add_node)
        self.name = QLineEdit()
        self.name.setPlaceholderText("方案名称")
        self.name.textEdited.connect(self.rename)
        self.name.editingFinished.connect(self.record_change)
        bar.addWidget(self.name, 1)
        self.preview_button = button(bar, "离线演练", self.preview_dialog)
        self.preview_button.setProperty("primary", True)

        body = QHBoxLayout()
        hint = QLabel("从节点右侧圆点拖到目标节点即可连线；拖到空白处可新建节点")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addLayout(body, 1)
        body.addWidget(self.canvas, 1)
        inspector = QWidget()
        inspector.setFixedWidth(260)
        body.addWidget(inspector)
        panel = QVBoxLayout(inspector)
        self.selection = QLabel()
        # 防：自定义投资环境名称含富文本标记时被 QLabel 解释为格式。
        self.selection.setTextFormat(Qt.TextFormat.PlainText)
        panel.addWidget(self.selection)
        self.node_details = QFrame()
        self.node_details.setObjectName("nodeDetails")
        details = QVBoxLayout(self.node_details)
        details.setContentsMargins(9, 8, 9, 8)
        self.node_description = QLabel()
        self.node_description.setObjectName("nodeDescription")
        self.node_description.setWordWrap(True)
        details.addWidget(self.node_description)
        self.conditions = QListWidget()
        self.conditions.setObjectName("inspectorConditions")
        self.conditions.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.conditions.model().rowsMoved.connect(self.reorder)
        self.conditions.itemDoubleClicked.connect(self.edit_branch)
        self.condition_pages = QStackedWidget()
        self.condition_pages.addWidget(self.conditions)
        empty_conditions = QWidget()
        empty_layout = QVBoxLayout(empty_conditions)
        self.add_empty_condition = QPushButton("＋ 添加条件")
        self.add_empty_condition.clicked.connect(self.add_branch)
        empty_layout.addWidget(self.add_empty_condition, 0, Qt.AlignmentFlag.AlignCenter)
        self.condition_pages.addWidget(empty_conditions)
        details.addWidget(self.condition_pages, 1)
        panel.addWidget(self.node_details, 1)
        self.branch_controls = QWidget()
        actions = QHBoxLayout(self.branch_controls)
        actions.setContentsMargins(0, 0, 0, 0)
        add_condition = button(actions, "＋", self.add_branch)
        add_condition.setToolTip("添加条件")
        add_condition.setAccessibleName("添加条件")
        button(actions, "编辑", self.edit_branch)
        remove_condition = button(actions, "−", self.remove_branch)
        remove_condition.setToolTip("删除条件")
        remove_condition.setAccessibleName("删除条件")
        panel.addWidget(self.branch_controls)
        self.run_environment_button = button(panel, "执行此环境选择", self.run_environment)
        self.run_partner_button = button(panel, "判断当前奇遇伙伴", self.run_partner)
        self.run_judge_button = button(panel, "判断当前角色或装备", self.run_judge)
        self.reconnect_button = button(panel, "改接目标", self.reconnect_edge)
        self.insert_button = button(panel, "插入判断节点", self.insert_on_selected_edge)
        self.disconnect_button = button(panel, "断开连接", self.disconnect_edge)
        self.delete_button = button(panel, "删除节点", self.delete_node)
        panel.addStretch()
        footer = QHBoxLayout()
        layout.addLayout(footer)
        button(footer, "自动整理", self.arrange)
        self.status = QLabel()
        self.status.setObjectName("editorStatus")
        # 防：文件里的节点 ID 和路径可能包含被 Qt 解释为富文本的字符。
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        footer.addWidget(self.status, 1)
        self.status.setWordWrap(True)
        self.scene.selectionChanged.connect(self.show_selection)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, activated=self.redo)
        delete_wire = QShortcut(QKeySequence("Delete"), self.canvas, activated=self.disconnect_edge)
        delete_wire.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.setStyleSheet(DARK_STYLE + """
            QGraphicsView { border: 1px solid #424a57; border-radius: 6px; }
            #editorStatus { color: #b6bfcc; }
            QFrame#nodeDetails { background: #242831; border: 1px solid #484f5d; border-radius: 6px; }
            #nodeDescription { color: #a8b2c2; }
            #inspectorConditions { background: transparent; border: none; padding: 0; }
            QToolButton { border: none; background: transparent; padding: 0; }
            QToolButton:hover { background: #3b4250; border-radius: 4px; }
            QToolButton:disabled { color: #626a78; }
        """)

    @property
    def nodes(self):
        return self.plan["nodes"]

    def reset(self):
        self.load_plan({"version": 1, "name": "新开局方案", "nodes": {
            "start": {"kind": "start", "next": "affix"},
            "affix": {"kind": "affix", "branches": [], "otherwise": None},
        }}, None)

    def load_plan(self, plan, path):
        self.plan, self.path = plan, path
        self.trace, self.pending = [], None
        self.name.setText(plan["name"])
        self.place_cards()
        self.undo_states, self.redo_states = [], []
        self.committed = deepcopy(self.plan)
        self.saved_plan = deepcopy(self.plan)
        self.dirty = False
        self.update_history()
        self.rebuild()
        self.fit()

    def rename(self, name):
        self.plan["name"] = name
        self.dirty = self.plan != self.saved_plan
        self.update_history()
        self.check_ready()

    def update_history(self):
        changed = history_content(self.plan) != history_content(self.committed)
        self.undo_button.setEnabled(bool(self.undo_states) or changed)
        self.redo_button.setEnabled(bool(self.redo_states) and not changed)

    def record_change(self):
        for node_id in self.committed["nodes"].keys() & self.nodes.keys():
            self.committed["nodes"][node_id]["position"] = self.nodes[node_id]["position"][:]
        if history_content(self.plan) != history_content(self.committed):
            self.undo_states.append(self.committed)
            del self.undo_states[:-50]
            self.redo_states.clear()
        self.committed = deepcopy(self.plan)
        self.dirty = self.plan != self.saved_plan
        self.update_history()

    def restore(self, states, other):
        self.record_change()
        if not states:
            return
        selected = self.selected()
        other.append(self.committed)
        positions = {node_id: node["position"][:] for node_id, node in self.nodes.items()}
        self.plan = deepcopy(states.pop())
        for node_id in self.nodes.keys() & positions.keys():
            self.nodes[node_id]["position"] = positions[node_id]
        self.committed = deepcopy(self.plan)
        self.name.setText(self.plan["name"])
        self.trace, self.pending = [], None
        self.dirty = self.plan != self.saved_plan
        self.update_history()
        self.rebuild(selected if selected in self.nodes else None)

    def undo(self):
        self.restore(self.undo_states, self.redo_states)

    def redo(self):
        self.restore(self.redo_states, self.undo_states)

    def check_ready(self):
        try:
            validate(self.plan, self.icons)
        except ValueError as error:
            self.status.setText(str(error))
            self.preview_button.setEnabled(False)
        else:
            self.status.setText("方案完整 · 可离线演练")
            self.preview_button.setEnabled(True)

    def rebuild(self, selected=None):
        self.scene.blockSignals(True)
        # 防：重建场景会销毁端口和拖线预览的 Qt 对象。
        self.canvas.source = self.canvas.preview = None
        self.canvas.drop_target = None
        self.scene.clear()
        steps = {step["node"]: step for step in self.trace}
        self.cards = {node_id: Card(self, node_id, node, node["position"], node_id in steps, node_id == self.pending)
                      for node_id, node in self.nodes.items()}
        for card in self.cards.values():
            self.scene.addItem(card)
        self.edges = {}
        for source, node in self.nodes.items():
            for port, target in exits(node):
                if target is not None:
                    active = steps.get(source, {}).get("exit") == port
                    edge = Edge(self, source, port, target, active)
                    self.scene.addItem(edge)
                    self.edges[source, port] = target, edge
        self.update_edges()
        if selected is not None:
            self.cards[selected].setSelected(True)
        self.scene.blockSignals(False)
        self.expand_canvas()
        self.show_selection()
        self.check_ready()

    def update_edges(self, moved=None):
        for (source, port), (target, edge) in self.edges.items():
            if moved is None or moved in (source, target):
                inlet = self.cards[target].scenePos() + QPointF(self.cards[target].rect().width() / 2, 0)
                card = self.cards[source]
                edge.setPath(wire(card.ports[port].scenePos(), inlet, card.sceneBoundingRect().bottom()))

    def move_card(self, card):
        pos = card.pos()
        self.nodes[card.node_id]["position"] = [pos.x(), pos.y()]
        self.update_edges(card.node_id)
        self.dirty = True

    def place_cards(self, *, all_cards=False):
        columns = defaultdict(int)
        heights = defaultdict(int)
        levels = layers(self.nodes)
        for node_id, level in levels.items():
            heights[level] = max(heights[level], card_size(self.nodes[node_id])[1])
        offsets = [35]
        for level in range(max(heights) + 1):
            offsets.append(offsets[-1] + heights[level] + 65)
        for node_id, level in levels.items():
            node = self.nodes[node_id]
            if all_cards or "position" not in node:
                node["position"] = [40 + columns[level] * (WIDTH + 45), offsets[level]]
            columns[level] += 1

    def arrange(self):
        self.place_cards(all_cards=True)
        self.record_change()
        self.rebuild(self.selected())
        self.fit()

    def fit(self):
        bounds = self.scene.itemsBoundingRect().adjusted(-32, -32, 32, 32)
        self.scene.setSceneRect(bounds)
        self.canvas.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)
        current = self.canvas.transform().m11()
        self.canvas.minimum_scale = min(0.15, current)
        if current > 1.15:
            self.canvas.zoom(1.15 / current)

    def expand_canvas(self):
        bounds = self.scene.itemsBoundingRect().adjusted(-32, -32, 32, 32)
        self.scene.setSceneRect(self.scene.sceneRect().united(bounds))

    def selected(self):
        selection = self.scene.selectedItems()
        return selection[0].node_id if len(selection) == 1 and isinstance(selection[0], Card) else None

    def selected_edge(self):
        selection = self.scene.selectedItems()
        return selection[0] if len(selection) == 1 and isinstance(selection[0], Edge) else None

    def branch_label(self, kind, branch):
        target = branch["target"]
        if kind == "equipment_owned":
            target = self.equipment_names.get(target, target)
        return f"{MODE_LABELS[kind][branch['mode']]} {target}"

    def show_selection(self):
        node_id = self.selected()
        node = self.nodes[node_id] if node_id is not None else None
        edge = self.selected_edge()
        affix = node is not None and node["kind"] in JUDGMENTS
        if edge is not None:
            source = self.nodes[edge.source]
            if isinstance(edge.port, int):
                branch = source["branches"][edge.port]
                port = self.branch_label(source["kind"], branch)
            else:
                port = "进入流程" if edge.port == "next" else "其他情况"
            self.selection.setText(f"连接线\n{LABELS[source['kind']]} [{edge.source}] · {port}\n"
                                   f"→ {LABELS[self.nodes[edge.target]['kind']]} [{edge.target}]")
        else:
            self.selection.setText(LABELS[node["kind"]] if node is not None else "选择节点或连接线以编辑")
        self.disconnect_button.setVisible(edge is not None)
        self.reconnect_button.setVisible(edge is not None)
        self.insert_button.setVisible(edge is not None)
        self.delete_button.setVisible(node is not None and node["kind"] != "start")
        self.node_description.setText(NODE_DESCRIPTIONS[node["kind"]] if node is not None else "")
        self.condition_pages.setVisible(affix)
        self.node_details.setSizePolicy(QSizePolicy.Policy.Preferred,
                                        QSizePolicy.Policy.Expanding if affix else QSizePolicy.Policy.Fixed)
        self.node_details.setVisible(node is not None)
        self.branch_controls.setVisible(affix)
        self.run_environment_button.setVisible(node is not None and node["kind"] == "environment_select" and self.host is not None)
        self.run_partner_button.setVisible(node is not None and node["kind"] == "partner" and self.host is not None)
        self.run_judge_button.setVisible(node is not None and node["kind"] in {"character_owned", "equipment_owned"}
                                         and self.host is not None)
        self.conditions.clear()
        if affix:
            for i, branch in enumerate(node["branches"], 1):
                self.conditions.addItem(f"{i}. {self.branch_label(node['kind'], branch)}")
            self.condition_pages.setCurrentIndex(0 if node["branches"] else 1)

    def changed(self, node_id=None):
        self.trace, self.pending = [], None
        self.record_change()
        self.rebuild(node_id)

    def connect_port(self, node_id, port, target):
        node = self.nodes[node_id]
        previous = dict(exits(node))[port]
        set_exit(node, port, target)
        try:
            # 仅校验本次连线涉及的约束，方案名称等错误可以留在编辑状态。
            if target is not None and self.nodes[target]["kind"] == "start":
                raise ValueError("开始节点不能接收连线")
            layers(self.nodes)
        except ValueError as error:
            set_exit(node, port, previous)
            self.status.setText(str(error))
            return
        self.changed(node_id)

    def disconnect_edge(self):
        edge = self.selected_edge()
        if edge is not None:
            self.connect_port(edge.source, edge.port, None)

    def reconnect_edge(self):
        edge = self.selected_edge()
        if edge is not None:
            self.port_menu(edge.source, edge.port,
                           self.reconnect_button.mapToGlobal(self.reconnect_button.rect().bottomLeft()))

    def insert_on_selected_edge(self):
        edge = self.selected_edge()
        if edge is None:
            return
        menu = QMenu(self)
        choices = {menu.addAction(f"{LABELS[kind]}（其他情况接回原目标）"): kind
                   for kind in JUDGMENTS_MENU}
        action = menu.exec(self.insert_button.mapToGlobal(self.insert_button.rect().bottomLeft()))
        if action in choices:
            point = edge.path().pointAtPercent(0.5)
            self.insert_node(edge.source, edge.port, choices[action], point)

    def insert_node(self, source, port, kind, position):
        target = dict(exits(self.nodes[source]))[port]
        key = self.create_node(kind, position)
        self.nodes[key]["otherwise"] = target
        set_exit(self.nodes[source], port, key)
        self.changed(key)
        self.canvas.ensureVisible(self.cards[key], 40, 40)

    def create_node(self, kind, position):
        key = uuid4().hex[:8]
        child = {"kind": kind, "position": [position.x(), position.y()]}
        if kind in JUDGMENTS:
            child.update(branches=[], otherwise=None)
        self.nodes[key] = child
        return key

    def add_node_menu(self, position):
        menu = QMenu(self)
        choices = {menu.addAction(LABELS[kind]): kind for kind in (*JUDGMENTS_MENU, "keep", "restart")}
        action = menu.exec(position)
        if action in choices:
            point = self.canvas.mapToScene(self.canvas.viewport().rect().center())
            rectangle = QRectF(point.x(), point.y(), WIDTH + 20, HEADER + ROW + 20)
            while any(rectangle.intersects(card.sceneBoundingRect()) for card in self.cards.values()):
                rectangle.translate(WIDTH + 45, 0)
            key = self.create_node(choices[action], rectangle.topLeft())
            self.changed(key)
            self.canvas.ensureVisible(self.cards[key], 40, 40)

    def port_menu(self, node_id, port, position, scene_position=None):
        node = self.nodes[node_id]
        menu = QMenu(self)
        add = {menu.addAction("新建 " + LABELS[kind]): kind for kind in (*JUDGMENTS_MENU, "keep", "restart")}
        choices = menu.addMenu("连接已有节点")
        links = {choices.addAction(f"{LABELS[item['kind']]} · {key}"): key
                 for key, item in self.nodes.items() if key != node_id and item["kind"] != "start"}
        choices.setEnabled(bool(links))
        remove = menu.addAction("断开连线")
        remove.setEnabled(dict(exits(node))[port] is not None)
        action = menu.exec(position)
        if action in add:
            if scene_position is None:
                x, y = node["position"]
                y += card_size(node)[1] + 65
            else:
                x, y = scene_position.x(), scene_position.y()
            rectangle = QRectF(x, y, WIDTH + 20, HEADER + ROW + 20)
            while any(rectangle.intersects(card.sceneBoundingRect()) for card in self.cards.values()):
                rectangle.translate(WIDTH + 45, 0)
            key = self.create_node(add[action], rectangle.topLeft())
            self.connect_port(node_id, port, key)
            self.canvas.ensureVisible(self.cards[key], 40, 40)
        elif action in links:
            self.connect_port(node_id, port, links[action])
        elif action == remove:
            self.connect_port(node_id, port, None)

    def edit_condition(self, index=None):
        node_id = self.selected()
        branches = self.nodes[node_id]["branches"]
        current = branches[index] if index is not None else None
        if self.nodes[node_id]["kind"] in ("environment", "environment_select"):
            self.edit_environment(node_id, index, current)
            return
        if self.nodes[node_id]["kind"] != "affix":
            self.edit_named_condition(node_id, index, current)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("首领词条条件")
        dialog.resize(900, 620)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)
        mode = QComboBox()
        for key, label in MODE_LABELS["affix"].items():
            mode.addItem(label, key)
        mode.setToolTip("判断首领界面展示的词条；确认不包含需要完整识别。")
        choices = AffixList()
        choices.setObjectName("affixChoices")
        choices.setViewMode(QListWidget.ViewMode.IconMode)
        choices.setResizeMode(QListWidget.ResizeMode.Adjust)
        choices.setSpacing(8)
        choices.setIconSize(next(iter(self.icons.values())).size() * 0.6)
        choices.setMinimumWidth(510)
        for name, image in self.icons.items():
            item = QListWidgetItem(QIcon(image), name)
            item.setData(Qt.ItemDataRole.UserRole, self.descriptions[name])
            item.setToolTip("右键查看词条详情")
            choices.addItem(item)
        if current is not None:
            mode.setCurrentIndex(mode.findData(current["mode"]))
        form.addRow("判断", mode)
        content = QHBoxLayout()
        layout.addLayout(content, 1)
        content.addWidget(choices, 1)
        detail_area = QScrollArea()
        detail_area.setObjectName("affixDetailArea")
        detail_area.setFixedWidth(372)
        detail_area.setWidgetResizable(True)
        detail_panel = QWidget()
        detail_layout = QVBoxLayout(detail_panel)
        detail_title = QLabel()
        detail_title.setObjectName("affixDetailTitle")
        detail_title.setTextFormat(Qt.TextFormat.PlainText)
        detail_title.setWordWrap(True)
        detail_description = QLabel()
        detail_description.setObjectName("affixDetailDescription")
        detail_description.setTextFormat(Qt.TextFormat.PlainText)
        detail_description.setWordWrap(True)
        detail_layout.addWidget(detail_title)
        detail_layout.addWidget(detail_description)
        detail_layout.addStretch()
        detail_area.setWidget(detail_panel)
        content.addWidget(detail_area)

        def show_detail(item, _previous):
            detail_title.setText(item.text() if item is not None else "")
            detail_description.setText(item.data(Qt.ItemDataRole.UserRole) if item is not None else "")
            detail_area.verticalScrollBar().setValue(0)

        choices.currentItemChanged.connect(show_detail)
        if current is not None:
            choices.setCurrentItem(choices.findItems(current["target"], Qt.MatchFlag.MatchExactly)[0])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(choices.currentItem() is not None)
        choices.currentItemChanged.connect(lambda item, _: ok.setEnabled(item is not None))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            value = {"mode": mode.currentData(), "target": choices.currentItem().text(),
                     "next": current["next"] if current is not None else None}
            if index is None:
                branches.append(value)
            else:
                branches[index] = value
            self.changed(node_id)

    def edit_environment(self, node_id, index, current):
        dialog = QDialog(self)
        dialog.setWindowTitle("投资环境条件")
        if self.nodes[node_id]["kind"] == "environment_select":
            dialog.setWindowTitle("投资环境选择 · 未命中默认刷新")
        dialog.resize(900, 620)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)
        mode = QComboBox()
        kind = self.nodes[node_id]["kind"]
        for key, label in MODE_LABELS[kind].items():
            mode.addItem(label, key)
        mode.setToolTip("判断三项投资环境候选；确认不包含需要完整识别。")
        name = QLineEdit(current["target"] if current else "")
        if current:
            mode.setCurrentIndex(mode.findData(current["mode"]))
        form.addRow("判断", mode)
        form.addRow("环境名称", name)
        content = QHBoxLayout()
        layout.addLayout(content, 1)
        choices = QListWidget()
        choices.setObjectName("environmentChoices")
        choices.setViewMode(QListWidget.ViewMode.IconMode)
        choices.setResizeMode(QListWidget.ResizeMode.Adjust)
        choices.setIconSize(self.environment_icons[next(iter(self.environment_icons))].size() * 0.6)
        choices.setSpacing(8)
        choices.setMinimumWidth(510)
        for item_name, image in self.environment_icons.items():
            choices.addItem(QListWidgetItem(QIcon(image), item_name))
        content.addWidget(choices, 1)
        detail = QLabel()
        detail.setObjectName("environmentDetail")
        detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        detail.setFixedWidth(350)
        detail.setWordWrap(True)
        detail_area = QScrollArea()
        detail_area.setObjectName("environmentDetailArea")
        detail_area.setFixedWidth(372)
        detail_area.setWidgetResizable(True)
        detail_area.setWidget(detail)
        content.addWidget(detail_area)

        def show_detail(item, _previous):
            if item is None:
                return
            selected = item.text()
            name.setText(selected)
            entry = self.environments[selected]
            if "detail_image" in entry:
                pixmap = QPixmap(str(ENVIRONMENT_DIR / entry["detail_image"]))
                detail.setPixmap(pixmap.scaledToWidth(350, Qt.TransformationMode.SmoothTransformation))
            else:
                detail.setText("录像未展示该环境的详情")
            detail_area.verticalScrollBar().setValue(0)

        choices.currentItemChanged.connect(show_detail)
        def clear_mismatched_detail(value):
            item = choices.currentItem()
            if item is not None and item.text() != value:
                choices.setCurrentItem(None)
                detail.clear()

        name.textEdited.connect(clear_mismatched_detail)
        if current:
            matches = choices.findItems(current["target"], Qt.MatchFlag.MatchExactly)
            if matches:
                choices.setCurrentItem(matches[0])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(bool(name.text().strip()))
        name.textChanged.connect(lambda value: ok.setEnabled(bool(value.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            value = {"mode": mode.currentData(), "target": name.text().strip(),
                     "next": current["next"] if current else None}
            branches = self.nodes[node_id]["branches"]
            if index is None:
                branches.append(value)
            else:
                branches[index] = value
            self.changed(node_id)

    def edit_named_condition(self, node_id, index, current):
        kind = self.nodes[node_id]["kind"]
        dialog = QDialog(self)
        dialog.setWindowTitle(LABELS[kind] + "条件")
        layout = QFormLayout(dialog)
        mode = QComboBox()
        for key, label in MODE_LABELS[kind].items():
            mode.addItem(label, key)
        if current:
            mode.setCurrentIndex(mode.findData(current["mode"]))
        layout.addRow("判断", mode)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        target = current["target"] if current else ""
        choices = None
        if kind in {"character_owned", "equipment_owned"}:
            dialog.resize(420, 470)
            names = ({name: name for name in roster()[0]} if kind == "character_owned"
                     else self.equipment_names.copy())
            # 防：旧方案可能含有名单以外的名称，编辑时保留原条件。
            if current:
                names.setdefault(target, target)
            search = QLineEdit()
            search.setObjectName("ownedSearch")
            search.setPlaceholderText("搜索名称" if kind == "character_owned" else "搜索名称或装备 ID")
            layout.addRow(search)
            choices = QListWidget()
            choices.setObjectName("ownedChoices")
            layout.addRow(choices)
            for key, label in sorted(names.items(), key=lambda item: (item[0] == item[1], item[1].casefold())):
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, key)
                choices.addItem(item)
                if key == target:
                    choices.setCurrentItem(item)

            def update_ok():
                item = choices.currentItem()
                ok.setEnabled(item is not None and not item.isHidden())

            def filter_choices(value):
                query = value.strip().casefold()
                for i in range(choices.count()):
                    item = choices.item(i)
                    key = item.data(Qt.ItemDataRole.UserRole)
                    item.setHidden(query not in item.text().casefold() and query not in key.casefold())
                update_ok()

            choices.currentItemChanged.connect(update_ok)
            search.textChanged.connect(filter_choices)
            QWidget.setTabOrder(search, choices)
            search.setFocus()
            update_ok()
        else:
            name = QLineEdit(target)
            layout.addRow("名称", name)
            ok.setEnabled(bool(target.strip()))
            name.textChanged.connect(lambda value: ok.setEnabled(bool(value.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec():
            target = name.text().strip() if choices is None else choices.currentItem().data(Qt.ItemDataRole.UserRole)
            value = {"mode": mode.currentData(), "target": target,
                     "next": current["next"] if current else None}
            branches = self.nodes[node_id]["branches"]
            if index is None:
                branches.append(value)
            else:
                branches[index] = value
            self.changed(node_id)

    def run_judge(self):
        node = self.nodes[self.selected()]
        if not node["branches"]:
            self.status.setText("请先添加判断条件")
            return
        if "opening-judge" in self.host.processes:
            self.status.setText("角色或装备判断正在执行")
            return
        args = ["opening-judge", "--kind", node["kind"], *("--branch=" + json.dumps(
            {"mode": branch["mode"], "target": branch["target"]}, ensure_ascii=False) for branch in node["branches"])]
        self.host.run_cli("opening-judge", args)

    def run_partner(self):
        node_id = self.selected()
        branches = self.nodes[node_id]["branches"]
        if not branches:
            self.status.setText("请先添加伙伴条件")
            return
        if "opening-partner" in self.host.processes:
            self.status.setText("伙伴判断正在执行")
            return
        args = ["opening-partner", *("--branch=" + json.dumps(
            {"mode": branch["mode"], "target": branch["target"]}, ensure_ascii=False) for branch in branches)]
        self.host.run_cli("opening-partner", args)

    def run_environment(self):
        node_id = self.selected()
        targets = [branch["target"] for branch in self.nodes[node_id]["branches"]]
        if not targets:
            self.status.setText("请先添加投资环境目标")
            return
        parent = self.host
        if "environment-priority" in parent.processes:
            self.status.setText("投资环境选择正在执行")
            return
        parent.run_cli("environment-priority", ["act", "environment-priority",
                                                *("--target=" + target for target in targets)])

    def add_branch(self):
        self.edit_condition()

    def edit_branch(self):
        if self.conditions.currentRow() >= 0:
            self.edit_condition(self.conditions.currentRow())

    def remove_branch(self):
        index = self.conditions.currentRow()
        if index >= 0:
            node_id = self.selected()
            del self.nodes[node_id]["branches"][index]
            self.changed(node_id)

    def reorder(self, _source, first, _last, _destination, row):
        node_id = self.selected()
        branches = self.nodes[node_id]["branches"]
        branches.insert(row - (row > first), branches.pop(first))
        self.record_change()
        QTimer.singleShot(0, self, lambda: self.changed(node_id))

    def delete_node(self):
        node_id = self.selected()
        del self.nodes[node_id]
        for node in self.nodes.values():
            for port, target in exits(node):
                if target == node_id:
                    set_exit(node, port, None)
        self.changed()

    def discard(self):
        if not self.dirty:
            return True
        choice = QMessageBox.question(self, "方案有改动", "要保存当前方案吗？",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                      QMessageBox.StandardButton.Cancel)
        return choice == QMessageBox.StandardButton.Discard or (choice == QMessageBox.StandardButton.Save and self.save())

    def new(self):
        if self.discard():
            self.reset()

    def open(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开开局方案", "", "开局方案 (*.json);;所有文件 (*)")
        if not path or not self.discard():
            return
        try:
            plan = read_json(path)
            validate(plan, self.icons, ready=False)
        except (OSError, ValueError) as error:
            self.report_error("打开方案", error)
            return
        self.load_plan(plan, Path(path))

    def save(self, *, save_as=False):
        self.record_change()
        path = self.path
        if path is None or save_as:
            name, _ = QFileDialog.getSaveFileName(self, "保存开局方案", str(path or ""), "开局方案 (*.json)")
            if not name:
                return False
            path = Path(name)
            if not path.suffix:
                path = path.with_suffix(".json")
        try:
            validate(self.plan, self.icons, ready=False)
            file = QSaveFile(str(path))
            data = (json.dumps(self.plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            # 防：写入失败时保留原方案，且草稿仍标为未保存。
            if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
                raise OSError(f"{path}: {file.errorString()}")
        except (OSError, ValueError) as error:
            self.report_error("保存方案", error)
            return False
        self.path, self.dirty = path, False
        self.saved_plan = deepcopy(self.plan)
        self.status.setText(f"已保存 {path.name}")
        return True

    def report_error(self, operation, error):
        logger.error("%s失败: %s: %s", operation, type(error).__name__, error)
        dialog = QMessageBox(QMessageBox.Icon.Warning, operation, "", QMessageBox.StandardButton.Ok, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(str(error))
        dialog.exec()

    def preview_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("离线演练")
        layout = QVBoxLayout(dialog)
        rows = QPlainTextEdit()
        rows.setPlaceholderText("粘贴词条识别文本，每行一条")
        layout.addWidget(rows)
        complete = QCheckBox("已读取全部词条")
        layout.addWidget(complete)
        environments = QPlainTextEdit()
        environments.setPlaceholderText("粘贴三项投资环境候选名称，每行一项")
        layout.addWidget(environments)
        environments_complete = QCheckBox("已完整读取三项投资环境候选")
        layout.addWidget(environments_complete)
        exhausted = QCheckBox("投资环境刷新次数已用尽")
        layout.addWidget(exhausted)
        extra = {}
        for kind in ("partner", "character_owned", "equipment_owned"):
            entry = QLineEdit()
            entry.setPlaceholderText(LABELS[kind] + "，多个名称用逗号分隔")
            complete_extra = QCheckBox("已完整读取")
            layout.addWidget(entry)
            layout.addWidget(complete_extra)
            extra[kind] = (entry, complete_extra)
        button(layout, "演练", dialog.accept)
        dialog.resize(460, 310)
        if dialog.exec():
            self.preview({"affix": {"observed": rows.toPlainText().splitlines(), "complete": complete.isChecked()},
                          "environment": {"observed": environments.toPlainText().splitlines(),
                                          "complete": environments_complete.isChecked(),
                                          "refresh_exhausted": exhausted.isChecked()},
                          **{kind: {"observed": [v.strip() for v in entry.text().split("，") if v.strip()],
                                    "complete": checkbox.isChecked()}
                             for kind, (entry, checkbox) in extra.items()}})

    def preview(self, sample):
        result = evaluate(self.plan, sample, self.icons)
        self.trace = result["path"]
        last = self.trace[-1]["node"]
        self.pending = last if result["result"] == "uncertain" else None
        self.rebuild(last)
        self.canvas.ensureVisible(self.cards[last])
        if self.pending is not None:
            logger.warning("离线演练待确认，节点=%s 原因=%s", last, result["message"])
            self.status.setText(f"待确认 · {result['message']}")
        else:
            self.status.setText(f"演练终点 · {LABELS[result['decision']]}")
        return result

    def closeEvent(self, event):
        if self.discard():
            event.accept()
        else:
            event.ignore()
