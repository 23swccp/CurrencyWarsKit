import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from flow import withdraw
from game.input import InputUncertain
from ocr import ImageController
import service


class Replay(ImageController):
    def __init__(self, image):
        super().__init__(image)
        self.clicks = []

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def touch_down(self, contact, x, y, pressure):
        return self.click(x, y)

    def touch_up(self, contact):
        return True


class Frames(Replay):
    def __init__(self, images):
        super().__init__(images[0])
        self.images = iter(images[1:])

    def click(self, x, y):
        self.clicks.append((x, y))
        self.image = next(self.images, self.image)
        return True


class WithdrawTests(unittest.TestCase):
    def session(self, screen="备战", shop="closed"):
        session = service.Session(1, "framepool")
        session.preparation_frame = Mock(side_effect=["before", "after"])
        session.preparation_scene = Mock(return_value={"screen": screen, "shop": shop})
        session.save_image = Mock(return_value={"screenshot": "saved.png"})
        return session

    def test_restart_closes_late_shop_before_quit(self):
        session = self.session(shop="open")
        session.shop = Mock(return_value=dict(result="success", screen="备战", shop="closed"))
        with patch("flow.withdraw.tasker_for"), patch("flow.withdraw.run", return_value=dict(succeeded=True, nodes=[])):
            result = withdraw.withdraw(session, close_shop=True)
        session.shop.assert_called_once_with("closed")
        self.assertEqual(result["screen"], "货币战争首页")

    def test_stop_during_close_prevents_quit(self):
        session = self.session(shop="open")

        def close(target):
            session.stopping = True
            return dict(result="success", screen="备战", shop=target)

        session.shop = close
        with patch("flow.withdraw.tasker_for") as create:
            result = withdraw.withdraw(session, close_shop=True)
        create.assert_not_called()
        self.assertEqual(result["message"], "服务正在停止")

    def test_restart_close_failure_does_not_quit(self):
        session = self.session(shop="open")
        session.shop = Mock(return_value=dict(result="uncertain", message="收店待确认"))
        with patch("flow.withdraw.tasker_for") as create, self.assertLogs("cw", level="WARNING") as logs:
            result = session.run("opening-run", lambda: withdraw.withdraw(session, close_shop=True))
        create.assert_not_called()
        self.assertEqual(result["result"], "uncertain")
        self.assertIn("收店待确认", logs.output[0])
        self.assertIn("opening-run", logs.output[0])

    def test_wrong_page_stops_without_starting_pipeline(self):
        session = self.session("投资环境")
        with patch("flow.withdraw.tasker_for") as create:
            result = service.withdraw(session, {})
        self.assertEqual(result["result"], "uncertain")
        create.assert_not_called()
        session.save_image.assert_called_once_with("before")

    def test_completed_pipeline_confirms_home(self):
        session = self.session()
        session.battle = Mock()
        task = {"succeeded": True, "clicked": True, "nodes": [("Home", True)]}
        with patch("flow.withdraw.tasker_for"), patch("flow.withdraw.run", return_value=task) as run:
            result = service.withdraw(session, {})
        self.assertEqual((result["result"], result["screen"]), ("success", "货币战争首页"))
        session.battle.begin.assert_called_once_with(result)
        self.assertEqual(run.call_args.args[1], "Quit")
        wait = run.call_args.args[2]["Quit"]["pre_wait_freezes"]
        self.assertLess(wait["time"], wait["timeout"])
        self.assertEqual(run.call_args.args[2]["Confirm"]["timeout"], 120000)
        session.save_image.assert_called_once_with("after")

    def test_failed_pipeline_reports_stage_and_input_state(self):
        for clicked, expected in ((False, "failed"), (True, "uncertain")):
            session = self.session()
            task = {"succeeded": False, "clicked": clicked, "nodes": [("Confirm", False)]}
            with self.subTest(clicked=clicked), patch("flow.withdraw.tasker_for"), \
                    patch("flow.withdraw.run", return_value=task), self.assertLogs("cw", level="WARNING") as logs:
                result = service.withdraw(session, {})
            self.assertEqual(result["result"], expected)
            self.assertEqual(result["nodes"], [("Confirm", False)])
            self.assertIn("withdraw", logs.output[0])
            self.assertIn("未完成", logs.output[0])

    def test_capture_failure_after_start_is_uncertain(self):
        session = self.session()
        session.preparation_frame.side_effect = ["before", OSError("窗口断开")]
        with patch("flow.withdraw.tasker_for"), patch("flow.withdraw.run", return_value={}), \
                self.assertLogs("cw", level="WARNING") as logs:
            with self.assertRaisesRegex(InputUncertain, "窗口断开"):
                service.withdraw(session, {})
        self.assertIn("withdraw", logs.output[0])
        self.assertIn("OSError", logs.output[0])

    def test_unnamed_failed_node_reports_next_stage(self):
        session = self.session()
        task = {"succeeded": False, "clicked": True, "nodes": [("Quit", True), ("", False)]}
        with patch("flow.withdraw.tasker_for"), patch("flow.withdraw.run", return_value=task), \
                self.assertLogs("cw", level="WARNING") as logs:
            result = service.withdraw(session, {})
        self.assertIn("Confirm", result["message"])
        self.assertIn("Confirm", logs.output[0])

    def test_real_quit_template_does_not_repeat_when_confirmation_missing(self):
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        icon = np.asarray(Image.open(withdraw.QUIT_ASSET).convert("RGB"))[:, :, ::-1]
        image[50:85, 38:75] = icon
        controller = Replay(image)
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        tasker = withdraw.tasker_for(controller)
        pipeline = withdraw.pipeline()
        pipeline["Quit"]["timeout"] = 300
        pipeline["Quit"]["post_delay"] = 0
        result = withdraw.run(tasker, "Quit", pipeline)
        self.assertFalse(result["succeeded"])
        self.assertTrue(result["clicked"])
        self.assertEqual(controller.clicks, [(58, 68)])
        self.assertEqual(result["nodes"][0], ("Quit", True))

    def test_pipeline_replays_all_stages_with_synthetic_confirmations(self):
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        image[50:85, 38:75] = np.asarray(Image.open(withdraw.QUIT_ASSET).convert("RGB"))[:, :, ::-1]

        def text_frame(text, xy):
            canvas = Image.new("RGB", (1920, 1080), "black")
            ImageDraw.Draw(canvas).text(xy, text, font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 36), fill="white")
            return np.asarray(canvas)[:, :, ::-1].copy()

        fixtures = Path(__file__).parent / "fixtures" / "settlement"
        images = [image, text_frame("放弃并结算", (700, 720)), text_frame("下一步", (900, 875))]
        for name in ("summary", "damage", "home"):
            images.append(np.asarray(Image.open(fixtures / f"{name}.png").convert("RGB"))[:, :, ::-1].copy())
        controller = Frames(images)
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        tasker = withdraw.tasker_for(controller)
        pipeline = withdraw.pipeline()
        for node in pipeline.values():
            node.update(timeout=3000, post_delay=0)
        result = withdraw.run(tasker, "Quit", pipeline)
        self.assertTrue(result["succeeded"], result)
        self.assertEqual(controller.clicks, [(58, 68), (769, 742), (960, 897), (960, 899), (960, 899)])

    def test_saved_game_frames_through_service(self):
        fixtures = Path(__file__).parent / "fixtures" / "withdraw"
        images = [np.asarray(Image.open(fixtures / f"{name}.webp").convert("RGB"))[:, :, ::-1].copy()
                  for name in ("board", "confirm", "challenge", "summary", "damage", "home")]
        session = service.Session(1, "framepool")
        session.controller = Frames(images)
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.save_image = Mock(return_value={"screenshot": "saved.png"})
        self.addCleanup(session.preparation_reader().close)
        result = service.withdraw(session, {})
        self.assertEqual((result["result"], result["screen"]), ("success", "货币战争首页"), result)
        self.assertEqual(session.controller.clicks, [(58, 68), (769, 742), (960, 897), (960, 899), (960, 899)])

    def test_tea_break_entry_replays_same_withdraw_pipeline(self):
        fixtures = Path(__file__).parent / "fixtures" / "withdraw"
        tea = Path(__file__).parent / "fixtures" / "tea-break" / "entry.webp"
        paths = [tea] + [fixtures / f"{name}.webp" for name in ("confirm", "challenge", "summary", "damage", "home")]
        images = [np.asarray(Image.open(path).convert("RGB"))[:, :, ::-1].copy() for path in paths]
        session = service.Session(1, "framepool")
        session.controller = Frames(images)
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.save_image = Mock(return_value={"screenshot": "saved.png"})
        self.addCleanup(session.preparation_reader().close)
        result = service.withdraw(session, {})
        self.assertEqual((result["result"], result["screen"]), ("success", "货币战争首页"), result)
        self.assertEqual(session.controller.clicks, [(58, 68), (769, 742), (960, 897), (960, 899), (960, 899)])

    def test_tea_break_menu_is_not_an_entry_board(self):
        session = self.session("幕后茶歇")
        session.preparation_scene.return_value["stage"] = "menu"
        with patch("flow.withdraw.tasker_for") as create:
            result = service.withdraw(session, {})
        self.assertEqual(result["result"], "uncertain")
        create.assert_not_called()

    def test_open_shop_is_not_accepted_for_either_board(self):
        for screen in ("备战", "幕后茶歇"):
            session = self.session(screen, "open")
            if screen == "幕后茶歇":
                session.preparation_scene.return_value["stage"] = "entry"
            with self.subTest(screen=screen), patch("flow.withdraw.tasker_for") as create:
                result = service.withdraw(session, {})
            self.assertEqual(result["result"], "uncertain")
            create.assert_not_called()
