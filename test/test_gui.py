import json
import os
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QMessageBox
from gui import Window


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.cli = patch.object(Window, "run_cli").start()
        self.catalog = patch.object(Window, "load_catalog")
        self.catalog.start()
        self.load = patch.object(Window, "load_cards").start()
        self.window = Window()

    def tearDown(self):
        if self.window.opening_editor is not None:
            self.window.opening_editor.dirty = False
        self.window.close()
        patch.stopall()

    def test_main_window_displays_project_logo(self):
        from PySide6.QtWidgets import QLabel
        logo = self.window.findChild(QLabel, "logo")
        self.assertFalse(logo.pixmap().isNull())
        self.assertFalse(self.window.windowIcon().isNull())

    def test_selected_cards_become_native_expression(self):
        self.window.insert_card("!熄火")
        self.window.insert_card("首领强化")
        self.window.cards[0].setChecked(True)
        self.window.cards[1].setChecked(True)
        self.window.start_reroll()
        action, args = self.cli.call_args.args
        self.assertEqual(action, "reroll")
        self.assertEqual(args[0], "native-reroll")
        self.assertIn("--affix=!熄火 首领强化", args)
        self.assertNotIn("--username", args)

    def test_quick_reroll_does_not_need_external_settings(self):
        self.window.start_reroll()
        action, args = self.cli.call_args.args
        self.assertEqual((action, args[0]), ("reroll", "native-reroll"))

    def test_start_opening_uses_current_plan_snapshot(self):
        from pathlib import Path
        plan = {"version": 1, "name": "当前方案", "nodes": {
            "start": {"kind": "start", "next": "keep"}, "keep": {"kind": "keep"}}}
        self.window.opening_editor.load_plan(plan, None)
        self.window.start_opening()
        action, args = self.cli.call_args.args
        self.assertEqual((action, args[0]), ("opening-run", "opening-run"))
        path = Path(args[1])
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), plan)
        self.window.opening_editor.plan["name"] = "修改后"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["name"], "当前方案")
        self.window.release_controls("opening-run")
        self.assertFalse(path.exists())

    def test_start_opening_rejects_unconnected_plan(self):
        with patch("gui.QMessageBox.warning") as warning:
            self.window.start_opening()
        warning.assert_called_once()
        self.assertNotEqual(self.cli.call_args.args[0], "opening-run")

    def test_quick_reroll_passes_user_character_and_limits(self):
        self.window.character.setCurrentText("白露")
        self.window.quantity.setValue(2)
        self.window.refresh_limit.setValue(3)
        self.window.start_reroll()
        args = self.cli.call_args.args[1]
        self.assertEqual(args[args.index("--character") + 1], "白露")
        self.assertEqual(args[args.index("--quantity") + 1], "2")
        self.assertEqual(args[args.index("--refresh-limit") + 1], "3")

    def test_quick_reroll_passes_selected_equipment(self):
        self.window.equipment_ids = ["absolute_heat", "folding_knife"]
        self.window.start_reroll()
        args = self.cli.call_args.args[1]
        self.assertIn("--equipment=absolute_heat,folding_knife", args)

    def test_quick_reroll_without_equipment_omits_argument(self):
        self.window.start_reroll()
        args = self.cli.call_args.args[1]
        self.assertFalse(any(value.startswith("--equipment") for value in args))

    def test_equipment_cards_list_catalog_and_filter_by_name_or_id(self):
        from gui import EquipmentDialog
        dialog = EquipmentDialog(self.window, ["absolute_heat"])
        self.addCleanup(dialog.deleteLater)
        names = [card.name for card in dialog.cards]
        self.assertIn("\u7edd\u5bf9\u70ed\u91cf", names)
        self.assertIn("absolute_heat", dialog.picked())
        dialog.search.setText("absolute")
        hidden = [card.name for card in dialog.cards if card.isHidden()]
        self.assertIn("\u6298\u53e0\u5c0f\u5200", hidden)
        self.assertNotIn("\u7edd\u5bf9\u70ed\u91cf", hidden)
        self.assertEqual(len(dialog.cards), len({card.key for card in dialog.cards}))

    def test_equipment_card_toggles_selection(self):
        from gui import EquipmentDialog
        dialog = EquipmentDialog(self.window, [])
        self.addCleanup(dialog.deleteLater)
        card = next(card for card in dialog.cards if card.key == "folding_knife")
        card.click()
        self.assertTrue(card.isChecked())
        self.assertIn("folding_knife", dialog.picked())
        card.click()
        self.assertNotIn("folding_knife", dialog.picked())

    def test_selected_equipment_is_shown_on_the_button(self):
        self.window.equipment_ids = ["absolute_heat"]
        with patch("gui.EquipmentDialog") as dialog:
            dialog.return_value.exec.return_value = True
            dialog.return_value.picked.return_value = ["absolute_heat", "folding_knife"]
            self.window.pick_equipment()
        self.assertEqual(self.window.equipment.text(), "\u7edd\u5bf9\u70ed\u91cf\u3001\u6298\u53e0\u5c0f\u5200")
    def test_invalid_response_logs_operation_and_error(self):
        from unittest.mock import Mock
        process = Mock()
        process.readAllStandardOutput.return_value = b"bad"
        process.readAllStandardError.return_value = b"broken"
        self.window.processes["reroll"] = process
        with patch("gui.QMessageBox.warning"), self.assertLogs("cw.gui", level="ERROR") as logs:
            self.window.finished("reroll", 1)
        self.assertIn("reroll", logs.output[0])
        self.assertIn("broken", logs.output[0])

    def test_controls_wait_for_both_stop_and_reroll(self):
        from unittest.mock import Mock
        stop = Mock()
        stop.readAllStandardOutput.return_value = b'{"result":"success","status":"stopped"}'
        stop.readAllStandardError.return_value = b""
        self.window.processes.update({"reroll": Mock(), "stop": stop})
        self.window.finished("stop", 0)
        self.assertFalse(self.window.start_button.isEnabled())
        self.assertFalse(self.window.settings.isEnabled())
        self.assertTrue(self.window.stop_button.isEnabled())

    def test_video_catalog_and_excluded_token(self):
        self.catalog.stop()
        self.window.load_catalog()
        self.assertEqual(len(self.window.cards), 53)
        self.assertTrue(all(not card.image.isNull() for card in self.window.cards))
        self.assertTrue(all(card.description.strip() for card in self.window.cards))
        card = next(card for card in self.window.cards if card.expression == "前台熄火")
        self.assertFalse(card.image.isNull())
        card.excluded = True
        card.setChecked(True)
        self.assertEqual(card.token(), "!前台熄火")

    def test_card_right_click_shows_video_effect_and_preserves_exclude_action(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel

        self.catalog.stop()
        self.window.load_catalog()
        card = next(card for card in self.window.cards if card.expression == "后台熄火")

        details = []
        def choose_exclude():
            menu = self.app.activePopupWidget()
            try:
                details.append((menu.findChild(QLabel, "affixDescription").text(), card.isChecked()))
                menu.setActiveAction(next(action for action in menu.actions() if action.text() == "排除词条"))
                QTest.keyClick(menu, Qt.Key.Key_Return)
            finally:
                menu.close()

        QTimer.singleShot(0, choose_exclude)
        card.customContextMenuRequested.emit(card.rect().center())
        description, checked = details[0]
        self.assertIn("我方后台", description)
        self.assertIn("1 点", description)
        self.assertFalse(checked)
        self.assertEqual(card.token(), "!后台熄火")
        self.assertTrue(card.isChecked())

    def test_right_clicking_node_choice_previews_without_changing_selection(self):
        from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
        from PySide6.QtGui import QContextMenuEvent, QMouseEvent
        from PySide6.QtWidgets import QDialog, QLabel
        from affix_menu import AffixList

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        descriptions = []
        selected_rows = []

        def read_popup():
            menu = self.app.activePopupWidget()
            try:
                descriptions.append(menu.findChild(QLabel, "affixDescription").text())
            finally:
                menu.close()

        def inspect():
            dialog = editor.findChild(QDialog)
            try:
                choices = dialog.findChild(AffixList)
                choices.setCurrentRow(0)
                pos = choices.visualItemRect(choices.item(1)).center()
                viewport = choices.viewport()
                screen = viewport.mapToGlobal(pos)
                right = Qt.MouseButton.RightButton
                press = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(pos), QPointF(screen),
                                    right, right, Qt.KeyboardModifier.NoModifier)
                self.app.sendEvent(viewport, press)
                QTimer.singleShot(0, read_popup)
                self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, screen))
                selected_rows.append(choices.currentRow())
            finally:
                dialog.reject()

        QTimer.singleShot(0, inspect)
        editor.add_branch()
        self.assertEqual(selected_rows, [0])
        self.assertIn("精英敌人", descriptions[0])
        self.assertIn("30%", descriptions[0])
        self.assertEqual(editor.nodes["affix"]["branches"], [])

    def test_builtin_name_matches_exact_affix_after_sra_normalization(self):
        import re
        self.catalog.stop()
        self.window.load_catalog()
        card = next(card for card in self.window.cards if card.expression == "第一位面强化")
        pattern = re.compile(card.token().replace("·", ""))
        self.assertIsNotNone(pattern.search("第一位面强化"))
        self.assertIsNone(pattern.search("侵蚀第一位面强化"))
        corroded = next(card for card in self.window.cards if card.expression == "侵蚀·第一位面强化")
        normalized = corroded.token().replace("·", "")
        self.assertIsNotNone(re.search(normalized, "侵蚀第一位面强化"))
        self.assertIsNone(re.search(normalized, "第一位面强化"))
        self.assertIsNotNone(re.search(normalized, "侵蚀第一位面强化其他词缀"))

    def test_extra_ocr_prefix_matches_non_overlapping_affix(self):
        import re
        self.catalog.stop()
        self.window.load_catalog()
        card = next(card for card in self.window.cards if card.expression == "后台熄火")
        self.assertIsNotNone(re.search(card.token(), "哈后台熄火"))
        card.excluded = True
        self.assertEqual(card.token(), "!后台熄火")

    def test_catalog_patterns_do_not_match_other_catalog_names(self):
        import re
        self.catalog.stop()
        self.window.load_catalog()
        for card in self.window.cards:
            pattern = re.compile(card.token().replace("·", ""))
            self.assertIsNotNone(pattern.search(card.expression.replace("·", "")))
            for other in self.window.cards:
                if other is not card:
                    self.assertIsNone(pattern.search(other.expression.replace("·", "")),
                                      f"{card.expression} 错配 {other.expression}")

    def test_builtin_selections_pass_matching_modes_to_reroll(self):
        self.catalog.stop()
        self.window.load_catalog()
        exact = next(card for card in self.window.cards if card.expression == "第一位面强化")
        excluded = next(card for card in self.window.cards if card.expression == "后台熄火")
        exact.setChecked(True)
        excluded.excluded = True
        excluded.setChecked(True)
        self.window.start_reroll()
        action, args = self.cli.call_args.args
        self.assertEqual(action, "reroll")
        self.assertIn("--affix=^第一位面强化$ !后台熄火", args)

    def test_clicking_a_cleared_exclusion_requires_the_card(self):
        self.catalog.stop()
        self.window.load_catalog()
        card = self.window.cards[0]
        card.excluded = True
        card.setChecked(False)
        card.click()
        self.assertTrue(card.isChecked())
        self.assertEqual(card.token(), "首领强化")

    def test_saved_custom_cards_do_not_include_catalog(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        self.catalog.stop()
        self.window.load_catalog()
        self.assertEqual(len(self.window.cards), 53)
        self.window.insert_card("!熄火")
        with TemporaryDirectory() as directory, patch("gui.CARDS", Path(directory) / "affixes.json"):
            self.window.save_cards()
            self.assertEqual(json.loads((Path(directory) / "affixes.json").read_text(encoding="utf-8")), ["!熄火"])
            self.window.cards[-1].excluded = False
            self.window.save_cards()
            self.assertEqual(json.loads((Path(directory) / "affixes.json").read_text(encoding="utf-8")), ["熄火"])

    def test_opening_editor_round_trip_and_path(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from flow.opening_rules import read_json
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        from PySide6.QtCore import QModelIndex
        self.assertTrue(editor.conditions.model().moveRow(QModelIndex(), 0, QModelIndex(), 2))
        self.app.processEvents()
        self.assertEqual(editor.nodes["boss"]["branches"][1]["next"], "keep")
        result = editor.preview({"observed": ["能量逃逸", "后台熄火"], "complete": True})
        self.assertEqual(result["decision"], "restart")
        editor.connect_port("boss", 0, "boss")
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "restart")
        self.assertIn("循环", editor.status.text())
        with self.assertLogs("cw.gui", level="WARNING") as logs:
            editor.preview({"observed": ["后台熄火"], "complete": False})
        self.assertEqual(editor.pending, "boss")
        self.assertIn("能量逃逸", logs.output[0])
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "方案.json"
            self.assertTrue(editor.save())
            self.assertFalse(editor.dirty)
            self.assertEqual(read_json(editor.path), editor.plan)
            editor.rename("同一文件的新名称")
            with patch("opening_editor.QFileDialog.getOpenFileName", return_value=(str(editor.path), "")), \
                    patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Save):
                editor.open()
            self.assertEqual(editor.plan["name"], "同一文件的新名称")
            editor.rename("仅在内存中")
            with patch("opening_editor.QFileDialog.getOpenFileName", return_value=(str(editor.path), "")), \
                    patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
                editor.open()
            self.assertEqual(editor.plan["name"], "同一文件的新名称")

    def test_new_opening_nodes_can_be_created_and_round_trip(self):
        from opening_editor import Editor, JUDGMENTS_MENU
        from PySide6.QtCore import QPointF
        editor = Editor()
        for kind in JUDGMENTS_MENU:
            key = editor.create_node(kind, QPointF(10, 10))
            self.assertEqual(editor.nodes[key]["kind"], kind)
            self.assertEqual(editor.nodes[key]["branches"], [])
        editor.rebuild()
        self.assertEqual(len(editor.cards), len(editor.nodes))
        editor.close()

    def test_node_description_follows_selection_inside_right_details(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QGraphicsSimpleTextItem
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        card = editor.cards["boss"]
        card.setSelected(True)
        description = editor.node_description
        self.assertEqual(description.text(), "检查首领信息页显示的开局词条")
        self.assertIs(description.parentWidget(), editor.condition_pages.parentWidget())
        details_x = editor.node_details.mapTo(editor, QPoint()).x()
        canvas_right = editor.canvas.mapTo(editor, QPoint(editor.canvas.width(), 0)).x()
        self.assertGreater(details_x, canvas_right)
        self.assertTrue(description.isVisible())
        self.assertTrue(editor.conditions.isVisible())
        self.assertNotIn(description.text(), [item.text() for item in card.childItems()
                                               if isinstance(item, QGraphicsSimpleTextItem)])

        editor.scene.clearSelection()
        editor.cards["keep"].setSelected(True)
        self.assertEqual(description.text(), "保留本局，停止刷取")
        self.assertTrue(description.isVisible())
        self.assertFalse(editor.condition_pages.isVisible())
        editor.scene.clearSelection()
        editor.edges["start", "next"][1].setSelected(True)
        self.assertFalse(description.isVisible())

    def test_old_supply_plan_round_trips_and_cannot_start(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from test_opening_rules import plan

        editor = self.window.opening_editor
        stored = plan()
        stored["nodes"]["boss"]["kind"] = "character_candidate"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "旧方案.json"
            path.write_text(json.dumps(stored, ensure_ascii=False), encoding="utf-8")
            with patch("opening_editor.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                editor.open()
            self.assertEqual(editor.nodes["boss"]["kind"], "character_candidate")
            self.assertFalse(editor.preview_button.isEnabled())
            self.assertTrue(editor.save())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), editor.plan)
            self.assertEqual(editor.nodes["boss"]["branches"], stored["nodes"]["boss"]["branches"])
            self.cli.reset_mock()
            with patch("gui.QMessageBox.warning") as warning, self.assertLogs("cw.gui", level="ERROR") as logs:
                self.window.start_opening()
            self.assertIn("刷开局截至 1-3 备战，请移除节点 boss", warning.call_args.args[2])
            self.assertIn("方案无法启动", logs.output[0])
            self.cli.assert_not_called()

    def test_character_node_passes_kind_and_conditions(self):
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "角色", "nodes": {
            "start": {"kind": "start", "next": "node"},
            "node": {"kind": "character_owned", "branches": [
                {"mode": "present", "target": "角色", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["node"].setSelected(True)
        with patch.object(self.window, "run_cli") as run:
            editor.run_judge()
        action, args = run.call_args.args
        self.assertEqual(action, "opening-judge")
        self.assertEqual(args[2], "character_owned")
        self.assertEqual(json.loads(args[3][len("--branch="):])["target"], "角色")

    def test_owned_condition_lists_search_and_save_recognition_values(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QDialogButtonBox, QLineEdit, QListWidget
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        for kind, query, label, target in (
            ("character_owned", "银狼", "银狼LV.999", "银狼LV.999"),
            ("equipment_owned", "生命之花", "生命之花", "flower_of_life"),
            ("equipment_owned", "flower_of_life", "生命之花", "flower_of_life"),
        ):
            with self.subTest(kind=kind):
                data = plan()
                data["nodes"]["boss"].update(kind=kind, branches=[])
                editor.load_plan(data, None)
                editor.cards["boss"].setSelected(True)
                shown = []

                def choose():
                    dialog = self.app.activeModalWidget()
                    try:
                        search = dialog.findChild(QLineEdit, "ownedSearch")
                        search.setText(query)
                        entries = dialog.findChild(QListWidget, "ownedChoices")
                        matches = [entries.item(i) for i in range(entries.count()) if not entries.item(i).isHidden()]
                        shown.extend((item.text(), item.data(Qt.ItemDataRole.UserRole), item.icon().isNull())
                                     for item in matches)
                        chosen = next(item for item in matches if item.text() == label)
                        entries.setCurrentItem(chosen)
                        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
                        search.setText("no_matching_item")
                        shown.append(ok.isEnabled())
                        search.setText(query)
                        entries.setCurrentItem(chosen)
                        ok.click()
                    finally:
                        if dialog.isVisible():
                            dialog.reject()

                QTimer.singleShot(0, choose)
                editor.add_branch()
                self.assertIn((label, target, True), shown)
                self.assertIs(shown.pop(), False)
                self.assertTrue(all(query in name or query in key for name, key, _ in shown))
                self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], target)
                self.assertIn(label, editor.conditions.item(0).text())

    def test_existing_owned_target_outside_catalog_survives_edit(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox
        from test_opening_rules import plan

        editor = self.window.opening_editor
        data = plan()
        condition = {"mode": "absent", "target": "legacy_equipment_id", "next": "keep"}
        data["nodes"]["boss"].update(kind="equipment_owned", branches=[condition])
        editor.load_plan(data, None)
        editor.cards["boss"].setSelected(True)

        def accept():
            dialog = self.app.activeModalWidget()
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            if dialog.isVisible():
                dialog.reject()

        QTimer.singleShot(0, accept)
        editor.edit_condition(0)
        self.assertEqual(editor.nodes["boss"]["branches"], [condition])

    def test_partner_node_passes_ordered_conditions(self):
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "伙伴", "nodes": {
            "start": {"kind": "start", "next": "partner"},
            "partner": {"kind": "partner", "branches": [
                {"mode": "present", "target": "珠珠鱼", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["partner"].setSelected(True)
        with patch.object(self.window, "run_cli") as run:
            editor.run_partner()
        action, args = run.call_args.args
        self.assertEqual(action, "opening-partner")
        self.assertEqual(json.loads(args[1][len("--branch="):]), {"mode": "present", "target": "珠珠鱼"})

    def test_condition_toolbar_uses_symbols_without_affix_test_button(self):
        from PySide6.QtWidgets import QPushButton
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        self.assertFalse(any("判断当前首领词条" in item.text() for item in editor.findChildren(QPushButton)))
        buttons = {item.text(): item for item in editor.branch_controls.findChildren(QPushButton) if item.isVisible()}
        for symbol, label in (("＋", "添加条件"), ("−", "删除条件")):
            self.assertEqual(buttons[symbol].toolTip(), label)
            self.assertEqual(buttons[symbol].accessibleName(), label)
        with patch.object(editor, "edit_condition") as edit:
            buttons["＋"].click()
            edit.assert_called_once_with()
        editor.conditions.setCurrentRow(0)
        buttons["−"].click()
        self.assertEqual([item["target"] for item in editor.nodes["boss"]["branches"]], ["能量逃逸"])

    def test_environment_node_runs_targets_in_order(self):
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "选择", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment_select", "branches": [
                {"mode": "present", "target": "经济过热", "next": "keep"},
                {"mode": "present", "target": "-h", "next": "keep"}], "otherwise": "keep"},
            "keep": {"kind": "keep"}}}, None)
        editor.cards["env"].setSelected(True)
        with patch.object(self.window, "run_cli") as run:
            editor.run_environment()
        run.assert_called_once_with("environment-priority", ["act", "environment-priority", "--target=经济过热", "--target=-h"])

    def test_condition_labels_distinguish_affixes_and_environment_candidates(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards['boss'].setSelected(True)
        self.assertIn('词条包含 后台熄火', editor.conditions.item(0).text())
        labels = []

        def inspect_mode():
            dialog = self.app.activeModalWidget()
            mode = dialog.findChild(QComboBox)
            labels.append([(mode.itemText(i), mode.itemData(i)) for i in range(mode.count())])
            dialog.reject()

        QTimer.singleShot(0, inspect_mode)
        editor.edit_condition()
        editor.load_plan({'version': 1, 'name': '环境', 'nodes': {
            'start': {'kind': 'start', 'next': 'env'},
            'env': {'kind': 'environment', 'branches': [
                {'mode': 'absent', 'target': '示例环境', 'next': None}], 'otherwise': None}}}, None)
        editor.cards['env'].setSelected(True)
        self.assertIn('候选不含 示例环境', editor.conditions.item(0).text())
        QTimer.singleShot(0, inspect_mode)
        editor.edit_condition()
        self.assertEqual(labels, [[('词条包含', 'present'), ('词条不含', 'absent')],
                                  [('候选包含', 'present'), ('候选不含', 'absent')]])

    def test_environment_cards_choose_target_and_show_recorded_detail(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtWidgets import QLabel, QListWidget, QScrollArea
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "环境", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment", "branches": [], "otherwise": None}}}, None)
        observed = {}

        def choose():
            dialog = self.app.activeModalWidget()
            choices = dialog.findChild(QListWidget, "environmentChoices")
            detail = dialog.findChild(QLabel, "environmentDetail")
            observed["initial_detail"] = detail.text()
            item = choices.findItems("开拓银轨概念股", Qt.MatchFlag.MatchExactly)[0]
            choices.setCurrentItem(item)
            detail_area = dialog.findChild(QScrollArea, "environmentDetailArea")
            dialog.resize(900, 360)
            self.app.processEvents()
            scrollbar = detail_area.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())
            observed.update(count=choices.count(), icon=item.icon().isNull(),
                            detail=detail.pixmap().isNull(), height=detail.pixmap().height(),
                            scroll_max=scrollbar.maximum(), scroll_value=scrollbar.value())
            choices.setCurrentItem(choices.findItems("连击概念股", Qt.MatchFlag.MatchExactly)[0])
            self.app.processEvents()
            observed["after_switch"] = scrollbar.value()
            dialog.accept()

        QTimer.singleShot(0, choose)
        editor.edit_environment("env", None, None)
        self.assertEqual(observed["count"], len(editor.environments))
        self.assertEqual(observed["initial_detail"], "")
        self.assertFalse(observed["icon"])
        self.assertFalse(observed["detail"])
        self.assertGreater(observed["height"], 400)
        self.assertGreater(observed["scroll_max"], 0)
        self.assertEqual(observed["scroll_value"], observed["scroll_max"])
        self.assertEqual(observed["after_switch"], 0)
        self.assertEqual(editor.nodes["env"]["branches"][0]["target"], "连击概念股")
        self.assertFalse(editor.environment_thumbnails["开拓银轨概念股"].isNull())

    def test_dimmed_environment_cards_are_brightened_for_display(self):
        from PySide6.QtGui import QPixmap
        from flow.opening_rules import ENVIRONMENT_DIR
        editor = self.window.opening_editor
        entry = editor.environments["增发货币"]
        original = QPixmap(str(ENVIRONMENT_DIR / entry["image"])).toImage()
        displayed = editor.environment_icons["增发货币"].toImage()
        x, y = original.width() // 2, original.height() // 2
        self.assertGreater(displayed.pixelColor(x, y).value(), original.pixelColor(x, y).value())
        entry = editor.environments["反击概念股"]
        original = QPixmap(str(ENVIRONMENT_DIR / entry["image"])).toImage()
        self.assertEqual(editor.environment_icons["反击概念股"].toImage(), original)
        def average_value(image):
            values = [image.pixelColor(x, y).value()
                      for y in range(10, image.height() - 10, 8)
                      for x in range(10, image.width() - 10, 8)]
            return sum(values) / len(values)

        normal = average_value(original)
        darker = next(entry for entry in editor.environments.values() if entry["image"] == "57.png")
        corrected = editor.environment_icons[darker["name"]].toImage()
        self.assertLess(abs(average_value(corrected) - normal), 30)

    def test_manual_environment_name_clears_previous_card_detail(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QLabel, QLineEdit, QListWidget
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "环境", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment", "branches": [], "otherwise": None}}}, None)
        seen = {}

        def choose():
            dialog = self.app.activeModalWidget()
            choices = dialog.findChild(QListWidget, "environmentChoices")
            choices.setCurrentRow(0)
            name = dialog.findChild(QLineEdit)
            name.selectAll()
            QTest.keyClicks(name, "custom")
            detail = dialog.findChild(QLabel, "environmentDetail")
            seen["selection"] = choices.currentItem()
            seen["text"] = detail.text()
            seen["pixmap"] = detail.pixmap().isNull()
            dialog.accept()

        QTimer.singleShot(0, choose)
        editor.edit_environment("env", None, None)
        self.assertIsNone(seen["selection"])
        self.assertEqual(seen["text"], "")
        self.assertTrue(seen["pixmap"])
        self.assertEqual(editor.nodes["env"]["branches"][0]["target"], "custom")

    def test_affix_condition_shows_selected_card_details(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLabel
        from affix_menu import AffixList
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        seen = {}

        def choose():
            dialog = self.app.activeModalWidget()
            choices = dialog.findChild(AffixList, "affixChoices")
            title = dialog.findChild(QLabel, "affixDetailTitle")
            description = dialog.findChild(QLabel, "affixDetailDescription")
            seen["initial"] = (title.text(), description.text())
            choices.setCurrentRow(1)
            seen["selected"] = (title.text(), description.text())
            dialog.accept()

        QTimer.singleShot(0, choose)
        editor.add_branch()
        self.assertEqual(seen["initial"], ("", ""))
        self.assertEqual(seen["selected"], ("随从强化", editor.descriptions["随从强化"]))
        self.assertEqual(editor.nodes["affix"]["branches"][0]["target"], "随从强化")
    def test_add_next_releases_mouse_before_opening_menu(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        from opening_editor import AddNext
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        action = next(item for item in editor.cards['affix'].childItems() if isinstance(item, AddNext))
        point = editor.canvas.mapFromScene(action.mapToScene(action.boundingRect().center()))
        viewport = editor.canvas.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertIsNone(self.app.activePopupWidget())

        def dismiss():
            self.assertIsNone(editor.scene.mouseGrabberItem())
            QTest.keyClick(self.app.activePopupWidget(), Qt.Key.Key_Escape)

        QTimer.singleShot(50, dismiss)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertIsNone(editor.scene.mouseGrabberItem())
        with patch.object(editor, 'port_menu') as menu:
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=viewport.rect().bottomRight() - QPoint(20, 20))
            self.app.processEvents()
        menu.assert_not_called()

    def test_add_next_creates_and_connects_in_one_undo_step(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from opening_editor import AddNext
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        action = next(item for item in editor.cards['affix'].childItems() if isinstance(item, AddNext))
        point = editor.canvas.mapFromScene(action.mapToScene(action.boundingRect().center()))

        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(item for item in menu.actions() if item.text() == '新建 保留开局'))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(50, choose)
        QTest.mouseClick(editor.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        target = editor.nodes['affix']['otherwise']
        self.assertEqual(editor.nodes[target]['kind'], 'keep')
        editor.undo()
        self.assertIsNone(editor.nodes['affix']['otherwise'])
        self.assertNotIn(target, editor.nodes)
        editor.redo()
        self.assertEqual(editor.nodes['affix']['otherwise'], target)

    def test_add_independent_node_and_undo(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor

        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(item for item in menu.actions() if item.text() == '投资环境'))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(0, choose)
        editor.add_node_menu(QPoint(100, 100))
        new = next(key for key, node in editor.nodes.items() if node['kind'] == 'environment')
        self.assertIsNone(editor.nodes[new]['otherwise'])
        editor.undo()
        self.assertNotIn(new, editor.nodes)

    def test_drag_to_empty_creates_node_near_drop_and_undoes_together(self):
        from PySide6.QtCore import QPoint, QTimer, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        canvas = editor.canvas
        self.app.processEvents()
        start = canvas.mapFromScene(editor.cards['affix'].ports['otherwise'].scenePos())
        end = canvas.viewport().rect().bottomRight() - QPoint(20, 20)
        dropped = canvas.mapToScene(end)
        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(action for action in menu.actions() if action.text() == '新建 重开'))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(50, choose)
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(canvas.viewport(), end)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
        target = editor.nodes['affix']['otherwise']
        self.assertEqual(editor.nodes[target]['kind'], 'restart')
        self.assertAlmostEqual(editor.nodes[target]['position'][1], dropped.y())
        editor.undo()
        self.assertIsNone(editor.nodes['affix']['otherwise'])
        self.assertNotIn(target, editor.nodes)

    def test_empty_conditions_offer_add_and_restore_list(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        self.assertIs(editor.condition_pages.currentWidget(), editor.conditions)
        editor.conditions.setCurrentRow(0)
        editor.remove_branch()
        editor.conditions.setCurrentRow(0)
        editor.remove_branch()
        self.assertTrue(editor.add_empty_condition.isVisible())
        with patch.object(editor, "edit_condition") as edit:
            editor.add_empty_condition.click()
            edit.assert_called_once_with()
        editor.nodes["boss"]["branches"].append({"mode": "present", "target": "后台熄火", "next": "keep"})
        editor.changed("boss")
        self.assertIs(editor.condition_pages.currentWidget(), editor.conditions)
        self.assertEqual(editor.conditions.count(), 1)

    def test_opening_editor_drag_connects_to_existing_target(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from test_opening_rules import plan

        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        self.app.processEvents()
        canvas = editor.canvas
        source = canvas.mapFromScene(editor.cards["boss"].ports[0].scenePos())
        target = canvas.mapFromScene(editor.cards["restart"].scenePos()) + QPoint(50, 15)
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=source)
        QTest.mouseMove(canvas.viewport(), target)
        self.assertTrue(editor.cards["restart"].drop_highlight)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=target)
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "restart")
        self.assertFalse(editor.cards["restart"].drop_highlight)
        self.assertFalse(editor.preview_button.isEnabled())  # 原保留节点已不可达
        editor.undo()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")

    def test_selecting_wire_and_delete_disconnects_without_deleting_nodes(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.dirty = False
        self.app.processEvents()
        edge = editor.edges["start", "next"][1]
        point = editor.canvas.mapFromScene(edge.path().pointAtPercent(0.5))
        QTest.mouseClick(editor.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertIs(editor.selected_edge(), edge)
        self.assertIn("连接线", editor.selection.text())
        self.assertTrue(editor.disconnect_button.isVisible())
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Delete)
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertIn("boss", editor.nodes)
        self.assertTrue(editor.dirty)
        self.assertNotIn(("start", "next"), editor.edges)

    def test_wire_disconnect_button_preserves_branch(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.edges["boss", 0][1].setSelected(True)
        self.assertIn("后台熄火", editor.selection.text())
        self.assertIn("[boss]", editor.selection.text())
        self.assertIn("[keep]", editor.selection.text())
        editor.disconnect_button.click()
        self.assertIsNone(editor.nodes["boss"]["branches"][0]["next"])
        self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], "后台熄火")
        self.assertIn("keep", editor.nodes)

    def test_history_keeps_more_edits_and_new_edit_clears_redo(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        self.assertFalse(editor.undo_button.isEnabled())
        for target in (None, "boss", None, "boss"):
            editor.connect_port("start", "next", target)
        self.assertEqual(len(editor.undo_states), 4)
        for expected in (None, "boss", None, "boss"):
            editor.undo_button.click()
            self.assertEqual(editor.nodes["start"]["next"], expected)
        self.assertFalse(editor.undo_button.isEnabled())
        editor.redo_button.click()
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.connect_port("boss", "otherwise", "keep")
        self.assertFalse(editor.redo_button.isEnabled())
        self.assertEqual(editor.redo_states, [])

    def test_insert_judgment_on_wire_and_undo(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtTest import QTest
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.edges["start", "next"][1].setSelected(True)

        def choose():
            menu = self.app.activePopupWidget()
            menu.setActiveAction(next(action for action in menu.actions() if action.text().startswith("投资环境（")))
            QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(0, choose)
        editor.insert_button.click()
        inserted = editor.nodes["start"]["next"]
        self.assertEqual(editor.nodes[inserted]["kind"], "environment")
        self.assertEqual(editor.nodes[inserted]["otherwise"], "boss")
        self.assertEqual(editor.nodes[inserted]["branches"], [])
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "boss")
        self.assertNotIn(inserted, editor.nodes)
        editor.redo()
        self.assertEqual(editor.nodes[inserted]["otherwise"], "boss")

    def test_history_restores_saved_state_and_resets_on_load(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "方案.json"
            self.assertTrue(editor.save())
            editor.connect_port("start", "next", None)
            self.assertTrue(editor.dirty)
            editor.undo()
            self.assertFalse(editor.dirty)
            editor.redo()
            self.assertTrue(editor.dirty)
            self.assertTrue(editor.save())
            editor.undo()
            self.assertTrue(editor.dirty)
            editor.redo()
            self.assertFalse(editor.dirty)
            editor.load_plan(plan(), None)
            self.assertFalse(editor.undo_button.isEnabled())
            self.assertFalse(editor.redo_button.isEnabled())

    def test_file_menu_shortcuts_create_save_and_open_plans(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.window.activateWindow()
        editor = self.window.opening_editor
        editor.canvas.setFocus()
        self.app.processEvents()
        viewport = editor.canvas.viewport()
        with TemporaryDirectory() as directory:
            first = Path(directory) / "first.json"
            second = Path(directory) / "second.json"
            editor.rename("保存方案")
            with patch("opening_editor.QFileDialog.getSaveFileName", return_value=(str(first), "")):
                QTest.keyClick(viewport, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["name"], "保存方案")
            editor.name.setFocus()
            editor.name.selectAll()
            QTest.keyClicks(editor.name, "renamed")
            with patch("opening_editor.QFileDialog.getSaveFileName") as save_dialog:
                QTest.keyClick(editor.name, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
                save_dialog.assert_not_called()
            self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["name"], "renamed")
            editor.canvas.setFocus()
            self.app.processEvents()
            self.assertFalse(editor.dirty)
            editor.rename("另存方案")
            with patch("opening_editor.QFileDialog.getSaveFileName", return_value=(str(second), "")):
                QTest.keyClick(viewport, Qt.Key.Key_S,
                               Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            self.assertEqual(json.loads(second.read_text(encoding="utf-8"))["name"], "另存方案")
            self.assertEqual(editor.path, second)
            editor.rename("未保存")
            with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
                QTest.keyClick(viewport, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(editor.plan["name"], "未保存")
            with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
                QTest.keyClick(viewport, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(editor.plan["name"], "新开局方案")
            self.assertIsNone(editor.path)
            with patch("opening_editor.QFileDialog.getOpenFileName", return_value=(str(first), "")):
                QTest.keyClick(viewport, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(editor.plan["name"], "renamed")
            self.assertEqual(editor.path, first)

    def test_edit_menu_reflects_history_and_undoes_changes(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        menu = self.window.menuBar().actions()[1].menu()
        undo, redo = menu.actions()
        menu.aboutToShow.emit()
        self.assertFalse(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        editor.connect_port("start", "next", None)
        menu.aboutToShow.emit()
        self.assertTrue(undo.isEnabled())
        self.assertFalse(redo.isEnabled())
        undo.trigger()
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        menu.aboutToShow.emit()
        self.assertTrue(redo.isEnabled())
        redo.trigger()
        self.assertIsNone(editor.nodes["start"]["next"])

    def test_history_shortcuts_work_in_canvas_without_stealing_text_undo(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.window.activateWindow()
        self.app.processEvents()
        editor.connect_port("start", "next", None)
        editor.canvas.setFocus()
        self.app.processEvents()
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(editor.nodes["start"]["next"])
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        QTest.keyClick(editor.canvas.viewport(), Qt.Key.Key_Z,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.name.setFocus()
        editor.name.selectAll()
        QTest.keyClicks(editor.name, "abc")
        QTest.keyClick(editor.name, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.name.text(), "新开局方案")
        self.assertIsNone(editor.nodes["start"]["next"])

    def test_node_move_preserves_content_history_and_saved_layout(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.window.activateWindow()
        self.app.processEvents()
        editor.connect_port("start", "next", None)
        original = editor.nodes["affix"]["position"][:]
        card = editor.cards["affix"]
        canvas = editor.canvas
        point = canvas.mapFromScene(card.scenePos()) + QPoint(90, 30)
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseMove(canvas.viewport(), point + QPoint(30, 15), delay=10)
        QTest.mouseMove(canvas.viewport(), point + QPoint(70, 35), delay=10)
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=point + QPoint(70, 35))
        moved = editor.nodes["affix"]["position"][:]
        self.assertNotEqual(moved, original)
        self.assertEqual(len(editor.undo_states), 1)
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "affix")
        self.assertEqual(editor.nodes["affix"]["position"], moved)
        editor.redo()
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertEqual(editor.nodes["affix"]["position"], moved)
        self.assertTrue(editor.dirty)

    def test_move_after_undo_keeps_redo_and_deleted_node_position(self):
        from PySide6.QtCore import QPointF
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.connect_port("start", "next", None)
        editor.undo()
        editor.cards["affix"].setPos(editor.cards["affix"].pos() + QPointF(55, 30))
        editor.record_change()
        moved = editor.nodes["affix"]["position"][:]
        self.assertTrue(editor.redo_button.isEnabled())
        editor.redo()
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertEqual(editor.nodes["affix"]["position"], moved)
        editor.scene.clearSelection()
        editor.cards["affix"].setSelected(True)
        editor.delete_node()
        editor.undo()
        self.assertEqual(editor.nodes["affix"]["position"], moved)

    def test_automatic_arrangement_does_not_create_history(self):
        from PySide6.QtCore import QPointF
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setPos(editor.cards["affix"].pos() + QPointF(80, 30))
        editor.record_change()
        editor.arrange()
        self.assertEqual(editor.undo_states, [])
        self.assertFalse(editor.undo_button.isEnabled())

    def test_layout_move_is_saved_without_an_undo_step(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import QPointF
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setPos(editor.cards["affix"].pos() + QPointF(40, 25))
        editor.record_change()
        self.assertFalse(editor.undo_button.isEnabled())
        self.assertTrue(editor.dirty)
        with TemporaryDirectory() as directory:
            editor.path = Path(directory) / "layout.json"
            self.assertTrue(editor.save())
            saved = json.loads(editor.path.read_text(encoding="utf-8"))
            self.assertEqual(saved["nodes"]["affix"]["position"], editor.nodes["affix"]["position"])
            self.assertFalse(editor.dirty)

    def test_history_buttons_use_compact_icons(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.assertFalse(editor.undo_button.icon().isNull())
        self.assertFalse(editor.redo_button.icon().isNull())
        self.assertEqual(editor.undo_button.width(), 26)
        self.assertEqual(editor.redo_button.width(), 26)

    def test_history_icons_dim_when_unavailable(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QIcon
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        for button in (editor.undo_button, editor.redo_button):
            normal = button.icon().pixmap(QSize(16, 16), QIcon.Mode.Normal).toImage()
            disabled = button.icon().pixmap(QSize(16, 16), QIcon.Mode.Disabled).toImage()
            def brightest(image):
                return max(image.pixelColor(x, y).value() for x in range(image.width())
                           for y in range(image.height()) if image.pixelColor(x, y).alpha())
            self.assertLess(brightest(disabled), brightest(normal))
            self.assertFalse(button.isEnabled())
        editor.connect_port("start", "next", None)
        self.assertTrue(editor.undo_button.isEnabled())
        self.assertFalse(editor.redo_button.isEnabled())
        editor.undo()
        self.assertFalse(editor.undo_button.isEnabled())
        self.assertTrue(editor.redo_button.isEnabled())

    def test_deleted_node_and_its_connections_can_be_restored(self):
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        editor.delete_node()
        self.assertNotIn("boss", editor.nodes)
        self.assertIsNone(editor.nodes["start"]["next"])
        editor.undo()
        self.assertEqual(editor.nodes["start"]["next"], "boss")
        self.assertEqual(editor.nodes["boss"]["branches"][0]["next"], "keep")
        editor.redo()
        self.assertNotIn("boss", editor.nodes)

    def test_reorder_and_name_edits_can_be_undone(self):
        from PySide6.QtCore import QModelIndex
        from test_opening_rules import plan
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan(plan(), None)
        editor.cards["boss"].setSelected(True)
        self.assertTrue(editor.conditions.model().moveRow(QModelIndex(), 0, QModelIndex(), 2))
        self.app.processEvents()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], "能量逃逸")
        editor.undo()
        self.assertEqual(editor.nodes["boss"]["branches"][0]["target"], "后台熄火")
        editor.rename("新的方案名")
        editor.undo()
        self.assertEqual(editor.plan["name"], "词条方案")
        self.assertEqual(editor.name.text(), "词条方案")

    def test_right_click_wire_offers_disconnect(self):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        edge = editor.edges["start", "next"][1]
        point = editor.canvas.mapFromScene(edge.path().pointAtPercent(0.5))
        viewport = editor.canvas.viewport()

        def choose():
            menu = self.app.activePopupWidget()
            try:
                menu.setActiveAction(next(action for action in menu.actions() if action.text() == "断开连接"))
                QTest.keyClick(menu, Qt.Key.Key_Return)
            finally:
                menu.close()

        QTimer.singleShot(0, choose)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        self.app.sendEvent(viewport, event)
        self.app.processEvents()
        self.assertIsNone(editor.nodes["start"]["next"])
        self.assertIn("affix", editor.nodes)

    def test_wire_inspector_treats_environment_name_as_plain_text(self):
        from PySide6.QtCore import Qt
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.load_plan({"version": 1, "name": "环境", "nodes": {
            "start": {"kind": "start", "next": "env"},
            "env": {"kind": "environment", "branches": [
                {"mode": "present", "target": "<b>自定义</b>", "next": "keep"}], "otherwise": None},
            "keep": {"kind": "keep"}}}, None)
        editor.edges["env", 0][1].setSelected(True)
        self.assertEqual(editor.selection.textFormat(), Qt.TextFormat.PlainText)
        self.assertIn("<b>自定义</b>", editor.selection.text())

    def test_empty_condition_node_add_link_opens_branch_editor(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from opening_editor import AddCondition
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        item = next(child for child in editor.cards["affix"].childItems() if isinstance(child, AddCondition))
        point = editor.canvas.mapFromScene(item.mapToScene(item.boundingRect().center()))
        with patch.object(editor, "add_branch") as add:
            QTest.mouseClick(editor.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.app.processEvents()
        add.assert_called_once_with()
        self.assertEqual(editor.selected(), "affix")

    def test_closing_main_window_honors_editor_draft(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.rename("未保存")
        with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.window.close())
            self.assertEqual(editor.plan["name"], "未保存")
        with patch("opening_editor.QMessageBox.question", return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.window.close())

    def test_node_editor_is_initial_view_and_quick_cards_are_in_dialog(self):
        from PySide6.QtWidgets import QLabel
        self.window.show()
        self.app.processEvents()
        self.assertTrue(self.window.opening_editor.isVisible())
        self.assertTrue(self.window.opening_editor.canvas.isVisible())
        self.assertFalse(self.window.quick_dialog.isVisible())
        self.window.show_quick_reroll()
        self.app.processEvents()
        self.assertTrue(self.window.quick_dialog.isVisible())
        self.assertFalse(self.window.quick_dialog.isModal())
        self.assertIn("不执行当前节点方案", self.window.quick_dialog.findChildren(QLabel)[0].text())

    def test_opening_editor_multiple_selection_disables_node_actions(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.cards["affix"].setSelected(True)
        self.assertTrue(editor.delete_button.isVisible())
        editor.cards["start"].setSelected(True)
        self.assertFalse(editor.delete_button.isVisible())
        self.assertFalse(editor.branch_controls.isVisible())

    def test_dragging_empty_canvas_pans_at_fit_and_minimum_zoom(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.window.show_opening_editor()
        self.app.processEvents()
        editor = self.window.opening_editor
        canvas = editor.canvas
        viewport = canvas.viewport()
        positions = {key: node["position"][:] for key, node in editor.nodes.items()}

        for factor in (1, 0.01):
            canvas.zoom(factor)
            self.app.processEvents()
            point = QPoint(20, 20)
            self.assertIsNone(canvas.itemAt(point))
            before = canvas.mapToScene(viewport.rect().center())
            for _ in range(12):
                QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=point)
                QTest.mouseMove(viewport, point + QPoint(100, 80), delay=10)
                QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=point + QPoint(100, 80))
            after = canvas.mapToScene(viewport.rect().center())
            self.assertLess(after.x(), before.x() - 800 / canvas.transform().m11())
            self.assertLess(after.y(), before.y() - 600 / canvas.transform().m11())
        self.assertEqual(positions, {key: node["position"] for key, node in editor.nodes.items()})
        self.assertFalse(editor.dirty)

    def test_mouse_wheel_zooms_canvas_without_control_key(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        self.window.show_opening_editor()
        self.app.processEvents()
        canvas = self.window.opening_editor.canvas
        viewport = canvas.viewport()
        position = QPointF(viewport.rect().center())
        global_position = QPointF(viewport.mapToGlobal(position.toPoint()))

        def wheel(delta):
            event = QWheelEvent(position, global_position, QPoint(), QPoint(0, delta),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            self.app.sendEvent(viewport, event)

        initial = canvas.transform().m11()
        wheel(120)
        self.assertAlmostEqual(canvas.transform().m11(), initial * 1.2)
        wheel(-120)
        self.assertAlmostEqual(canvas.transform().m11(), initial)
        for _ in range(8):
            wheel(15)
        self.assertAlmostEqual(canvas.transform().m11(), initial * 1.2)
        wheel(-240)
        self.assertAlmostEqual(canvas.transform().m11(), initial / 1.2)
        wheel(120)
        wheel(0)
        self.assertAlmostEqual(canvas.transform().m11(), initial)
        for _ in range(50):
            wheel(120)
        self.assertAlmostEqual(canvas.transform().m11(), 2.5)
        for _ in range(100):
            wheel(-120)
        self.assertAlmostEqual(canvas.transform().m11(), canvas.minimum_scale)

    def test_fit_keeps_wide_plan_inside_the_viewport(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        self.app.processEvents()
        editor.nodes.update({f"keep-{i}": {"kind": "keep"} for i in range(35)})
        editor.arrange()
        width = editor.canvas.mapFromScene(editor.scene.itemsBoundingRect()).boundingRect().width()
        self.assertLessEqual(width, editor.canvas.viewport().width())
        fitted = editor.canvas.transform().m11()
        editor.canvas.zoom(3)
        editor.canvas.zoom(0.1)
        self.assertAlmostEqual(editor.canvas.transform().m11(), fitted)

    def test_growing_a_node_expands_the_scrollable_canvas(self):
        self.window.show_opening_editor()
        editor = self.window.opening_editor
        editor.nodes["affix"]["branches"].extend(
            {"mode": "present", "target": "后台熄火", "next": None} for _ in range(8))
        editor.changed("affix")
        self.assertTrue(editor.scene.sceneRect().contains(editor.cards["affix"].sceneBoundingRect()))
