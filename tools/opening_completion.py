"""节点连线建议与预览图元。建议中的空目标表示接受时需要新建终点。"""

from typing import NamedTuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPathStroker, QPen
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsRectItem

from flow.opening_rules import JUDGMENTS, LABELS, exits, layers, shop_policy


class Suggestion(NamedTuple):
    target: str | None
    kind: str
    reason: str


def suggest(nodes, source, muted):
    node = nodes[source]
    if node["kind"] not in JUDGMENTS or not node["branches"] or shop_policy(node):
        return {}
    groups = {}
    for branch in node["branches"]:
        if branch["next"] is not None:
            if branch["next"] not in nodes:
                return {}
            groups.setdefault(branch["mode"], set()).add(branch["next"])
    suggestions = {}
    destinations = set()
    for port, branch in enumerate(node["branches"]):
        target = branch["next"]
        if target is None:
            candidates = groups.get(branch["mode"], set())
            if len(candidates) != 1:
                continue
            target = next(iter(candidates))
            kind = nodes[target]["kind"]
            if kind in muted:
                continue
            suggestions[port] = Suggestion(target, kind, "同类条件已连接到此节点")
        destinations.add(nodes[target]["kind"])
    if node["otherwise"] is not None or any(
            b["next"] is None and i not in suggestions for i, b in enumerate(node["branches"])):
        return suggestions
    if destinations == {"restart"}:
        kind, reason = "keep", "所有条件都重开，其他情况建议保留"
    elif "restart" not in destinations:
        kind, reason = "restart", "所有条件都继续或保留，其他情况建议重开"
    else:
        return suggestions
    if kind in muted:
        return suggestions
    target = next((key for key, item in nodes.items() if item["kind"] == kind), None)
    if target is None:
        reason += "（将新建终点）"
    suggestions["otherwise"] = Suggestion(target, kind, reason)
    return suggestions


class PreviewLine(QGraphicsPathItem):
    def __init__(self, path, port, suggestion):
        super().__init__(path)
        self.port = port
        self.target = suggestion.target
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{suggestion.reason}。单击接受 → {LABELS[suggestion.kind]}")
        self.highlight(False)

    def shape(self):
        stroker = QPainterPathStroker()
        stroker.setWidth(8)
        return stroker.createStroke(self.path())

    def highlight(self, hovered):
        self.setPen(QPen(QColor("#c0a6ff" if hovered else "#596477"), 3 if hovered else 2,
                         Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        # 位于实线与卡片之间，避免实线较宽的点击区域遮挡建议。
        self.setZValue(0.5 if hovered else 0.25)

    def hoverEnterEvent(self, event):
        self.highlight(True)

    def hoverLeaveEvent(self, event):
        self.highlight(False)


class PreviewEnd(QGraphicsRectItem):
    port = "otherwise"

    def __init__(self, kind, position):
        super().__init__(0, 0, 210, 68)
        self.setPos(position)
        self.kind = kind
        self.setPen(QPen(QColor("#454e5e"), 1))
        self.setBrush(QColor("#272c36"))
        self.setZValue(0.75)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("单击新建终点并连接其他情况")

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawRoundedRect(self.rect(), 8, 8)
        painter.setPen(QColor("#a1aabd"))
        painter.drawText(QRectF(14, 6, 182, 28), Qt.AlignmentFlag.AlignVCenter, LABELS[self.kind])
        painter.setPen(QColor("#8993a5"))
        painter.drawText(QPointF(14, 51), "建议新建 · 单击接受")


class Completions:
    def __init__(self, editor, wire, muted_kinds):
        self.editor = editor
        self.wire = wire
        self.muted_kinds = muted_kinds
        self.source = self.end = None
        self.lines = {}
        self.default_hint = editor.hint.text(), editor.hint.toolTip()

    def clear(self):
        if not self.lines:
            return
        editor = self.editor
        for item in self.lines.values():
            editor.scene.removeItem(item)
        if self.end is not None:
            editor.scene.removeItem(self.end)
        self.end = self.source = None
        self.lines.clear()
        editor.hint.setText(self.default_hint[0])
        editor.hint.setToolTip(self.default_hint[1])

    def show(self, source):
        self.clear()
        editor = self.editor
        # 所有条件出口共用规则，0 代表第一条条件。
        muted = self.muted_kinds(editor.nodes[source]["kind"], 0)
        suggestions = suggest(editor.nodes, source, muted)
        if not suggestions:
            return
        self.source = source
        card = editor.cards[source]
        bounds = card.sceneBoundingRect()
        for port, suggestion in suggestions.items():
            if suggestion.target is None:
                end = PreviewEnd(suggestion.kind, bounds.bottomLeft() + QPointF(0, 65))
                while any(end.sceneBoundingRect().intersects(c.sceneBoundingRect()) for c in editor.cards.values()):
                    end.moveBy(end.rect().width() + 35, 0)
                editor.scene.addItem(end)
                self.end = end
            else:
                end = editor.cards[suggestion.target]
            inlet = end.scenePos() + QPointF(end.rect().width() / 2, 0)
            path = self.wire(card.ports[port].scenePos(), inlet, bounds.bottom(), suggested=True)
            line = PreviewLine(path, port, suggestion)
            self.lines[port] = line
            editor.scene.addItem(line)
        editor.expand_canvas()
        editor.hint.setText(f"Tab 接受 {len(self.lines)} 条建议　·　Esc 忽略")
        editor.hint.setToolTip("单击暗色连线或建议节点接受一条，按 Tab 接受全部。Ctrl+Z 可撤销本次补全。")
        editor.canvas.setFocus()

    def accept(self, port=None):
        editor, source = self.editor, self.source
        node = editor.nodes[source]
        ports = list(self.lines) if port is None else [port]
        current = dict(exits(node))
        # 防：建议只填空出口，不能覆盖用户已改接的目标。
        if any(current[key] is not None for key in ports):
            self.clear()
            return
        created = None
        for key in ports:
            target = self.lines[key].target
            if target is None:
                created = target = editor.create_node(self.end.kind, self.end.pos())
            if key == "otherwise":
                node["otherwise"] = target
            else:
                node["branches"][key]["next"] = target
        try:
            layers(editor.nodes)
        except ValueError as error:
            for key in ports:
                if key == "otherwise":
                    node["otherwise"] = None
                else:
                    node["branches"][key]["next"] = None
            if created is not None:
                del editor.nodes[created]
            self.clear()
            editor.status.setText(str(error))
            return
        editor.changed(source)
        if port is not None:
            self.show(source)
