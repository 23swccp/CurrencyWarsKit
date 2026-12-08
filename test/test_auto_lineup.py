import unittest
from unittest.mock import Mock, patch

from flow.auto_lineup import fill, next_move
import service


def board(current=0, limit=2):
    return {"result": "success", "screen": "备战", "shop": "closed",
            "deployment": {"current": current, "limit": limit},
            "slots": {"front_1": None, "front_2": None, "back_1": None, "back_2": None,
                      "bench_1": {"name": "白露", "positions": ["back"]},
                      "bench_2": {"name": "那刻夏", "positions": ["front"]},
                      "bench_3": {"kind": "armament"}, "bench_4": {"unknown": True}}}


class AutoLineupTests(unittest.TestCase):
    def test_bench_order_and_valid_positions(self):
        scene = board()
        self.assertEqual(next_move(scene), {"result": "move", "source": "bench_1", "target": "back_1", "name": "白露"})
        scene["slots"]["front_1"] = {"name": "其他"}
        scene["slots"]["front_2"] = {"name": "其他"}
        self.assertEqual(next_move(scene)["target"], "back_1")
        self.assertEqual(next_move(scene)["name"], "白露")

    def test_skips_character_already_deployed(self):
        scene = board(1, 3)
        scene["slots"]["back_1"] = {"name": "白露"}
        self.assertEqual(next_move(scene)["source"], "bench_2")

    def test_fills_until_full_and_checks_each_move(self):
        first = board()
        second = board(1)
        second["slots"].update(bench_1=None, back_1={"name": "白露"})
        third = board(2)
        third["slots"].update(bench_2=None, bench_1=None, front_1={"name": "那刻夏"}, back_1={"name": "白露"})
        session = service.Session(1, "framepool")
        session.observe = Mock(side_effect=[first, second, third])
        session.move_character = Mock(return_value={"result": "uncertain", "action": "move"})
        result = service.auto_lineup(session, {})
        self.assertEqual(result["result"], "success")
        self.assertEqual(session.move_character.call_count, 2)
        self.assertEqual([(item["from"], item["to"]) for item in result["moves"]],
                         [("bench_1", "back_1"), ("bench_2", "front_1")])

    def test_move_opens_double_dragons_then_confirms_movement(self):
        session = service.Session(1, "framepool")
        initial = board(1, 2)
        initial["slots"].update(bench_1=None, front_1={"name": "白露"})
        after = board(2, 2)
        after["slots"].update(bench_1=None, bench_2=None, front_1={"name": "白露"}, front_2={"name": "那刻夏"})
        popup = {"result": "success", "screen": "双龙吟", "options": [{"trait": "连击"}]}
        session.observe = Mock(side_effect=[initial, popup])
        session.move_character = Mock(return_value={"result": "uncertain", "action": "move"})
        session.enter_preparation = Mock(return_value=after)
        with patch("flow.auto_choice.double_dragons", return_value={"result": "success"}) as choose:
            result = fill(session)
        self.assertEqual(result["result"], "success")
        self.assertEqual(result["moves"][0]["to"], "front_2")
        choose.assert_called_once_with(session, "连击")

    def test_double_dragons_failure_preserves_reason_and_stops(self):
        session = service.Session(1, "framepool")
        initial = board(1, 2)
        initial["slots"].update(bench_1=None, front_1={"name": "白露"})
        popup = {"result": "success", "screen": "双龙吟", "options": [{"trait": "治疗"}]}
        session.observe = Mock(side_effect=[initial, popup])
        session.move_character = Mock(return_value={"result": "uncertain", "action": "move"})
        with self.assertLogs("cw", level="WARNING") as logs:
            result = service.auto_lineup(session, {})
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("未出现连击", result["message"])
        self.assertIn("未出现连击", logs.output[0])
        self.assertEqual(result["moves"], [])
        session.move_character.assert_called_once()

    def test_move_remains_unconfirmed_after_double_dragons(self):
        session = service.Session(1, "framepool")
        initial = board(1, 2)
        initial["slots"].update(bench_1=None, front_1={"name": "白露"})
        popup = {"result": "success", "screen": "双龙吟", "options": [{"trait": "连击"}]}
        session.observe = Mock(side_effect=[initial, popup])
        session.move_character = Mock(return_value={"result": "uncertain", "action": "move"})
        session.enter_preparation = Mock(return_value=initial)
        with patch("flow.auto_choice.double_dragons", return_value={"result": "success"}), \
                self.assertLogs("cw", level="WARNING") as logs:
            result = service.auto_lineup(session, {})
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("自动上阵结果待确认", logs.output[0])
        session.move_character.assert_called_once()

    def test_unconfirmed_movement_stops_without_repeating(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(side_effect=[board(), board()])
        session.move_character = Mock(return_value={"result": "uncertain", "action": "move"})
        with self.assertLogs("cw", level="WARNING") as logs:
            result = service.auto_lineup(session, {})
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("bench_1", result["message"])
        self.assertEqual(session.move_character.call_count, 1)
        self.assertIn("auto-lineup", logs.output[0])
        self.assertIn("待确认", logs.output[0])

    def test_move_waits_for_observed_transition(self):
        initial = board(0, 1)
        transition = board(0, 1)
        transition["slots"]["bench_1"] = None
        settled = board(1, 1)
        settled["slots"].update(bench_1=None, back_1={"name": "白露"})
        session = Mock(stopping=False)
        session.observe.side_effect = [initial, transition, settled]
        session.move_character.return_value = {"action": "move"}
        with patch("flow.auto_lineup.sleep"):
            result = fill(session)
        self.assertEqual(result["result"], "success")
        self.assertEqual(len(result["moves"]), 1)
        session.move_character.assert_called_once()

    def test_move_waits_for_unknown_destination_during_animation(self):
        initial = board(0, 1)
        transition = board(1, 1)
        transition["slots"].update(bench_1=None, back_1={"unknown": True})
        settled = board(1, 1)
        settled["slots"].update(bench_1=None, back_1={"name": "白露"})
        session = Mock(stopping=False)
        session.observe.side_effect = [initial, transition, settled]
        session.move_character.return_value = {"action": "move"}
        with patch("flow.auto_lineup.sleep"):
            result = fill(session)
        self.assertEqual(result["result"], "success")
        session.move_character.assert_called_once()
        session.controller.post_click.assert_called_once()

    def test_final_unknown_frame_after_deadline_clears_hover_once(self):
        initial = board(0, 1)
        transit = board(0, 1)
        transit["slots"]["bench_1"] = None
        hovered = board(1, 1)
        hovered["slots"].update(bench_1=None, back_1={"unknown": True})
        settled = board(1, 1)
        settled["slots"].update(bench_1=None, back_1={"name": "白露"})
        session = Mock(stopping=False)
        session.observe.side_effect = [initial, transit, hovered, settled]
        session.move_character.return_value = {"action": "move"}
        with patch("flow.auto_lineup.sleep"), patch("flow.auto_lineup.monotonic", side_effect=[0, 1, 6]):
            result = fill(session)
        self.assertEqual(result["result"], "success")
        session.controller.post_click.assert_called_once_with(1450, 800)

    def test_unknown_population_or_wrong_page_does_not_move(self):
        for scene in ({**board(), "deployment": {"current": None, "limit": 2}},
                      {**board(), "screen": "投资环境"}):
            session = Mock()
            session.stopping = False
            session.observe.return_value = scene
            result = fill(session)
            self.assertEqual(result["result"], "uncertain")
            session.move_character.assert_not_called()

    def test_full_board_and_unknown_bench_do_not_move(self):
        self.assertEqual(next_move(board(2, 2))["result"], "success")
        scene = board()
        scene["slots"]["bench_1"] = {"unknown": True}
        scene["slots"]["bench_2"] = None
        self.assertEqual(next_move(scene)["result"], "uncertain")

    def test_move_rejected_before_input_preserves_failure(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.move_character = Mock(return_value={"result": "failed", "message": "后台布局不符"})
        result = service.auto_lineup(session, {})
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["message"], "后台布局不符")

    def test_unknown_valid_destination_is_not_reported_as_no_space(self):
        scene = board()
        scene["slots"].update(front_1={"unknown": True}, front_2={"unknown": True},
                              back_1={"unknown": True}, back_2={"unknown": True})
        result = next_move(scene)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("槽位待确认", result["message"])

    def test_stop_prevents_next_move(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.stopping = True
        session.move_character = Mock()
        self.assertEqual(fill(session)["result"], "failed")
        session.move_character.assert_not_called()
