"""节点式开局的桌面编辑器与流程预览。"""
from collections import defaultdict
from copy import deepcopy
from html import escape
import json
import logging
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QEvent, QIODevice, QPointF, QRectF, QSaveFile, QSize, QTimer, Qt
from PySide6.QtGui import (QAction, QBrush, QColor, QContextMenuEvent, QFont, QFontMetricsF, QIcon, QKeySequence, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGraphicsEllipseItem,
                               QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QSpinBox, QTabWidget, QTextBrowser, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QStyle, QToolButton, QVBoxLayout, QWidget)

from affix_menu import AffixList
from flow.opening_rules import (ADVANCE_TARGETS, AFFIX_DIR, ENVIRONMENT_DIR, JUDGMENTS, LABELS, catalog, environment_catalog,
                                evaluate, exits, layers, read_json, validate)
from game.equipment import ASSETS as EQUIPMENT_DIR, equipment_names
from game.traits import roster
from gui_style import DARK_STYLE
from opening_completion import Completions, PreviewEnd, PreviewLine


logger = logging.getLogger("cw.gui")
WIDTH, HEADER, ROW = 400, 48, 42
WIRE = "#9ba6b7"
ACTIVE = "#70cfaa"
PENDING = "#edb76d"
SELECTED = "#b6a5ff"
CARD_BACKGROUND = "#303643"
BASIC_EQUIPMENT = (
    "roller_skates", "folding_knife", "peace_pistol", "lucky_star",
    "flower_of_life", "mass_produced_armor", "aether_drill", "solar_battery",
)
CONDITION_CARD_STYLE = """
    QListWidget::item { background: #303643; border: 1px solid #485263;
                        border-radius: 8px; padding: 6px; }
    QListWidget::item:hover { background: #3b4352; border-color: #a5b0c1; }
    QListWidget::item:selected { background: #403863; border: 2px solid #b6a5ff; }
"""
JUDGMENTS_MENU = ("affix", "environment", "environment_select", "partner", "shop", "character_owned", "equipment_owned")
NEXT_KINDS = (*JUDGMENTS_MENU, *ADVANCE_TARGETS, "keep", "restart")
NODE_DESCRIPTIONS = {
    "start": "沿连线开始筛选",
    **{kind: f"自动推进至 {target} 备战，再执行下一步" for kind, target in ADVANCE_TARGETS.items()},
    "affix": "检查首领信息页显示的开局词条",
    "partner": "检查首领信息页显示的奇遇伙伴",
    "environment": "检查投资环境页的三个候选",
    "environment_select": "按条件选择投资环境，未命中时尝试刷新",
    "shop": "当前备战买指定角色，免费和付费刷新都计次。双击目标可修改。",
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
    "shop": {"present": "买够"},
    "partner": {"present": "伙伴是", "absent": "伙伴不是"},
    "character_candidate": {"present": "候选包含", "absent": "候选不含"},
    "character_owned": {"present": "拥有", "absent": "未拥有"},
    "equipment_candidate": {"present": "候选包含", "absent": "候选不含"},
    "equipment_owned": {"present": "已获得", "absent": "未获得"},
}


def muted_next_kinds(source, port):
    """重复判断或回到已离开的页面时仅提示，不限制连线。"""
    if source == "start":
        return set()
    if source in ADVANCE_TARGETS:
        stages = list(ADVANCE_TARGETS)
        return {"affix", "partner", "environment", "environment_select",
                *stages[:stages.index(source) + 1]}
    muted = {source}
    if source in {"environment", "environment_select", "shop", "character_owned", "equipment_owned"}:
        muted.update(("affix", "partner"))
    if source in {"shop", "character_owned", "equipment_owned"} or (
            source == "environment_select" and port != "otherwise"):
        muted.update(("environment", "environment_select"))
    return muted


class NextMenu(QMenu):
    def add_target(self, text, muted):
        action = self.addAction(text)
        action.setProperty("muted", muted)
        return action

    def initStyleOption(self, option, action):
        super().initStyleOption(option, action)
        # 只改变绘制状态，悬停时恢复高亮，实际动作保持可用。
        if action.property("muted") and not option.state & QStyle.StateFlag.State_Selected:
            option.state &= ~QStyle.StateFlag.State_Enabled


def multi_conditions(choices, ok, summary, search=None):
    """按点选顺序添加独立条件，搜索隐藏的选项仍保留。"""
    choices.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
    choices.setMovement(QListWidget.Movement.Static)
    picked = []

    def refresh():
        labels = [item.text() for item in picked]
        ok.setEnabled(bool(picked))
        ok.setText(f"添加 {len(picked)} 条条件" if picked else "添加条件")
        summary.setToolTip("\n".join(f"{i}. {name}" for i, name in enumerate(labels, 1)))
        if labels:
            text = "、".join(labels[:4]) + (" …" if len(labels) > 4 else "")
            hidden = sum(item.isHidden() for item in picked)
            note = f"（筛选隐藏 {hidden} 项）" if hidden else ""
            summary.setText(f"已选 {len(labels)} 项{note}，分别连线　{text}")
        else:
            summary.setText("点击可多选，再点取消。每项生成一条独立条件，按点击顺序排列。")

    def selection_changed(selected, deselected):
        for index in deselected.indexes():
            picked.remove(choices.item(index.row()))
        for index in selected.indexes():
            picked.append(choices.item(index.row()))
        refresh()

    choices.selectionModel().selectionChanged.connect(selection_changed)
    if search is not None:
        search.setClearButtonEnabled(True)
        search.textChanged.connect(refresh)
    refresh()
    return picked


def card_size(node):
    if node["kind"] == "start" or node["kind"] in ADVANCE_TARGETS:
        return 310, 68
    if node["kind"] in ("keep", "restart"):
        return 210, 68
    return WIDTH, HEADER + ROW * len(exits(node)) + (30 if not node["branches"] else 0)


def button(layout, label, action):
    widget = QPushButton(label)
    widget.clicked.connect(action)
    layout.addWidget(widget)
    return widget


def wire(start, end, lower_edge, *, suggested=False):
    curve = QPainterPath(start)
    # 向左回接时先绕过源卡片右侧，保留每个出口的线头。
    if end.x() < start.x() and end.y() > lower_edge + 20:
        lane = start.x() + 20 + (lower_edge - start.y()) * 0.2
        curve.quadTo(lane, start.y(), lane, start.y() + 13)
        offset = 18 if suggested and end.y() - lower_edge >= 60 else 0
        curve.lineTo(lane, lower_edge + 10 + offset)
        curve.cubicTo(QPointF(lane, end.y() - 12 + offset / 2), end - QPointF(0, 30 - offset), end)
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


def tool_icon(name):
    paths = {
        "connect": "M8 3v5m8-5v5M5 8h14M6 8v4a6 6 0 0 0 12 0V8M12 18v4",
        "play": "M7 4L20 12 7 20Z",
        "stop": "M5 5H19V19H5Z",
        "add": "M5 12H19M12 5V19",
        "remove": "M5 12H19",
        "layout": "M8 3H16V9H8Z M12 9V13M5 16V13H19V16M2 16H8V21H2Z M16 16H22V21H16Z",
        "fit": "M4 9V4H9M15 4H20V9M20 15V20H15M9 20H4V15 M8 9H16V15H8Z",
    }
    fill = "#ffffff" if name in {"play", "stop"} else "none"
    stroke = "none" if fill != "none" else "#bac5d8"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24">'
           f'<path d="{paths[name]}" fill="{fill}" stroke="{stroke}" stroke-width="1.7" '
           'stroke-linejoin="round" stroke-linecap="round"/></svg>')
    pixmap = QPixmap()
    pixmap.loadFromData(svg.encode(), "SVG")
    return QIcon(pixmap)


class PlanName(QLineEdit):
    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.selectAll()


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


def fallback_label(kind):
    return "未买够" if kind == "shop" else "其他情况"


class AddCondition(QGraphicsSimpleTextItem):
    def __init__(self, card):
        super().__init__("＋ 设置购买目标" if card.kind == "shop" else "＋ 添加条件", card)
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


class ConditionIcon(QGraphicsItem):
    def __init__(self, card, mode, label, y):
        super().__init__(card)
        self.included = mode == "present"
        self.setPos(24, y)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setToolTip(f"<span>{escape(label)}</span>")

    def boundingRect(self):
        return QRectF(-11, -11, 22, 22)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(ACTIVE if self.included else "#ff9d99")
        painter.setPen(QPen(color, 1.5))
        painter.setBrush(QColor(color.red(), color.green(), color.blue(), 28))
        painter.drawEllipse(QPointF(), 8, 8)
        painter.setPen(QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.included:
            painter.drawLine(-4, 0, -1, 3)
            painter.drawLine(-1, 3, 4, -3)
        else:
            painter.drawLine(-5, 5, 5, -5)


class AddNext(QGraphicsItem):
    def __init__(self, card, port, y):
        super().__init__(card)
        self.card, self.port = card, port
        self.setPos(card.rect().width() - 36, y)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("添加下一步 · 新建节点或连接已有节点")

    def boundingRect(self):
        return QRectF(-15, -15, 30, 30)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = option.state & QStyle.StateFlag.State_MouseOver
        painter.setBrush(QColor("#7966c5" if hover else "#484566"))
        painter.setPen(QPen(QColor(SELECTED if hover else "#756ba0"), 1))
        painter.drawRoundedRect(QRectF(-11, -11, 22, 22), 6, 6)
        painter.setPen(QPen(QColor("#ffffff" if hover else "#d7cbff"), 2,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(-5, 0, 5, 0)
        painter.drawLine(0, -5, 0, 5)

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
        marker = "»" if self.kind in ADVANCE_TARGETS else {"start": "●", "keep": "■", "restart": "↻"}.get(self.kind, "◇")
        self.text(marker, 15, 14, color=accent)
        title = self.text(LABELS[node["kind"]], 37, 12, color="#f0f2f7")
        title.setFont(QFont("Microsoft YaHei", 12, QFont.Weight.DemiBold))
        if node["kind"] in ("keep", "restart"):
            self.text("保留当前现场" if node["kind"] == "keep" else "放弃本局并重新开始", 37, 40, color="#bac2cf")
        if node["kind"] == "start":
            self.text("开始刷取", 37, 40, color="#bac2cf")
        if self.kind in ADVANCE_TARGETS:
            self.text("到达备战后继续", 37, 40, color="#bac2cf")
        if node["kind"] in JUDGMENTS and not node["branches"]:
            AddCondition(self)
        for i, (port, target) in enumerate(exits(node)):
            if port == "next":
                self.ports[port] = Port(self, port, height / 2, target is not None)
                if target is None:
                    AddNext(self, port, height / 2)
                continue
            y = HEADER + i * ROW + (30 if not node["branches"] else 0)
            if isinstance(port, int):
                branch = node["branches"][port]
                label = editor.branch_label(node["kind"], branch)
                icon = self.kind in {"affix", "environment", "character_candidate", "equipment_candidate"}
                if icon:
                    ConditionIcon(self, branch["mode"], label, y + 15)
                x = 41 if icon else 15
                text = branch["target"] if icon else label
                displayed = QFontMetricsF(QFont("Microsoft YaHei", 10)).elidedText(
                    text, Qt.TextElideMode.ElideRight, width - x - (60 if target is None else 24))
                item = self.text(displayed, x, y + 6)
                if icon or displayed != text:
                    item.setToolTip(f"<span>{escape(label)}</span>")
            else:
                self.text(fallback_label(self.kind), 15, y + 6)
            self.ports[port] = Port(self, port, y + 15, target is not None)
            if target is None:
                AddNext(self, port, y + 15)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        border = ACTIVE if self.drop_highlight else SELECTED if self.isSelected() else PENDING if self.pending else ACTIVE if self.trace else "#566172"
        painter.setPen(QPen(QColor(border), 3 if self.drop_highlight else 2 if self.isSelected() or self.pending or self.trace else 1))
        painter.setBrush(QColor("#394152" if self.isSelected() else CARD_BACKGROUND))
        painter.drawRoundedRect(self.rect(), 8, 8)
        painter.setPen(QPen(QColor("#566172"), 1))
        divider = HEADER - 4 if self.kind in JUDGMENTS else 37
        painter.drawLine(QPointF(15, divider), QPointF(self.rect().width() - 15, divider))

    def text(self, label, x, y, color="#e6e9ef", parent=None):
        item = QGraphicsSimpleTextItem(label, self if parent is None else parent)
        item.setBrush(QColor(color))
        item.setFont(QFont("Microsoft YaHei", 10))
        item.setPos(x, y)
        return item

    def contextMenuEvent(self, event):
        self.editor.open_inspector(self.node_id)
        event.accept()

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
        self.suggestion_press = None
        self.minimum_scale = 0.15
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Windows 下局部重绘会留下拖动卡片的旧边框。
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def event(self, event):
        # Tab 的焦点切换先于 keyPressEvent，只在画布有建议时接管。
        if (event.type() == QEvent.Type.KeyPress and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Escape) and self.editor.completions.lines):
            if event.key() == Qt.Key.Key_Tab:
                self.editor.completions.accept()
            else:
                self.editor.completions.clear()
            return True
        return super().event(event)

    def item_at(self, event, item_type):
        for item in self.items(event.position().toPoint()):
            while item is not None:
                if isinstance(item, item_type):
                    return item
                item = item.parentItem()
        return None

    def contextMenuEvent(self, event):
        if event.reason() == QContextMenuEvent.Reason.Mouse and self.itemAt(event.pos()) is None:
            self.editor.inspector.hide()
            self.editor.add_node_menu(event.globalPos(), self.mapToScene(event.pos()))
            event.accept()
            return
        if event.reason() == QContextMenuEvent.Reason.Keyboard and self.editor.selected() is not None:
            self.editor.open_inspector(self.editor.selected())
            event.accept()
            return
        super().contextMenuEvent(event)

    def mousePressEvent(self, event):
        self.suggestion_press = None
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and isinstance(item, (PreviewLine, PreviewEnd)):
            self.suggestion_press = item
            event.accept()
            return
        self.editor.completions.clear()
        if event.button() != Qt.MouseButton.RightButton or self.item_at(event, Card) is None:
            self.editor.inspector.hide()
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
        if self.suggestion_press is not None:
            item, self.suggestion_press = self.suggestion_press, None
            if event.button() == Qt.MouseButton.LeftButton and self.itemAt(event.position().toPoint()) is item:
                self.editor.completions.accept(item.port)
            event.accept()
            return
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
        self.editor.update_zoom_label()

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
        self.resize(960, 620)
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
        for key, label in self.equipment_names.items():
            base = key.removesuffix("_privilege")
            if key == label and base != key and self.equipment_names.get(base, base) != base:
                self.equipment_names[key] = self.equipment_names[base] + "·特权"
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
        self.completions = Completions(self, wire, muted_next_kinds)
        self.reset()
        QTimer.singleShot(0, self, self.fit)

    def create_ui(self):
        base = QWidget()
        self.setCentralWidget(base)
        layout = QVBoxLayout(base)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(12, 6, 12, 6)
        layout.addLayout(toolbar)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        toolbar.addLayout(bar, 1)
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
        divider = QFrame()
        divider.setFixedSize(1, 18)
        divider.setStyleSheet("background: #3a404c;")
        bar.addWidget(divider)
        add_node = QPushButton(tool_icon("add"), "节点")
        add_node.setObjectName("flatAction")
        add_node.setToolTip("添加节点（也可右键点击画布空白处）")
        add_node.clicked.connect(lambda: self.add_node_menu(add_node.mapToGlobal(add_node.rect().bottomLeft())))
        bar.addWidget(add_node)
        arrange = QToolButton()
        arrange.setIcon(tool_icon("layout"))
        arrange.setIconSize(QSize(19, 19))
        arrange.setFixedSize(30, 30)
        arrange.setToolTip("自动整理节点")
        arrange.setAccessibleName("自动整理")
        arrange.clicked.connect(self.arrange)
        bar.addWidget(arrange)
        bar.addStretch()
        self.name = PlanName()
        self.name.setObjectName("planName")
        self.name.setToolTip("双击重命名方案")
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name.returnPressed.connect(self.canvas.setFocus)
        self.name.setPlaceholderText("方案名称")
        self.name.textEdited.connect(self.rename)
        self.name.editingFinished.connect(self.record_change)
        toolbar.addWidget(self.name, 2)
        self.run_controls = QHBoxLayout()
        self.run_controls.addStretch()
        toolbar.addLayout(self.run_controls, 1)
        self.preview_action = QAction("预览", self)
        self.preview_action.triggered.connect(self.preview_dialog)
        preview = QPushButton("预览")
        preview.setFixedSize(68, 32)
        preview.setToolTip("模拟路线，查看所有分支")
        preview.clicked.connect(self.preview_action.trigger)
        self.run_controls.addWidget(preview)
        if self.host is None:
            self.menuBar().addMenu("工具(&T)").addAction(self.preview_action)

        self.canvas_layout = QGridLayout()
        layout.addLayout(self.canvas_layout, 1)
        self.canvas_layout.addWidget(self.canvas, 0, 0)
        self.inspector = QFrame()
        self.inspector.setObjectName("inspector")
        self.inspector.setFixedWidth(280)
        self.inspector.hide()
        self.canvas_layout.addWidget(self.inspector, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        panel = QVBoxLayout(self.inspector)
        heading = QHBoxLayout()
        panel.addLayout(heading)
        self.selection = QLabel()
        self.selection.setObjectName("nodeTitle")
        # 防：自定义投资环境名称含富文本标记时被 QLabel 解释为格式。
        self.selection.setTextFormat(Qt.TextFormat.PlainText)
        heading.addWidget(self.selection, 1)
        close = QToolButton()
        close.setText("×")
        close.setObjectName("closeInspector")
        close.setToolTip("关闭节点详情 (Esc)")
        close.setFixedSize(26, 26)
        close.clicked.connect(self.inspector.hide)
        heading.addWidget(close)
        QShortcut(QKeySequence("Esc"), self.inspector, activated=self.inspector.hide)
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
        self.conditions.setToolTip("双击修改条件，拖动调整顺序")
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
        self.add_condition = button(actions, "", self.add_branch)
        self.add_condition.setIcon(tool_icon("add"))
        self.add_condition.setToolTip("添加条件")
        self.add_condition.setAccessibleName("添加条件")
        self.edit_purchase = button(actions, "修改目标", self.edit_branch)
        remove_condition = button(actions, "", self.remove_branch)
        remove_condition.setIcon(tool_icon("remove"))
        remove_condition.setToolTip("删除条件")
        remove_condition.setAccessibleName("删除条件")
        panel.addWidget(self.branch_controls)
        self.run_environment_button = button(panel, "执行此环境选择", self.run_environment)
        self.run_partner_button = button(panel, "判断当前奇遇伙伴", self.run_partner)
        self.run_judge_button = button(panel, "判断当前角色或装备", self.run_judge)
        self.delete_button = button(panel, "删除节点", self.delete_node)
        self.delete_button.setObjectName("deleteNode")
        self.delete_button.setToolTip("删除节点 (Delete)")
        footer = QHBoxLayout()
        layout.addLayout(footer)
        footer.setContentsMargins(12, 3, 10, 3)
        footer.setSpacing(6)
        self.status = QLabel()
        self.status.setObjectName("editorStatus")
        # 防：文件里的节点 ID 和路径可能包含被 Qt 解释为富文本的字符。
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        footer.addWidget(self.status, 1)
        self.status.setWordWrap(True)
        self.hint = QLabel("右键空白处新建 · 右键节点编辑 · 拖动圆点连线")
        self.hint.setObjectName("canvasHint")
        self.hint.setToolTip("从节点右侧圆点拖到目标节点即可连线，拖到空白处可新建节点")
        footer.addWidget(self.hint)
        self.reconnect_button = button(footer, "改接目标", self.reconnect_edge)
        self.insert_button = button(footer, "插入节点", self.insert_on_selected_edge)
        self.disconnect_button = button(footer, "断开连接", self.disconnect_edge)
        for control in (self.reconnect_button, self.insert_button, self.disconnect_button):
            control.setObjectName("flatAction")
        self.zoom_label = QToolButton()
        self.zoom_label.setFixedSize(54, 26)
        self.zoom_label.setToolTip("恢复 100% 缩放")
        self.zoom_label.clicked.connect(lambda: self.canvas.zoom(1 / self.canvas.transform().m11()))
        self.update_zoom_label()
        footer.addWidget(self.zoom_label)
        fit = QToolButton()
        fit.setIcon(tool_icon("fit"))
        fit.setFixedSize(26, 26)
        fit.setToolTip("适应画布")
        fit.setAccessibleName("适应画布")
        fit.clicked.connect(self.fit)
        footer.addWidget(fit)
        self.scene.selectionChanged.connect(self.show_selection)
        QShortcut(QKeySequence.StandardKey.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, activated=self.redo)
        delete_shortcut = QShortcut(QKeySequence("Delete"), self.canvas, activated=self.delete_selection)
        delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.setStyleSheet(DARK_STYLE + """
            QGraphicsView { border: none; border-top: 1px solid #313743; border-bottom: 1px solid #313743; }
            #planName { background: transparent; border: 1px solid transparent; font-weight: 600; padding: 4px; }
            #planName:hover { background: #242933; }
            #planName:focus { background: #242933; border-color: #8a7bd2; }
            #flatAction, #inspector QPushButton {
                border: none; background: transparent; padding: 5px 8px; color: #c3cede;
            }
            #flatAction:hover, #flatAction:focus, #inspector QPushButton:hover, #inspector QPushButton:focus {
                background: #394151; color: #ffffff;
            }
            #inspector QPushButton#deleteNode { color: #ed9b9d; }
            #stopRun { background: #a14550; color: white; border: none; padding: 4px; }
            #stopRun:hover { background: #bc5260; }
            #stopRun:disabled { background: #59333c; }
            QPushButton[primary="true"] { padding: 4px 10px; }
            #editorStatus { color: #b6bfcc; }
            #canvasHint { color: #9da8bb; font-size: 12px; }
            #nodeTitle { font-size: 16px; font-weight: 600; }
            QFrame#inspector { background: #292e38; border: 1px solid #626b80; border-radius: 9px; }
            QFrame#nodeDetails { background: transparent; border: none; }
            #nodeDescription { color: #a8b2c2; }
            #inspectorConditions { background: transparent; border: none; padding: 0; }
            QToolButton { border: none; background: transparent; padding: 0; }
            QToolButton:hover, QToolButton:focus { background: #3b4250; border-radius: 4px; }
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
        else:
            self.status.setText("方案完整")

    def rebuild(self, selected=None):
        self.completions.clear()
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
        self.completions.clear()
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
        self.update_zoom_label()

    def update_zoom_label(self):
        self.zoom_label.setText(f"{self.canvas.transform().m11():.0%}")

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
        if kind == "shop":
            return f"买够 {target} × {branch['quantity']}　最多刷新 {branch['refresh_limit']} 次"
        if kind == "equipment_owned":
            target = self.equipment_names.get(target, target)
        return f"{MODE_LABELS[kind][branch['mode']]} {target}"

    def open_inspector(self, node_id):
        self.scene.clearSelection()
        card = self.cards[node_id]
        card.setSelected(True)
        center = self.canvas.mapFromScene(card.sceneBoundingRect().center())
        side = Qt.AlignmentFlag.AlignLeft if center.x() > self.canvas.viewport().width() / 2 else Qt.AlignmentFlag.AlignRight
        self.canvas_layout.setAlignment(self.inspector, side | Qt.AlignmentFlag.AlignVCenter)
        self.inspector.show()
        self.inspector.raise_()

    def show_selection(self):
        node_id = self.selected()
        if self.completions.source != node_id:
            self.completions.clear()
        node = self.nodes[node_id] if node_id is not None else None
        edge = self.selected_edge()
        affix = node is not None and node["kind"] in JUDGMENTS
        if edge is not None:
            source = self.nodes[edge.source]
            if isinstance(edge.port, int):
                branch = source["branches"][edge.port]
                port = self.branch_label(source["kind"], branch)
            else:
                port = "到达备战" if source["kind"] in ADVANCE_TARGETS else "进入流程" if edge.port == "next" else fallback_label(source["kind"])
            self.selection.setText(f"连接线\n{LABELS[source['kind']]} [{edge.source}] · {port}\n"
                                   f"→ {LABELS[self.nodes[edge.target]['kind']]} [{edge.target}]")
        else:
            self.selection.setText(LABELS[node["kind"]] if node is not None else "选择节点或连接线以编辑")
        if node is None:
            self.inspector.hide()
        self.hint.setVisible(edge is None)
        self.disconnect_button.setVisible(edge is not None)
        self.reconnect_button.setVisible(edge is not None)
        self.insert_button.setVisible(edge is not None)
        if edge is not None:
            for control in (self.reconnect_button, self.insert_button, self.disconnect_button):
                control.setToolTip(escape(self.selection.text()))
        self.delete_button.setVisible(node is not None and node["kind"] != "start")
        self.node_description.setText(NODE_DESCRIPTIONS[node["kind"]] if node is not None else "")
        self.condition_pages.setVisible(affix)
        self.node_details.setSizePolicy(QSizePolicy.Policy.Preferred,
                                        QSizePolicy.Policy.Expanding if affix else QSizePolicy.Policy.Fixed)
        self.node_details.setVisible(node is not None)
        shopping = affix and node["kind"] == "shop"
        self.add_empty_condition.setText("＋ 设置购买目标" if shopping else "＋ 添加条件")
        self.branch_controls.setVisible(affix and bool(node["branches"]))
        self.add_condition.setVisible(not shopping)
        self.edit_purchase.setVisible(shopping)
        self.run_environment_button.setVisible(node is not None and node["kind"] == "environment_select" and self.host is not None)
        self.run_partner_button.setVisible(node is not None and node["kind"] == "partner" and self.host is not None)
        self.run_judge_button.setVisible(node is not None and node["kind"] in {"character_owned", "equipment_owned"}
                                         and self.host is not None)
        self.conditions.clear()
        if affix:
            for i, branch in enumerate(node["branches"], 1):
                self.conditions.addItem(f"{i}. {self.branch_label(node['kind'], branch)}")
            if shopping and node["branches"]:
                self.conditions.setCurrentRow(0)
            self.condition_pages.setMaximumHeight(max(68, min(148, self.conditions.count() * 30 + 10)))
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
        if target is not None:
            self.completions.show(node_id)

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
        choices = {menu.addAction(f"{LABELS[kind]}（{fallback_label(kind)}接回原目标）"): kind
                   for kind in JUDGMENTS_MENU}
        for kind in ADVANCE_TARGETS:
            choices[menu.addAction(f"{LABELS[kind]}（到达后接回原目标）")] = kind
        action = menu.exec(self.insert_button.mapToGlobal(self.insert_button.rect().bottomLeft()))
        if action in choices:
            point = edge.path().pointAtPercent(0.5)
            self.insert_node(edge.source, edge.port, choices[action], point)

    def insert_node(self, source, port, kind, position):
        target = dict(exits(self.nodes[source]))[port]
        key = self.create_node(kind, position)
        self.nodes[key]["next" if kind in ADVANCE_TARGETS else "otherwise"] = target
        set_exit(self.nodes[source], port, key)
        self.changed(key)
        self.canvas.ensureVisible(self.cards[key], 40, 40)

    def create_node(self, kind, position):
        key = uuid4().hex[:8]
        child = {"kind": kind, "position": [position.x(), position.y()]}
        if kind in JUDGMENTS:
            child.update(branches=[], otherwise=None)
        elif kind in ADVANCE_TARGETS:
            child["next"] = None
        self.nodes[key] = child
        return key

    def add_node_menu(self, position, scene_position=None):
        menu = QMenu(self)
        choices = {menu.addAction(LABELS[kind]): kind for kind in NEXT_KINDS}
        action = menu.exec(position)
        if action in choices:
            if scene_position is None:
                point = self.canvas.mapToScene(self.canvas.viewport().rect().center())
                rectangle = QRectF(point.x(), point.y(), WIDTH + 20, HEADER + ROW + 20)
                while any(rectangle.intersects(card.sceneBoundingRect()) for card in self.cards.values()):
                    rectangle.translate(WIDTH + 45, 0)
                scene_position = rectangle.topLeft()
            key = self.create_node(choices[action], scene_position)
            self.changed(key)
            self.canvas.ensureVisible(self.cards[key], 40, 40)

    def port_menu(self, node_id, port, position, scene_position=None):
        node = self.nodes[node_id]
        muted = muted_next_kinds(node["kind"], port)
        menu = NextMenu(self)
        add = {menu.add_target("新建 " + LABELS[kind], kind in muted): kind
               for kind in NEXT_KINDS}
        choices = NextMenu("连接已有节点", menu)
        menu.addMenu(choices)
        links = {}
        for key, item in self.nodes.items():
            kind = item["kind"]
            if key == node_id or kind == "start":
                continue
            skips_read = kind in JUDGMENTS and all(
                target is not None and self.nodes[target]["kind"] == "restart" for _, target in exits(item))
            links[choices.add_target(f"{LABELS[kind]} · {key}", kind in muted or skips_read)] = key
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
        choices.setStyleSheet(CONDITION_CARD_STYLE)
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
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if index is None:
            summary = QLabel()
            summary.setTextFormat(Qt.TextFormat.PlainText)
            summary.setWordWrap(True)
            layout.addWidget(summary)
            picked = multi_conditions(choices, ok, summary)
        else:
            choices.setCurrentItem(choices.findItems(current["target"], Qt.MatchFlag.MatchExactly)[0])
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            if index is None:
                branches.extend({"mode": mode.currentData(), "target": item.text(), "next": None}
                                for item in picked)
            else:
                branches[index] = {"mode": mode.currentData(), "target": choices.currentItem().text(),
                                   "next": current["next"]}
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
        if kind == "shop":
            dialog.setWindowTitle("刷商店 · 当前备战")
            quantity, limit = QSpinBox(), QSpinBox()
            quantity.setObjectName("quantity")
            limit.setObjectName("refreshLimit")
            quantity.setRange(1, 2147483647)
            limit.setRange(0, 2147483647)
            quantity.setValue(current["quantity"] if current else 1)
            limit.setValue(current["refresh_limit"] if current else 0)
            limit.setSpecialValueText("0 · 只看当前货架")
            layout.addRow("购买张数", quantity)
            layout.addRow("最多刷新", limit)
            layout.addRow(QLabel("免费与付费刷新都计次。付费刷新会消耗金币。"))
        else:
            layout.addRow("判断", mode)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if kind == "shop":
            ok.setText("确定")
            buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        target = current["target"] if current else ""
        choices = None
        picked = None
        if kind in {"shop", "character_owned", "equipment_owned"}:
            equipment = kind == "equipment_owned"
            if equipment:
                dialog.resize(656, 452)
                names = {key: self.equipment_names[key] for key in BASIC_EQUIPMENT}
            else:
                dialog.resize(420, 530 if kind == "shop" else 470)
                names = {name: name for name in roster()[0]}
                # 防：旧方案可能含有名单以外的角色，编辑时保留原条件。
                if current:
                    names.setdefault(target, target)
                names = dict(sorted(names.items(), key=lambda item: item[1].casefold()))
            search = QLineEdit()
            search.setObjectName("ownedSearch")
            search.setPlaceholderText("搜索基础装备名称或 ID" if equipment else "搜索名称")
            layout.addRow(search)
            choices = QListWidget()
            choices.setObjectName("ownedChoices")
            layout.addRow(choices)
            if equipment:
                choices.setViewMode(QListWidget.ViewMode.IconMode)
                choices.setMovement(QListWidget.Movement.Static)
                choices.setResizeMode(QListWidget.ResizeMode.Adjust)
                choices.setIconSize(QSize(74, 74))
                choices.setSpacing(7)
                choices.setStyleSheet(CONDITION_CARD_STYLE)
                detail = QLabel()
                detail.setTextFormat(Qt.TextFormat.PlainText)
                detail.setWordWrap(True)
                layout.addRow(detail)
            for key, label in names.items():
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, key)
                if equipment:
                    item.setSizeHint(QSize(139, 116))
                    item.setIcon(QIcon(str(EQUIPMENT_DIR / f"{key}.png")))
                    item.setToolTip(f"{label}（{key}）")
                choices.addItem(item)
                if key == target:
                    choices.setCurrentItem(item)

            def update_ok():
                item = choices.currentItem()
                ok.setEnabled(item is not None and not item.isHidden())
                if equipment:
                    if ok.isEnabled():
                        detail.setText(item.toolTip())
                    elif current and target not in names:
                        detail.setText("旧条件使用非基础装备。选择基础装备可替换，取消可保留原条件。")
                    else:
                        detail.setText("请选择一件基础装备")

            def filter_choices(value):
                query = value.strip().casefold()
                for i in range(choices.count()):
                    item = choices.item(i)
                    key = item.data(Qt.ItemDataRole.UserRole)
                    item.setHidden(query not in item.text().casefold() and query not in key.casefold())
                if picked is None:
                    update_ok()

            search.textChanged.connect(filter_choices)
            if equipment and index is None:
                picked = multi_conditions(choices, ok, detail, search)
            else:
                choices.currentItemChanged.connect(update_ok)
                update_ok()
            if current and kind == "shop":
                search.setText(target)
            QWidget.setTabOrder(search, choices)
            search.setFocus()
        else:
            name = QLineEdit(target)
            layout.addRow("名称", name)
            ok.setEnabled(bool(target.strip()))
            name.textChanged.connect(lambda value: ok.setEnabled(bool(value.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec():
            branches = self.nodes[node_id]["branches"]
            if picked is not None:
                branches.extend({"mode": mode.currentData(), "target": item.data(Qt.ItemDataRole.UserRole),
                                 "next": None} for item in picked)
                self.changed(node_id)
                return
            target = name.text().strip() if choices is None else choices.currentItem().data(Qt.ItemDataRole.UserRole)
            value = {"mode": mode.currentData(), "target": target,
                     "next": current["next"] if current else None}
            if kind == "shop":
                value.update(quantity=quantity.value(), refresh_limit=limit.value())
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

    def delete_selection(self):
        if self.selected_edge() is not None:
            self.disconnect_edge()
        elif self.selected() is not None:
            self.delete_node()

    def delete_node(self):
        node_id = self.selected()
        if node_id is None or self.nodes[node_id]["kind"] == "start":
            return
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
        from opening_preview import render_plan, route_view

        dialog = QDialog(self)
        dialog.setWindowTitle("方案预览")
        layout = QVBoxLayout(dialog)
        view = QTextBrowser()
        view.setObjectName("allSteps")
        view.setOpenLinks(False)
        view.setStyleSheet("QTextBrowser { background: #20242c; color: #e3e7ef; padding: 12px; border: none; }")
        view.setHtml(render_plan(self.plan, self.icons, self.branch_label))
        tabs = QTabWidget()
        tabs.setStyleSheet("QTabWidget::pane { border: 0; } QTabBar::tab { background: #303643; padding: 9px 20px; }"
                           "QTabBar::tab:selected { background: #514878; color: white; }")
        tabs.addTab(route_view(self.plan, self.icons, self.branch_label), "模拟路线")
        tabs.addTab(view, "全部步骤")
        layout.addWidget(tabs)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        screen = self.screen()
        dialog.resize(730, min(680, screen.availableGeometry().height() - 80) if screen else 680)
        dialog.exec()
        dialog.deleteLater()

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
