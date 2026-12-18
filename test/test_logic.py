'''开局逻辑门、跨阶段判断与编辑器回归。'''
import os
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from flow import logic
from flow.opening_rules import validate, evaluate
from flow.opening_run import run
from opening_editor import Editor
from opening_preview import route_html, render_plan

NAMES = {"后台熄火", "能量逃逸", "第一位面强化"}


def plan(kind="xor"):
    return {"version": 1, "name": "互斥词条", "nodes": {
        "start": {"kind": "start", "next": "check"},
        "a": {"kind": "condition", "field": "affix", "target": "后台熄火"},
        "b": {"kind": "condition", "field": "affix", "target": "能量逃逸"},
        "gate": {"kind": kind, "inputs": ["a", "b"]},
        "check": {"kind": "branch", "inputs": ["gate"], "yes": "keep", "no": "again", "unknown": None},
        "keep": {"kind": "keep"}, "again": {"kind": "restart"}}}


def board(stage, name="白露"):
    return dict(screen="备战", shop="closed", node=stage, result="success", health=80,
                slots={"bench_1": {"name": name}}, backstage_count=6, inventory={})


class LogicTests(unittest.TestCase):
    def test_truth(self):
        for kind, values, result in (("and", [None, False], False), ("or", [None, True], True),
                                     ("not", [None], None), ("not", [False], True),
                                     ("xor", [True, None], None), ("xor", [True, True, None], False),
                                     ("xor", [True, False, False], True)):
            self.assertIs(logic.gate(dict(kind=kind), values), result)
        for op, threshold, result in (("ge", 1, True), ("le", 0, False), ("eq", 2, None)):
            self.assertIs(logic.gate(dict(kind="count", op=op, threshold=threshold), [True, None]), result)

    def test_xor_complete_and_missing(self):
        for rows, complete, port in [(["后台熄火"], True, "yes"), (["能量逃逸"], True, "yes"),
                                     (["后台熄火", "能量逃逸"], True, "no"),
                                     (["第一位面强化"], True, "no"), (["能量逃逸"], False, "unknown")]:
            result = evaluate(plan(), {"affix": dict(observed=rows, complete=complete)}, NAMES)
            self.assertEqual(result["path"][1]["exit"], port)
            self.assertEqual(result["decision"], "keep" if port == "yes" else "restart")

    def test_invalid_wires(self):
        for refs in [["gate", "b"], ["start", "b"], ["a", "a"], [], ["missing", "b"]]:
            data = plan()
            data["nodes"]["gate"]["inputs"] = refs
            with self.assertRaises(ValueError):
                validate(data, NAMES)
        data = plan()
        data["nodes"]["start"]["next"] = "a"
        with self.assertRaises(ValueError):
            validate(data, NAMES)

    def test_reused_gate(self):
        data = plan()
        nodes = data["nodes"]
        nodes["both"] = dict(kind="and", inputs=["a", "gate"])
        nodes["check"]["inputs"] = ["both"]
        self.assertEqual(evaluate(data, {"observed": ["后台熄火"], "complete": True}, NAMES)["decision"], "keep")

    def setUp(self):
        self.session = Mock(stopping=False, synthesize_equipment=True)
        self.nav = Mock()
        self.nav.opening_start_page.return_value = dict(screen="首领信息", result="success")
        self.nav.read_affixes.return_value = dict(screen="首领信息", result="success", affix_complete=False, affixes=["后台熄火"])
        self.nav.run.side_effect = [dict(screen="投资环境", result="success", options=[{"texts": ["蓝海"]}]*3),
                                    dict(result="uncertain", input_sent=True, target="蓝海")]
        self.nav.dismiss_adventure_intro.return_value = None
        self.session.observe.return_value = board("1-1")
        self.enterContext(patch("flow.opening_run.Navigator", return_value=self.nav))
        self.enterContext(patch("flow.navigation.sleep"))
        self.enterContext(patch("flow.logic_run.sleep"))

    def test_complete_boss_frame_resolves_xor(self):
        self.nav.read_affixes.return_value.update(
            affixes=["侵蚀·随从强化", "软弱无力", "笑面可惩", "能量逃逸"], affix_complete=True)
        result = run(self.session, plan())
        self.assertEqual(result["path"][1]["exit"], "yes")
        self.assertIs(result["path"][1]["values"]["a"], False)
        self.assertIs(result["path"][1]["values"]["b"], True)
        self.nav.run.assert_not_called()

    def test_unknown_is_not_absence(self):
        data = plan()
        data["nodes"]["check"]["unknown"] = "keep"
        with patch("flow.opening_run.service_log.event") as event:
            result = run(self.session, data)
        self.assertEqual(result["path"][1]["exit"], "unknown")
        self.assertEqual(event.call_args.args[0], "logic_unknown")
        self.nav.read_affixes.assert_called_once()
        self.nav.run.assert_not_called()

    def test_rotation_changes_only_after_confirmed_withdrawal(self):
        first, second = plan("and"), plan("or")
        first["name"], second["name"] = "甲", "乙"
        self.nav.read_affixes.side_effect = [
            dict(result="success", screen="首领信息", affixes=hits, affix_complete=False)
            for hits in ([], [], ["能量逃逸", "后台熄火"])]
        self.nav.run.side_effect = [dict(screen="投资环境", result="success"),
                                    dict(result="uncertain", input_sent=True)] * 2
        with patch("flow.opening_run.withdraw", return_value={"result": "success"}) as withdraw, \
                patch("flow.opening_run.service_log.event") as event:
            result = run(self.session, [first, second])
        calls = [c.kwargs["plan"] for c in event.call_args_list if c.args[0] == "opening_rotation"]
        self.assertEqual(calls, ["甲", "乙", "甲"])
        self.assertEqual(result["attempt"], 3)
        self.assertEqual([(s["attempts"], s["restarts"], s["kept"]) for s in result["statistics"]],
                         [(2, 1, 1), (1, 1, 0)])
        self.assertEqual(withdraw.call_count, 2)

    def test_rotation_cli_loads_all_files_before_sending_request(self):
        import cw
        with patch("sys.argv", ["cw", "opening-run", "a", "--then", "b"]), \
                patch("flow.opening_rules.read_json", side_effect=[plan(), plan("and")]), \
                patch("service.INFO"), patch("service.request", return_value={"result": "success"}) as request, \
                patch("sys.stdout"), patch("sys.stderr"):
            self.assertEqual(cw.main(), 0)
        self.assertEqual(request.call_args.kwargs["data"]["plan"], [plan(), plan("and")])

    def test_unconfirmed_withdrawal_ends_rotation(self):
        with patch("flow.opening_run.withdraw", return_value={"result": "uncertain", "message": "退出待确认"}), \
                self.assertLogs("cw", level="WARNING") as logs:
            result = run(self.session, [plan(), plan("or")])
        self.assertEqual(result["attempt"], 1)
        self.assertEqual(result["message"], "退出待确认")
        self.assertIn("logic_unknown", logs.output[0])

    def test_selected_and_candidate_are_different_observations(self):
        data = plan("and")
        data["nodes"]["a"].update(field="environment", target="蓝海")
        data["nodes"]["b"].update(field="selected", target="蓝海")
        result = run(self.session, data)
        self.assertEqual(result["decision"], "keep")
        self.assertEqual(result["path"][1]["automatic"], ["环境", "备战"])

    def test_refresh_hit_updates_candidate_memory(self):
        data = plan("and")
        nodes = data["nodes"]
        nodes["start"]["next"] = "choose"
        nodes["choose"] = dict(kind="environment_select", branches=[
            dict(mode="present", target="蓝海", next="check")], otherwise="again")
        nodes["a"].update(field="environment", target="新候选")
        nodes["b"].update(field="selected", target="蓝海")
        self.nav.run.side_effect = [dict(screen="投资环境", result="success", options=[{"texts": ["旧"]}]*3),
                                    dict(result="uncertain", input_sent=True, target="蓝海",
                                         observed_candidates=["新候选", "蓝海", "其他"], refresh_sent=True)]
        result = run(self.session, data)
        self.assertEqual(result["decision"], "keep")
        self.assertTrue(result["path"][-2]["values"]["a"])

    def test_implicit_choice_is_recorded(self):
        data = plan("and")
        data["nodes"]["b"].update(field="character_owned", stage="1-2", target="白露")
        entry = dict(screen="选择主角", result="success", stage="entry", node="1-2", health=80)
        self.session.protagonist_action.return_value = board("1-2")
        with patch("flow.opening_run.advance", return_value=entry):
            result = run(self.session, data)
        self.assertEqual(result["path"][1]["automatic"], ["备战", "1-2", "选择主角"])
        self.session.protagonist_action.assert_called_once_with("open")

    def test_equipment_missing_three_reads_takes_unknown(self):
        data = plan("and")
        data["nodes"]["b"].update(field="equipment_owned", target="roller_skates")
        data["nodes"]["check"]["unknown"] = "keep"
        with self.assertLogs("cw", level="WARNING"):
            result = run(self.session, data)
        self.assertEqual(result["path"][1]["exit"], "unknown")
        self.assertEqual(self.session.observe.call_count, 3)

    def test_stop_during_read_prevents_selection(self):
        def stop(_):
            self.session.stopping = True
            return dict(result="failed", message="服务正在停止")
        self.nav.read_affixes.side_effect = stop
        result = run(self.session, plan())
        self.assertEqual(result["result"], "failed")
        self.nav.run.assert_not_called()

    def test_short_circuit_or(self):
        data = plan("or")
        data["nodes"]["b"].update(field="character_owned", target="白露", stage="1-3")
        result = run(self.session, data)
        self.assertEqual(result["decision"], "keep")
        self.nav.run.assert_not_called()

    def test_advance_uses_earlier_snapshot(self):
        data = plan("and")
        nodes = data["nodes"]
        nodes["a"].update(field="character_owned", stage="1-2", target="白露")
        nodes["b"].update(field="character_owned", stage="1-3", target="三月七")
        with patch("flow.opening_run.advance", side_effect=[board("1-2"), board("1-3", "三月七")]):
            result = run(self.session, data)
        self.assertEqual(result["path"][1]["automatic"], ["备战", "1-2", "1-3"])
        self.assertEqual(result["decision"], "keep")
        self.assertTrue(self.session.synthesize_equipment)

    def test_explicit_advance_remembers_intermediate_stage_and_boss(self):
        data = plan("and")
        nodes = data["nodes"]
        nodes["b"].update(field="character_owned", stage="1-2", target="白露")
        nodes["start"]["next"] = "three"
        nodes["three"] = dict(kind="advance_1_3", next="check")
        with patch("flow.opening_run.advance", side_effect=[board("1-2"), board("1-3", "三月七")]):
            result = run(self.session, data)
        self.assertEqual(result["decision"], "keep")
        self.assertEqual(result["node"], "1-3")
        self.nav.read_affixes.assert_called_once()

    def test_no_implicit_selection_before_explicit_environment(self):
        data = plan("and")
        nodes = data["nodes"]
        nodes["b"].update(field="character_owned", stage="1-3", target="白露")
        nodes["check"].update(yes="choose", unknown="keep")
        nodes["choose"] = dict(kind="environment_select", branches=[
            dict(mode="present", target="蓝海", next="keep")], otherwise="again")
        result = run(self.session, data)
        self.assertEqual(result["path"][1]["exit"], "unknown")
        self.nav.run.assert_not_called()

    def test_advance_failure_never_uses_unknown_exit(self):
        data = plan("and")
        data["nodes"]["b"].update(field="character_owned", stage="1-2", target="白露")
        data["nodes"]["check"]["unknown"] = "keep"
        with patch("flow.opening_run.advance", return_value=dict(result="uncertain", message="战斗待确认")):
            result = run(self.session, data)
        self.assertEqual(result["result"], "uncertain")
        self.assertNotIn("decision", result)


class LogicEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rotate_dialog_uses_saved_paths_in_order(self):
        from gui import Window
        from PySide6.QtWidgets import QDialog, QFileDialog, QPushButton

        def select(dialog):
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            buttons["添加方案"].click()
            self.assertTrue(buttons["开始轮换"].isEnabled())
            return True

        with patch.object(Window, "run_cli") as cli, patch.object(QDialog, "exec", select), \
                patch.object(QFileDialog, "getOpenFileNames", return_value=(["甲.json", "乙.json"], "")):
            from tempfile import TemporaryDirectory
            from pathlib import Path
            folder = TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            window = Window(workspace_root=Path(folder.name))
            window.rotate_openings()
            cli.assert_called_with("opening-run", ["opening-run", "甲.json", "--then", "乙.json"])
            window.close()

    def test_preview_short_circuit_and_later_stage(self):
        data = plan("or")
        data["nodes"]["b"].update(field="character_owned", stage="1-3", target="白露")
        html, _ = route_html(data, NAMES, None, {"a": True})
        self.assertNotIn("自动选择投资环境", html)
        html, _ = route_html(data, NAMES, None, {"a": False, "b": True})
        self.assertIn("自动选择投资环境", html)
        self.assertIn("自动推进至 1-3", html)

    def test_blue_wiring_and_preview(self):
        editor = Editor()
        editor.load_plan(plan(), None)
        self.assertIn(("a", ("value", "gate")), editor.edges)
        editor.connect_port("a", ("value", "gate"), None)
        self.assertEqual(editor.nodes["gate"]["inputs"], ["b"])
        editor.connect_port("gate", "value", "gate")
        self.assertEqual(editor.nodes["gate"]["inputs"], ["b"])
        editor.connect_port("a", "value", "gate")
        validate(editor.plan, editor.icons)
        editor.connect_port("start", "next", "a")
        self.assertEqual(editor.nodes["start"]["next"], "check")
        html = render_plan(editor.plan, editor.icons, editor.branch_label)
        self.assertIn("XOR", html)
        self.assertIn("蓝线", html)
        self.assertNotIn("第一条命中", html)
        html, links = route_html(editor.plan, editor.icons, editor.branch_label, {"a": True, "b": False})
        self.assertIn("保留开局", html)
        self.assertEqual(len(links), 2)
        editor.scene.clearSelection()
        editor.cards["a"].setSelected(True)
        editor.delete_node()
        self.assertEqual(editor.nodes["gate"]["inputs"], ["b"])
        editor.undo()
        validate(editor.plan, editor.icons)
        editor.deleteLater()
