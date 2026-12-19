"""出战识别、等待时限与输入结果测试。"""

import unittest
from pathlib import Path
from threading import Lock
from unittest.mock import Mock, call, patch

import numpy as np
from PIL import Image

from screens.battle import (Battle, CONTINUE_BUTTON, LIMIT_CONFIRM, Monitor, PROGRESS, START, continue_battle, finish,
                            limit_warning, start, settlement_details)
from screens.preparation import Preparation
from game.input import InputUncertain
from service import ROUTES, Session


class BattleReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = Battle.__new__(Battle)
        self.preparation = Mock()
        self.image = np.zeros((1080, 1920, 3), dtype="uint8")

    def scores(self, **values):
        self.reader.score = Mock(side_effect=lambda image, name, roi: values.get(name[:-4], 0.2))

    def test_saved_victory_screen_reads_result_and_health(self):
        path = Path(__file__).parent / "fixtures" / "battle" / "victory.png"
        with Image.open(path) as source:
            image = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        preparation = Preparation()
        self.addCleanup(preparation.close)
        self.assertEqual(settlement_details(image, preparation),
                         {"outcome": "victory", "title": "挑战成功", "health": 75})

    def test_unrecognized_settlement_does_not_invent_outcome_or_health(self):
        preparation = Mock()
        preparation.text.side_effect = ["其他标题", ""]
        self.assertEqual(settlement_details(self.image, preparation),
                         {"outcome": "unknown", "title": "其他标题", "health": None})

    def test_plane_end_title_is_reported_without_claiming_victory(self):
        preparation = Mock()
        preparation.text.side_effect = ["挑战结束", "小队生命值1"]
        self.assertEqual(settlement_details(self.image, preparation),
                         {"outcome": "unknown", "title": "挑战结束", "health": 1})

    def test_flag_intro_or_ending_confirms_entry(self):
        for marker in ("flag", "intro", "ending"):
            with self.subTest(marker=marker):
                self.scores(**{marker: 0.9})
                result = self.reader.recognize(self.image)
                self.assertEqual(result["screen"], "战斗")
                self.assertEqual(result["result"], "success")
                self.assertTrue(all(c.args[0] is self.image for c in self.reader.score.call_args_list))

    def test_entry_without_either_marker_remains_uncertain(self):
        self.scores(flag=0.89, intro=0.89)
        self.assertEqual(self.reader.recognize(self.image)["result"], "uncertain")

    def test_continue_button_takes_priority_at_entry(self):
        self.scores(**{"continue": 0.9, "flag": 1, "intro": 1, "ending": 1})
        result = self.reader.recognize(self.image)
        self.assertEqual(result["screen"], "本场结算")
        self.assertEqual(self.reader.score.call_count, 1)

    def test_size_is_checked_before_matching(self):
        self.reader.score = Mock()
        with self.assertRaisesRegex(ValueError, "1920×1080"):
            self.reader.recognize(self.image[:720, :1280])
        self.reader.score.assert_not_called()

    def test_preparation_failure_stops_before_button_ocr(self):
        self.reader.score = Mock()
        with patch("screens.battle.preparation_page", return_value={"result": "uncertain", "screen": "未知"}):
            self.assertEqual(self.reader.ready(self.image, self.preparation)["result"], "failed")
        self.reader.score.assert_not_called()
        self.preparation.action_button.assert_not_called()

    def test_start_button_requires_visible_text(self):
        self.reader.score = Mock()
        self.preparation.action_button.return_value = {"button_text": "", "next_action": None}
        with patch("screens.battle.preparation_page", return_value={"result": "success", "screen": "备战"}):
            result = self.reader.ready(self.image, self.preparation)
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["button_text"], "")
        self.reader.score.assert_not_called()
        self.preparation.action_button.assert_called_once_with(self.image)

    def test_buff_button_names_do_not_need_templates_or_a_name_list(self):
        self.reader.score = Mock()
        self.preparation.health.return_value = 80
        for text in ("出战", "任意增益修改的文字", "Go!"):
            self.preparation.action_button.return_value = {
                "button_text": text, "next_action": "start-battle" if text == "出战" else None}
            with self.subTest(text=text), patch("screens.battle.preparation_page",
                                                return_value={"result": "success", "screen": "备战"}):
                result = self.reader.ready(self.image, self.preparation)
            self.assertEqual(result["result"], "success")
            self.assertEqual(result["button_text"], text)
            self.assertEqual(result["health"], 80)
        self.assertTrue(all(call.args[0] is self.image for call in self.preparation.health.call_args_list))
        self.reader.score.assert_not_called()

    def test_known_main_character_entry_is_not_clicked_as_battle(self):
        self.preparation.action_button.return_value = {"button_text": "选择主角", "next_action": "protagonist-open"}
        with patch("screens.battle.preparation_page", return_value={"result": "success", "screen": "备战"}):
            result = self.reader.ready(self.image, self.preparation)
        self.assertEqual(result["result"], "failed")
        self.assertEqual(result["next_action"], "protagonist-open")

    def test_image_controller_connection_failure_is_reported(self):
        with patch("screens.battle.ImageController") as controller:
            controller.return_value.post_connection.return_value.wait.return_value.succeeded = False
            with self.assertRaisesRegex(RuntimeError, "图片控制器连接失败"):
                Battle()


class BattleOperationTests(unittest.TestCase):
    def test_limit_warning_reads_saved_confirmation_frame(self):
        path = Path(__file__).parent / "fixtures" / "battle" / "limit-warning.png"
        with Image.open(path) as source:
            image = np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        reader = Preparation()
        self.addCleanup(reader.close)
        self.assertTrue(limit_warning(image, reader))

    def setUp(self):
        self.now = 0.0
        self.captures = []
        self.session = Mock()
        self.session.save_image.side_effect = lambda image: {"screenshot": f"{image}.png"}
        self.job = self.session.controller.post_screencap.return_value.wait.return_value
        self.job.succeeded = True
        self.job.get.side_effect = self.frame
        self.session.controller.post_click.return_value.wait.return_value.succeeded = True
        self.reader = Mock()
        self.reader.ready.return_value = {"result": "success", "screen": "备战", "node": "1-1", "health": 80}
        self.reader.recognize.return_value = {"result": "uncertain", "screen": "未知"}
        self.clock_patch = patch("screens.battle.monotonic", side_effect=lambda: self.now)
        self.sleep_patch = patch("screens.battle.sleep", side_effect=self.advance)
        self.clock_patch.start()
        self.sleep = self.sleep_patch.start()
        self.warning_patch = patch("screens.battle.limit_warning", return_value=False)
        self.warning = self.warning_patch.start()
        self.addCleanup(self.clock_patch.stop)
        self.addCleanup(self.sleep_patch.stop)
        self.addCleanup(self.warning_patch.stop)

    def advance(self, seconds):
        self.now += seconds

    def frame(self):
        self.captures.append(self.now)
        return f"frame-{len(self.captures)}"

    def test_first_observation_waits_two_seconds_and_clicks_once(self):
        self.reader.recognize.return_value = {"result": "success", "screen": "战斗"}
        result = start(self.session, self.reader)
        self.assertEqual(result["screen"], "战斗")
        self.assertEqual(result["screenshot"], "frame-2.png")
        self.assertEqual(self.captures, [0, 2])
        self.sleep.assert_called_once_with(2)
        self.session.controller.post_click.assert_called_once_with(*START)
        self.session.save_image.assert_called_once_with("frame-2")
        self.reader.ready.assert_called_once_with("frame-1", self.session.preparation_reader.return_value)
        self.reader.update_receipt.assert_called_once_with(self.reader.ready.return_value)
        self.reader.start_receipt.assert_called_once_with("1-1", 80)
        self.reader.confirm_start.assert_called_once_with()
        self.assertLess(self.reader.method_calls.index(call.start_receipt("1-1", 80)),
                        self.reader.method_calls.index(call.confirm_start()))
        self.assertLess(self.reader.method_calls.index(call.confirm_start()),
                        self.reader.method_calls.index(call.begin(self.reader.recognize.return_value)))
        self.assertLess(self.reader.method_calls.index(call.update_receipt(self.reader.ready.return_value)),
                        self.reader.method_calls.index(call.start_receipt("1-1", 80)))

    def test_timeout_stops_at_ten_seconds_with_five_checks(self):
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "uncertain")
        self.assertTrue(result["needs_ai"])
        self.assertEqual(result["screenshot"], "frame-6.png")
        self.assertEqual(self.captures, [0, 2, 4, 6, 8, 10])
        self.assertEqual(self.reader.recognize.call_count, 5)
        self.assertEqual(self.warning.call_count, 5)
        self.session.controller.post_click.assert_called_once_with(*START)
        self.session.controller.post_click_key.assert_not_called()
        self.session.save_image.assert_called_once_with("frame-6")
        self.reader.confirm_start.assert_not_called()

    def test_final_wait_uses_remaining_budget(self):
        def recognize(image):
            self.now += 0.25
            return {"result": "uncertain", "screen": "未知"}
        self.reader.recognize.side_effect = recognize
        start(self.session, self.reader)
        self.assertEqual(self.captures, [0, 2, 4.25, 6.5, 8.75, 10])
        self.assertEqual(self.sleep.call_args_list, [call(2), call(2), call(2), call(2), call(1)])

    def test_tenth_second_match_is_accepted(self):
        self.reader.recognize.side_effect = [{"result": "uncertain", "screen": "未知"}] * 4 + [
            {"result": "success", "screen": "战斗"}]
        self.assertEqual(start(self.session, self.reader)["result"], "success")
        self.assertEqual(self.now, 10)

    def test_out_of_limit_warning_is_confirmed_once_then_waits(self):
        self.warning.side_effect = [True, False, False]
        self.reader.recognize.side_effect = [{"result": "uncertain", "screen": "未知"}] * 2 + [
            {"result": "success", "screen": "战斗"}]
        result = start(self.session, self.reader)
        self.assertEqual(result["screen"], "战斗")
        self.assertEqual(self.session.controller.post_click.call_args_list,
                         [call(*START), call(*LIMIT_CONFIRM)])
        self.reader.confirm_start.assert_called_once_with()
        self.assertEqual(self.now, 6)

    def test_persistent_warning_confirms_once_and_times_out(self):
        self.warning.return_value = True
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("确认人数后 10 秒", result["message"])
        self.assertEqual(self.session.controller.post_click.call_args_list,
                         [call(*START), call(*LIMIT_CONFIRM)])
        self.assertEqual(result["screenshot"], "frame-7.png")

    def test_limit_confirm_click_failure_is_uncertain(self):
        self.warning.return_value = True
        self.session.controller.post_click.side_effect = [
            Mock(**{"wait.return_value.succeeded": True}),
            Mock(**{"wait.return_value.succeeded": False})]
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("InputUncertain", result["message"])

    def test_settlement_can_arrive_before_battle_match(self):
        self.reader.recognize.return_value = {"result": "success", "screen": "本场结算", "needs_ai": True}
        result = start(self.session, self.reader)
        self.assertEqual(result["screen"], "本场结算")
        self.assertEqual(result["result"], "success")
        self.reader.confirm_start.assert_not_called()

    def test_unconfirmed_preparation_sends_no_input(self):
        self.reader.ready.return_value = {"result": "failed", "screen": "未知"}
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "failed")
        self.session.controller.post_click.assert_not_called()
        self.reader.recognize.assert_not_called()
        self.sleep.assert_not_called()

    def test_click_failure_returns_last_observation(self):
        self.session.controller.post_click.return_value.wait.return_value.succeeded = False
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("InputUncertain", result["message"])
        self.assertEqual(result["screenshot"], "frame-1.png")
        self.assertEqual(self.captures, [0])
        self.sleep.assert_not_called()
        self.session.controller.post_click.assert_called_once()
        self.reader.start_receipt.assert_called_once_with("1-1", 80)

    def test_capture_failure_before_click_is_reported(self):
        self.job.succeeded = False
        with self.assertRaisesRegex(RuntimeError, "截图失败"):
            start(self.session, self.reader)
        self.session.controller.post_click.assert_not_called()

    def test_button_ocr_error_before_click_propagates_without_input(self):
        self.reader.ready.side_effect = RuntimeError("备战 OCR 详情缺失：右侧行动按钮")
        with self.assertRaisesRegex(RuntimeError, "OCR 详情缺失"):
            start(self.session, self.reader)
        self.session.controller.post_click.assert_not_called()
        self.reader.recognize.assert_not_called()

    def test_capture_failure_after_click_is_uncertain(self):
        self.job.get.side_effect = ["before", RuntimeError("截图数据出错")]
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("RuntimeError: 截图数据出错", result["message"])
        self.assertEqual(result["screenshot"], "before.png")
        self.session.controller.post_click.assert_called_once()

    def test_recognition_error_after_click_preserves_context(self):
        self.reader.recognize.side_effect = ValueError("画面尺寸改变")
        result = start(self.session, self.reader)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("ValueError: 画面尺寸改变", result["message"])
        self.assertEqual(result["screenshot"], "frame-2.png")

    def test_save_error_after_click_is_uncertain(self):
        self.reader.recognize.return_value = {"result": "success", "screen": "战斗"}
        self.session.save_image.side_effect = OSError("截图写入出错")
        with self.assertRaisesRegex(InputUncertain, "OSError"):
            start(self.session, self.reader)
        self.session.controller.post_click.assert_called_once()

    def test_session_caches_reader(self):
        session = Session(1, "framepool")
        with patch("screens.battle.Battle") as reader, patch("screens.battle.start") as execute:
            session.start_battle()
            session.start_battle()
        reader.assert_called_once_with()
        self.assertEqual(execute.call_args_list, [call(session, reader.return_value)] * 2)


class BattleFinishTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.reader = Mock()
        self.session.save_image.return_value = {"screenshot": "settlement.png"}
        self.session.controller.post_click.return_value.wait.return_value.succeeded = True
        self.result = {"result": "success", "screen": "备战", "screenshot": "prepared.png", "slots": {}}
        self.session.enter_preparation.return_value = self.result
        self.sleep = patch("screens.battle.sleep").start()
        patch("screens.battle.settlement_details", return_value={"outcome": "victory", "health": 75}).start()
        self.addCleanup(patch.stopall)

    def test_continue_clicks_once_waits_eight_seconds_then_hands_off(self):
        result = finish(self.session, self.reader, "settlement")
        self.session.controller.post_click.assert_called_once_with(*CONTINUE_BUTTON)
        self.sleep.assert_not_called()
        self.session.enter_preparation.assert_called_once_with(delay=8, stop_at_entry=False)
        self.assertEqual(result["screenshot"], "prepared.png")
        self.assertEqual(result["action"], "continue-battle")
        self.assertEqual(self.reader.begin.call_args_list, [
            call({"result": "success", "screen": "等待备战"}), call(result)])

    def test_preparation_confirmation_failure_does_not_repeat_continue(self):
        self.session.enter_preparation.return_value = {"result": "uncertain", "screen": "未知"}
        self.assertEqual(finish(self.session, self.reader, "settlement")["result"], "uncertain")
        self.session.controller.post_click.assert_called_once()
        self.session.enter_preparation.assert_called_once()

    def test_click_failure_stops_and_preserves_settlement_context(self):
        self.session.controller.post_click.return_value.wait.return_value.succeeded = False
        result = finish(self.session, self.reader, "settlement")
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("InputUncertain", result["message"])
        self.assertEqual(result["screenshot"], "settlement.png")
        self.session.enter_preparation.assert_not_called()
        self.sleep.assert_not_called()

    def test_manual_continue_checks_current_button_before_input(self):
        self.reader.recognize.return_value = {"result": "uncertain", "screen": "未知"}
        with patch("screens.battle.capture", return_value="current"):
            result = continue_battle(self.session, self.reader)
        self.assertEqual(result["result"], "failed")
        self.reader.recognize.assert_called_once_with("current")
        self.session.controller.post_click.assert_not_called()
        self.reader.confirm_end.assert_not_called()

    def test_manual_continue_records_end_after_recognition(self):
        self.reader.recognize.return_value = {"result": "success", "screen": "本场结算"}
        with patch("screens.battle.capture", return_value="current"), \
                patch("screens.battle.finish", return_value={"result": "success"}):
            continue_battle(self.session, self.reader)
        self.reader.confirm_end.assert_called_once_with()
        self.assertLess(self.reader.method_calls.index(call.recognize("current")),
                        self.reader.method_calls.index(call.confirm_end()))


class BattleStateTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.reader = Battle.__new__(Battle)
        self.reader.state_lock = Lock()
        self.reader.state = {"result": "uncertain", "screen": "未知"}
        self.reader.check_after = None
        self.reader.active_battle = None
        self.reader.latest_battle = None
        self.reader.started_at = None
        self.reader.ended_at = None
        self.image = np.zeros((1080, 1920, 3), dtype="uint8")
        self.reader.score = Mock(return_value=0.2)
        timer = patch("screens.battle.monotonic", side_effect=lambda: self.now)
        timer.start()
        self.addCleanup(timer.stop)
        self.reader.begin({"result": "success", "screen": "战斗"})

    def observe_at(self, now):
        self.now = now
        return self.reader.observe(self.image)

    def test_hidden_flag_keeps_battle_until_five_seconds(self):
        for now in (2, 4):
            result = self.observe_at(now)
            self.assertEqual(result["screen"], "战斗")
            self.assertEqual(result["result"], "success")
        self.assertTrue(all(c.args[1] == "flag.png" for c in self.reader.score.call_args_list))
        self.reader.score.side_effect = [0.2, 0.95]
        result = self.observe_at(5)
        self.assertEqual(result["screen"], "本场结算")
        self.assertTrue(result["needs_ai"])
        self.assertEqual(self.reader.current()["screen"], "本场结算")
        self.assertTrue(all(c.args[0] is self.image for c in self.reader.score.call_args_list))

    def test_visible_flag_restarts_window(self):
        self.reader.score.return_value = 0.95
        self.observe_at(4)
        self.reader.score.return_value = 0.2
        self.reader.score.reset_mock()
        self.observe_at(8)
        self.assertEqual(self.reader.score.call_count, 1)
        self.reader.score.side_effect = [0.2, 0.95]
        self.assertEqual(self.observe_at(9)["screen"], "本场结算")

    def test_missing_continue_starts_another_five_second_window(self):
        self.assertEqual(self.observe_at(5)["screen"], "战斗")
        self.assertEqual(self.reader.score.call_count, 2)
        self.reader.score.reset_mock()
        for now in (7, 9):
            self.observe_at(now)
        self.assertEqual(self.reader.score.call_count, 2)
        self.reader.score.side_effect = [0.2, 0.95]
        self.assertEqual(self.observe_at(10)["screen"], "本场结算")

    def test_flag_takes_priority_during_monitoring(self):
        self.reader.score.return_value = 0.95
        self.assertEqual(self.observe_at(5)["screen"], "战斗")
        self.reader.score.assert_called_once()

    def test_final_poll_uses_window_remainder(self):
        self.observe_at(4)
        self.assertEqual(self.reader.next_delay(), 1)
        self.observe_at(5)
        self.assertEqual(self.reader.next_delay(), 2)

    def test_monitor_error_publishes_context(self):
        self.reader.fail(RuntimeError("识别详情缺失"))
        result = self.reader.current()
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screen"], "未知")
        self.assertIn("RuntimeError: 识别详情缺失", result["message"])

    def test_progress_keeps_last_reading_and_resets_for_next_battle(self):
        self.reader.start_receipt("1-7", 80)
        preparation = Mock()
        preparation.text_boxes.side_effect = [[{"text": "1-70%"}],
                                              [{"text": "101%"}, {"text": "73"}],
                                              [{"text": " 66％ "}]]
        self.reader.sample_progress(self.image, preparation, hwnd=1)
        self.assertEqual(self.reader.active_battle["last_progress_percent"], 0)
        self.now = 1
        self.reader.sample_progress(self.image, preparation, hwnd=1)
        self.now = 2
        self.reader.sample_progress(self.image, preparation, hwnd=1)
        self.assertEqual(self.reader.active_battle["last_progress_percent"], 0)
        self.now = 4
        self.reader.sample_progress(self.image, preparation, hwnd=1)
        self.reader.confirm_end()
        self.now = 6
        self.reader.sample_progress(self.image, preparation, hwnd=1)
        self.assertEqual(preparation.text_boxes.call_count, 3)
        self.reader.settlement_receipt("first.png", "victory", 75)
        self.assertEqual(self.reader.receipt()["last_progress_percent"], 66)
        self.reader.start_receipt("1-8", 75)
        self.reader.settlement_receipt("next.png", "unknown", None)
        self.assertIsNone(self.reader.receipt()["last_progress_percent"])

    def test_progress_ocr_failure_logs_once_and_preserves_battle_monitoring(self):
        self.reader.start_receipt("1-7", 80)
        preparation = Mock()
        preparation.text_boxes.side_effect = [[{"text": "13%"}], RuntimeError("OCR 详情缺失")]
        self.reader.sample_progress(self.image, preparation, hwnd=1)
        with self.assertLogs("cw", level="WARNING") as logs:
            for now in (2, 4):
                self.now = now
                self.reader.sample_progress(self.image, preparation, hwnd=1)
        self.assertEqual(preparation.text_boxes.call_count, 2)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("event=battle-progress", logs.output[0])
        self.assertIn("node='1-7'", logs.output[0])
        self.assertIn("error_type='RuntimeError' error='OCR 详情缺失'", logs.output[0])
        self.reader.score.side_effect = [0.2, 0.95]
        self.assertEqual(self.observe_at(5)["screen"], "本场结算")
        self.reader.settlement_receipt("first.png", "victory", 75)
        self.assertEqual(self.reader.receipt()["last_progress_percent"], 13)

    def test_duration_uses_first_confirmed_times_and_resets_for_next_battle(self):
        self.reader.start_receipt("1-1", 80)
        self.now = 2
        self.reader.confirm_start()
        self.now = 32.46
        self.reader.confirm_end()
        self.now = 40
        self.reader.confirm_end()
        self.reader.settlement_receipt("first.png", "victory", 80)
        self.assertEqual(self.reader.receipt()["duration_seconds"], 30.5)
        self.reader.settlement_receipt("second.png", "victory", 80)
        self.assertEqual(self.reader.receipt()["duration_seconds"], 30.5)
        self.reader.start_receipt("1-2", 80)
        self.reader.confirm_end()
        self.reader.settlement_receipt("next.png", "victory", 80)
        self.assertIsNone(self.reader.receipt()["duration_seconds"])

    def test_monitor_interruption_discards_incomplete_duration(self):
        self.reader.start_receipt("1-1", 80)
        self.reader.confirm_start()
        self.reader.fail(RuntimeError("截图失败"))
        self.reader.confirm_end()
        self.reader.settlement_receipt("manual.png", "unknown", None)
        self.assertIsNone(self.reader.receipt()["duration_seconds"])

    def test_failure_after_end_keeps_confirmed_duration(self):
        self.reader.start_receipt("1-1", 80)
        self.reader.confirm_start()
        self.now = 12
        self.reader.confirm_end()
        self.reader.fail(RuntimeError("结算读取失败"))
        self.reader.settlement_receipt("manual.png", "unknown", None)
        self.assertEqual(self.reader.receipt()["duration_seconds"], 12.0)

    def test_manual_settlement_after_completed_battle_does_not_reuse_time(self):
        self.reader.start_receipt("1-1", 80)
        self.reader.confirm_start()
        self.now = 12
        self.reader.confirm_end()
        self.reader.settlement_receipt("first.png", "victory", 80)
        self.reader.end_battle()
        self.reader.confirm_end()
        self.reader.settlement_receipt("manual.png", "unknown", None)
        self.assertIsNone(self.reader.receipt()["duration_seconds"])

    def test_receipt_waits_for_next_preparation_and_records_net_health_change(self):
        self.reader.start_receipt("1-1", 80)
        self.reader.settlement_receipt("settlement.png", "unknown", None)
        self.reader.update_receipt({"screen": "遭遇"})
        receipt = self.reader.receipt()
        self.assertEqual((receipt["node"], receipt["outcome"], receipt["health_before"]), ("1-1", "unknown", 80))
        self.assertEqual(receipt["settlement_screenshot"], "settlement.png")
        self.assertTrue(receipt["awaiting_health"])
        self.reader.update_receipt({"screen": "备战", "node": "1-2", "health": 84})
        receipt = self.reader.receipt()
        self.assertEqual((receipt["health_after"], receipt["health_change"]), (84, 4))
        self.assertEqual(receipt["health_after_source"], "preparation")
        self.assertFalse(receipt["awaiting_health"])

    def test_missing_health_is_not_assigned_to_previous_battle(self):
        self.reader.start_receipt("1-1", 80)
        self.reader.settlement_receipt("settlement.png", "unknown", None)
        self.reader.update_receipt({"screen": "备战", "node": "1-2", "health": None})
        self.assertIsNone(self.reader.receipt()["health_after"])
        self.reader.start_receipt("1-2", 75)
        self.reader.update_receipt({"screen": "备战", "node": "1-3", "health": 70})
        self.assertIsNone(self.reader.receipt()["health_after"])
        self.reader.settlement_receipt("second.png", "unknown", None)
        self.reader.update_receipt({"screen": "备战", "node": "1-3", "health": 70})
        self.assertEqual(self.reader.receipt()["health_change"], -5)
        self.assertEqual(self.reader.receipt()["node"], "1-2")
        self.assertEqual(self.reader.receipt()["settlement_screenshot"], "second.png")

    def test_same_node_preparation_after_settlement_supplies_health(self):
        self.reader.start_receipt("1-1", 80)
        self.reader.settlement_receipt("settlement.png", "unknown", None)
        self.reader.update_receipt({"screen": "备战", "node": "1-1", "health": 74})
        self.assertEqual(self.reader.receipt()["health_change"], -6)

    def test_missing_final_health_cannot_be_filled_by_next_game(self):
        self.reader.start_receipt("3-7", 80)
        self.reader.settlement_receipt("settlement.png", "victory", None, final=True)
        self.reader.final_health(None)
        self.reader.update_receipt({"screen": "备战", "node": "1-1", "health": 100})
        self.assertIsNone(self.reader.receipt()["health_after"])
        self.assertFalse(self.reader.receipt()["awaiting_health"])

    def test_manual_settlement_without_start_retains_unknown_before(self):
        self.reader.settlement_receipt("settlement.png", "unknown", None)
        self.reader.update_receipt({"screen": "备战", "node": "1-3", "health": 70})
        self.assertIsNone(self.reader.receipt()["health_before"])
        self.assertIsNone(self.reader.receipt()["health_change"])
        self.assertEqual(self.reader.receipt()["health_after"], 70)

    def test_settlement_health_is_not_replaced_by_later_preparation(self):
        self.reader.start_receipt("1-7", 80)
        self.reader.settlement_receipt("settlement.png", "victory", 75)
        self.reader.update_receipt({"screen": "备战", "node": "1-8", "health": 85})
        receipt = self.reader.receipt()
        self.assertEqual((receipt["outcome"], receipt["health_after"], receipt["health_change"]),
                         ("victory", 75, -5))
        self.assertEqual(receipt["health_after_source"], "settlement")
        self.assertEqual(receipt["next_screen"], "备战")


class BattleReceiptIntegrationTests(unittest.TestCase):
    def test_monitor_samples_saved_progress_on_existing_capture(self):
        session = Session(1, "framepool")
        session.controller = Mock()
        session.preparation = preparation = Preparation()
        self.addCleanup(preparation.close)
        preparation.load_ocr()
        session.battle = reader = Battle()
        reader.score = Mock(return_value=0.95)
        reader.start_receipt("1-7", 80)
        reader.begin({"screen": "战斗"})
        session.overlay = overlay = Mock()
        image = np.zeros((1080, 1920, 3), dtype="uint8")
        x, y, width, height = PROGRESS
        with Image.open(Path(__file__).parent / "fixtures" / "battle" / "progress-13.png") as source:
            image[y:y + height, x:x + width] = np.asarray(source.convert("RGB"))[:, :, ::-1]
        job = session.controller.post_screencap.return_value.wait.return_value
        job.get.return_value = image
        monitor = Monitor.__new__(Monitor)
        monitor.session = session
        monitor.reader = reader
        with patch.object(session, "save_image") as save_image:
            monitor.tick()
        session.controller.post_screencap.assert_called_once()
        save_image.assert_not_called()
        overlay.mark.assert_called_once()
        frame, roi, label, kind = overlay.mark.call_args.args
        self.assertEqual((frame.width, frame.height, roi, label, kind), (1920, 1080, PROGRESS, "战斗进度", "ocr"))
        reader.settlement_receipt("settlement.png", "victory", 80)
        self.assertEqual(ROUTES["/battle-result"](session, {})["battle"]["last_progress_percent"], 13)

    def test_rechecking_settlement_after_uncertain_click_preserves_before(self):
        session = Session(1, "framepool")
        reader = Battle.__new__(Battle)
        reader.state_lock = Lock()
        reader.state = {"screen": "战斗"}
        reader.check_after = None
        reader.active_battle = None
        reader.latest_battle = None
        reader.started_at = None
        reader.ended_at = None
        session.battle = reader
        session.controller = Mock()
        session.controller.post_click.return_value.wait.return_value.succeeded = False
        session.save_image = Mock(side_effect=[{"screenshot": "first.png"}, {"screenshot": "second.png"}])
        reader.start_receipt("1-7", 90)
        with patch("screens.battle.settlement_details", side_effect=[
                {"outcome": "victory", "health": 75}, {"outcome": "unknown", "health": None}]):
            finish(session, reader, "first")
            finish(session, reader, "second")
        receipt = reader.receipt()
        self.assertEqual((receipt["node"], receipt["health_before"], receipt["health_after"]), ("1-7", 90, 75))
        self.assertEqual((receipt["outcome"], receipt["health_change"], receipt["settlement_screenshot"]),
                         ("victory", -15, "first.png"))

    def test_background_finish_then_observe_updates_receipt(self):
        session = Session(1, "framepool")
        reader = Battle.__new__(Battle)
        reader.state_lock = Lock()
        reader.state = {"screen": "战斗"}
        reader.check_after = None
        reader.active_battle = None
        reader.latest_battle = None
        session.battle = reader
        session.controller = Mock()
        session.controller.post_click.return_value.wait.return_value.succeeded = True
        session.save_image = Mock(return_value={"screenshot": "settlement.png"})
        session.preparation_flow = Mock()
        session.preparation_flow.enter.return_value = {"screen": "遭遇", "result": "success"}
        reader.start_receipt("1-7", 90)
        with patch("screens.battle.settlement_details", return_value={"outcome": "unknown", "health": None}):
            finish(session, reader, "settlement-frame")
        self.assertTrue(ROUTES["/battle-result"](session, {})["battle"]["awaiting_health"])
        session.run("observe", lambda: {"screen": "备战", "result": "success", "node": "1-8", "health": 92})
        receipt = ROUTES["/battle-result"](session, {})["battle"]
        self.assertEqual((receipt["node"], receipt["health_before"], receipt["health_after"]), ("1-7", 90, 92))
        self.assertEqual(receipt["health_change"], 2)
        self.assertEqual(receipt["settlement_screenshot"], "settlement.png")
        self.assertTrue(session.status()["battle_result_available"])

    def test_fresh_session_has_no_result(self):
        session = Session(1, "framepool")
        self.assertIsNone(ROUTES["/battle-result"](session, {})["battle"])
        self.assertFalse(session.status()["battle_result_available"])


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.session = Session(1, "framepool")
        self.session.controller = Mock()
        self.job = self.session.controller.post_screencap.return_value.wait.return_value
        self.job.succeeded = True
        self.job.get.return_value = "frame"
        self.reader = Mock()
        self.reader.current.return_value = {"screen": "战斗"}
        self.reader.observe.return_value = {"screen": "战斗"}
        self.reader.next_delay.return_value = 1
        self.monitor = Monitor.__new__(Monitor)
        self.monitor.session = self.session
        self.monitor.reader = self.reader

    def test_tick_uses_operation_lock_and_leaves_it_free(self):
        self.assertEqual(self.monitor.tick(), 1)
        self.reader.observe.assert_called_once_with("frame")
        self.assertTrue(self.session.operation_lock.acquire(blocking=False))
        self.session.operation_lock.release()

    def test_monitor_release_wakes_only_waiting_collection(self):
        self.session.collector = worker = Mock()
        self.reader.current.return_value = {"screen": "备战"}
        worker.state = "waiting"
        self.monitor.tick()
        worker.wake.assert_called_once()
        worker.wake.reset_mock()
        worker.state = "paused"
        self.monitor.tick()
        worker.wake.assert_not_called()

    def test_background_recognition_reports_regions_to_enabled_overlay(self):
        from recognition_debug import mark_region

        self.session.overlay = observer = Mock()
        self.job.get.return_value = np.zeros((1080, 1920, 3), dtype=np.uint8)
        def observe(image):
            mark_region(image, (35, 0, 100, 65), "flag.png", "template")
            return {"screen": "战斗"}
        self.reader.observe.side_effect = observe
        self.assertEqual(self.monitor.tick(), 1)
        observer.mark.assert_called_once()
        frame, roi, label, kind = observer.mark.call_args.args
        self.assertEqual((frame.width, frame.height), (1920, 1080))
        self.assertEqual((roi, label, kind), ((35, 0, 100, 65), "flag.png", "template"))
        observer.begin.assert_called_once()

    def test_cli_operation_skips_monitor_capture(self):
        with self.session.operation_lock:
            self.assertEqual(self.monitor.tick(), 2)
        self.session.controller.post_screencap.assert_not_called()
        self.reader.observe.assert_not_called()

    def test_preparation_stops_further_captures(self):
        self.reader.current.return_value = {"screen": "备战"}
        self.assertEqual(self.monitor.tick(), 2)
        self.session.controller.post_screencap.assert_not_called()

    def test_settlement_uses_verified_frame_and_serializes_entire_handoff(self):
        self.reader.observe.return_value = {"screen": "本场结算"}
        def handoff(image):
            self.assertEqual(image, "frame")
            self.assertTrue(self.session.operation_lock.locked())
            self.assertEqual(self.session.status()["status"], "busy")
            self.assertEqual(self.session.operation, "continue-battle")
            self.reader.current.return_value = {"screen": "备战"}
            return {"result": "uncertain", "screen": "备战", "message": "战后结果待核对"}
        self.session.finish_battle = Mock(side_effect=handoff)
        with self.assertLogs("cw", level="WARNING") as logs:
            self.monitor.tick()
        self.monitor.tick()
        self.session.finish_battle.assert_called_once_with("frame")
        self.session.controller.post_screencap.assert_called_once()
        self.assertIsNone(self.session.operation)
        self.assertFalse(self.session.operation_lock.locked())
        self.assertEqual(len(logs.records), 1)
        self.assertIn("operation='continue-battle' source='background'", logs.records[0].getMessage())
        self.assertIn("战后结果待核对", logs.records[0].getMessage())

    def test_changed_settlement_publishes_fresh_observation_without_input(self):
        self.reader.current.return_value = {"screen": "本场结算"}
        result = {"result": "uncertain", "screen": "未知"}
        self.reader.recognize.return_value = result
        self.session.finish_battle = Mock()
        self.monitor.tick()
        self.reader.begin.assert_called_once_with(result)
        self.session.finish_battle.assert_not_called()

    def test_capture_error_records_state_and_releases_lock(self):
        self.job.succeeded = False
        self.reader.fail.return_value = "战斗监测出错：RuntimeError: 战斗截图失败"
        with self.assertLogs("cw", level="WARNING") as logs:
            self.assertEqual(self.monitor.tick(), 2)
        self.assertIn("RuntimeError", self.session.error)
        self.reader.fail.assert_called_once()
        self.assertFalse(self.session.operation_lock.locked())
        self.assertEqual(len(logs.records), 1)
        self.assertIn("operation='battle-monitor' source='background'", logs.records[0].getMessage())

    def test_loop_uses_deadline_delay(self):
        self.monitor.stopped = Mock()
        self.monitor.stopped.wait.side_effect = [False, False, True]
        self.monitor.tick = Mock(side_effect=[1, 2])
        self.monitor.run()
        self.assertEqual(self.monitor.stopped.wait.call_args_list, [call(2), call(1), call(2)])

    def test_close_wakes_waiting_thread(self):
        self.reader.current.return_value = {"screen": "未知"}
        monitor = Monitor(self.session, self.reader)
        monitor.close()
        self.assertFalse(monitor.thread.is_alive())
        self.session.controller.post_screencap.assert_not_called()


class BattleSessionTests(unittest.TestCase):

    def test_idle_service_can_report_battle_stage(self):
        session = Session(1, "framepool")
        session.battle = Mock()
        session.battle.current.return_value = {"screen": "战斗"}
        self.assertEqual(session.status()["status"], "idle")
        self.assertEqual(session.status()["screen"], "战斗")

    def test_confirmed_start_launches_monitor_and_returns(self):
        session = Session(1, "framepool")
        session.battle = Mock()
        result = {"result": "success", "screen": "战斗"}
        with patch("screens.battle.start", return_value=result), patch("screens.battle.Monitor") as monitor:
            self.assertEqual(session.start_battle(), result)
            session.watch_battle()
        monitor.assert_called_once_with(session, session.battle)

    def test_uncertain_start_does_not_launch_monitor(self):
        session = Session(1, "framepool")
        session.battle = Mock()
        with patch("screens.battle.start", return_value={"result": "uncertain", "screen": "未知"}), \
                patch("screens.battle.Monitor") as monitor:
            session.start_battle()
        monitor.assert_not_called()


    def test_stop_signals_monitor(self):
        session = Session(1, "framepool")
        session.battle_monitor = Mock()
        session.stop()
        session.battle_monitor.stop.assert_called_once_with()


    def test_wrong_observation_command_keeps_battle_stage(self):
        session = Session(1, "framepool")
        session.battle = Mock()
        session.strategy = Mock()
        with patch("screens.strategy.StrategyOperation") as operation:
            result = {"result": "uncertain", "screen": "未知"}
            operation.return_value.execute.return_value = result
            operation.return_value.save.return_value = result
            session.investment_strategy()
        session.battle.begin.assert_not_called()




if __name__ == "__main__":
    unittest.main()
