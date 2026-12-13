'''逻辑节点的参数编辑和画布文字。'''
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QSpinBox
from flow import logic
from game.traits import roster

BLUE = "#64c9ff"


def summary(node, equipment):
    kind = node["kind"]
    if kind == "condition":
        field = node["field"]
        name = node["target"]
        if field == "equipment_owned":
            name = equipment.get(name, name)
        if field == "character_owned":
            name += f" ≥ {node.get('quantity', 1)} 张"
        stage = node.get("stage", "current")
        prefix = ("当前备战" if stage == "current" else stage) + " · " if field in logic.BOARD else ""
        return f"{prefix}{logic.FIELDS[field]} · {name}"
    if kind == "count":
        return f"{logic.OPS[node['op']]} {node['threshold']} 个成立"
    return logic.LABELS[kind]


def settings(editor, kind, current=None):
    dialog = QDialog(editor)
    dialog.setWindowTitle(logic.LABELS[kind])
    dialog.setMinimumWidth(380)
    layout = QFormLayout(dialog)
    group, target, stage = QComboBox(), QComboBox(), QComboBox()
    count = QSpinBox()
    count.setRange(0 if kind == "count" else 1, 2147483647)
    count.setValue(1)
    if kind == "count":
        for op, label in logic.OPS.items():
            group.addItem(label, op)
        layout.addRow("比较", group)
        layout.addRow("成立个数", count)
        if current:
            group.setCurrentIndex(group.findData(current["op"]))
            count.setValue(current["threshold"])
    else:
        for field, label in logic.FIELDS.items():
            group.addItem(label, field)
        stage.addItem("当前备战", "current")
        for name in logic.STAGES:
            stage.addItem(name + " 首次备战", name)
        target.setEditable(True)
        target.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        layout.addRow("信息来源", group)
        layout.addRow("目标", target)
        layout.addRow("观察时机", stage)
        layout.addRow("至少拥有", count)
        if current:
            group.setCurrentIndex(group.findData(current["field"]))
            stage.setCurrentIndex(stage.findData(current.get("stage", "current")))
            count.setValue(current.get("quantity", 1))

        def populate():
            field = group.currentData()
            target.clear()
            if field == "equipment_owned":
                for key, name in editor.basic_equipment.items():
                    target.addItem(name, key)
            else:
                names = {"affix": editor.icons, "character_owned": roster()[0],
                         "partner": ["珠珠鱼"]}.get(field, editor.environments)
                for name in sorted(names):
                    target.addItem(name, name)
            layout.setRowVisible(stage, field in logic.BOARD)
            layout.setRowVisible(count, field == "character_owned")

        populate()
        group.currentIndexChanged.connect(populate)
        if current:
            target.setCurrentIndex(target.findData(current["target"]))
            if target.currentIndex() < 0:
                target.setEditText(current["target"])

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
    ok.setText("确定")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    if kind == "condition":
        def update():
            ok.setEnabled(bool(target.currentText().strip()) and (
                group.currentData() in {"partner", "environment", "selected"}
                or target.findText(target.currentText()) >= 0))
        target.currentTextChanged.connect(update)
        group.currentIndexChanged.connect(update)
        update()
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    if not dialog.exec():
        return None
    if kind == "count":
        return {"op": group.currentData(), "threshold": count.value()}
    field = group.currentData()
    value = target.currentText().strip()
    if field == "equipment_owned":
        value = target.itemData(target.findText(target.currentText()))
    result = {"field": field, "target": value}
    if field in logic.BOARD:
        result["stage"] = stage.currentData()
    if field == "character_owned":
        result["quantity"] = count.value()
    return result
