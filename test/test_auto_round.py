import unittest
from unittest.mock import Mock, call, patch

import service


def board():
    return {"result": "success", "screen": "备战", "next_action": "start-battle",
            "slots": {"front_1": {"name": "那刻夏"}}}


class AutoRoundTests(unittest.TestCase):
    def session(self):
        session = service.Session(1, "framepool")
        session.enter_preparation = Mock(return_value=board())
        session.start_battle = Mock(return_value={"result": "success", "screen": "战斗"})
        return session

    def test_late_trail_shop_closes_before_second_lineup(self):
        session = self.session()
        session.observe = Mock(side_effect=[dict(result="success", screen="开拓商店"), board()])
        with patch("flow.auto_round.armament", return_value=board()), patch("flow.auto_round.fill", return_value=board()), \
                patch("flow.auto_shop.TrailShop") as panel:
            panel.return_value.run.return_value = board()
            result = service.auto_round(session, {})
        panel.return_value.run.assert_called_once_with("close")
        self.assertEqual(result["screen"], "战斗")

    def test_late_trail_shop_failure_is_logged(self):
        session = self.session()
        session.observe = Mock(return_value=dict(result="success", screen="开拓商店"))
        with patch("flow.auto_round.armament", return_value=board()), patch("flow.auto_round.fill", return_value=board()), \
                patch("flow.auto_shop.TrailShop") as panel, self.assertLogs("cw", level="WARNING") as logs:
            panel.return_value.run.return_value = dict(result="uncertain", message="关闭开拓商店结果待确认")
            result = service.auto_round(session, {})
        self.assertEqual(result["result"], "uncertain")
        session.start_battle.assert_not_called()
        self.assertIn("关闭开拓商店结果待确认", logs.output[0])

    def test_success_runs_all_stages_before_battle(self):
        session = self.session()
        with patch("flow.auto_round.armament", return_value=board()), patch("flow.auto_round.fill", return_value=board()) as fill, \
                patch("flow.auto_round.shop", return_value=board()) as shop:
            result = service.auto_round(session, {})
        self.assertEqual(result["screen"], "战斗")
        self.assertEqual([step["step"] for step in result["steps"]],
                         ["prepare", "armament", "lineup", "shop", "lineup-after-shop", "start-battle"])
        self.assertEqual(fill.call_args_list, [call(session), call(session)])
        shop.assert_called_once_with(session)
        session.start_battle.assert_called_once_with()

    def test_unrecognized_selection_page_stops_before_automatic_operations(self):
        session = self.session()
        session.enter_preparation.return_value = {"result": "success", "screen": "未知选择"}
        with patch("flow.auto_round.fill") as fill, self.assertLogs("cw", level="WARNING") as logs:
            result = service.auto_round(session, {})
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screen"], "未知选择")
        self.assertIn("当前界面", logs.output[0])
        fill.assert_not_called()
        session.start_battle.assert_not_called()

    def test_prepare_strategy_is_resolved_before_lineup(self):
        session = self.session()
        choices = [{"slot": f"option_{i}", "name": f"策略{i}"} for i in (1, 2, 3)]
        session.enter_preparation.return_value = {"result": "success", "screen": "投资策略", "options": choices}
        session.investment_strategy = Mock(return_value=board())
        with patch("flow.auto_round.armament", return_value=board()), patch("flow.auto_round.fill", return_value=board()) as fill, \
                patch("flow.auto_round.shop", return_value=board()):
            result = service.auto_round(session, {})
        self.assertEqual(result["screen"], "战斗")
        session.investment_strategy.assert_called_once_with("choose", 2, expected=choices[1])
        self.assertEqual(fill.call_count, 2)

    def test_tea_break_new_node_returns_before_starting_next_battle(self):
        from flow.auto_round import run
        session = self.session()
        old = {"result": "success", "screen": "幕后茶歇", "stage": "menu", "node": "2-6", "health": 80,
               "options": [{"slot": 1, "title": "狼"}]}
        next_scene = {**board(), "node": "2-7"}
        session.enter_preparation.return_value = old
        session.tea_break_action = Mock(return_value=next_scene)
        with patch("flow.auto_round.armament") as armament:
            result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["node"]), ("success", "2-7"))
        armament.assert_not_called()
        session.start_battle.assert_not_called()

    def test_armament_new_node_returns_before_lineup_and_battle(self):
        from flow.auto_round import run
        session = self.session()
        session.enter_preparation.return_value = {**board(), "node": "2-6"}
        next_scene = {**board(), "node": "2-7"}
        with patch("flow.auto_round.armament", return_value=next_scene) as armament, \
                patch("flow.auto_round.fill") as fill:
            result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["node"]), ("success", "2-7"))
        armament.assert_called_once_with(session, start_node="2-6", equipment=None)
        fill.assert_not_called()
        session.start_battle.assert_not_called()

    def test_new_node_on_armament_observation_is_returned_without_opening(self):
        from flow.auto_round import run
        session = self.session()
        session.enter_preparation.return_value = {**board(), "node": "2-6"}
        session.observe = Mock(return_value={"result": "success", "screen": "备战", "shop": "closed",
                                             "node": "2-7", "slots": {"bench_1": {"kind": "armament"}}})
        session.armament_action = Mock()
        with patch("flow.auto_round.fill") as fill:
            result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["node"]), ("success", "2-7"))
        session.armament_action.assert_not_called()
        fill.assert_not_called()
        session.start_battle.assert_not_called()

    def test_armament_same_node_entry_returns_for_checkpoint(self):
        from flow.auto_round import run
        session = self.session()
        session.enter_preparation.return_value = {**board(), "node": "2-6"}
        entry = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "2-6",
                 "opened": [{"slot": "bench_1", "name": "折叠小刀"}]}
        with patch("flow.auto_round.armament", return_value=entry), patch("flow.auto_round.fill") as fill:
            result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["screen"]), ("success", "幕后茶歇"))
        self.assertEqual(result["steps"][-1]["opened"], entry["opened"])
        fill.assert_not_called()
        session.start_battle.assert_not_called()

    def test_prepare_same_node_entry_is_opened_after_node_check(self):
        from flow.auto_round import run
        session = self.session()
        entry = {"result": "success", "screen": "选择主角", "stage": "entry", "node": "1-9"}
        session.enter_preparation.return_value = entry
        session.protagonist_action = Mock(return_value={"result": "uncertain", "message": "选择页待确认"})
        with patch("flow.auto_round.armament") as armament:
            result = run(session, start_node="1-9")
        self.assertEqual(result["result"], "uncertain")
        session.enter_preparation.assert_called_once_with(stop_at_entry=True)
        session.protagonist_action.assert_called_once_with("open")
        armament.assert_not_called()
        session.start_battle.assert_not_called()

    def test_prepare_new_node_entry_is_not_opened(self):
        from flow.auto_round import run
        session = self.session()
        entry = {"result": "success", "screen": "选择主角", "stage": "entry", "node": "2-7"}
        session.enter_preparation = Mock(side_effect=lambda stop_at_entry=False: entry if stop_at_entry else
                                         {"result": "success", "screen": "选择主角", "stage": "selection"})
        session.protagonist_action = Mock()
        with patch("flow.auto_round.armament") as armament:
            result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["stage"], result["node"]), ("success", "entry", "2-7"))
        session.protagonist_action.assert_not_called()
        armament.assert_not_called()

    def test_prepare_same_node_tea_opens_and_checks_next_node(self):
        from flow.auto_round import run
        session = self.session()
        entry = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "2-6"}
        session.enter_preparation.return_value = entry
        session.tea_break_action = Mock(return_value={"result": "success", "screen": "备战", "node": "2-7"})
        with patch("flow.auto_round.armament") as armament:
            result = run(session, start_node="2-6")
        self.assertEqual((result["result"], result["node"]), ("success", "2-7"))
        session.tea_break_action.assert_called_once_with("advance", None, stop_at_entry=True)
        armament.assert_not_called()

    def test_lineup_failure_and_missing_front_never_start_battle(self):
        for final in ({"result": "uncertain", "screen": "备战", "message": "识别失败"},
                      {**board(), "slots": {"front_1": None}}):
            session = self.session()
            with self.subTest(final=final), patch("flow.auto_round.armament", return_value=board()), patch("flow.auto_round.fill", return_value=final), \
                    patch("flow.auto_round.shop", return_value=board()):
                result = service.auto_round(session, {})
            self.assertEqual(result["result"], "uncertain")
            session.start_battle.assert_not_called()

    def test_stop_between_stages_prevents_further_actions(self):
        from flow.auto_round import run
        session = self.session()
        def stopped(**_kwargs):
            session.stopping = True
            return board()
        session.enter_preparation.side_effect = stopped
        with patch("flow.auto_round.fill") as fill:
            result = run(session)
        self.assertEqual(result["result"], "failed")
        fill.assert_not_called()
        session.start_battle.assert_not_called()
