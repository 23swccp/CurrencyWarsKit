import unittest
from unittest.mock import Mock, patch

import numpy as np
from maa.resource import Resource
from maa.tasker import Tasker

from game.background import BackgroundController
from flow.rewards import sweep
from ocr import ImageController


class Window(ImageController):
    def __init__(self):
        super().__init__(np.zeros((720, 1280, 3), dtype=np.uint8))
        self.events = []

    def touch_down(self, contact, x, y, pressure):
        self.events.append(("down", x, y))
        return True

    def touch_move(self, contact, x, y, pressure):
        self.events.append(("move", x, y))
        return True

    def touch_up(self, contact):
        self.events.append(("up", contact))
        return True

    def key_down(self, key):
        self.events.append(("key_down", key))
        return True

    def key_up(self, key):
        self.events.append(("key_up", key))
        return True


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.cursor = (90, 30)
        self.positions = []
        self.now = 0
        self.stop = False
        self.buttons = Mock(return_value=False)
        api = Mock()
        api.ClientToScreen.side_effect = self.origin
        patches = patch.multiple("game.background", position=lambda: self.cursor, move=self.move,
                                 user32=api, buttons_down=self.buttons, monotonic=lambda: self.now,
                                 sleep=self.advance)
        patches.start()
        self.addCleanup(patches.stop)
        self.window = Window()
        self.controller = BackgroundController(self.window, 1, lambda: self.stop)
        for ctrl in (self.window, self.controller):
            self.assertTrue(ctrl.post_connection().wait().succeeded)
            self.assertTrue(ctrl.set_screenshot_use_raw_size(True))
        self.assertEqual(self.controller.post_screencap().wait().get().shape, (720, 1280, 3))

    def origin(self, hwnd, ptr):
        ptr._obj.x, ptr._obj.y = -100, 50
        return True

    def advance(self, seconds):
        self.now += seconds

    def move(self, x, y):
        self.positions.append((x, y))
        self.cursor = (x, y)

    def test_pipeline_click_waits_for_release_and_restores(self):
        self.buttons.side_effect = lambda: self.now < 0.3
        tasker = Tasker()
        resource = Resource()
        tasker.bind(resource, self.controller)
        job = tasker.post_task("Click", {"Click": {"action": "Click", "target": [50, 80, 1, 1]}}).wait()
        self.assertTrue(job.succeeded)
        self.assertGreaterEqual(self.now, .53)
        self.assertEqual(self.positions, [(-50, 130), (90, 30)])
        self.assertEqual(self.window.events, [("down", 50, 80), ("up", 0)])

    def test_swipe_restores_and_key_does_not_move(self):
        self.assertTrue(self.controller.post_swipe(30, 40, 200, 100, 120).wait().succeeded)
        self.assertEqual(self.cursor, (90, 30))
        self.assertIn(("move", 200, 100), self.window.events)
        self.assertEqual(self.window.events[-1], ("up", 0))
        self.positions.clear()
        self.assertTrue(self.controller.post_click_key(27).wait().succeeded)
        self.assertFalse(self.positions)
        self.assertEqual(self.window.events[-2:], [("key_down", 27), ("key_up", 27)])

    def test_user_motion_accumulates_during_hold(self):
        self.assertTrue(self.controller.post_touch_down(150, 100).wait().succeeded)
        self.cursor = (55, 147)
        self.assertTrue(self.controller.post_touch_move(170, 100).wait().succeeded)
        self.cursor = (73, 155)
        self.assertTrue(self.controller.post_touch_up().wait().succeeded)
        self.assertEqual(self.cursor, (98, 32))

    def test_busy_timeout_does_not_click(self):
        self.buttons.return_value = True
        with self.assertLogs("cw", level="WARNING") as logs:
            self.assertFalse(self.controller.post_click(10, 10).wait().succeeded)
        self.assertIn("等待鼠标空闲", logs.output[0])
        self.assertFalse(self.window.events)
        self.assertFalse(self.positions)

    def test_busy_reward_sweep_preserves_down_failure(self):
        self.buttons.return_value = True
        with self.assertLogs("cw", level="WARNING"), self.assertRaisesRegex(RuntimeError, "奖励收集按下失败"):
            sweep(self.controller)
        self.assertFalse(self.window.events)

    def test_failed_restore_is_logged_and_fails_click(self):
        with patch("game.background.move", side_effect=[None, OSError("拒绝移动")]), self.assertLogs("cw") as logs:
            self.assertFalse(self.controller.post_click(100, 40).wait().succeeded)
        self.assertIn("后台光标恢复失败", logs.output[0])
        self.assertIn("拒绝移动", logs.output[0])
        self.assertEqual(self.window.events[-1], ("up", 0))

    def test_failed_release_still_restores_cursor(self):
        with patch.object(self.window, "touch_up", return_value=False), self.assertLogs("cw", level="WARNING") as logs:
            self.assertFalse(self.controller.post_click(100, 40).wait().succeeded)
        self.assertIn("释放失败", logs.output[0])
        self.assertEqual(self.cursor, (90, 30))

    def test_stop_while_waiting_never_moves_cursor(self):
        self.stop = True
        with self.assertLogs("cw", level="WARNING") as logs:
            self.assertFalse(self.controller.post_swipe(30, 40, 150, 80, 120).wait().succeeded)
        self.assertIn("服务正在停止", logs.output[0])
        self.assertFalse(self.window.events)
        self.assertFalse(self.positions)

    def test_stop_or_user_button_releases_once(self):
        for stop in (False, True):
            self.buttons.return_value = False
            self.window.events.clear()
            self.assertTrue(self.controller.post_touch_down(150, 100).wait().succeeded)
            self.stop = stop
            self.buttons.return_value = not stop
            with self.assertLogs("cw", level="WARNING") as logs:
                self.assertFalse(self.controller.post_touch_move(180, 90).wait().succeeded)
            self.controller.post_touch_up().wait()
            self.assertIn("拖动中断", logs.output[0])
            self.assertEqual(self.window.events, [("down", 150, 100), ("up", 0)])
            self.assertEqual(self.cursor, (90, 30))
