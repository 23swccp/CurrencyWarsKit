import unittest
from unittest.mock import ANY, Mock, patch

from flow.opening_run import run
import service


def plan(next_kind="affix"):
    return {"nodes": {"start": {"kind": "start", "next": "judge"},
                      "judge": {"kind": next_kind, "branches": [{"mode": "present", "target": "后台熄火", "next": "keep"}], "otherwise": "restart"},
                      "keep": {"kind": "keep"}, "restart": {"kind": "restart"}}}


def navigator(branch):
    nav = Mock()
    nav.dismiss_adventure_intro.return_value = None
    nav.opening_start_page.return_value = {"result": "success", "screen": "货币战争首页", "screenshot": "home.png"}
    nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                           {"result": "success", "screen": "投资环境"},
                           {"result": "uncertain", "input_sent": True}]
    nav.read_affixes.return_value = {"result": "success", "branch": branch}
    return nav


def stage_plan(kind="advance_1_3"):
    data = plan()
    data["nodes"]["judge"] = {"kind": kind, "next": "keep"}
    return data


def board(node):
    return {"screen": "备战", "shop": "closed", "node": node, "result": "success"}


class OpeningRunTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("flow.navigation.sleep"))

    def test_shop_uses_default_environment_and_fresh_counts(self):
        from test.test_auto_shop import board as bench, market
        state = {**board("1-1"), **bench()}
        for name, expected in (("白露", 0), (None, "otherwise")):
            data = plan("shop")
            data["nodes"]["judge"]["branches"][0].update(target="白露", quantity=1, refresh_limit=0)
            data["nodes"]["judge"]["otherwise"] = "keep"
            session, nav = Mock(stopping=False), navigator(0)
            session.observe.return_value = state
            session.shop.side_effect = [market(name), state]
            session.buy_character.return_value = {"result": "success", "evidence": {}}
            with patch("flow.opening_run.Navigator", return_value=nav):
                result = run(session, data)
            self.assertEqual(result["decision"], "keep")
            self.assertEqual(result["path"][1]["exit"], expected)
            self.assertEqual(result["path"][1]["bought"], int(name is not None))
            nav.run.assert_called_with(option=1)
            session.refresh_shop.assert_not_called()

    def test_shop_policies_on_insufficient_gold_and_refresh_limit(self):
        from test.test_auto_shop import board as bench, market
        state = {**board("1-1"), **bench()}
        for policy in ("required", "best_effort"):
            for shelf in ({**market("白露"), "gold": 0}, market()):
                data = plan("shop")
                node = data["nodes"]["judge"]
                node["otherwise"] = None
                node["branches"][0].update(target="白露", quantity=10, refresh_limit=0, policy=policy)
                session, nav = Mock(stopping=False), navigator(0)
                session.observe.return_value = state
                session.shop.side_effect = [shelf, state]
                with patch("flow.opening_run.Navigator", return_value=nav), patch(
                        "flow.opening_run.withdraw", return_value=dict(result="failed", message="测试结束")) as withdraw:
                    result = run(session, data)
                session.buy_character.assert_not_called()
                session.refresh_shop.assert_not_called()
                if policy == "required":
                    withdraw.assert_called_once()
                else:
                    withdraw.assert_not_called()
                    self.assertEqual(result["decision"], "keep")
                    self.assertEqual(result["path"][1]["bought"], 0)

    def test_required_restarts_until_sufficient_then_keeps(self):
        from test.test_auto_shop import board as bench, market
        state = {**board("1-1"), **bench()}
        data = plan("shop")
        data["nodes"]["judge"]["otherwise"] = None
        data["nodes"]["judge"]["branches"][0].update(target="白露", quantity=1, refresh_limit=0, policy="required")
        session = Mock(stopping=False)
        session.observe.return_value = state
        session.shop.side_effect = [market(), state, market("白露"), state]
        session.buy_character.return_value = {"result": "success", "evidence": {}}
        with patch("flow.opening_run.Navigator", side_effect=[navigator(0), navigator(0)]), patch(
                "flow.opening_run.withdraw", return_value={"result": "success"}) as withdraw:
            result = run(session, data)
        withdraw.assert_called_once()
        self.assertEqual((result["attempt"], result["decision"]), (2, "keep"))

    def test_two_shops_start_independently_and_preserve_failure_path(self):
        session, nav = Mock(stopping=False), navigator(0)
        session.observe.return_value = board("1-1")
        data = plan("shop")
        data["nodes"]["judge"]["branches"][0].update(target="白露", quantity=1, refresh_limit=1, next="second")
        data["nodes"]["second"] = {"kind": "shop", "branches": [
            dict(mode="present", target="白露", quantity=1, refresh_limit=1, next="keep")], "otherwise": "restart"}
        starts = []

        def buy_once(session, state):
            starts.append((state["bought"], state["refreshed"]))
            if len(starts) == 1:
                state.update(bought=1, refreshed=1)
                return board("1-1")
            return {"result": "uncertain", "message": "购买待确认"}

        with patch("flow.opening_run.Navigator", return_value=nav), patch("flow.opening_run.shop", buy_once), \
                patch("flow.opening_run.withdraw") as withdraw:
            result = run(session, data)
        self.assertEqual(starts, [(0, 0), (0, 0)])
        self.assertEqual((result["result"], result["attempt"]), ("uncertain", 1))
        self.assertEqual(result["path"][-1]["node"], "second")
        self.assertEqual(result["shop_plan"]["bought"], 0)
        withdraw.assert_not_called()

    def test_shop_degradation_preserves_scene_instead_of_restarting(self):
        session, nav = service.Session(1, "framepool"), navigator(0)
        session.observe = Mock(return_value=board("1-1"))
        data = plan("shop")
        data["nodes"]["judge"]["otherwise"] = None
        data["nodes"]["judge"]["branches"][0].update(target="白露", quantity=2, refresh_limit=3, policy="best_effort")

        def degraded(session, state):
            self.assertEqual((state["quantity"], state["refresh_limit"]), (2, 3))
            state["degraded"] = [{"message": "刷新结果未确认"}]
            return board("1-1")

        with patch("flow.opening_run.Navigator", return_value=nav), patch("flow.opening_run.shop", degraded), \
                patch("flow.opening_run.withdraw") as withdraw, self.assertLogs("cw", level="WARNING") as logs:
            result = service.opening_run(session, {"plan": data})
        self.assertEqual(result["result"], "uncertain")
        self.assertTrue(any("刷商店待核对" in line for line in logs.output))
        self.assertIn("刷新结果未确认", result["message"])
        withdraw.assert_not_called()

    def test_advance_to_three_and_judge_equipment_on_arrival(self):
        session = Mock(stopping=False, synthesize_equipment=True)
        session.observe.return_value = board("1-1")
        data = stage_plan()
        data["nodes"]["judge"]["next"] = "items"
        data["nodes"]["items"] = {"kind": "equipment_owned", "branches": [
            {"mode": "present", "target": "lucky_star", "next": "keep"}], "otherwise": "restart"}
        starts = []

        def advance(s, start_node):
            self.assertFalse(s.synthesize_equipment)
            starts.append(start_node)
            return board("1-2") if len(starts) == 1 else {**board("1-3"), "inventory": {"a": {"id": "lucky_star"}}}

        with patch("flow.opening_run.Navigator", return_value=navigator(0)), patch("flow.opening_run.advance", advance):
            result = run(session, data)
        self.assertEqual(starts, ["1-1", "1-2"])
        self.assertEqual((result["decision"], result["node"]), ("keep", "1-3"))
        self.assertEqual(result["path"][1], {"node": "judge", "target": "1-3", "exit": "next"})
        self.assertTrue(session.synthesize_equipment)

    def test_advance_to_two_resolves_strategy_without_fighting_target(self):
        session = Mock(stopping=False, synthesize_equipment=True)
        session.observe.return_value = board("1-1")
        session.investment_strategy.return_value = board("1-2")
        choice = {"result": "success", "screen": "投资策略", "options": [{}, {}, {}]}
        with patch("flow.opening_run.Navigator", return_value=navigator(0)), \
                patch("flow.opening_run.advance", return_value=choice) as advance:
            result = run(session, stage_plan("advance_1_2"))
        self.assertEqual((result["decision"], result["node"]), ("keep", "1-2"))
        advance.assert_called_once_with(session, start_node="1-1")

    def test_advance_checks_position_and_never_replays_stale_board(self):
        for start, expected, calls in [("1-2", "success", 0), ("1-3", "uncertain", 0),
                                       (None, "uncertain", 0), ("1-1", "uncertain", 1)]:
            session = Mock(stopping=False, synthesize_equipment=True)
            session.observe.return_value = board(start)
            with patch("flow.opening_run.Navigator", return_value=navigator(0)), \
                    patch("flow.opening_run.advance", return_value=board(start)) as advance:
                result = run(session, stage_plan("advance_1_2"))
            self.assertEqual((result["result"], advance.call_count), (expected, calls))
            self.assertTrue(session.synthesize_equipment)

    def test_advance_preserves_target_entry_and_stops_on_unread_or_repeated_stage(self):
        for screen in ("选择主角", "幕后茶歇"):
            entry = {**board("1-2"), "screen": screen, "stage": "entry"}
            for after, expected in [(entry, "success"), (dict(entry, node="1-4"), "uncertain"),
                                    ({"screen": "备战", "result": "success"}, "uncertain")]:
                session = Mock(stopping=False, synthesize_equipment=True)
                session.observe.return_value = board("1-1")
                with patch("flow.opening_run.Navigator", return_value=navigator(0)), \
                        patch("flow.opening_run.advance", return_value=after) as advance:
                    result = run(session, stage_plan("advance_1_2"))
                self.assertEqual(result["result"], expected)
                advance.assert_called_once()
                session.protagonist_action.assert_not_called()
                session.tea_break_action.assert_not_called()
            with patch("flow.opening_run.Navigator", return_value=navigator(0)), \
                    patch("flow.opening_run.advance", side_effect=[entry, entry]):
                self.assertEqual(run(session, stage_plan())["result"], "uncertain")

    def test_advance_restores_synthesis_after_exception(self):
        session = Mock(stopping=False, synthesize_equipment=True)
        session.observe.return_value = board("1-1")
        with patch("flow.opening_run.Navigator", return_value=navigator(0)), \
                patch("flow.opening_run.advance", side_effect=RuntimeError("截图失败")), \
                self.assertRaisesRegex(RuntimeError, "截图失败"):
            run(session, stage_plan())
        self.assertTrue(session.synthesize_equipment)

    def test_stop_during_advance_never_starts_second_fight(self):
        session = Mock(stopping=False, synthesize_equipment=True)
        session.observe.return_value = board("1-1")
        def stop(*args, **kwargs):
            session.stopping = True
            return board("1-2")
        with patch("flow.opening_run.Navigator", return_value=navigator(0)), \
                patch("flow.opening_run.advance", side_effect=stop) as advance:
            result = run(session, stage_plan())
        advance.assert_called_once()
        self.assertEqual(result["result"], "failed")
        self.assertTrue(session.synthesize_equipment)

    def test_service_route_serializes_running_plan(self):
        session = Mock()
        session.run.side_effect = lambda name, action: action()
        data = plan()
        with patch("flow.opening_run.run", return_value={"result": "success"}) as execute:
            self.assertEqual(service.ROUTES["/opening-run"](session, {"plan": data})["result"], "success")
        self.assertEqual(session.run.call_args.args[0], "opening-run")
        execute.assert_called_once_with(session, data, ANY)

    def test_service_logs_unconfirmed_node(self):
        session = service.Session(1, "framepool")
        with patch("flow.opening_run.run", return_value={"result": "uncertain", "message": "词条未读全"}), \
                self.assertLogs("cw", level="WARNING") as logs:
            result = service.ROUTES["/opening-run"](session, {"plan": plan()})
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("opening-run", logs.output[0])
        self.assertIn("词条未读全", logs.output[0])

    def test_capture_error_keeps_partial_stats_and_logs(self):
        session = service.Session(1, "framepool")
        with patch("flow.opening_run.Navigator") as nav, self.assertLogs("cw", level="ERROR") as logs:
            nav.return_value.opening_start_page.side_effect = OSError("截图中断")
            result = service.opening_run(session, {"plan": plan()})
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["statistics"][0]["attempts"], 1)
        self.assertNotIn("opening_progress", session.status())
        self.assertIn("opening-run", logs.output[0])
        self.assertIn("截图中断", logs.output[0])

    def test_stop_retains_counts_without_observation(self):
        session = service.Session(1, "framepool")
        def interrupt():
            session.stop()
            return {"result": "success", "screen": "首领信息"}
        with patch("flow.opening_run.Navigator") as nav, self.assertLogs("cw", level="WARNING"):
            nav.return_value.opening_start_page.side_effect = interrupt
            result = service.opening_run(session, {"plan": plan()})
        self.assertEqual(result["reason"], "stopping")
        self.assertEqual(result["statistics"][0]["nodes"]["start"]["exits"], {})
        self.assertNotIn("screen", result)
        self.assertNotIn("opening_progress", session.status())

    def test_affix_match_keeps_scene(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.read_affixes.return_value["screenshot"] = "latest.png"
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan())
        self.assertEqual((result["result"], result["decision"], result["attempt"]), ("success", "keep", 1))
        self.assertEqual(result["path"][-1]["node"], "keep")
        self.assertEqual(result["screenshot"], "latest.png")

    def test_unknown_start_page_stops_without_navigation(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.opening_start_page.return_value = {"result": "uncertain", "screen": "未知", "screenshot": "current.png",
                                               "message": "已识别 3 次，开局页面未确认"}
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan())
        self.assertEqual((result["result"], result["screenshot"]), ("uncertain", "current.png"))
        nav.run.assert_not_called()
        nav.read_affixes.assert_not_called()

    def test_boss_start_judges_current_page_without_navigation(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.opening_start_page.return_value = {"result": "success", "screen": "首领信息", "screenshot": "boss.png"}
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan())
        self.assertEqual(result["decision"], "keep")
        nav.run.assert_not_called()
        nav.read_affixes.assert_called_once()

    def test_mode_start_runs_navigation_to_boss(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.opening_start_page.return_value = {"result": "success", "screen": "模式选择"}
        with patch("flow.opening_run.Navigator", return_value=nav) as factory:
            result = run(session, plan())
        self.assertEqual(result["decision"], "keep")
        factory.assert_called_once_with(session, preserve_on_timeout=True)
        nav.run.assert_called_once_with(stop_at_boss=True)

    def test_restart_then_keep_runs_another_attempt(self):
        session = Mock(stopping=False)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        first, second = navigator("otherwise"), navigator(0)
        with patch("flow.opening_run.Navigator", side_effect=[first, second]), \
                patch("flow.opening_run.withdraw", return_value={"result": "success"}) as withdraw:
            snapshots = []
            with patch("flow.opening_stats.monotonic_ns", side_effect=[i * 100000000 for i in range(8)]):
                result = run(session, plan(), snapshots.append)
        stats, = result["statistics"]
        self.assertEqual((stats["attempts"], stats["restarts"], stats["kept"]), (2, 1, 1))
        self.assertEqual(stats["nodes"]["judge"], {"visits": 2, "elapsed_ms": 200, "exits": {"0": 1, "otherwise": 1}})
        self.assertEqual(stats["elapsed_ms"], 600)
        self.assertEqual(snapshots[0][0]["attempts"], 1)
        self.assertEqual((result["decision"], result["attempt"]), ("keep", 2))
        withdraw.assert_called_once_with(session, close_shop=True)

    def test_unconfirmed_affix_restarts_then_keeps(self):
        session = Mock(stopping=False)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        nav, second = navigator(0), navigator(0)
        nav.read_affixes.return_value = {"result": "uncertain", "screen": "首领信息", "message": "词条未读全"}
        with patch("flow.opening_run.Navigator", side_effect=[nav, second]), \
                patch("flow.opening_run.withdraw", return_value={"result": "success"}) as withdraw, \
                patch("flow.opening_run.service_log.event") as event:
            result = run(session, plan())
        self.assertEqual((result["decision"], result["attempt"]), ("keep", 2))
        withdraw.assert_called_once_with(session, close_shop=True)
        self.assertEqual(result["statistics"][0]["unconfirmed_restarts"], 1)
        self.assertEqual(event.call_args_list[0].args[0], "opening_unconfirmed_restart")
        self.assertEqual(event.call_args_list[0].kwargs["reason"], "词条未读全")

    def test_all_affix_exits_restart_without_reading(self):
        session, nav = Mock(stopping=False), navigator(0)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        data = plan()
        data["nodes"]["judge"]["branches"][0]["next"] = "restart2"
        data["nodes"]["restart2"] = {"kind": "restart"}
        def stop_after_withdraw(_session, *, close_shop):
            session.stopping = True
            return {"result": "success"}
        with patch("flow.opening_run.Navigator", return_value=nav), \
                patch("flow.opening_run.withdraw", side_effect=stop_after_withdraw):
            result = run(session, data)
        self.assertEqual(result["message"], "服务正在停止")
        nav.read_affixes.assert_not_called()
        self.assertEqual(result["path"][1]["exit"], "same_restart")

    def test_partner_unconfirmed_retries_and_restarts(self):
        session, first, second = Mock(stopping=False), navigator(0), navigator(0)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        first.read_partner.return_value = {"result": "uncertain", "screen": "首领信息", "message": "伙伴待确认"}
        second.read_partner.return_value = {"result": "success", "branch": 0}
        with patch("flow.opening_run.Navigator", side_effect=[first, second]), \
                patch("flow.opening_run.sleep"), \
                patch("flow.opening_run.withdraw", return_value={"result": "success"}):
            result = run(session, plan("partner"))
        self.assertEqual((result["decision"], result["attempt"]), ("keep", 2))
        self.assertEqual(first.read_partner.call_count, 3)

    def test_unknown_owned_character_retries_then_restarts(self):
        session, first, second = Mock(stopping=False), navigator(0), navigator(0)
        unknown = {"result": "success", "screen": "备战", "shop": "closed",
                   "backstage_count": None, "slots": {"front_1": {"kind": "unknown"}}}
        known = {"result": "success", "screen": "备战", "shop": "closed",
                 "backstage_count": 6, "slots": {"front_1": {"name": "后台熄火"}}}
        session.observe.side_effect = [unknown, unknown, unknown, known]
        with patch("flow.opening_run.Navigator", side_effect=[first, second]), \
                patch("flow.opening_run.sleep"), \
                patch("flow.opening_run.withdraw", return_value={"result": "success"}):
            result = run(session, plan("character_owned"))
        self.assertEqual((result["decision"], result["attempt"]), ("keep", 2))

    def test_stop_during_judgment_never_restarts(self):
        session, nav = Mock(stopping=False), navigator("otherwise")
        def stop(_branches):
            session.stopping = True
            return {"result": "success", "branch": "otherwise"}
        nav.read_affixes.side_effect = stop
        with patch("flow.opening_run.Navigator", return_value=nav), \
                patch("flow.opening_run.withdraw") as withdraw:
            result = run(session, plan())
        self.assertEqual(result["result"], "failed")
        withdraw.assert_not_called()

    def test_environment_judgment_uses_current_options(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"result": "success", "screen": "投资环境",
                                "options": [{"texts": ["蓝海"]}, {"texts": ["人才引进"]}, {"texts": ["刷刷刷"]}]}]
        data = plan("environment")
        data["nodes"]["judge"]["branches"][0]["target"] = "蓝海"
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, data)
        self.assertEqual((result["decision"], result["screen"]), ("keep", "投资环境"))

    def test_owned_character_reaches_board_and_uses_judgment(self):
        session, nav = Mock(stopping=False), navigator(0)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed",
                                        "backstage_count": 6, "slots": {"front_1": {"name": "白露"}}}
        data = plan("character_owned")
        data["nodes"]["judge"]["branches"][0]["target"] = "白露"
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, data)
        self.assertEqual((result["decision"], result["screen"]), ("keep", "备战"))

    def test_environment_selection_records_selected_branch(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"result": "success", "screen": "投资环境"},
                               {"result": "uncertain", "input_sent": True, "target": "蓝海"}]
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        data = plan("environment_select")
        data["nodes"]["judge"]["branches"][0]["target"] = "蓝海"
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, data)
        self.assertEqual(result["decision"], "keep")
        self.assertEqual(result["path"][1]["exit"], 0)
        self.assertEqual(nav.run.call_args.kwargs, {"targets": ["蓝海"]})

    def test_environment_selection_does_not_keep_unconfirmed_board(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"result": "success", "screen": "投资环境"},
                               {"result": "uncertain", "input_sent": True, "target": "蓝海"}]
        nav.dismiss_adventure_intro.return_value = None
        session.observe.return_value = {"result": "uncertain", "screen": "未知"}
        data = plan("environment_select")
        data["nodes"]["judge"]["branches"][0]["target"] = "蓝海"
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, data)
        self.assertEqual(result["result"], "uncertain")
        self.assertNotIn("decision", result)

    def test_owned_character_resolves_protagonist_before_judging(self):
        session, nav = Mock(stopping=False), navigator(0)
        entry = {"result": "success", "screen": "选择主角", "stage": "entry"}
        board = {"result": "success", "screen": "备战", "shop": "closed", "node": "1-3",
                 "backstage_count": 6, "slots": {"front_1": {"name": "白露"}}}
        session.observe.return_value = entry
        nav.dismiss_adventure_intro.return_value = None
        data = plan("character_owned")
        data["nodes"]["judge"]["branches"][0]["target"] = "白露"
        with patch("flow.opening_run.Navigator", return_value=nav), \
                patch("flow.opening_run.resolve", return_value=board) as resolve:
            result = run(session, data)
        self.assertEqual((result["decision"], result["node"]), ("keep", "1-3"))
        resolve.assert_called_once_with(session, entry, stop_at_entry=False)

    def test_stopping_during_environment_entry_never_selects(self):
        session, nav = Mock(stopping=False), navigator(0)
        def enter(**kwargs):
            if kwargs.get("stop_at_boss"):
                return {"result": "success", "screen": "首领信息"}
            session.stopping = True
            return {"result": "failed", "message": "服务正在停止"}
        nav.run.side_effect = enter
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan("character_owned"))
        self.assertEqual(result["message"], "服务正在停止")
        self.assertEqual(nav.run.call_count, 2)

    def test_navigation_failure_preserves_reason(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.run.side_effect = [{"result": "failed", "message": "导航失败"}]
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan())
        self.assertEqual((result["result"], result["message"]), ("failed", "导航失败"))

    def test_stop_during_home_observation_does_not_navigate(self):
        session, nav = Mock(stopping=False), navigator(0)
        def observe():
            session.stopping = True
            return ["开始货币战争"], []
        nav.opening_start_page.side_effect = lambda: (observe(), {"result": "success", "screen": "货币战争首页"})[1]
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan())
        self.assertEqual(result["message"], "服务正在停止")
        nav.run.assert_not_called()

    def test_default_environment_failure_is_preserved(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"result": "success", "screen": "投资环境"},
                               {"result": "failed", "message": "环境选择失败", "input_sent": False}]
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan("character_owned"))
        self.assertEqual((result["result"], result["message"]), ("failed", "环境选择失败"))

    def test_environment_selection_failure_preserves_reason(self):
        session, nav = Mock(stopping=False), navigator(0)
        nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                               {"result": "success", "screen": "投资环境"},
                               {"result": "failed", "message": "刷新失败"}]
        with patch("flow.opening_run.Navigator", return_value=nav):
            result = run(session, plan("environment_select"))
        self.assertEqual((result["result"], result["message"]), ("failed", "刷新失败"))
