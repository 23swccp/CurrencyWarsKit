import unittest
from unittest.mock import Mock, call, patch

from flow.native_reroll import affix_decision, environment_patterns
import service


def options(**values):
    return {"node": "2-3", "minimum": 60, "attempts": 2, "affix": "", "environment": "", **values}


def board(node="1-1", health=100):
    return {"result": "success", "screen": "备战", "shop": "closed", "node": node, "health": health}


def navigator():
    nav = Mock()
    nav.observe.return_value = (["开始货币战争"], [])
    nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                           {"screen": "投资环境"},
                           {"result": "uncertain", "input_sent": True, "message": "待确认"}]
    nav.read_affixes.return_value = {"result": "success", "screen": "首领信息", "affixes": ["后台熄火"], "affix_complete": False}
    nav.dismiss_adventure_intro.return_value = None
    return nav


class NativeRerollTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("flow.navigation.sleep"))

    def session(self):
        session = service.Session(1, "framepool")
        session.observe = Mock(return_value=board())
        session.capture = Mock(return_value={"screenshot": "frame.png"})
        return session

    def test_equipment_targets_are_passed_to_advance(self):
        session = self.session()
        with patch("flow.native_reroll.Navigator", return_value=navigator()), \
                patch("flow.native_reroll.advance", return_value=board("2-3")) as advance:
            service.native_reroll(session, options(node="2-3", equipment=["absolute_heat"]))
        self.assertEqual(advance.call_args.kwargs["equipment"], ["absolute_heat"])

    def test_synthesis_switch_is_off_during_reroll_and_restored_after(self):
        session = self.session()
        seen = []
        session.observe.side_effect = lambda: seen.append(session.synthesize_equipment) or board()
        with patch("flow.native_reroll.Navigator") as navigator:
            navigator.return_value.dismiss_adventure_intro.return_value = None
            navigator.return_value.observe.return_value = (["开始货币战争"], [])
            navigator.return_value.run.side_effect = [{"result": "success", "screen": "首领信息"},
                                                      {"screen": "投资环境"},
                                                      {"result": "uncertain", "input_sent": True}]
            service.native_reroll(session, options(node="1-1"))
        self.assertEqual(seen[:1], [False])
        self.assertTrue(session.synthesize_equipment)

    def test_adventure_intro_is_closed_before_checking_target(self):
        session, nav = self.session(), navigator()
        session.observe.side_effect = [board(), board("1-1")]
        nav.dismiss_adventure_intro.return_value = {"result": "success"}
        with patch("flow.native_reroll.Navigator", return_value=nav):
            result = service.native_reroll(session, options(node="1-1"))
        self.assertEqual(result["result"], "success")
        nav.dismiss_adventure_intro.assert_called_once()

    def test_stop_during_intro_prevents_further_observation(self):
        session, nav = self.session(), navigator()

        def stop():
            session.stopping = True
            return {"result": "success"}

        nav.dismiss_adventure_intro.side_effect = stop
        with patch("flow.native_reroll.Navigator", return_value=nav), self.assertLogs("cw", level="WARNING"):
            result = service.native_reroll(session, options())
        self.assertEqual(result["result"], "failed")
        session.observe.assert_called_once()

    def test_entry_animation_is_bounded_before_restart(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = {"result": "uncertain", "screen": "备战", "gold": None}
        with patch("flow.native_reroll.Navigator", return_value=nav), patch("flow.native_reroll.withdraw") as quit_game, self.assertLogs("cw", level="WARNING") as logs:
            result = service.native_reroll(session, options())
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(session.observe.call_count, 3)
        self.assertIn("投资环境选择后", str(logs.output))
        quit_game.assert_not_called()

    def test_adventure_intro_failure_stops_with_details(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = {"result": "uncertain", "screen": "备战"}
        nav.dismiss_adventure_intro.return_value = {"result": "uncertain", "message": "奇遇介绍关闭待确认：节点失败"}
        with patch("flow.native_reroll.Navigator", return_value=nav), self.assertLogs("cw", level="WARNING") as logs:
            result = service.native_reroll(session, options(node="1-1"))
        self.assertIn("节点失败", result["message"])
        self.assertIn("节点失败", logs.output[0])

    def test_failed_random_environment_pipeline_preserves_failure_details(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"screen": "投资环境"},
                               {"result": "uncertain", "input_sent": True, "message": "随机环境确认结果待核对",
                                "pipeline": {"succeeded": False, "nodes": [["ConfirmRandomEnvironment", False]]}}]
        with patch("flow.native_reroll.Navigator", return_value=nav), self.assertLogs("cw", level="WARNING") as logs:
            result = service.native_reroll(session, options())
        self.assertEqual(result["pipeline"]["nodes"][0][0], "ConfirmRandomEnvironment")
        self.assertIn("随机环境", logs.output[0])
        session.observe.assert_not_called()

    def test_target_node_checks_user_purchase_condition(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = board("1-3")
        def buy(_session, plan):
            plan["bought"] = 2
            plan["refreshed"] = 1
            return board("1-3")
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.shop", side_effect=buy):
            result = service.native_reroll(session, options(node="1-3", character="白露", quantity=2, refresh_limit=3))
        self.assertEqual(result["result"], "success")
        self.assertEqual((result["shop_plan"]["bought"], result["shop_plan"]["refreshed"]), (2, 1))

    def test_unmet_purchase_condition_restarts_with_fresh_counts(self):
        session = self.session()
        session.observe.return_value = board("1-3")
        plans = []
        def buy(_session, plan):
            plans.append((plan["bought"], plan["refreshed"]))
            plan["bought"] = len(plans) - 1
            plan["refreshed"] = 1
            return board("1-3")
        with patch("flow.native_reroll.Navigator", side_effect=[navigator(), navigator()]), \
                patch("flow.native_reroll.shop", side_effect=buy), \
                patch("flow.native_reroll.withdraw", return_value={"result": "success"}) as withdraw:
            result = service.native_reroll(session, options(node="1-3", character="白露", quantity=1, refresh_limit=1))
        self.assertEqual((result["result"], result["attempt"]), ("success", 2))
        self.assertEqual(plans, [(0, 0), (0, 0)])
        withdraw.assert_called_once()

    def test_target_frees_full_bench_before_finishing_purchase(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = board("1-3")
        def purchase(_session, plan):
            if not plan["bought"] and not plan["refreshed"]:
                plan["refreshed"] = 1
                return {**board("1-3"), "message": "备战席已满", "shop_status": "full"}
            plan["bought"] = 1
            return board("1-3")
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.shop", side_effect=purchase), \
                patch("flow.native_reroll.fill", return_value={**board("1-3"), "moves": [{"from": "bench_1"}]}) as fill:
            result = service.native_reroll(session, options(node="1-3", character="白露", quantity=1, refresh_limit=1))
        self.assertEqual(result["result"], "success")
        fill.assert_called_once_with(session)

    def test_satisfied_purchase_preserves_target_hero_entry(self):
        session, nav = self.session(), navigator()
        entry = {"result": "success", "screen": "选择主角", "stage": "entry", "node": "1-3", "health": 80}
        def advance(_session, start_node, plan, equipment=None):
            plan["bought"] = 1
            return entry
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.advance", side_effect=advance), \
                patch("flow.native_reroll.shop") as shop:
            result = service.native_reroll(session, options(node="1-3", character="白露", quantity=1, refresh_limit=0))
        self.assertEqual((result["result"], result["screen"]), ("success", "选择主角"))
        shop.assert_not_called()

    def test_affix_matching_does_not_claim_unobserved_absence(self):
        self.assertEqual(affix_decision("后台", ["后台熄火"], complete=False)[0], "advance")
        self.assertEqual(affix_decision("!后台", ["后台熄火"], complete=False)[0], "restart")
        self.assertEqual(affix_decision("!后台", ["追忆时耗"], complete=False)[0], "uncertain")
        self.assertEqual(affix_decision("后台", ["追忆时耗"], complete=False)[0], "uncertain")

    def test_environment_patterns_preserve_regular_expressions(self):
        self.assertEqual(environment_patterns("^蓝海$"), ["^蓝海$"])

    def test_required_environment_has_priority_over_optional(self):
        targets = environment_patterns("?蓝海 经济过热")
        self.assertLess(targets.index("经济过热"), targets.index("蓝海"))

    def test_progresses_until_target_using_native_actions(self):
        session = self.session()
        nav = navigator()
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.advance", side_effect=[board("1-2"), board("2-3", 70)]) as advance:
            result = service.native_reroll(session, options(affix="后台"))
        self.assertEqual((result["result"], result["attempt"], result["node"]), ("success", 1, "2-3"))
        self.assertEqual(advance.call_args_list, [call(session, start_node="1-1", plan=None, equipment=None), call(session, start_node="1-2", plan=None, equipment=None)])
        self.assertEqual(nav.run.call_args_list[-1].kwargs, {"option": 1})

    def test_low_health_withdraws_then_restarts(self):
        session = self.session()
        session.observe.side_effect = [board("2-3", 40), board("2-3", 80)]
        nav1, nav2 = navigator(), navigator()
        with patch("flow.native_reroll.Navigator", side_effect=[nav1, nav2]), \
                patch("flow.native_reroll.withdraw", return_value={"result": "success"}) as withdraw:
            result = service.native_reroll(session, options())
        self.assertEqual((result["result"], result["attempt"]), ("success", 2))
        withdraw.assert_called_once_with(session, close_shop=True)

    def test_supply_is_resolved_before_checking_next_board(self):
        session, nav = self.session(), navigator()
        options_list = [{"slot": f"option_{i}", "character": "那刻夏", "equipment": "装备"}
                        for i in range(1, 6)]
        supply = {"result": "success", "screen": "补给", "options": options_list}
        session.supply_action = Mock(return_value=board("2-3", 80))
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.advance", return_value=supply):
            result = service.native_reroll(session, options())
        self.assertEqual((result["result"], result["node"]), ("success", "2-3"))
        session.supply_action.assert_called_once_with("choose", 3, expected=options_list[2])

    def test_target_hero_entry_is_kept_before_selection(self):
        session, nav = self.session(), navigator()
        target = {"result": "success", "screen": "选择主角", "stage": "entry", "node": "1-9", "health": 80}
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.advance", return_value=target):
            result = service.native_reroll(session, options(node="1-9"))
        self.assertEqual((result["result"], result["screen"], result["stage"]), ("success", "选择主角", "entry"))

    def test_same_node_entry_from_armament_is_checked_before_next_advance(self):
        session, nav = self.session(), navigator()
        entry = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "1-1", "health": 80}
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.advance", side_effect=[entry, board("2-3", 80)]) as advance:
            result = service.native_reroll(session, options())
        self.assertEqual((result["result"], result["node"]), ("success", "2-3"))
        self.assertEqual(advance.call_args_list, [call(session, start_node="1-1", plan=None, equipment=None), call(session, start_node="1-1", plan=None, equipment=None)])

    def test_low_health_at_tea_entry_withdraws_before_retry(self):
        session = self.session()
        first, second = navigator(), navigator()
        session.observe.side_effect = [board("1-1"), board("2-6", 80)]
        tea = {"result": "success", "screen": "幕后茶歇", "stage": "entry", "node": "2-6", "health": 40}
        with patch("flow.native_reroll.Navigator", side_effect=[first, second]), \
                patch("flow.native_reroll.advance", return_value=tea), \
                patch("flow.native_reroll.withdraw", return_value={"result": "success"}) as withdraw:
            result = service.native_reroll(session, options(node="2-6", minimum=60))
        self.assertEqual((result["result"], result["attempt"]), ("success", 2))
        withdraw.assert_called_once_with(session, close_shop=True)

    def test_complete_missing_requirement_reaches_attempt_limit(self):
        session, nav = self.session(), navigator()
        nav.read_affixes.return_value.update(
            affixes=["侵蚀·随从强化", "软弱无力", "笑面可惩", "能量逃逸"], affix_complete=True)
        with patch("flow.native_reroll.Navigator", return_value=nav), self.assertLogs("cw", level="WARNING") as logs:
            result = service.native_reroll(session, options(affix="后台", attempts=1))
        self.assertEqual(result["result"], "failed")
        self.assertEqual(nav.run.call_count, 1)
        self.assertIn("达到尝试上限：未命中要求的词条：后台", logs.output[0])

    def test_unread_exclusion_stops_at_boss_without_selecting(self):
        session, nav = self.session(), navigator()
        nav.read_affixes.return_value["affixes"] = ["追忆时耗"]
        with patch("flow.native_reroll.Navigator", return_value=nav), self.assertLogs("cw", level="WARNING") as logs:
            result = service.native_reroll(session, options(affix="!后台"))
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(nav.run.call_count, 1)
        self.assertIn("缺席待确认", logs.output[0])

    def test_failed_environment_choice_never_advances(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"}, {"screen": "投资环境"},
                               {"result": "failed", "message": "选择失败"}]
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.advance") as advance:
            result = service.native_reroll(session, options())
        self.assertEqual(result["result"], "failed")
        session.observe.assert_not_called()
        advance.assert_not_called()

    def test_unmatched_environment_withdraws_and_retries(self):
        session = self.session()
        session.observe.side_effect = [{"result": "uncertain", "screen": "备战", "gold": None},
                                       board(), board("2-3", 80)]
        first, second = navigator(), navigator()
        first.run.side_effect = [{"result": "success", "screen": "首领信息"},
                                 {"screen": "投资环境"},
                                 {"result": "failed", "reason": "no_match", "message": "环境未命中"},
                                 {"result": "uncertain", "input_sent": True}]
        with patch("flow.native_reroll.Navigator", side_effect=[first, second]), \
                patch("flow.native_reroll.withdraw", return_value={"result": "success"}) as withdraw:
            result = service.native_reroll(session, options(environment="蓝海"))
        self.assertEqual((result["result"], result["attempt"]), ("success", 2))
        self.assertEqual(first.run.call_args_list[-1], call(option=1))
        withdraw.assert_called_once_with(session, close_shop=True)

    def test_unmatched_environment_at_limit_does_not_select(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"screen": "投资环境"},
                               {"result": "failed", "reason": "no_match", "message": "环境未命中"}]
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.withdraw") as withdraw, self.assertLogs("cw", level="WARNING"):
            result = service.native_reroll(session, options(environment="蓝海", attempts=1))
        self.assertEqual((result["result"], result["attempt"]), ("failed", 1))
        self.assertEqual(nav.run.call_count, 3)
        session.observe.assert_not_called()
        withdraw.assert_not_called()

    def test_unmatched_optional_environment_continues_without_restart(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = board("2-3", 80)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"screen": "投资环境"},
                               {"result": "failed", "reason": "no_match", "message": "环境未命中"},
                               {"result": "uncertain", "input_sent": True}]
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.withdraw") as withdraw:
            result = service.native_reroll(session, options(environment="?蓝海", attempts=1))
        self.assertEqual((result["result"], result["attempt"]), ("success", 1))
        self.assertEqual(nav.run.call_args_list[-1], call(option=1))
        withdraw.assert_not_called()

    def test_optional_environment_without_match_selects_default(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = board("2-3", 80)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"screen": "投资环境"},
                               {"result": "failed", "reason": "no_match", "message": "环境未命中"},
                               {"result": "uncertain", "input_sent": True}]
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.withdraw") as withdraw:
            result = service.native_reroll(session, options(environment="?不存在的环境", attempts=1))
        self.assertEqual(result["result"], "success")
        self.assertEqual(nav.run.call_args_list[-1], call(option=1))
        withdraw.assert_not_called()

    def test_unknown_required_environment_is_passed_to_page_matching(self):
        session, nav = self.session(), navigator()
        session.observe.return_value = board("2-3", 80)
        with patch("flow.native_reroll.Navigator", return_value=nav):
            result = service.native_reroll(session, options(environment="不存在的必选 ?蓝海"))
        self.assertEqual(result["result"], "success")
        self.assertEqual(nav.run.call_args_list[-1], call(patterns=["不存在的必选", "蓝海"]))

    def test_unconfirmed_optional_fallback_does_not_continue(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"screen": "投资环境"},
                               {"result": "failed", "reason": "no_match", "message": "环境未命中"},
                               {"result": "uncertain", "input_sent": False}]
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.withdraw") as withdraw, self.assertLogs("cw", level="WARNING"):
            result = service.native_reroll(session, options(environment="?蓝海"))
        self.assertEqual(result["result"], "uncertain")
        session.observe.assert_not_called()
        withdraw.assert_not_called()

    def test_successful_navigation_on_wrong_page_is_not_reroll_success(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "投资环境"}]
        with patch("flow.native_reroll.Navigator", return_value=nav), self.assertLogs("cw", level="WARNING"):
            result = service.native_reroll(session, options())
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screen"], "投资环境")

    def test_unmatched_environment_failed_selection_never_withdraws(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"screen": "投资环境"},
                               {"result": "failed", "reason": "no_match", "message": "环境未命中"},
                               {"result": "failed", "message": "无法选择环境"}]
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.withdraw") as withdraw, self.assertLogs("cw", level="WARNING"):
            result = service.native_reroll(session, options(environment="蓝海"))
        self.assertEqual(result["result"], "failed")
        session.observe.assert_not_called()
        withdraw.assert_not_called()

    def test_environment_navigation_failure_keeps_failure_result(self):
        session, nav = self.session(), navigator()
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"result": "failed", "message": "环境页识别出错"}]
        with patch("flow.native_reroll.Navigator", return_value=nav):
            result = service.native_reroll(session, options())
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["message"], "环境页识别出错")

    def test_last_attempt_keeps_boss_page_when_excluded_affix_found(self):
        session, nav = self.session(), navigator()
        with patch("flow.native_reroll.Navigator", return_value=nav), \
                patch("flow.native_reroll.withdraw") as withdraw:
            result = service.native_reroll(session, options(affix="!后台", attempts=1))
        self.assertEqual((result["result"], result["attempt"]), ("failed", 1))
        self.assertIn("达到尝试上限", result["message"])
        self.assertEqual(nav.run.call_count, 1)
        withdraw.assert_not_called()

    def test_incomplete_game_does_not_start_new_one(self):
        session, nav = self.session(), navigator()
        nav.observe.return_value = (["继续对局"], [])
        with patch("flow.native_reroll.Navigator", return_value=nav):
            result = service.native_reroll(session, options())
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("首页", result["message"])
        nav.run.assert_not_called()
