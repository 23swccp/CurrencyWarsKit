import unittest
from unittest.mock import Mock, patch

from flow.opening_run import run
import service


def plan(next_kind="affix"):
    return {"nodes": {"start": {"kind": "start", "next": "judge"},
                      "judge": {"kind": next_kind, "branches": [{"mode": "present", "target": "后台熄火", "next": "keep"}], "otherwise": "restart"},
                      "keep": {"kind": "keep"}, "restart": {"kind": "restart"}}}


def navigator(branch):
    nav = Mock()
    nav.opening_start_page.return_value = {"result": "success", "screen": "货币战争首页", "screenshot": "home.png"}
    nav.run.side_effect = [{"result": "success", "screen": "首领信息"},
                           {"result": "success", "screen": "投资环境"},
                           {"result": "uncertain", "input_sent": True}]
    nav.read_affixes.return_value = {"result": "success", "branch": branch}
    return nav


class OpeningRunTests(unittest.TestCase):
    def test_service_route_serializes_running_plan(self):
        session = Mock()
        session.run.side_effect = lambda name, action: action()
        data = plan()
        with patch("flow.opening_run.run", return_value={"result": "success"}) as execute:
            self.assertEqual(service.ROUTES["/opening-run"](session, {"plan": data})["result"], "success")
        self.assertEqual(session.run.call_args.args[0], "opening-run")
        execute.assert_called_once_with(session, data)

    def test_service_logs_unconfirmed_node(self):
        session = service.Session(1, "framepool")
        with patch("flow.opening_run.run", return_value={"result": "uncertain", "message": "词条未读全"}), \
                self.assertLogs("cw", level="WARNING") as logs:
            result = service.ROUTES["/opening-run"](session, {"plan": plan()})
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("opening-run", logs.output[0])
        self.assertIn("词条未读全", logs.output[0])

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
            result = run(session, plan())
        self.assertEqual((result["decision"], result["attempt"]), ("keep", 2))
        withdraw.assert_called_once_with(session)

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
        withdraw.assert_called_once_with(session)
        self.assertEqual(event.call_args_list[0].args[0], "opening_unconfirmed_restart")
        self.assertEqual(event.call_args_list[0].kwargs["reason"], "词条未读全")

    def test_all_affix_exits_restart_without_reading(self):
        session, nav = Mock(stopping=False), navigator(0)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        data = plan()
        data["nodes"]["judge"]["branches"][0]["next"] = "restart2"
        data["nodes"]["restart2"] = {"kind": "restart"}
        def stop_after_withdraw(_session):
            session.stopping = True
            return {"result": "success"}
        with patch("flow.opening_run.Navigator", return_value=nav), \
                patch("flow.opening_run.withdraw", side_effect=stop_after_withdraw):
            result = run(session, data)
        self.assertEqual(result["message"], "服务正在停止")
        nav.read_affixes.assert_not_called()
        self.assertEqual(result["path"][1]["exit"], "same_restart")

    def test_all_candidate_exits_restart_without_advancing(self):
        session, nav = Mock(stopping=False), navigator(0)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
        data = plan("character_candidate")
        data["nodes"]["judge"]["branches"][0]["next"] = "restart"
        def stop_after_withdraw(_session):
            session.stopping = True
            return {"result": "success"}
        with patch("flow.opening_run.Navigator", return_value=nav), \
                patch("flow.opening_run.advance") as advance, \
                patch("flow.opening_run.withdraw", side_effect=stop_after_withdraw):
            result = run(session, data)
        self.assertEqual(result["message"], "服务正在停止")
        advance.assert_not_called()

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

    def test_candidate_restart_resolves_supply_before_withdraw(self):
        session, first, second = Mock(stopping=False), navigator(0), navigator(0)
        board = {"result": "success", "screen": "备战", "shop": "closed", "node": "1-1"}
        supply = {"result": "success", "screen": "补给", "options": [
            {"character": "白露", "equipment": "刀"} for _ in range(5)]}
        session.observe.return_value = board
        data = plan("character_candidate")
        data["nodes"]["judge"]["branches"][0].update(target="白露", next="restart")
        data["nodes"]["judge"]["otherwise"] = "keep"
        def withdraw(_session):
            session.stopping = True
            return {"result": "success"}
        with patch("flow.opening_run.Navigator", side_effect=[first, second]), \
                patch("flow.opening_run.advance", return_value=supply), \
                patch("flow.opening_run.resolve", return_value=board) as resolve, \
                patch("flow.opening_run.withdraw", side_effect=withdraw) as quit_game:
            result = run(session, data)
        self.assertEqual(result["message"], "服务正在停止")
        resolve.assert_called_once_with(session, supply, stop_at_entry=False)
        quit_game.assert_called_once_with(session)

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

    def test_advancement_failure_preserves_reason(self):
        session, nav = Mock(stopping=False), navigator(0)
        session.observe.return_value = {"result": "success", "screen": "备战", "shop": "closed", "node": "1-1"}
        with patch("flow.opening_run.Navigator", return_value=nav), \
                patch("flow.opening_run.advance", return_value={"result": "failed", "message": "出战失败"}):
            result = run(session, plan("character_candidate"))
        self.assertEqual((result["result"], result["message"]), ("failed", "出战失败"))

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
