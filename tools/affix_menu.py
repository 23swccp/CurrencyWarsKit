"""词条卡片和条件选择器共用的详情弹层。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QLabel, QListWidget, QMenu, QVBoxLayout, QWidget, QWidgetAction


def affix_menu(parent, name, description):
    menu = QMenu(parent)
    panel = QWidget()
    panel.setFixedWidth(340)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(14, 10, 14, 10)
    layout.setSpacing(5)
    title = QLabel(name)
    title.setTextFormat(Qt.TextFormat.PlainText)
    title.setWordWrap(True)
    font = title.font()
    font.setBold(True)
    title.setFont(font)
    body = QLabel(description)
    body.setTextFormat(Qt.TextFormat.PlainText)
    body.setWordWrap(True)
    body.setObjectName("affixDescription")
    layout.addWidget(title)
    layout.addWidget(body)
    details = QWidgetAction(menu)
    details.setDefaultWidget(panel)
    menu.addAction(details)
    return menu


class AffixList(QListWidget):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        item = self.currentItem() if event.reason() == QContextMenuEvent.Reason.Keyboard else self.itemAt(event.pos())
        if item is not None:
            menu = affix_menu(self, item.text(), item.data(Qt.ItemDataRole.UserRole))
            menu.exec(event.globalPos())
            menu.deleteLater()
