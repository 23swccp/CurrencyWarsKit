import unittest
from unittest.mock import Mock, patch

from flow.auto_choice import resolve


class AutoChoiceTests(unittest.TestCase):
    def session(self):
        session = Mock()
        session.stopping = False
        return session

    def test_supply_uses_middle_option_and_passes_observed_option(self):
        session = self.session()
        options = [{"slot": "option_1", "character": "白露", "equipment": "装备A"},
                   {"slot": "option_2", "character": "那刻夏", "equipment": "装备B"},
                   {"slot": "option_3", "character": "其他", "equipment": "装备C"}]
        scene = {"result": "success", "screen": "补给", "options": options}
        session.supply_action.return_value = {"result": "success", "screen": "备战"}
        result = resolve(session, scene)
        self.assertEqual(result["screen"], "备战")
        session.supply_action.assert_called_once_with("choose", 3, expected=options[2])

    def test_encounter_chooses_lower_difficulty(self):
        session = self.session()
        options = [{"slot": "option_1", "difficulty": 3}, {"slot": "option_2", "difficulty": 1}]
        scene = {"result": "success", "screen": "遭遇", "options": options}
        session.encounter_action.return_value = {"result": "success", "screen": "备战"}
        resolve(session, scene)
        session.encounter_action.assert_called_once_with("choose", 2, expected=options[1])

    def test_strategy_selects_middle_after_recheck(self):
        session = self.session()
        options = [{"slot": f"option_{i}", "name": f"策略{i}"} for i in (1, 2, 3)]
        scene = {"result": "success", "screen": "投资策略", "options": options}
        session.investment_strategy.return_value = {"result": "success", "screen": "备战"}
        self.assertEqual(resolve(session, scene)["screen"], "备战")
        session.investment_strategy.assert_called_once_with("choose", 2, expected=options[1])

    def test_protagonist_character_and_aura_are_confirmed_in_order(self):
        session = self.session()
        aura = {"slot": "option_1", "name": "逐日", "text": "效果"}
        scene = {"result": "success", "screen": "选择主角", "stage": "selection",
                 "characters": {"front_1": {"name": "那刻夏"}}, "character": None,
                 "options": [aura], "confirm_enabled": False}
        selected = {**scene, "character": {"name": "那刻夏"}}
        ready = {**selected, "confirm_enabled": True}
        session.protagonist_action.side_effect = [selected, ready, {"result": "success", "screen": "备战"}]
        self.assertEqual(resolve(session, scene)["screen"], "备战")
        self.assertEqual([item.args[0] for item in session.protagonist_action.call_args_list],
                         ["character", "aura", "confirm"])
        self.assertEqual(session.protagonist_action.call_args_list[0].kwargs["expected"], "那刻夏")
        self.assertEqual(session.protagonist_action.call_args_list[1].kwargs["expected"], aura)

    def test_unconfirmed_aura_stops_without_repeating(self):
        session = self.session()
        scene = {"result": "success", "screen": "选择主角", "stage": "selection",
                 "character": {"name": "那刻夏"}, "confirm_enabled": False,
                 "options": [{"slot": "option_1", "name": "逐日"}]}
        session.protagonist_action.return_value = scene
        result = resolve(session, scene)
        self.assertEqual(result["result"], "uncertain")
        session.protagonist_action.assert_called_once()

    def test_supply_without_target_chooses_middle(self):
        session = self.session()
        options = [{"slot": f"option_{i}", "character": f"其他{i}"} for i in range(1, 6)]
        scene = {"result": "success", "screen": "补给", "options": options}
        session.supply_action.return_value = {"result": "success", "screen": "备战"}
        self.assertEqual(resolve(session, scene)["screen"], "备战")
        session.supply_action.assert_called_once_with("choose", 3, expected=options[2])

    def test_unread_difficulty_stops_without_input(self):
        session = self.session()
        scene = {"result": "success", "screen": "遭遇", "options": [{"slot": "option_1", "difficulty": None}]}
        self.assertEqual(resolve(session, scene)["result"], "uncertain")
        session.encounter_action.assert_not_called()

    def test_protagonist_falls_back_to_recognized_front_and_left_aura(self):
        session = self.session()
        aura = {"slot": "option_1", "name": "其他光环"}
        scene = {"result": "success", "screen": "选择主角", "stage": "selection",
                 "characters": {"front_1": {"name": "云璃"}}, "character": None,
                 "options": [aura], "confirm_enabled": False}
        selected = {**scene, "character": {"name": "云璃"}}
        ready = {**selected, "confirm_enabled": True}
        session.protagonist_action.side_effect = [selected, ready, {"result": "success", "screen": "备战"}]
        self.assertEqual(resolve(session, scene)["screen"], "备战")
        self.assertEqual(session.protagonist_action.call_args_list[0].kwargs["expected"], "云璃")
        self.assertEqual(session.protagonist_action.call_args_list[1].kwargs["expected"], aura)

    def test_stopping_prevents_selection(self):
        session = self.session()
        session.stopping = True
        scene = {"result": "success", "screen": "遭遇", "options": []}
        self.assertEqual(resolve(session, scene)["result"], "failed")
        session.encounter_action.assert_not_called()

    def test_tea_break_uses_health_then_commission_and_returns_next_entry(self):
        session = self.session()
        options = [{"slot": 1, "title": "狼的诱惑"},
                   {"slot": 2, "title": "享用茶歇", "health_recovery": 20}]
        menu = {"result": "success", "screen": "幕后茶歇", "stage": "menu", "health": 35, "options": options}
        target = {"result": "success", "screen": "选择主角", "stage": "entry", "node": "2-7"}
        session.tea_break_action.return_value = target
        self.assertEqual(resolve(session, menu, stop_at_entry=True), target)
        session.tea_break_action.assert_called_once_with("choose", 2, expected=options[1], stop_at_entry=True)
        session.protagonist_action.assert_not_called()

    def test_tea_break_unknown_health_stops(self):
        session = self.session()
        menu = {"result": "success", "screen": "幕后茶歇", "stage": "menu", "health": None, "options": []}
        self.assertEqual(resolve(session, menu)["result"], "uncertain")
        session.tea_break_action.assert_not_called()

    def test_tea_break_commission_uses_last_option(self):
        session = self.session()
        choice = {"slot": 2, "title": "委托"}
        scene = {"result": "success", "screen": "幕后茶歇", "stage": "commission",
                 "options": [{"slot": 1, "title": "其他"}, choice]}
        session.tea_break_action.return_value = {"result": "success", "screen": "备战"}
        self.assertEqual(resolve(session, scene)["screen"], "备战")
        session.tea_break_action.assert_called_once_with("commission", 2, expected=choice, stop_at_entry=False)

    def test_tea_break_fixed_stage_reuses_advance(self):
        session = self.session()
        scene = {"result": "success", "screen": "幕后茶歇", "stage": "reward"}
        session.tea_break_action.return_value = {"result": "success", "screen": "备战"}
        self.assertEqual(resolve(session, scene)["screen"], "备战")
        session.tea_break_action.assert_called_once_with("advance", None, stop_at_entry=False)

    def test_double_dragons_chooses_combo_and_resumes_preparation(self):
        session = self.session()
        scene = {"result": "success", "screen": "双龙吟", "options": [{"trait": "治疗"}, {"trait": "连击"}]}
        session.enter_preparation.return_value = {"result": "success", "screen": "备战"}
        with patch("flow.auto_choice.double_dragons", return_value={"result": "success"}) as choose:
            self.assertEqual(resolve(session, scene)["screen"], "备战")
        choose.assert_called_once_with(session, "连击")
        session.enter_preparation.assert_called_once_with(stop_at_entry=False)

    def test_double_dragons_preserves_next_entry_when_requested(self):
        session = self.session()
        scene = {"result": "success", "screen": "双龙吟", "options": [{"trait": "连击"}]}
        entry = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "2-6"}
        session.enter_preparation.return_value = entry
        with patch("flow.auto_choice.double_dragons", return_value={"result": "success"}):
            self.assertEqual(resolve(session, scene, stop_at_entry=True), entry)
        session.enter_preparation.assert_called_once_with(stop_at_entry=True)
        session.tea_break_action.assert_not_called()

    def test_double_dragons_without_combo_or_failed_selection_stops(self):
        session = self.session()
        scene = {"result": "success", "screen": "双龙吟", "options": [{"trait": "治疗"}]}
        with patch("flow.auto_choice.double_dragons") as choose:
            self.assertEqual(resolve(session, scene)["result"], "uncertain")
        choose.assert_not_called()
        scene["options"].append({"trait": "连击"})
        with patch("flow.auto_choice.double_dragons", return_value={"result": "uncertain", "message": "未确认"}):
            self.assertEqual(resolve(session, scene)["result"], "uncertain")
        session.enter_preparation.assert_not_called()

    def test_stop_after_double_dragons_does_not_resume_preparation(self):
        session = self.session()
        scene = {"result": "success", "screen": "双龙吟", "options": [{"trait": "连击"}]}
        def choose(*_args):
            session.stopping = True
            return {"result": "success", "screen": "备战"}
        with patch("flow.auto_choice.double_dragons", side_effect=choose):
            self.assertEqual(resolve(session, scene)["result"], "failed")
        session.enter_preparation.assert_not_called()
