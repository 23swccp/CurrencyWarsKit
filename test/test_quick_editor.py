"""快速表单、画布与离线判断共用同一份开局方案。"""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QPushButton

from flow.opening_rules import evaluate, read_json, validate
from opening_editor import Editor, history_content
from quick_editor import QuickEditor


def choose(box, value):
    box.setCurrentIndex(box.findData(value))


class QuickEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = Editor()
        self.addCleanup(self.editor.deleteLater)

    def form(self):
        return QuickEditor(self.editor, history_content(self.editor.plan)["nodes"])

    def test_picture_grid_search_pick_cancel_and_clear(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit, QListView

        form = self.form()
        form.show()
        self.app.processEvents()
        for key, box in form.fields.items():
            with self.subTest(key=key):
                QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=box.rect().center())
                self.app.processEvents()
                dialog = self.app.activeModalWidget()
                grid = dialog.findChild(QListView, "pictureGrid")
                self.assertTrue(grid.isRowHidden(0))
                self.assertTrue(all(not box.itemIcon(i).pixmap(64, 64).isNull() for i in range(1, box.count())))
                first = grid.visualRect(box.model().index(1, 0))
                second = grid.visualRect(box.model().index(2, 0))
                self.assertEqual(first.top(), second.top())
                self.assertGreater(second.left(), first.left())
                self.assertGreater(grid.visualRect(box.model().index(box.count() - 1, 0)).top(), first.top())
                target = "roller_skates" if key == "equipment_owned" else box.itemData(box.count() - 1)
                search = dialog.findChild(QLineEdit)
                search.setText("无此目标123")
                self.assertTrue(grid.isHidden())
                if key == "equipment_owned":
                    search.setText("_s")
                    self.app.processEvents()
                    rows = [box.findData(k) for k in ("roller_skates", "lucky_star")]
                    self.assertEqual([i for i in range(box.count()) if not grid.isRowHidden(i)], rows)
                    left, right = [grid.visualRect(box.model().index(i, 0)) for i in rows]
                    self.assertEqual(left.top(), right.top())
                    self.assertLess(left.right(), right.left())
                search.setText(target)
                self.app.processEvents()
                index = box.model().index(box.findData(target), 0)
                point = grid.visualRect(index).center()
                self.assertTrue(grid.viewport().rect().contains(point))
                QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=point)
                if key in ("character_owned", "equipment_owned"):
                    dialog.findChild(QPushButton, "confirmPicks").click()
                self.assertEqual(box.currentData(), target)
                self.assertEqual(form.plan()["nodes"][key]["branches"][0]["target"], target)
                box.showPopup()
                self.app.processEvents()
                dialog = self.app.activeModalWidget()
                self.assertEqual(dialog.findChild(QListView, "pictureGrid").currentIndex().row(), index.row())
                QTest.keyClick(dialog, Qt.Key.Key_Escape)
                self.assertEqual(box.currentData(), target)
                box.showPopup()
                self.app.processEvents()
                self.app.activeModalWidget().findChild(QPushButton).click()
                self.assertIsNone(box.currentData())
                self.assertNotIn(key, form.plan()["nodes"])
        self.assertFalse(form.apply.isEnabled())

    def test_unreadable_portrait_keeps_name_and_logs_source(self):
        from quick_editor import portrait
        with self.assertLogs("cw.gui", level="WARNING") as logs:
            self.assertTrue(portrait("缺失头像测试").isNull())
        self.assertIn("快速编辑角色头像加载失败", logs.output[0])
        self.assertIn("缺失头像测试.png", logs.output[0])

    def test_only_dim_portraits_are_brightened(self):
        from PySide6.QtGui import QPixmap
        from quick_editor import ASSETS, portrait
        for name in ("三月七", "万敌"):
            original = QPixmap(str(ASSETS / "character" / f"{name}.png")).toImage()
            displayed = portrait(name).toImage()
            if name == "万敌":
                self.assertEqual(displayed, original)
            else:
                before = original.pixelColor(70, 70)
                after = displayed.pixelColor(70, 70)
                self.assertGreater(after.lightness(), before.lightness())
                self.assertEqual(after.red(), min(255, before.red() * 2))
            self.assertEqual(QPixmap(str(ASSETS / "character" / f"{name}.png")).toImage(), original)

    def test_multiple_picks_search_cancel_reopen_and_require_all(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLineEdit, QListView
        form = self.form()
        form.show()
        targets = {"character_owned": ["白露", "三月七"], "equipment_owned": ["roller_skates", "solar_battery"]}
        for kind, names in targets.items():
            box = form.fields[kind]
            box.showPopup()
            self.app.processEvents()
            dialog = self.app.activeModalWidget()
            grid = dialog.findChild(QListView, "pictureGrid")
            search = dialog.findChild(QLineEdit)
            for name in [names[0], names[1], names[1], names[1]]:
                search.setText(name)
                self.app.processEvents()
                point = grid.visualRect(box.model().index(box.findData(name), 0)).center()
                QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertFalse(box.rows)
            dialog.findChild(QPushButton, "confirmPicks").click()
            self.assertEqual([box.itemData(i) for i in box.rows], names)
            QTest.keyClick(box, Qt.Key.Key_Down)
            self.app.processEvents()
            dialog = self.app.activeModalWidget()
            grid = dialog.findChild(QListView, "pictureGrid")
            self.assertEqual(len(grid.selectionModel().selectedIndexes()), 2)
            grid.clearSelection()
            dialog.reject()
            self.assertEqual([box.itemData(i) for i in box.rows], names)
        plan = form.plan()
        sample = {k: {"observed": names, "complete": True} for k, names in targets.items()}
        self.assertEqual(evaluate(plan, sample, self.editor.icons)["decision"], "keep")
        for kind, names in targets.items():
            missing = {**sample, kind: {"observed": names[:1], "complete": True}}
            self.assertEqual(evaluate(plan, missing, self.editor.icons)["decision"], "restart")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "multi.json"
            self.editor.load_plan(deepcopy(plan), path)
            self.assertTrue(self.editor.save())
            self.editor.load_plan(read_json(path), path)
        restored = self.form()
        self.assertFalse(restored.create_new)
        self.assertEqual(restored.plan(), plan)
        for kind in targets:
            box = restored.fields[kind]
            self.assertEqual(len(box.rows), 2)
            box.showPopup()
            self.app.processEvents()
            self.app.activeModalWidget().findChild(QPushButton).click()
            self.assertFalse(box.rows)
            self.assertNotIn(kind, restored.plan()["nodes"])
        self.assertFalse(restored.apply.isEnabled())

    def test_equipment_choices_are_basic_and_legacy_plan_stays_intact(self):
        from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox
        from logic_editor import settings
        expected = ["roller_skates", "folding_knife", "peace_pistol", "lucky_star",
                    "flower_of_life", "mass_produced_armor", "aether_drill", "solar_battery"]
        form = self.form()
        box = form.fields["equipment_owned"]
        self.assertEqual([box.itemData(i) for i in range(1, box.count())], expected)
        box.set_rows([1, 2])
        original = form.plan()
        original["nodes"]["equipment_owned_2"]["branches"][0]["target"] = "absolute_heat"
        self.editor.load_plan(deepcopy(original), None)
        restored = self.form()
        self.assertTrue(restored.create_new)
        self.assertFalse(restored.fields["equipment_owned"].rows)
        self.assertEqual(history_content(self.editor.plan), original)
        self.assertIn("绝对热量", self.editor.branch_label("equipment_owned",
                      original["nodes"]["equipment_owned_2"]["branches"][0]))

        def inspect(dialog):
            box = next(b for b in dialog.findChildren(QComboBox) if b.isEditable())
            self.assertEqual([box.itemData(i) for i in range(box.count())], expected)
            ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            self.assertFalse(ok.isEnabled())
            choose(box, "solar_battery")
            return ok.isEnabled()

        with patch.object(QDialog, "exec", inspect):
            result = settings(self.editor, "condition", dict(field="equipment_owned", target="absolute_heat"))
        self.assertEqual(result["target"], "solar_battery")

    def test_character_check_without_stage(self):
        form = self.form()
        self.assertFalse(form.apply.isEnabled())
        self.assertFalse(form.preview.isEnabled())
        self.assertNotIn("shop", form.fields)
        from PySide6.QtWidgets import QLabel
        self.assertNotIn("推进至", [label.text() for label in form.findChildren(QLabel)])
        choose(form.fields["character_owned"], "白露")
        self.assertTrue(form.apply.isEnabled())
        self.assertIn("第一个投资环境", form.note.text())
        plan = form.plan()
        self.assertEqual(set(plan["nodes"]), {"start", "character_owned", "retry", "keep"})
        sample = {"character_owned": {"observed": ["白露"], "complete": True}}
        self.assertEqual(evaluate(plan, sample, self.editor.icons)["decision"], "keep")
        form.name.setText("  ")
        self.assertFalse(form.apply.isEnabled())

    def test_excluded_affix_only_keeps_at_boss(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        form = self.form()
        form.show()
        self.assertTrue(form.mode.isEnabled())
        QTest.mouseClick(form.mode, Qt.MouseButton.LeftButton, pos=form.mode.rect().center())
        self.assertTrue(form.mode.view().isVisible())
        QTest.keyClick(form.mode.view(), Qt.Key.Key_Down)
        QTest.keyClick(form.mode.view(), Qt.Key.Key_Return)
        self.assertEqual(form.mode.currentText(), "不能有")
        self.assertNotIn("affix", form.plan()["nodes"])
        self.assertFalse(form.apply.isEnabled())
        choose(form.fields["affix"], "后台熄火")
        form.fields["affix"].setCurrentIndex(0)
        self.assertTrue(form.mode.isEnabled())
        self.assertNotIn("affix", form.plan()["nodes"])
        choose(form.fields["affix"], "后台熄火")
        self.assertEqual(form.plan()["nodes"]["affix"]["branches"][0]["mode"], "absent")
        self.assertIn("停在首领页", form.note.text())
        for name, expected in [("后台熄火", "restart"), ("能量逃逸", "keep")]:
            result = evaluate(form.plan(), {"observed": [name], "complete": True}, self.editor.icons)
            self.assertEqual(result["decision"], expected)

    def test_full_plan_without_purchases(self):
        form = self.form()
        env = next(iter(self.editor.environments))
        for field, value in (("affix", "后台熄火"), ("environment_select", env),
                             ("character_owned", "白露"), ("equipment_owned", "roller_skates")):
            choose(form.fields[field], value)
        plan = form.plan()
        self.assertNotIn("shop", plan["nodes"])
        def row(*names):
            return {"observed": list(names), "complete": True}
        sample = {"affix": row("后台熄火"), "environment": row(env, "其他", "第三项"),
                  "character_owned": row("白露"), "equipment_owned": row("roller_skates")}
        result = evaluate(plan, sample, self.editor.icons)
        self.assertEqual([s["node"] for s in result["path"]], [
            "start", "affix", "environment_select", "character_owned", "equipment_owned", "keep"])
        sample["character_owned"] = row("其他")
        self.assertEqual(evaluate(plan, sample, self.editor.icons)["decision"], "restart")
        sample["environment"] = dict(row("甲", "乙", "丙"), refresh_exhausted=True)
        result = evaluate(plan, sample, self.editor.icons)
        self.assertEqual([s["node"] for s in result["path"]], ["start", "affix", "environment_select", "retry"])

    def test_old_stage_plan_is_preserved_on_canvas(self):
        nodes = {"start": {"kind": "start", "next": "advance_1_3"},
                 "advance_1_3": {"kind": "advance_1_3", "next": "keep"}, "keep": {"kind": "keep"}}
        self.editor.load_plan(dict(version=1, name="原推进方案", nodes=nodes), None)
        original = deepcopy(self.editor.plan)
        form = self.form()
        self.assertTrue(form.create_new)
        self.assertFalse(form.apply.isEnabled())
        self.assertEqual(self.editor.plan, original)
        self.assertEqual(evaluate(original, {}, self.editor.icons)["decision"], "keep")

    def test_old_filter_and_stage_file_is_not_overwritten(self):
        editor = self.editor
        nodes = {"start": {"kind": "start", "next": "affix"},
                 "affix": {"kind": "affix", "otherwise": "retry", "branches": [
                     dict(mode="present", target="后台熄火", next="advance_1_2")]},
                 "advance_1_2": {"kind": "advance_1_2", "next": "keep"},
                 "retry": {"kind": "restart"}, "keep": {"kind": "keep"}}

        def fill(form):
            self.assertTrue(form.create_new)
            self.assertIsNone(form.fields["affix"].currentData())
            choose(form.fields["character_owned"], "白露")
            return 1

        with TemporaryDirectory() as directory:
            path = Path(directory) / "old.json"
            editor.load_plan(dict(version=1, name="旧方案", nodes=nodes), path)
            self.assertTrue(editor.save())
            with patch.object(QuickEditor, "exec", fill):
                editor.quick_edit()
            self.assertIsNone(editor.path)
            self.assertEqual(set(editor.nodes), {"start", "character_owned", "retry", "keep"})
            self.assertEqual(read_json(path)["nodes"], nodes)
            validate(read_json(path), editor.icons)

    def test_old_shop_plan_opens_as_separate_quick_plan(self):
        nodes = {"start": {"kind": "start", "next": "shop"}, "retry": {"kind": "restart"},
                 "keep": {"kind": "keep"}, "shop": {"kind": "shop", "otherwise": "retry", "branches": [
                     dict(target="白露", mode="present", quantity=2, refresh_limit=3, next="keep")]}}
        self.editor.load_plan(dict(version=1, name="原商店方案", nodes=nodes), None)
        original = deepcopy(self.editor.plan)
        form = self.form()
        self.assertTrue(form.create_new)
        self.assertNotIn("shop", form.fields)
        self.assertEqual(self.editor.plan, original)

    def test_toolbar_preview_apply_undo_and_save(self):
        editor = self.editor
        original = deepcopy(editor.plan)
        def fill(form):
            choose(form.fields["character_owned"], "白露")
            form.name.setText("角色方案")
            form.preview.click()
            self.assertEqual(editor.plan, original)
            return 1
        with patch.object(QuickEditor, "exec", fill), patch.object(editor, "show_preview") as preview:
            editor.findChild(QPushButton, "quickEdit").click()
        self.assertEqual(preview.call_args.args[0], history_content(editor.plan))
        validate(editor.plan, editor.icons)
        self.assertTrue(editor.dirty)
        editor.undo()
        self.assertEqual(history_content(editor.plan), history_content(original))
        self.assertFalse(editor.dirty)
        self.assertIsNone(editor.path)
        editor.redo()
        with TemporaryDirectory() as directory:
            editor.plan_dir = Path(directory)
            path = editor.plan_dir / "角色方案.json"
            self.assertTrue(editor.save())
            editor.load_plan(read_json(path), path)
            form = self.form()
            self.assertFalse(form.create_new)
            self.assertEqual(form.fields["character_owned"].currentData(), "白露")
            self.assertEqual(form.plan(), history_content(editor.plan))
            editor.nodes["character_owned"]["otherwise"] = "keep"
            form = self.form()
            self.assertTrue(form.create_new)
            self.assertFalse(form.apply.isEnabled())

    def test_custom_graph_stays_intact_on_cancel_and_new_file_is_separate(self):
        editor = self.editor
        editor.example()
        editor.path = Path("custom.json")
        original = deepcopy(editor.plan)
        def fill(form):
            self.assertTrue(form.create_new)
            choose(form.fields["affix"], "能量逃逸")
            return 1
        with patch.object(QuickEditor, "exec", return_value=0):
            editor.quick_edit()
        with patch.object(QuickEditor, "exec", fill), patch.object(editor, "discard", return_value=False):
            editor.quick_edit()
        self.assertEqual(editor.plan, original)
        self.assertEqual(editor.path, Path("custom.json"))
        with patch.object(QuickEditor, "exec", fill):
            editor.quick_edit()
        self.assertIsNone(editor.path)
        self.assertTrue(editor.dirty)
        self.assertNotIn("gate", editor.nodes)
