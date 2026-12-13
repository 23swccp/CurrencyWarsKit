import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import numpy as np
from PIL import Image

from flow.navigation import Navigator, current_screen
from ocr import ImageController
from screens.environment import random_reveal
from screens.preparation import Preparation


class NavigationTests(unittest.TestCase):
    def navigator(self, observations):
        nav = Navigator.__new__(Navigator)
        nav.clicked = False
        nav.stop_at_boss = False
        nav.preserve_on_timeout = False
        nav.session = Mock()
        nav.session.stopping = False
        nav.session.capture.return_value = {"screenshot": "test.png"}
        nav.session.save_image.return_value = {"screenshot": "after-esc.png"}
        nav.session.controller.post_click_key.return_value.wait.return_value.succeeded = True
        nav.capture_image = Mock(return_value="after-esc-image")
        nav.texts = Mock(return_value=["开始对局"])
        nav.observe = Mock(side_effect=observations)
        nav.click = Mock()
        nav.opening = Mock(return_value={"screen": "投资环境", "needs_ai": True})
        return nav

    def test_home_to_standard(self):
        nav = self.navigator([(["开始货币战争】"], []), (["进入标准博弈"], ["标准博弈"])])
        nav.enter_rank = Mock(return_value={"screen": "标准博弈入口"})
        self.assertEqual(nav.run()["screen"], "标准博弈入口")
        nav.click.assert_called_once_with(1590, 973)

    def test_opening_start_page_identifies_home_mode_and_boss_from_one_frame(self):
        cases = [(["开始货币战争"], ["货币战争"], [], [], "货币战争首页"),
                 (["进入标准博弈"], [], ["标准博弈"], [], "模式选择"),
                 (["下一步"], [], [], ["本场对局首领"], "首领信息"),
                 (["开始货币战争", "进入标准博弈"], ["货币战争"], ["标准博弈"], [], "未知"),
                 (["开始货币战争"], [], [], [], "未知")]
        for button, header, modes, boss, expected in cases:
            with self.subTest(expected=expected):
                nav = self.navigator([])
                nav.texts.side_effect = [button, header, modes, boss] * (3 if expected == "未知" else 1)
                with patch("flow.navigation.sleep"):
                    result = nav.opening_start_page()
                self.assertEqual(result["screen"], expected)
                self.assertEqual(result["result"], "uncertain" if expected == "未知" else "success")
                self.assertEqual(nav.capture_image.call_count, 3 if expected == "未知" else 1)
                nav.click.assert_not_called()

    def test_opening_start_retries_unknown_then_recognizes_page(self):
        nav = self.navigator([])
        nav.capture_image.side_effect = ["loading", "ready"]
        nav.texts.side_effect = [[], [], [], [], ["进入标准博弈"], [], ["标准博弈"], []]
        with patch("flow.navigation.sleep") as sleep:
            result = nav.opening_start_page()
        self.assertEqual((result["result"], result["screen"]), ("success", "模式选择"))
        nav.session.save_image.assert_called_once_with("ready")
        sleep.assert_called_once_with(0.5)
        nav.click.assert_not_called()

    def test_opening_start_stops_before_next_ocr(self):
        nav = self.navigator([])
        nav.texts.return_value = []
        with patch("flow.navigation.sleep", side_effect=lambda _: setattr(nav.session, "stopping", True)):
            result = nav.opening_start_page()
        self.assertEqual(result["message"], "服务正在停止")
        nav.capture_image.assert_called_once()
        nav.click.assert_not_called()

    def test_navigation_continues_after_initial_unrecognized_frame(self):
        nav = self.navigator([])
        nav.preserve_on_timeout = True
        nav.texts.side_effect = [[], [], [], [], ["进入标准博弈"], [], ["标准博弈"], []]
        nav.enter_rank = Mock(return_value={"result": "success", "screen": "职级选择"})
        with patch("flow.navigation.sleep"):
            result = nav.run(stop_at_boss=True)
        self.assertEqual(result["screen"], "职级选择")
        nav.enter_rank.assert_called_once()

    def test_navigation_dispatches_by_identified_mode_not_extra_button_text(self):
        nav = self.navigator([])
        nav.preserve_on_timeout = True
        nav.texts.side_effect = [["进入标准博弈", "下一步", "开始货币战争"], [], ["标准博弈"], []]
        nav.enter_rank = Mock(return_value={"result": "success", "screen": "职级选择"})
        result = nav.run(stop_at_boss=True)
        self.assertEqual(result["screen"], "职级选择")
        nav.opening.assert_not_called()
        nav.click.assert_not_called()
        nav.enter_rank.assert_called_once()

    def test_home_start_retries_only_after_home_is_reconfirmed(self):
        nav = self.navigator([([], []), (["进入标准博弈"], ["标准博弈"])])
        nav.preserve_on_timeout = True
        home = {"result": "success", "screen": "货币战争首页", "buttons": ["开始货币战争"], "modes": []}
        mode = {"result": "success", "screen": "模式选择", "buttons": ["进入标准博弈"], "modes": ["标准博弈"]}
        nav.opening_start_page = Mock(side_effect=[home, home, mode])
        nav.enter_rank = Mock(return_value={"result": "success", "screen": "职级选择"})
        with patch("flow.navigation.monotonic", side_effect=[0, 9, 10]), patch("flow.navigation.sleep"):
            result = nav.run(stop_at_boss=True)
        self.assertEqual(result["screen"], "职级选择")
        self.assertEqual(nav.click.call_args_list, [call(1590, 973), call(1590, 973)])
        self.assertEqual(nav.opening_start_page.call_count, 3)

    def test_home_start_does_not_retry_when_page_is_unknown(self):
        nav = self.navigator([([], [])])
        nav.preserve_on_timeout = True
        home = {"result": "success", "screen": "货币战争首页", "buttons": ["开始货币战争"], "modes": []}
        unknown = {"result": "uncertain", "screen": "未知", "screenshot": "unknown.png", "message": "未确认"}
        nav.opening_start_page = Mock(side_effect=[home, unknown])
        with patch("flow.navigation.monotonic", side_effect=[0, 9]), patch("flow.navigation.sleep"):
            result = nav.run(stop_at_boss=True)
        self.assertEqual((result["result"], result["screenshot"]), ("uncertain", "unknown.png"))
        nav.click.assert_called_once_with(1590, 973)

    def test_mode_text_alone_does_not_trigger_next_action(self):
        nav = self.navigator([(["进入超频博弈"], ["标准博弈"])])
        nav.preserve_on_timeout = True
        home = {"result": "success", "screen": "货币战争首页", "buttons": ["开始货币战争"], "modes": []}
        unknown = {"result": "uncertain", "screen": "未知", "message": "未确认"}
        nav.opening_start_page = Mock(side_effect=[home, unknown])
        with patch("flow.navigation.monotonic", return_value=0), patch("flow.navigation.sleep"):
            result = nav.run(stop_at_boss=True)
        self.assertEqual(result["result"], "uncertain")
        nav.click.assert_called_once_with(1590, 973)

    def test_home_start_stops_after_three_confirmed_attempts(self):
        nav = self.navigator([([], [])] * 3)
        nav.preserve_on_timeout = True
        home = {"result": "success", "screen": "货币战争首页", "buttons": ["开始货币战争"], "modes": [], "screenshot": "home.png"}
        nav.opening_start_page = Mock(return_value=home)
        with patch("flow.navigation.monotonic", side_effect=[0, 9, 10, 19, 20, 29]), patch("flow.navigation.sleep"):
            result = nav.run(stop_at_boss=True)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("点击 3 次", result["message"])
        self.assertEqual(nav.click.call_count, 3)

    def test_opening_home_saved_frame_passes_real_ocr(self):
        with Image.open(Path(__file__).parent / "fixtures" / "settlement" / "home.png") as source:
            frame = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        session = Mock(stopping=False)
        session.controller = ImageController(frame)
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.save_image.return_value = {"screenshot": "home.png"}
        nav = Navigator(session, preserve_on_timeout=True)
        self.assertEqual(nav.opening_start_page()["screen"], "货币战争首页")

    def test_opening_navigation_timeout_preserves_page_without_escape(self):
        nav = self.navigator([])
        nav.preserve_on_timeout = True
        nav.texts.return_value = ["投资环境"]
        from flow.navigation import NavigationStopped
        with self.assertRaises(NavigationStopped) as stopped:
            nav.timeout("页面未确认")
        self.assertEqual(stopped.exception.result["screen"], "投资环境")
        self.assertIn("保留当前页面", stopped.exception.result["message"])
        nav.session.controller.post_click_key.assert_not_called()

    def test_navigation_rechecks_page_before_input(self):
        nav = self.navigator([])
        nav.preserve_on_timeout = True
        nav.opening_start_page = Mock(return_value={"result": "uncertain", "screen": "未知", "screenshot": "changed.png"})
        result = nav.run(stop_at_boss=True)
        self.assertEqual((result["result"], result["screenshot"]), ("uncertain", "changed.png"))
        nav.click.assert_not_called()
        nav.session.controller.post_click_key.assert_not_called()

    def test_stopping_before_navigation_click_sends_no_input(self):
        nav = self.navigator([])
        nav.click = Navigator.click.__get__(nav, Navigator)
        nav.preserve_on_timeout = True
        nav.session.stopping = True
        from flow.navigation import NavigationStopped
        with self.assertRaises(NavigationStopped):
            nav.click(1590, 973)
        nav.session.controller.post_click.assert_not_called()

    def test_other_mode_selects_standard(self):
        nav = self.navigator([(["进入超频博弈"], ["标准博弈"]), (["进入标准博弈"], ["标准博弈"])])
        nav.enter_rank = Mock(return_value={"screen": "标准博弈入口"})
        self.assertEqual(nav.run()["screen"], "标准博弈入口")
        nav.click.assert_called_once_with(260, 260)

    def test_unrecognized_button_does_not_select_mode(self):
        nav = self.navigator([([], ["标准博弈"])] * 4)
        with patch("flow.navigation.sleep"):
            self.assertEqual(nav.run()["result"], "uncertain")
        nav.click.assert_not_called()

    def test_mode_button_rendered_one_frame_later_is_not_a_failure(self):
        """12-10 实机帧 2.png：左侧已显示标准博弈，右下按钮晚一帧才渲染。"""
        nav = self.navigator([(["开始货币战争"], []), ([], ["标准博弈"]), (["进入标准博弈"], ["标准博弈"])])
        nav.enter_rank = Mock(return_value={"screen": "标准博弈入口"})
        with patch("flow.navigation.monotonic", return_value=0), patch("flow.navigation.sleep"):
            self.assertEqual(nav.run()["screen"], "标准博弈入口")
        nav.click.assert_called_once_with(1590, 973)

    def test_rank_reset_then_start(self):
        nav = self.navigator([(["开始对局"], []), (["开始对局"], [])])
        nav.texts.side_effect = [["返回最高职级", "开始对局"]]
        with patch("flow.navigation.sleep") as sleep:
            result = nav.run()
        self.assertEqual(result["screen"], "投资环境")
        self.assertTrue(result["rank_reset"])
        sleep.assert_called_once_with(5)
        nav.opening.assert_called_once_with()
        self.assertEqual(nav.click.call_args_list, [call(960, 843), call(1380, 966), call(1690, 966)])

    def test_rank_down_needs_another_frame_before_return_button(self):
        nav = self.navigator([(["开始对局"], []), (["开始对局"], [])])
        nav.texts.side_effect = [["开始对局"], ["返回最高职级", "开始对局"]]
        with patch("flow.navigation.sleep") as sleep, \
                patch("flow.navigation.monotonic", side_effect=[0, 1, 2]):
            result = nav.run()
        self.assertTrue(result["rank_reset"])
        self.assertIn(call(0.3), sleep.call_args_list)
        self.assertEqual(nav.click.call_args_list, [call(960, 843), call(1380, 966), call(1690, 966)])

    def test_highest_rank_without_return_button_starts_directly(self):
        nav = self.navigator([(["开始对局"], [])])
        with patch("flow.navigation.monotonic", side_effect=[0, 9]), patch("flow.navigation.sleep") as sleep:
            result = nav.run()
        self.assertEqual(result["screen"], "投资环境")
        self.assertFalse(result["rank_reset"])
        self.assertEqual(nav.click.call_args_list, [call(960, 843), call(1690, 966)])
        sleep.assert_called_once_with(5)
        nav.session.controller.post_click_key.assert_not_called()

    def test_rank_page_without_any_button_stops_after_escape(self):
        nav = self.navigator([(["开始对局"], [])])
        nav.texts.return_value = []
        with patch("flow.navigation.monotonic", side_effect=[0, 9]):
            result = nav.run()
        self.assertIn("下移后", result["message"])
        self.assertEqual(result["screenshot"], "after-esc.png")
        nav.session.controller.post_click_key.assert_called_once_with(0x1B)
        self.assertEqual(nav.click.call_args_list, [call(960, 843)])

    def test_each_navigation_timeout_escapes_once_and_returns_new_page(self):
        scenarios = [
            [(["开始货币战争"], []), ([], [])],
            [(["进入超频博弈"], ["标准博弈"]), ([], [])],
            [(["开始对局"], []), ([], [])],
        ]
        for observations in scenarios:
            with self.subTest(observations=observations):
                nav = self.navigator(observations)
                nav.texts.return_value = ["本场对局首领", "下一步"]
                with patch("flow.navigation.monotonic", side_effect=[0, 9]):
                    result = nav.run()
                self.assertEqual(result["screen"], "首领介绍")
                self.assertEqual(result["result"], "uncertain")
                nav.session.controller.post_click_key.assert_called_once_with(0x1B)
                nav.session.save_image.assert_called_once_with("after-esc-image")
                nav.opening.assert_not_called()

    def test_text_timeout_escapes_once_without_selecting_option(self):
        nav = self.navigator([])
        nav.texts.side_effect = [[], ["无法确认的文字"]]
        with patch("flow.navigation.monotonic", side_effect=[0, 9]):
            result = nav.run(1)
        self.assertEqual(result["screen"], "未知")
        self.assertEqual(result["texts"], ["无法确认的文字"])
        nav.session.controller.post_click_key.assert_called_once_with(0x1B)
        nav.click.assert_not_called()

    def test_failed_escape_is_not_repeated_or_reported_as_a_page(self):
        from game.input import InputUncertain
        nav = self.navigator([(["开始对局"], [])])
        nav.texts.return_value = []
        nav.session.controller.post_click_key.return_value.wait.return_value.succeeded = False
        with patch("flow.navigation.monotonic", side_effect=[0, 9]):
            with self.assertRaises(InputUncertain):
                nav.run()
        nav.session.controller.post_click_key.assert_called_once_with(0x1B)
        # Esc 之前判位置只截一帧；Esc 失败后不再截图。
        self.assertEqual(nav.capture_image.call_count, 1)

    def test_known_page_and_unknown_page_are_distinct(self):
        self.assertEqual(current_screen(["投资环境", "确认"]), "投资环境")
        self.assertEqual(current_screen(["开始对局"]), "职级选择")
        self.assertEqual(current_screen(["下一步"]), "未知")

    def test_enter_standard_waits_for_rank_page(self):
        nav = self.navigator([(["进入标准博弈"], ["标准博弈"]), (["开始对局"], []),
                              (["返回最高职级", "开始对局"], []), (["开始对局"], [])])
        with patch("flow.navigation.sleep"):
            self.assertEqual(nav.run()["screen"], "投资环境")
        self.assertEqual(nav.click.call_args_list[0], call(1634, 960))

    def test_opening_stops_at_options_without_choosing(self):
        nav = self.navigator([])
        nav.wait_text = Mock(return_value="image")
        nav.read = Mock()
        nav.equipment = Mock()
        nav.session.save_image.return_value = {"screenshot": "same-frame.png"}
        with patch("flow.navigation.sleep") as sleep, patch("screens.environment.recognize", return_value={"options": [{}, {}, {}], "needs_ai": True}) as recognize:
            result = Navigator.opening(nav)
        sleep.assert_called_once_with(3)
        self.assertTrue(result["needs_ai"])
        self.assertEqual(nav.click.call_args_list, [call(1400, 984), call(960, 965)])
        recognize.assert_called_once_with("image", nav.read, nav.equipment)
        nav.session.save_image.assert_called_once_with("image")

    def test_opening_can_stop_at_boss_before_clicking(self):
        nav = self.navigator([])
        nav.stop_at_boss = True
        nav.wait_text = Mock(side_effect=["title-frame", "boss-frame"])
        result = Navigator.opening(nav)
        self.assertEqual((result["result"], result["screen"]), ("success", "首领信息"))
        nav.session.save_image.assert_called_once_with("boss-frame")
        nav.click.assert_not_called()

    def test_environment_waits_for_all_cards_and_returns_one_frame(self):
        nav = self.navigator([])
        nav.read = Mock()
        nav.equipment = Mock()
        nav.capture_image.side_effect = ["partial-frame", "ready-frame"]
        ready = {"options": [{"texts": ["名称", "描述"], "equipment": [{"unknown": True}]}] * 3}
        with patch("flow.navigation.sleep"), patch("screens.environment.recognize", side_effect=[
                {"options": [{"unknown": True}] * 3},
                {"options": [{}, {}, {"unknown": True}]}, ready]) as recognize:
            result = nav.read_environment("title-frame")
        self.assertEqual(result["result"], "success")
        self.assertEqual(result["options"], ready["options"])
        self.assertEqual([args.args[0] for args in recognize.call_args_list],
                         ["title-frame", "partial-frame", "ready-frame"])
        nav.session.save_image.assert_called_once_with("ready-frame")
        nav.click.assert_not_called()
        nav.session.controller.post_click_key.assert_not_called()

    def test_environment_text_timeout_escapes_once_and_uses_last_frame(self):
        nav = self.navigator([])
        nav.read = Mock()
        nav.equipment = Mock()
        nav.capture_image.side_effect = ["old-frame", "transition-frame", "new-frame"]
        nav.texts.return_value = ["进入标准博弈"]
        with patch("flow.navigation.sleep"), patch("flow.navigation.monotonic", side_effect=[0, 9]), \
                patch("screens.environment.recognize", return_value={"options": [{"unknown": True}] * 3}):
            from flow.navigation import NavigationStopped
            with self.assertRaises(NavigationStopped) as stopped:
                nav.read_environment("title-frame")
        self.assertEqual(stopped.exception.result["result"], "uncertain")
        self.assertEqual(stopped.exception.result["screen"], "模式选择")
        nav.texts.assert_called_once_with("new-frame", (35, 55, 1850, 980))
        nav.session.save_image.assert_called_once_with("new-frame")
        nav.session.controller.post_click_key.assert_called_once_with(0x1B)
        nav.click.assert_not_called()

    def test_navigate_reads_current_environment_without_clicking(self):
        nav = self.navigator([([], [])])
        nav.texts.return_value = ["投资环境"]
        nav.read_environment = Mock(return_value={"screen": "投资环境", "needs_ai": True})
        self.assertEqual(nav.run()["screen"], "投资环境")
        nav.read_environment.assert_called_once_with("after-esc-image")
        nav.click.assert_not_called()
        nav.session.controller.post_click_key.assert_not_called()

    def test_escape_capture_failure_stops_without_more_input(self):
        from game.input import InputUncertain
        nav = self.navigator([(["开始对局"], [])])
        nav.texts.return_value = []
        nav.capture_image.side_effect = ["old-frame", RuntimeError("第二次截图失败")]
        with patch("flow.navigation.sleep"), patch("flow.navigation.monotonic", side_effect=[0, 9]):
            with self.assertRaisesRegex(InputUncertain, "第二次截图失败"):
                nav.run()
        nav.session.controller.post_click_key.assert_called_once_with(0x1B)
        nav.session.save_image.assert_not_called()

    def test_partner_node_matches_order_and_stops_on_unknown(self):
        branches = [{"mode": "present", "target": "其他"}, {"mode": "present", "target": "珠珠鱼"}]
        nav = self.navigator([])
        nav.texts.side_effect = [["本场对局首领"], ["珠珠鱼"]]
        result = nav.read_partner(branches)
        self.assertEqual(result["branch"], 1)
        nav.texts.side_effect = [["本场对局首领"], ["未知伙伴"]]
        result = nav.read_partner(branches)
        self.assertEqual(result["result"], "uncertain")
        self.assertNotIn("branch", result)
        nav.click.assert_not_called()

    def test_affix_node_uses_observed_matches_and_stops_on_absence(self):
        nav = self.navigator([])
        branches = [{"mode": "absent", "target": "后台熄火"},
                    {"mode": "present", "target": "追忆时耗"}]
        nav.texts.side_effect = [["本场对局首领"], ["敌人难度86", "哈后台熄火", "追忆时耗"]]
        result = nav.read_affixes(branches)
        self.assertEqual(result["branch"], 1)
        self.assertEqual(result["affixes"], ["后台熄火", "追忆时耗"])
        nav.texts.side_effect = [["本场对局首领"], ["追忆时耗"], ["本场对局首领"], ["追忆时耗"],
                                 ["本场对局首领"], ["追忆时耗"]]
        with patch("flow.navigation.sleep"):
            result = nav.read_affixes(branches)
        self.assertEqual(result["result"], "uncertain")
        self.assertNotIn("branch", result)
        nav.click.assert_not_called()

    def test_affix_retries_when_other_affix_appears_first(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["本场对局首领"], ["追忆时耗"], ["本场对局首领"], ["追忆时耗", "后台熄火"]]
        with patch("flow.navigation.sleep"):
            result = nav.read_affixes([{"mode": "present", "target": "后台熄火"}])
        self.assertEqual((result["result"], result["branch"]), ("success", 0))

    def test_affix_first_matching_branch_needs_no_later_target(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["本场对局首领"], ["后台熄火"]]
        branches = [{"mode": "present", "target": "后台熄火"},
                    {"mode": "present", "target": "追忆时耗"}]
        result = nav.read_affixes(branches)
        self.assertEqual((result["result"], result["branch"]), ("success", 0))
        self.assertEqual(nav.capture_image.call_count, 1)

    def test_affix_retry_stops_if_page_changes(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["本场对局首领"], ["追忆时耗"], ["投资环境"]]
        with patch("flow.navigation.sleep"):
            result = nav.read_affixes([{"mode": "present", "target": "后台熄火"}])
        self.assertEqual(result["message"], "未确认首领信息页")
        self.assertNotIn("screen", result)

    def test_affix_node_requires_boss_page(self):
        nav = self.navigator([])
        nav.texts.return_value = ["投资环境"]
        result = nav.read_affixes([{"mode": "present", "target": "后台熄火"}])
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(nav.texts.call_count, 1)
        nav.click.assert_not_called()

    def test_adventure_intro_is_confirmed_before_pipeline(self):
        nav = self.navigator([])
        nav.tasker = Mock()
        nav.texts.side_effect = [["本局奇遇"], ["点击空白处继续"], [], []]
        job = Mock(succeeded=True)
        with patch("flow.navigation.run_pipeline", return_value=job) as run:
            result = nav.dismiss_adventure_intro()
        self.assertEqual(result["result"], "success")
        self.assertEqual(run.call_args.args[1], "DismissAdventureIntro")
        self.assertEqual(run.call_args.args[2]["DismissAdventureIntro"]["timeout"], 8000)

    def test_adventure_still_visible_despite_board_title(self):
        nav = self.navigator([])
        nav.tasker = Mock()
        nav.texts.side_effect = [["本局奇遇"], ["点击空白处继续"]] * 2
        with patch("flow.navigation.run_pipeline", return_value=Mock(succeeded=True)) as run:
            result = nav.dismiss_adventure_intro()
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("本局奇遇", result["message"])
        run.assert_called_once()

    def test_other_screen_does_not_dismiss_adventure_intro(self):
        nav = self.navigator([])
        nav.texts.side_effect = [[], []]
        with patch("flow.navigation.run_pipeline") as run:
            self.assertIsNone(nav.dismiss_adventure_intro())
        run.assert_not_called()

    def test_affixes_wait_for_delayed_animation(self):
        nav = self.navigator([])
        rows = ["侵蚀·随从强化", "软弱无力", "笑面可惩", "能量逃逸"]
        nav.texts.side_effect = [["本场对局首领"], rows[:3], ["本场对局首领"], rows]
        with patch("flow.navigation.sleep") as sleep, patch("flow.navigation.monotonic", return_value=0):
            result = nav.read_affixes([{"mode": "absent", "target": "后台熄火"}])
        self.assertTrue(result["affix_complete"])
        self.assertEqual(result["branch"], 0)
        self.assertEqual(result["affixes"], sorted(rows))
        sleep.assert_called_once_with(0.8)

    def test_four_rows_must_resolve_to_four_distinct_names(self):
        for last in ["无法辨认", "软弱无力", "哈能量逃逸"]:
            with self.subTest(last=last), patch("flow.navigation.sleep"):
                nav = self.navigator([])
                nav.texts.side_effect = [["本场对局首领"], ["侵蚀·随从强化", "软弱无力", "笑面可惩", last]] * 3
                result = nav.read_affixes([{"mode": "absent", "target": "后台熄火"}])
                self.assertFalse(result["affix_complete"])
                self.assertEqual(result["result"], "uncertain")

    def test_extra_row_at_deadline_cannot_prove_absence(self):
        nav = self.navigator([])
        rows = ["侵蚀·随从强化", "软弱无力", "笑面可惩", "能量逃逸", "正当防卫"]
        nav.texts.side_effect = [["本场对局首领"], rows]
        with patch("flow.navigation.monotonic", side_effect=[0, 8]):
            result = nav.read_affixes([{"mode": "absent", "target": "后台熄火"}])
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("首领词条未完整识别：后台熄火", result["message"])
        self.assertEqual(nav.capture_image.call_count, 1)

    def test_saved_boss_frame_reads_affixes_with_real_ocr(self):
        from flow.native_reroll import affix_decision
        with Image.open(Path(__file__).parent / "fixtures" / "navigation" / "boss-recording.jpg") as source:
            frame = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        session = Mock()
        session.controller = ImageController(frame)
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.save_image.return_value = {"screenshot": "boss.jpg"}
        nav = Navigator(session)
        result = nav.read_affixes([])
        self.assertEqual(result["result"], "success")
        self.assertEqual(set(result["affixes"]),
                         {"侵蚀·第三位面强化", "冷冻冬眠", "正当防卫", "永久创伤"})
        self.assertTrue(result["affix_complete"])
        self.assertEqual(affix_decision("正当防卫", result["affixes"], complete=True)[0], "advance")
        self.assertEqual(affix_decision("!正当防卫", result["affixes"], complete=True)[0], "restart")
        self.assertEqual(affix_decision("!后台熄火", result["affixes"], complete=True)[0], "advance")
        self.assertEqual(affix_decision("后台熄火", result["affixes"], complete=True)[0], "restart")

    def test_environment_priority_uses_target_order_and_rechecks_card(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["经济过热"], ["其他"]]
        nav.choose_environment = Mock(return_value={"result": "uncertain", "message": "请核对现场"})
        result = nav.run(targets=["经济过热", "蓝海"])
        nav.choose_environment.assert_called_once_with(2, expected="经济过热")
        self.assertEqual(result["target"], "经济过热")

    def test_environment_patterns_match_live_titles_and_recheck_chosen_name(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["新环境·增益"], ["其他"]]
        nav.choose_environment = Mock(return_value={"result": "uncertain", "input_sent": True})
        result = nav.run(patterns=["^新环境增益$", "蓝海"])
        nav.choose_environment.assert_called_once_with(2, expected="新环境增益")
        self.assertEqual(result["target"], "新环境增益")

    def test_environment_pattern_matching_rejects_incomplete_titles(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], [], ["其他"]]
        nav.choose_environment = Mock()
        result = nav.run(patterns=["蓝海"])
        self.assertEqual(result["result"], "uncertain")
        nav.choose_environment.assert_not_called()

    def test_environment_patterns_use_real_ocr_on_saved_frame(self):
        with Image.open(Path(__file__).parent / "fixtures" / "environment" / "blue-sea-menu.webp") as source:
            frame = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        session = Mock()
        session.stopping = False
        session.controller = ImageController(frame)
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        nav = Navigator(session)
        nav.choose_environment = Mock(return_value={"result": "uncertain", "input_sent": True})
        result = nav.run(patterns=["^召唤概念股$", "蓝海"])
        nav.choose_environment.assert_called_once_with(2, expected="召唤概念股")
        self.assertEqual(result["target"], "召唤概念股")

    def test_environment_priority_incomplete_or_missed_never_clicks(self):
        for titles, message in (([["投资环境"], ["蓝海"], [], ["其他"]], "未读全"),
                                ([["投资环境"], ["蓝海"], ["其他"], ["第三项"], []], "次数待确认")):
            with self.subTest(message=message):
                nav = self.navigator([])
                nav.texts.side_effect = titles
                nav.choose_environment = Mock()
                result = nav.run(targets=["经济过热"])
                self.assertIn(message, result["message"])
                self.assertFalse(result["input_sent"])
                nav.choose_environment.assert_not_called()

    def test_environment_priority_refreshes_then_selects(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["其他"], ["第三项"], ["剩余次数：1"],
                                 ["投资环境"], ["目标"], ["其他"], ["第三项"]]
        nav.refresh_environment = Mock(return_value=("new-frame", None))
        nav.choose_environment = Mock(return_value={"result": "uncertain"})
        result = nav.run(targets=["目标"])
        nav.refresh_environment.assert_called_once_with(1)
        self.assertEqual(result["observed_candidates"], ["目标", "其他", "第三项"])
        nav.choose_environment.assert_called_once_with(1, expected="目标")
        self.assertEqual(result["target"], "目标")

    def test_environment_priority_reports_confirmed_exhaustion(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["其他"], ["第三项"], ["剩余次数：0"]]
        nav.choose_environment = Mock()
        result = nav.run(targets=["目标"])
        self.assertEqual((result["result"], result["reason"]), ("failed", "no_match"))
        nav.choose_environment.assert_not_called()

    def test_environment_stop_during_read_prevents_selection_or_refresh(self):
        import service
        for matched in (True, False):
            nav = self.navigator([])
            nav.session = service.Session(1, "framepool")
            nav.session.save_image = Mock(return_value={"screenshot": "last.png"})
            values = iter([["投资环境"], ["目标" if matched else "其他"], ["其他"], ["第三项"], ["剩余次数：1"]])
            def read(*_args):
                value = next(values)
                if value == ["第三项"]:
                    nav.session.stopping = True
                return value
            nav.texts = Mock(side_effect=read)
            nav.choose_environment = Mock()
            nav.refresh_environment = Mock()
            with self.subTest(matched=matched), self.assertLogs("cw", level="WARNING") as logs:
                result = nav.session.run("environment-priority", lambda: nav.run(targets=["目标"]))
            self.assertEqual(result["result"], "failed")
            self.assertIn("停止", logs.output[0])
            nav.choose_environment.assert_not_called()
            nav.refresh_environment.assert_not_called()

    def test_environment_priority_refresh_failure_does_not_repeat(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["其他"], ["第三项"], ["剩余次数：1"]]
        nav.refresh_environment = Mock(return_value=("last-frame", "刷新后的剩余次数待确认"))
        result = nav.run(targets=["目标"])
        self.assertEqual(result["result"], "uncertain")
        self.assertFalse(result["input_sent"])
        self.assertTrue(result["refresh_sent"])
        nav.refresh_environment.assert_called_once_with(1)
        nav.click.assert_not_called()

    def test_environment_refresh_then_unreadable_titles_are_not_selection(self):
        import service
        nav = self.navigator([])
        nav.session = service.Session(1, "framepool")
        nav.session.save_image = Mock(return_value={"screenshot": "last.png"})
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["其他"], ["第三项"], ["剩余次数：1"],
                                 ["投资环境"], [], ["投资环境"], [], ["投资环境"], []]
        nav.refresh_environment = Mock(return_value=("new-frame", None))
        with patch("flow.navigation.sleep"), self.assertLogs("cw", level="WARNING") as logs:
            result = nav.session.run("environment-priority", lambda: nav.run(targets=["目标"]))
        self.assertEqual(result["result"], "uncertain")
        self.assertFalse(result["input_sent"])
        self.assertTrue(result["refresh_sent"])
        self.assertIn("environment-priority", logs.output[0])
        self.assertIn("候选名称未读全", logs.output[0])
        nav.refresh_environment.assert_called_once_with(1)

    def test_environment_refresh_rechecks_animation_before_selecting(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["蓝海"], ["其他"], ["第三项"], ["剩余次数：1"],
                                 ["投资环境"], [], ["投资环境"], ["目标"], ["其他"], ["第三项"]]
        nav.refresh_environment = Mock(return_value=("animation", None))
        nav.choose_environment = Mock(return_value={"result": "uncertain", "input_sent": True})
        with patch("flow.navigation.sleep") as wait:
            result = nav.run(targets=["目标"])
        wait.assert_called_once_with(0.7)
        nav.refresh_environment.assert_called_once_with(1)
        nav.choose_environment.assert_called_once_with(1, expected="目标")
        self.assertEqual(result["target"], "目标")

    def test_environment_refresh_count_on_saved_frame(self):
        reader = Preparation()
        self.addCleanup(reader.close)
        reader.load_ocr()
        with Image.open(Path(__file__).parent / "fixtures" / "environment" / "blue-sea-menu.webp") as source:
            frame = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        nav = self.navigator([])
        nav.texts = lambda image, roi: [item["text"] for item in reader.text_boxes(image, "刷新次数", roi)]
        self.assertEqual(nav.refresh_environment_count(frame), 1)

    def test_environment_refresh_pipeline_requires_count_decrease(self):
        nav = self.navigator([])
        nav.tasker = Mock()
        nav.refresh_environment_count = Mock(side_effect=[1, 0])
        nav.capture_image = Mock(side_effect=["before", "animation", "new-cards"])
        job = Mock(succeeded=True)
        with patch("flow.navigation.run_pipeline", return_value=job) as pipeline, patch("flow.navigation.sleep") as sleep:
            image, error = nav.refresh_environment(1)
        self.assertIsNone(error)
        self.assertEqual(image, "new-cards")
        self.assertEqual(sleep.call_args_list, [call(0.3), call(1)])
        self.assertEqual(nav.capture_image.call_count, 3)
        self.assertEqual(pipeline.call_args.args[1], "RefreshEnvironment")
        self.assertTrue(nav.clicked)

    def test_environment_refresh_pipeline_on_saved_frame(self):
        with Image.open(Path(__file__).parent / "fixtures" / "environment" / "blue-sea-menu.webp") as source:
            frame = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        class Replay(ImageController):
            def __init__(self):
                super().__init__(frame)
                self.clicks = []
            def click(self, x, y):
                self.clicks.append((x, y))
                return True
            def touch_down(self, contact, x, y, pressure):
                return self.click(x, y)
            def touch_up(self, contact):
                return True
        session = Mock()
        session.controller = Replay()
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        nav = Navigator(session)
        nav.refresh_environment_count = Mock(return_value=0)
        image, error = nav.refresh_environment(1)
        self.assertIsNone(error)
        self.assertIsNotNone(image)
        self.assertEqual(session.controller.clicks, [(672, 984)])

    def test_environment_priority_recheck_stops_if_target_changed(self):
        nav = self.navigator([])
        nav.texts.side_effect = [["投资环境"], ["其他"]]
        result = nav.choose_environment(2, expected="经济过热")
        self.assertFalse(result["input_sent"])
        self.assertIn("已变化", result["message"])
        nav.click.assert_not_called()

    def test_previous_refresh_does_not_count_as_selection_input(self):
        nav = self.navigator([])
        nav.clicked = True
        nav.texts.side_effect = [["投资环境"], ["目标"], ["其他"], ["第三项"]]
        nav.choose_environment = Mock(return_value={"result": "uncertain", "input_sent": False,
                                                     "message": "目标已变化"})
        result = nav.run(targets=["目标"])
        self.assertFalse(result["input_sent"])
        nav.choose_environment.assert_called_once_with(1, expected="目标")

    def test_environment_choice_confirms_then_waits_and_dismisses_intro(self):
        nav = self.navigator([])
        nav.wait_text = Mock()
        steps = Mock()
        steps.attach_mock(nav.wait_text, "wait_text")
        steps.attach_mock(nav.click, "click")
        steps.attach_mock(nav.session.capture, "capture")
        with patch("flow.navigation.sleep") as sleep:
            steps.attach_mock(sleep, "sleep")
            result = nav.run(2)
        self.assertEqual(result["option"], 2)
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screenshot"], "test.png")
        self.assertEqual(steps.mock_calls, [
            call.wait_text((850, 65, 240, 75), "投资环境"),
            call.click(960, 530),
            call.wait_text((770, 950, 385, 75), "确认"),
            call.click(960, 984),
            call.sleep(4),
            call.click(100, 1000),
            call.capture(),
        ])

    def test_environment_confirm_failure_stops_before_dismissing_intro(self):
        from game.input import InputUncertain
        nav = self.navigator([])
        nav.wait_text = Mock()
        nav.click.side_effect = [None, InputUncertain("确认点击失败")]
        with patch("flow.navigation.sleep") as sleep:
            with self.assertRaisesRegex(InputUncertain, "确认点击失败"):
                nav.run(2)
        sleep.assert_not_called()
        self.assertEqual(nav.click.call_args_list, [call(960, 530), call(960, 984)])
        nav.session.capture.assert_not_called()

    def test_blue_sea_confirms_revealed_environment_once(self):
        nav = self.navigator([])
        nav.wait_text = Mock(return_value="menu")
        nav.texts = Mock(return_value=["蓝海"])
        nav.capture_image.side_effect = ["reveal", "board"]
        nav.tasker = Mock()
        job = nav.tasker.post_task.return_value.wait.return_value
        job.succeeded = True
        job.get.return_value = Mock(nodes=[Mock(name="ConfirmRandomEnvironment", completed=True)])
        with patch("flow.navigation.sleep") as sleep, patch("screens.environment.random_reveal", return_value=["特权阶级", "装备"]):
            result = nav.run(1)
        self.assertEqual(result["random_environment"], ["特权阶级", "装备"])
        self.assertTrue(result["pipeline"]["succeeded"])
        self.assertIn(call(3), sleep.call_args_list)
        self.assertEqual(nav.click.call_args_list, [call(440, 530), call(960, 984)])
        nav.tasker.post_task.assert_called_once()
        nav.session.save_image.assert_called_once_with("board")

    def test_blue_sea_unconfirmed_reveal_stops_before_second_confirmation(self):
        nav = self.navigator([])
        nav.wait_text = Mock(return_value="menu")
        nav.texts = Mock(return_value=["蓝海"])
        nav.tasker = Mock()
        with patch("flow.navigation.sleep"), patch("screens.environment.random_reveal", return_value=None):
            result = nav.run(1)
        self.assertIn("随机环境页面待确认", result["message"])
        self.assertTrue(result["input_sent"])
        self.assertEqual(nav.click.call_args_list, [call(440, 530), call(960, 984)])
        nav.tasker.post_task.assert_not_called()

    def test_environment_reads_selected_card_title_before_clicking(self):
        nav = self.navigator([])
        nav.wait_text = Mock(return_value="menu")
        nav.texts = Mock(return_value=[])
        result = nav.run(3)
        nav.texts.assert_called_once_with("menu", (1255, 380, 450, 34))
        self.assertEqual(result["message"], "投资环境名称待确认")
        self.assertFalse(result["input_sent"])
        nav.click.assert_not_called()
        nav.session.save_image.assert_called_once_with("menu")

    def test_random_environment_reveal_is_distinct_from_three_card_menu(self):
        reader = Preparation()
        self.addCleanup(reader.close)
        reader.load_ocr()
        fixtures = Path(__file__).parent / "fixtures" / "environment"
        for name, expected in (("blue-sea-menu.webp", False), ("random-reveal.webp", True)):
            with self.subTest(frame=name), Image.open(fixtures / name) as source:
                image = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
                texts = lambda frame, roi: [item["text"] for item in reader.text_boxes(frame, "投资环境", roi)]
                result = random_reveal(image, texts)
                self.assertEqual(result is not None, expected)
                if expected:
                    self.assertIn("特权阶级", result)

    def test_blue_sea_saved_frames_through_navigation_pipeline(self):
        fixtures = Path(__file__).parent / "fixtures" / "environment"
        def frame(name):
            with Image.open(fixtures / f"{name}.webp") as source:
                return np.asarray(source.convert("RGB"))[:, :, ::-1].copy()

        class Replay(ImageController):
            def __init__(self):
                super().__init__(frame("blue-sea-menu"))
                self.frames = iter(("blue-sea-menu", "random-reveal", "random-reveal", "intro"))
                self.clicks = []

            def click(self, x, y):
                self.clicks.append((x, y))
                self.image = frame(next(self.frames))
                return True

            def touch_down(self, contact, x, y, pressure):
                return self.click(x, y)

            def touch_up(self, contact):
                return True

        session = Mock(stopping=False)
        session.controller = Replay()
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.save_image.return_value = {"screenshot": "replay.png"}
        nav = Navigator(session)
        with patch("flow.navigation.sleep"):
            result = nav.run(1)
        self.assertTrue(result["pipeline"]["succeeded"], result)
        self.assertIn("特权阶级", result["random_environment"])
        self.assertEqual(session.controller.clicks, [(440, 530), (960, 984), (960, 390), (960, 984)])


if __name__ == "__main__":
    unittest.main()
