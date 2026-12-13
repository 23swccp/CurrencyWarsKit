"""把常用的顺序筛选表单转换为现有开局节点。"""
import logging
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListView, QPushButton, QVBoxLayout)

from game.traits import roster

ASSETS = Path(__file__).resolve().parents[1] / "asset"


def portrait(name):
    path = ASSETS / "character" / f"{name}.png"
    image = QPixmap(str(path))
    # 防：Qt 加载失败时返回空图，无法对空缓冲取峰值，保留名称供选择。
    if image.isNull():
        logging.getLogger("cw.gui").warning("快速编辑角色头像加载失败，文件缺失或无法解码：%s", path)
        return image
    # 角色图集有两档亮度。32×32 采样的最高通道值分别为 126–128 和 255。
    sample = image.toImage().scaled(32, 32).convertToFormat(QImage.Format.Format_RGB888)
    if max(sample.constBits()) <= 128:
        bright = image.copy()
        with QPainter(bright) as painter:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            painter.drawPixmap(0, 0, image)
        return bright
    return image


class PictureChoice(QComboBox):
    CARD_SIZE = QSize(130, 158)

    def __init__(self, multiple):
        super().__init__()
        self.multiple = multiple
        self.rows = []
        self.currentIndexChanged.connect(self.single_row)

    def single_row(self, row):
        self.rows = [row] if row > 0 else []
        self.setToolTip("")

    def set_rows(self, rows):
        self.setCurrentIndex(rows[0] if rows else 0)
        self.rows = list(rows)
        self.setToolTip("、".join(self.itemText(i) for i in rows))
        self.update()

    # 防：组合框默认的方向键、键入搜索和滚轮会把多选结果替换为单项。
    def keyPressEvent(self, event):
        if not self.multiple:
            super().keyPressEvent(event)
        elif event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Space, Qt.Key.Key_F4):
            self.showPopup()
        else:
            event.ignore()

    def wheelEvent(self, event):
        if self.multiple:
            event.ignore()
        else:
            super().wheelEvent(event)

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if len(self.rows) > 1:
            option.currentText = f"已选 {len(self.rows)} 项　" + "、".join(self.itemText(i) for i in self.rows)

    def showPopup(self):
        dialog = QDialog(self.window())
        dialog.setWindowTitle(self.accessibleName())
        screen = self.screen().availableGeometry()
        compact = self.count() - 1 <= 8
        width = (4 if compact else 6) * self.CARD_SIZE.width() + 50
        height = 2 * self.CARD_SIZE.height() + 124 if compact else 620
        dialog.resize(min(width, screen.width() - 40), min(height, screen.height() - 80))
        layout = QVBoxLayout(dialog)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        search = QLineEdit()
        search.setPlaceholderText("搜索" + self.accessibleName())
        search.setClearButtonEnabled(True)
        controls.addWidget(search, 1)
        clear = QPushButton(self.itemText(0))
        clear.setAutoDefault(False)
        controls.addWidget(clear)
        grid = QListView()
        grid.setObjectName("pictureGrid")
        grid.setModel(self.model())
        grid.setViewMode(QListView.ViewMode.IconMode)
        grid.setMovement(QListView.Movement.Static)
        grid.setResizeMode(QListView.ResizeMode.Adjust)
        grid.setEditTriggers(QListView.EditTrigger.NoEditTriggers)
        grid.setIconSize(QSize(100, 112))
        grid.setGridSize(self.CARD_SIZE)
        grid.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        grid.setStyleSheet('''
            QListView { background: #191c23; border: none; outline: none; }
            QListView::item { background: #292f3a; border: 1px solid #434c5b;
                              margin: 4px; padding: 6px; border-radius: 8px; }
            QListView::item:hover { background: #383f50; border-color: #9185cc; }
            QListView::item:selected { background: #403863; border: 2px solid #b6a5ff; }
        ''')
        layout.addWidget(grid, 1)
        empty = QLabel("没有匹配的选项")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(empty, 1)
        empty.hide()
        grid.setRowHidden(0, True)
        if self.multiple:
            grid.setSelectionMode(QListView.SelectionMode.MultiSelection)
        selection = grid.selectionModel()
        for row in self.rows:
            selection.select(self.model().index(row, 0), QItemSelectionModel.SelectionFlag.Select)
        if self.rows:
            selection.setCurrentIndex(self.model().index(self.rows[0], 0), QItemSelectionModel.SelectionFlag.NoUpdate)

        def filter_cards(text):
            query = text.strip().casefold()
            found = False
            for i in range(1, self.count()):
                matches = query in (self.itemText(i) + " " + self.itemData(i)).casefold()
                grid.setRowHidden(i, not matches)
                found |= matches
            grid.setVisible(found)
            empty.setVisible(not found)
            grid.scrollToTop()

        def accept_rows(rows):
            self.set_rows(rows)
            dialog.accept()

        search.textChanged.connect(filter_cards)
        clear.clicked.connect(lambda: accept_rows([]))
        if self.multiple:
            picked = self.rows.copy()
            footer = QHBoxLayout()
            layout.addLayout(footer)
            count = QLabel()
            footer.addWidget(count)
            footer.addStretch()
            cancel = QPushButton("取消")
            cancel.setAutoDefault(False)
            cancel.clicked.connect(dialog.reject)
            footer.addWidget(cancel)
            confirm = QPushButton("确定")
            confirm.setObjectName("confirmPicks")
            confirm.setProperty("primary", True)
            confirm.setDefault(True)
            confirm.clicked.connect(lambda: accept_rows(picked))
            footer.addWidget(confirm)

            def show_count():
                count.setText(f"已选 {len(picked)} 项 · 需要全部获得" if picked else "不限")

            def toggle(selected, deselected):
                for index in deselected.indexes():
                    picked.remove(index.row())
                picked.extend(index.row() for index in selected.indexes())
                show_count()

            selection.selectionChanged.connect(toggle)
            show_count()
        else:
            grid.clicked.connect(lambda index: accept_rows([index.row()]))
            grid.activated.connect(lambda index: accept_rows([index.row()]))
        dialog.finished.connect(self.hidePopup)
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()
        if self.currentIndex() > 0:
            grid.scrollTo(grid.currentIndex(), QListView.ScrollHint.PositionAtCenter)


def filter_key(kind, index):
    return kind if index == 0 else f"{kind}_{index + 1}"


def quick_nodes(filters):
    nodes = {"keep": {"kind": "keep"}}
    if filters:
        nodes["retry"] = {"kind": "restart"}
    target = "keep"
    # 同一节点里的各分支按先后顺序匹配。多选用连续判断，全部满足才保留。
    for kind in ("equipment_owned", "character_owned", "environment_select", "affix"):
        branches = filters.get(kind, [])
        for index in reversed(range(len(branches))):
            key = filter_key(kind, index)
            branch = branches[index]
            nodes[key] = {"kind": kind, "branches": [{**branch, "next": target}], "otherwise": "retry"}
            target = key
    nodes["start"] = {"kind": "start", "next": target}
    return nodes


class QuickEditor(QDialog):
    def __init__(self, editor, nodes):
        super().__init__(editor)
        self.setWindowTitle("快速编辑")
        self.setMinimumWidth(580)
        self.setStyleSheet("""
            #quickNote { background: #252d3a; border-radius: 8px; padding: 12px; color: #bcdbf9; }
            #quickName { font-size: 16px; font-weight: 600; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(16)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        def row(label, *widgets):
            index = grid.rowCount()
            grid.addWidget(QLabel(label), index, 0)
            line = QHBoxLayout()
            line.setSpacing(8)
            for widget in widgets:
                line.addWidget(widget, int(isinstance(widget, (QLineEdit, QComboBox))))
            grid.addLayout(line, index, 1)

        self.name = QLineEdit()
        self.name.setObjectName("quickName")
        row("方案名称", self.name)
        self.fields = {}

        def choice(kind, title, items, icons=None):
            box = PictureChoice(kind in ("character_owned", "equipment_owned"))
            box.setObjectName(kind)
            box.setAccessibleName(title)
            box.setIconSize(QSize(26, 26))
            box.addItem("不限角色" if kind == "character_owned" else "不限")
            for key, label in items:
                if kind == "character_owned":
                    icon = QIcon(portrait(key))
                elif kind == "equipment_owned":
                    icon = QIcon(str(ASSETS / "equipment" / f"{key}.png"))
                else:
                    icon = QIcon(icons[key])
                box.addItem(icon, label, key)
                box.setItemData(box.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
                box.setItemData(box.count() - 1, box.CARD_SIZE, Qt.ItemDataRole.SizeHintRole)
            self.fields[kind] = box
            return box

        self.mode = QComboBox()
        self.mode.addItem("必须有", "present")
        self.mode.addItem("不能有", "absent")
        self.mode.setToolTip("选择具体词条后生效，选「不限」时跳过判断")
        self.mode.setFixedWidth(108)
        row("首领词条", self.mode, choice("affix", "首领词条", [(k, k) for k in editor.icons], editor.icons))
        row("投资环境", choice("environment_select", "投资环境", [(k, k) for k in editor.environments],
                                editor.environment_icons))
        characters = [(k, k) for k in sorted(roster()[0])]
        row("获得的角色", choice("character_owned", "角色", characters))
        row("获得的装备", choice("equipment_owned", "装备", editor.basic_equipment.items()))
        self.note = QLabel()
        self.note.setObjectName("quickNote")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        buttons.addStretch()
        self.preview = QPushButton("预览")
        self.preview.clicked.connect(lambda: editor.show_preview(self.plan(), self))
        buttons.addWidget(self.preview)
        self.create_new = nodes != editor.blank_nodes() and not self.restore(nodes)
        self.name.setText("新开局方案" if self.create_new else editor.plan["name"])
        self.apply = QPushButton("另建方案" if self.create_new else "应用方案")
        self.apply.setProperty("primary", True)
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        buttons.addWidget(self.apply)
        self.name.textChanged.connect(self.refresh)
        for box in self.fields.values():
            box.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def restore(self, nodes):
        # 防：只回填能原样重建的方案，不能吞掉画布上的其他出口、条件或未知目标。
        for kind, box in self.fields.items():
            rows = []
            while True:
                node = nodes.get(filter_key(kind, len(rows)))
                if not node or node["kind"] != kind or not node["branches"]:
                    break
                branch = node["branches"][0]
                index = box.findData(branch["target"])
                if index < 0 or index in rows:
                    break
                rows.append(index)
                if kind == "affix":
                    self.mode.setCurrentIndex(self.mode.findData(branch["mode"]))
                if not box.multiple:
                    break
            box.set_rows(rows)
        if nodes == self.plan()["nodes"]:
            return True
        for box in (*self.fields.values(), self.mode):
            box.setCurrentIndex(0)
        return False

    def plan(self):
        filters = {kind: [{"target": box.itemData(row), "mode": "present"} for row in box.rows]
                   for kind, box in self.fields.items() if box.rows}
        if "affix" in filters:
            filters["affix"][0]["mode"] = self.mode.currentData()
        return {"version": 1, "name": self.name.text().strip(),
                "nodes": quick_nodes(filters)}

    def refresh(self):
        chosen = {k for k, box in self.fields.items() if box.currentData() is not None}
        valid = bool(self.name.text().strip() and chosen)
        self.preview.setEnabled(valid)
        self.apply.setEnabled(valid)
        parts = []
        if self.create_new:
            parts.append("当前画布含自定义节点，将另建方案。")
        if not self.name.text().strip():
            parts.append("请填写方案名称。")
        elif not valid:
            parts.append("选择你需要的目标，其余留空。")
        else:
            if "environment_select" in chosen:
                parts.append("环境未命中先刷新，次数用尽仍未命中就重开。")
            elif chosen - {"affix"}:
                parts.append("进入备战时自动选择第一个投资环境。")
            if "equipment_owned" in chosen:
                parts.append("仅检查库存，已穿戴的装备可能无法识别。")
            if chosen == {"affix"}:
                parts.append("符合时停在首领页，不符合就重开。")
            else:
                parts.append("全部满足就保留，否则重开。")
        self.note.setText("".join(parts))
