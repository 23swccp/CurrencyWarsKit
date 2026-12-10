"""备战入场、确认重试与策略恢复测试。"""

import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import numpy as np
from PIL import Image

from game.input import InputUncertain
from flow.prepare import PreparationFlow
from service import Session
from game.slots import BLANK, SHOP_TOGGLE
from ocr import ImageController


def preparation(shop="closed"):
    return {"result": "success", "screen": "备战", "shop": shop}


def strategy(unknown=False):
    options = [{"name": "策略", "text": "效果", "refreshes_left": 1} for _ in range(3)]
    if unknown:
        options[0]["unknown"] = True
    return {"screen": "投资策略", "options": options, "needs_ai": True}


class ShopReplay(ImageController):
    def __init__(self, closed):
        super().__init__(closed)
        self.closed = closed
        self.clicks = []

    def click(self, x, y):
        self.clicks.append((x, y))
        self.image = self.closed
        return True

    def touch_down(self, contact, x, y, pressure):
        return self.click(x, y)

    def touch_up(self, contact):
        return True


class PreparationReplayTests(unittest.TestCase):
    def test_shop_open_after_sweep_replays_saved_supply_frames(self):
        directory = Path(__file__).parent / "fixtures" / "prepare"
        def frame(name):
            with Image.open(directory / f"supply-{name}.png") as source:
                return np.asarray(source.convert("RGB"))[:, :, ::-1].copy()
        closed, opened = frame("closed"), frame("open")
        session = Session(1, "framepool")
        session.controller = ShopReplay(closed)
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.save_image = Mock(return_value={"screenshot": "saved.png"})
        self.addCleanup(lambda: session.preparation_reader().close())
        with patch("flow.prepare.sweep", side_effect=lambda controller: setattr(controller, "image", opened)), \
                patch("flow.prepare.sleep"), \
                patch("flow.prepare.synthesize", side_effect=lambda session, image, inventory:
                      (image, inventory, {"result": "success", "completed": []}, False)):
            result = session.enter_preparation(closed)
        self.assertEqual((result["node"], result["shop"]), ("1-6", "closed"))
        self.assertNotIn("商店收起仍待确认", result.get("message", ""))
        self.assertEqual(session.controller.clicks, [SHOP_TOGGLE])


class PreparationFlowTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.save_image.side_effect = lambda image: {"screenshot": f"{image}.png"}
        self.session.controller.post_click.return_value.wait.return_value.succeeded = True
        self.job = self.session.controller.post_screencap.return_value.wait.return_value
        self.job.succeeded = True
        self.job.get.side_effect = [f"frame-{i}" for i in range(1, 20)]
        self.flow = PreparationFlow(self.session)
        self.flow.reader.score.return_value = 0
        self.flow.reader.action_button.return_value = {"next_action": None}
        self.session.supply_reader.return_value.page.return_value = False
        self.session.encounter_reader.return_value.page.return_value = False
        self.session.protagonist_reader.return_value.selection_page.return_value = False
        self.flow.reader.observe.return_value = {"result": "success", "slots": {"front_1": None}, "gold": 31,
                                                 "inventory": {}}
        self.strategy = self.session.strategy_reader.return_value
        self.strategy.page.return_value = False
        self.layout = patch("flow.preparation_scene.layout", return_value=preparation()).start()
        self.sleep = patch("flow.prepare.sleep").start()
        self.sweep = patch("flow.prepare.sweep").start()
        self.addCleanup(patch.stopall)

    def test_transition_retries_then_collects_and_reads_new_frame(self):
        self.layout.side_effect = [None, None, preparation(), preparation()]
        result = self.flow.enter()
        self.assertEqual(result["result"], "success")
        self.assertEqual(result["screenshot"], "frame-4.png")
        self.assertEqual(result["slots"], {"front_1": None})
        self.assertEqual(self.sleep.call_args_list, [call(2), call(2)])
        self.sweep.assert_called_once_with(self.session.controller)
        self.flow.reader.observe.assert_called_once_with("frame-4")
        self.assertEqual(result["gold"], 31)

    def test_stop_at_entry_preserves_hero_and_tea_break(self):
        for screen in ("选择主角", "幕后茶歇"):
            with self.subTest(screen=screen):
                scene = {"result": "success", "screen": screen, "stage": "entry", "node": "1-9"}
                self.flow.confirm = Mock(side_effect=lambda *args, **kwargs: setattr(self.flow, "image", "entry") or scene)
                self.flow.reader.observe.return_value = {"result": "success", "node": "1-9", "health": 75}
                result = self.flow.enter(stop_at_entry=True)
                self.assertEqual((result["screen"], result["stage"], result["health"]), (screen, "entry", 75))
                self.assertEqual(result["screenshot"], "entry.png")
                self.session.controller.post_click.assert_not_called()
                self.sweep.assert_not_called()

    def test_trail_shop_panel_is_closed_and_returns_preparation(self):
        flow = PreparationFlow(self.session)
        with patch("flow.prepare.TrailShop") as trail:
            trail.return_value.run.return_value = {"result": "success", "screen": "备战", "shop": "closed"}
            trail.return_value.clicked = True
            trail.return_value.image = "frame-closed"
            result = flow.close_trail_shop({"result": "success", "screen": "开拓商店"})
        self.assertEqual(result["screen"], "备战")
        trail.return_value.run.assert_called_once_with("close")
        self.assertTrue(flow.clicked)
        self.assertEqual(flow.image, "frame-closed")

    def test_other_screens_are_not_closed(self):
        flow = PreparationFlow(self.session)
        with patch("flow.prepare.TrailShop") as trail:
            result = flow.close_trail_shop({"result": "success", "screen": "备战"})
        trail.assert_not_called()
        self.assertEqual(result["screen"], "备战")

    def test_reroll_switch_skips_synthesis(self):
        """刷开局到目标节点就放弃对局，合成装备没有意义，进入备战时不再合成。"""
        self.layout.side_effect = [preparation(), preparation()]
        self.session.synthesize_equipment = False
        with patch("flow.prepare.synthesize") as synthesize:
            result = self.flow.enter()
        self.assertEqual(result["result"], "success")
        synthesize.assert_not_called()
        self.assertIn("aha_equipment", result)
        self.assertNotIn("synthesis", result)

    def test_default_entry_still_synthesizes(self):
        self.layout.side_effect = [preparation(), preparation()]
        with patch("flow.prepare.synthesize", return_value=("frame-2", {}, {"result": "success"}, False)) as synthesize:
            result = self.flow.enter()
        self.assertEqual(result["result"], "success")
        synthesize.assert_called_once()
        self.assertEqual(result["synthesis"]["result"], "success")

    def test_uncertain_synthesis_after_input_does_not_publish_old_board_data(self):
        with patch("flow.prepare.synthesize", return_value=("preview", {},
                   {"result": "uncertain", "message": "预览待核对", "completed": []}, True)):
            result = self.flow.enter()
        self.assertEqual((result["result"], result["screen"], result["screenshot"]),
                         ("uncertain", "未知", "preview.png"))
        self.assertNotIn("gold", result)
        self.assertNotIn("slots", result)
        self.assertEqual(result["synthesis"]["message"], "预览待核对")

    def test_three_misses_return_last_frame_after_two_blank_clicks(self):
        self.layout.return_value = None
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screen"], "未知")
        self.assertEqual(result["screenshot"], "frame-3.png")
        self.assertIn("3 次", result["message"])
        self.assertEqual(self.sleep.call_args_list, [call(2), call(2)])
        self.assertEqual(self.session.controller.post_click.call_args_list, [call(*BLANK)] * 2)
        self.sweep.assert_not_called()

    def test_open_shop_clicks_once_and_waits_for_closed_layout(self):
        self.layout.side_effect = [preparation("open"), preparation("open"), None,
                                   preparation(), preparation()]
        result = self.flow.enter()
        self.assertEqual(result["result"], "success")
        self.assertEqual(self.session.controller.post_click.call_args_list, [call(*SHOP_TOGGLE), call(*BLANK)])
        self.assertEqual(self.sleep.call_args_list, [call(2), call(2), call(2)])
        self.sweep.assert_called_once()
        self.flow.reader.observe.assert_called_once_with("frame-5")

    def test_shop_close_timeout_stops_before_collecting(self):
        self.layout.return_value = preparation("open")
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screenshot"], "frame-4.png")
        self.session.controller.post_click.assert_called_once_with(*SHOP_TOGGLE)
        self.sweep.assert_not_called()
        self.flow.reader.observe.assert_not_called()

    def test_choice_before_collecting_returns_options_to_ai(self):
        self.strategy.page.return_value = True
        self.strategy.read.return_value = strategy()
        result = self.flow.enter()
        self.assertEqual(result["screen"], "投资策略")
        self.assertTrue(result["needs_ai"])
        self.assertEqual(len(result["options"]), 3)
        self.layout.assert_not_called()
        self.sweep.assert_not_called()
        self.session.controller.post_click.assert_not_called()

    def test_incomplete_choice_retries_and_keeps_last_options(self):
        self.layout.return_value = None
        self.strategy.page.return_value = True
        self.strategy.read.return_value = strategy(unknown=True)
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screen"], "投资策略")
        self.assertTrue(result["options"][0]["unknown"])
        self.assertEqual(self.strategy.read.call_count, 3)
        self.assertEqual(result["screenshot"], "frame-3.png")
        self.sweep.assert_not_called()
        self.session.controller.post_click.assert_not_called()

    def test_wait_clicks_at_two_four_six_seconds_and_caps_total_at_three(self):
        now = 0
        clicks = []
        def sleep(seconds):
            nonlocal now
            now += seconds
        click_job = self.session.controller.post_click.return_value
        def click(*point):
            clicks.append((now, point))
            return click_job
        self.sleep.side_effect = sleep
        self.session.controller.post_click.side_effect = click
        self.layout.return_value = None
        result = self.flow.enter(delay=8)
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(clicks, [(2, BLANK), (4, BLANK), (6, BLANK)])
        self.assertEqual(now, 12)
        self.assertEqual(self.job.get.call_count, 6)
        self.sweep.assert_not_called()

    def test_wait_stops_clicking_after_preparation_and_keeps_remaining_delay(self):
        self.layout.side_effect = [None, preparation(), preparation(), preparation()]
        result = self.flow.enter(delay=8)
        self.assertEqual(result["result"], "success")
        self.assertEqual(self.sleep.call_args_list, [call(2), call(2), call(4)])
        self.session.controller.post_click.assert_called_once_with(*BLANK)
        self.flow.reader.observe.assert_called_once_with("frame-4")
        self.strategy.read.assert_not_called()

    def test_strategy_title_stops_wait_clicks_before_reading_text(self):
        self.strategy.page.return_value = True
        self.strategy.read.return_value = strategy()
        result = self.flow.enter(delay=8)
        self.assertEqual(result["screen"], "投资策略")
        self.assertEqual(self.sleep.call_args_list, [call(2), call(6)])
        self.strategy.read.assert_called_once_with("frame-2")
        self.layout.assert_not_called()
        self.session.controller.post_click.assert_not_called()
        self.sweep.assert_not_called()

    def test_blank_click_failure_returns_latest_frame_and_stops_wait(self):
        self.layout.return_value = None
        self.session.controller.post_click.return_value.wait.return_value.succeeded = False
        result = self.flow.enter(delay=8)
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("InputUncertain", result["message"])
        self.assertEqual(result["screenshot"], "frame-1.png")
        self.session.controller.post_click.assert_called_once_with(*BLANK)
        self.assertEqual(self.sleep.call_args_list, [call(2)])
        self.sweep.assert_not_called()

    def test_choice_after_collecting_resumes_without_another_sweep(self):
        self.strategy.page.side_effect = [False, True, False]
        self.strategy.read.return_value = strategy()
        self.assertEqual(self.flow.enter()["screen"], "投资策略")
        result = self.flow.resume("chosen")
        self.assertEqual(result["screen"], "备战")
        self.sweep.assert_called_once()
        self.flow.reader.observe.assert_called_once_with("chosen")
        self.assertEqual(result["screenshot"], "chosen.png")

    def test_choice_before_collecting_resumes_with_one_sweep(self):
        self.strategy.page.side_effect = [True, False, False]
        self.strategy.read.return_value = strategy()
        self.flow.enter()
        result = self.flow.resume("chosen")
        self.assertEqual(result["screen"], "备战")
        self.sweep.assert_called_once()
        self.flow.reader.observe.assert_called_once_with("frame-2")

    def test_new_entry_starts_a_new_collection_round(self):
        self.flow.enter()
        self.flow.enter()
        self.assertEqual(self.sweep.call_count, 2)

    def test_post_collection_confirmation_retries_without_repeating_input(self):
        self.layout.side_effect = [preparation(), None, None, None]
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["screenshot"], "frame-4.png")
        self.sweep.assert_called_once()
        self.flow.reader.observe.assert_not_called()

    def test_shop_opens_after_collection_is_closed_once(self):
        self.layout.side_effect = [preparation(), preparation("open"), preparation()]
        result = self.flow.enter()
        self.assertEqual(result["result"], "success")
        self.assertEqual(result["shop"], "closed")
        self.sweep.assert_called_once()
        self.session.controller.post_click.assert_called_once_with(*SHOP_TOGGLE)
        self.flow.reader.observe.assert_called_once()

    def test_shop_reopens_after_prior_close_is_not_clicked_again(self):
        self.layout.side_effect = [preparation("open"), preparation(), *[preparation("open")] * 3]
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["shop"], "open")
        self.sweep.assert_called_once()
        self.session.controller.post_click.assert_called_once_with(*SHOP_TOGGLE)
        self.flow.reader.observe.assert_not_called()

    def test_shop_click_failure_returns_context_and_stops(self):
        self.layout.return_value = preparation("open")
        self.session.controller.post_click.return_value.wait.return_value.succeeded = False
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("InputUncertain", result["message"])
        self.session.controller.post_click.assert_called_once()
        self.sweep.assert_not_called()

    def test_capture_failure_after_sweep_returns_last_observation(self):
        self.job.get.side_effect = ["before", RuntimeError("截图数据出错")]
        result = self.flow.enter()
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("RuntimeError: 截图数据出错", result["message"])
        self.assertEqual(result["screenshot"], "before.png")
        self.sweep.assert_called_once()

    def test_initial_capture_failure_reports_error(self):
        self.job.succeeded = False
        with self.assertRaisesRegex(RuntimeError, "备战入场截图失败"):
            self.flow.enter()
        self.sweep.assert_not_called()

    def test_save_failure_after_sweep_is_input_uncertain(self):
        self.session.save_image.side_effect = OSError("保存失败")
        with self.assertRaisesRegex(InputUncertain, "OSError"):
            self.flow.enter()
        self.sweep.assert_called_once()


class PreparationSessionTests(unittest.TestCase):
    def test_main_character_entry_opens_before_collecting(self):
        session = Mock()
        flow = PreparationFlow(session)
        flow.reader.score.return_value = 0
        session.protagonist_reader.return_value.selection_page.return_value = False
        session.supply_reader.return_value.page.return_value = False
        session.encounter_reader.return_value.page.return_value = False
        session.strategy_reader.return_value.page.return_value = False
        entry = {"result": "success", "screen": "选择主角", "stage": "entry", "needs_ai": True,
                 "button_text": "选择主角", "next_action": "protagonist-open", "node": "1-9"}
        flow.reader.action_button.return_value = {"button_text": "选择主角", "next_action": "protagonist-open"}
        session.save_image.side_effect = lambda image: {"screenshot": f"{image}.png"}
        with patch("flow.preparation_scene.layout", return_value={**preparation(), "node": "1-9"}), \
                patch("flow.prepare.ProtagonistOperation") as operation, patch("flow.prepare.sweep") as sweep:
            operation.return_value.execute.return_value = {"result": "success", "screen": "选择主角", "stage": "selection"}
            operation.return_value.image = "options"
            operation.return_value.clicked = True
            result = flow.enter("entry")
        operation.return_value.execute.assert_called_once_with("open", image="entry", observation=entry)
        self.assertEqual(result["screenshot"], "options.png")
        sweep.assert_not_called()
        flow.reader.observe.assert_not_called()

    def test_main_character_title_stops_blank_clicking_during_wait(self):
        session = Mock()
        flow = PreparationFlow(session)
        flow.reader.score.return_value = 0
        protagonist = session.protagonist_reader.return_value
        protagonist.selection_page.return_value = True
        choice = {"screen": "选择主角", "stage": "selection", "needs_ai": True,
                  "gold": 46, "refreshes_left": 6, "options": [{"name": "光环", "text": "效果"}]}
        protagonist.read.return_value = choice
        session.controller.post_screencap.return_value.wait.return_value.get.return_value = "options"
        session.save_image.return_value = {"screenshot": "options.png"}
        with patch("flow.prepare.sleep") as sleep, patch("flow.prepare.sweep") as sweep:
            result = flow.enter(delay=8)
        self.assertEqual(result["screen"], "选择主角")
        self.assertEqual(sleep.call_args_list, [call(2), call(6)])
        session.controller.post_click.assert_not_called()
        sweep.assert_not_called()

    def test_entry_is_cached_and_publishes_completed_stage(self):
        session = Session(1, "framepool")
        session.battle = Mock()
        result = {"result": "success", "screen": "备战"}
        with patch("flow.prepare.PreparationFlow") as flow:
            flow.return_value.enter.return_value = result
            session.enter_preparation()
            session.enter_preparation("frame")
        flow.assert_called_once_with(session)
        self.assertEqual(flow.return_value.enter.call_args_list, [call(None, 0, False), call("frame", 0, False)])
        session.battle.begin.assert_has_calls([call(result), call(result)])

    def test_strategy_choice_resumes_existing_collection_progress(self):
        session = Session(1, "framepool")
        session.strategy = Mock()
        session.preparation_flow = Mock()
        session.preparation_flow.resume.return_value = {"result": "success", "screen": "备战", "slots": {}}
        with patch("screens.strategy.StrategyOperation") as operation:
            operation.return_value.execute.return_value = preparation()
            operation.return_value.image = "selected-frame"
            result = session.investment_strategy("choose", 2)
        session.preparation_flow.resume.assert_called_once_with("selected-frame")
        operation.return_value.save.assert_not_called()
        self.assertEqual(result["action"], "strategy")
        self.assertEqual(result["option"], 2)


if __name__ == "__main__":
    unittest.main()
