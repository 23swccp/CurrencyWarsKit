import unittest
from unittest.mock import Mock, call

from flow.auto_armament import EQUIPMENT, run
import service


def board(box=True):
    return {"result": "success", "screen": "备战", "shop": "closed",
            "slots": {"bench_1": {"kind": "armament"} if box else None}}


class AutoArmamentTests(unittest.TestCase):
    def test_user_equipment_goes_first_in_priority(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "success", "name": "绝对热量"}])
        session.enter_preparation = Mock(return_value=board(False))
        result = run(session, equipment=["absolute_heat"])
        self.assertEqual(result["opened"], [{"slot": "bench_1", "name": "绝对热量"}])
        session.armament_action.assert_any_call("priority", ("absolute_heat", *EQUIPMENT))

    def test_keeps_box_when_target_absent_by_closing_panel(self):
        """箱里没有想要的装备时点左下角关掉面板、保留箱子，并继续处理其它箱子。"""
        session = service.Session(1, "framepool")
        two = {"result": "success", "screen": "备战", "shop": "closed",
               "slots": {"bench_1": {"kind": "armament"}, "bench_2": {"kind": "armament"}}}
        session.observe = Mock(side_effect=[two, two, dict(two, slots={"bench_1": {"kind": "armament"}, "bench_2": None})])
        session.armament_action = Mock(side_effect=[
            {"result": "success"},
            {"result": "failed", "reason": "no_match"},
            {"result": "success", "screen": "备战"},
            {"result": "success"},
            {"result": "success", "name": "折叠小刀"}])
        session.enter_preparation = Mock(return_value=board(False))
        result = run(session, equipment=["absolute_heat"])
        self.assertEqual(session.armament_action.call_args_list[2], call("close", None))
        self.assertEqual(result["missed"][0], {"slot": "bench_1", "skipped": True})
        self.assertEqual(result["opened"][0]["slot"], "bench_2")

    def test_close_failure_returns_uncertain_instead_of_selecting_default(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[
            {"result": "success"},
            {"result": "failed", "reason": "no_match"},
            {"result": "uncertain", "message": "关闭武装箱面板结果待确认"}])
        result = run(session, equipment=["absolute_heat"])
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["pending_box"], "bench_1")


        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[
            {"result": "success"},
            {"result": "uncertain", "reason": "equipment_unknown", "message": "武装箱装备图标待确认"}])
        result = run(session, equipment=["absolute_heat"])
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(session.armament_action.call_count, 2)

    def test_opens_selects_and_reobserves(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[{"result": "success", "screen": "武装箱选择"},
                                                     {"result": "success", "name": "折叠小刀"}])
        session.enter_preparation = Mock(return_value=board(False))
        result = run(session)
        self.assertEqual(result["result"], "success")
        self.assertEqual(result["opened"], [{"slot": "bench_1", "name": "折叠小刀"}])
        self.assertEqual(session.armament_action.call_args_list, [call("open", "bench_1"), call("priority", EQUIPMENT)])
        session.enter_preparation.assert_called_once_with(stop_at_entry=False)

    def test_resolves_supply_after_opening_then_continues(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "success", "name": "折叠小刀"}])
        options = [{"slot": f"option_{i}", "character": "那刻夏" if i == 1 else "其他"} for i in range(1, 6)]
        session.enter_preparation = Mock(return_value={"result": "success", "screen": "补给", "options": options})
        session.supply_action = Mock(return_value=board(False))
        result = run(session)
        self.assertEqual(result["result"], "success")
        self.assertEqual(result["opened"][0]["name"], "折叠小刀")
        session.supply_action.assert_called_once_with("choose", 3, expected=options[2])

    def test_opening_stops_at_new_node_before_another_box(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value={**board(), "node": "2-6"})
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "success", "name": "折叠小刀"}])
        entry = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "2-7"}
        session.enter_preparation = Mock(return_value=entry)
        result = run(session, start_node="2-6")
        self.assertEqual((result["screen"], result["node"]), ("幕后茶歇", "2-7"))
        self.assertEqual(session.armament_action.call_count, 2)
        session.enter_preparation.assert_called_once_with(stop_at_entry=True)

    def test_opening_stops_at_new_board_node_even_with_another_box(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value={**board(), "node": "2-6"})
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "success", "name": "折叠小刀"}])
        session.enter_preparation = Mock(return_value={**board(), "node": "2-7"})
        result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["node"]), ("success", "2-7"))
        self.assertEqual(len(result["opened"]), 1)
        self.assertEqual(session.armament_action.call_count, 2)

    def test_opening_preserves_entry_on_same_node(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value={**board(), "node": "2-6"})
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "success", "name": "折叠小刀"}])
        entry = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "2-6"}
        session.enter_preparation = Mock(return_value=entry)
        result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["screen"], result["stage"]), ("success", "幕后茶歇", "entry"))
        self.assertEqual(len(result["opened"]), 1)
        self.assertEqual(session.armament_action.call_count, 2)

    def test_selected_box_failure_reports_pending_slot(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "uncertain", "message": "选择未确认"}])
        with self.assertLogs("cw", level="WARNING") as logs:
            result = session.run("auto-armament", lambda: run(session))
        self.assertEqual(result["pending_box"], "bench_1")
        self.assertEqual(result["opened"], [])
        self.assertIn("选择未确认", logs.output[0])

    def test_choice_failure_after_opening_preserves_reason_and_stops(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(side_effect=[{"result": "success"}, {"result": "success", "name": "折叠小刀"}])
        options = [{"slot": f"option_{i}", "character": "那刻夏" if i == 1 else "其他"} for i in range(1, 6)]
        session.enter_preparation = Mock(return_value={"result": "success", "screen": "补给", "options": options})
        session.supply_action = Mock(return_value={"result": "uncertain", "message": "补给选项已变化"})
        with self.assertLogs("cw", level="WARNING") as logs:
            result = session.run("auto-armament", lambda: run(session))
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(len(result["opened"]), 1)
        self.assertIn("补给选项已变化", logs.output[0])
        session.supply_action.assert_called_once()

    def test_unconfirmed_open_does_not_select(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.armament_action = Mock(return_value={"result": "uncertain", "message": "箱子待确认"})
        with self.assertLogs("cw", level="WARNING") as logs:
            result = session.run("auto-armament", lambda: run(session))
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("箱子待确认", logs.output[0])
        session.armament_action.assert_called_once_with("open", "bench_1")

    def test_changed_or_unread_node_returns_before_opening(self):
        for node in ("2-7", None):
            session = service.Session(1, "framepool")
            session.observe = Mock(return_value={**board(), "node": node})
            session.armament_action = Mock()
            with self.subTest(node=node):
                result = run(session, start_node="2-6")
                self.assertEqual(result["node"], node)
                self.assertEqual(result["opened"], [])
                session.armament_action.assert_not_called()

    def test_stop_after_open_does_not_select(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        def open_box(*_args):
            session.stopping = True
            return {"result": "success"}
        session.armament_action = Mock(side_effect=open_box)
        result = run(session)
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["pending_box"], "bench_1")
        session.armament_action.assert_called_once_with("open", "bench_1")
