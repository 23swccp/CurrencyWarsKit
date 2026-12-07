"""双龙吟录像帧与 Pipeline 回放。"""

from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

import numpy as np
from PIL import Image

from screens import double_dragons
from screens.preparation import Preparation
from service import init_maa
from test_trail_shop import Replay


def frame(number):
    path = Path(__file__).parent / "fixtures" / "double_dragons" / f"{number}.webp"
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()


class DoubleDragonsTests(TestCase):
    def setUp(self):
        init_maa()
        self.reader = Preparation()
        self.addCleanup(self.reader.close)

    def test_candidates_and_selected_states(self):
        for number, selected in ((10, None), (40, "召唤"), (60, "连击")):
            with self.subTest(number=number):
                image = frame(number)
                self.assertTrue(double_dragons.page(self.reader, image))
                result = double_dragons.read(self.reader, image)
                self.assertEqual(result["result"], "success")
                self.assertEqual([item["trait"] for item in result["options"]], ["召唤", "治疗", "连击", "反击"])
                self.assertEqual(result["selected_trait"], selected)
                self.assertEqual(result["can_confirm"], selected is not None)
        self.assertFalse(double_dragons.page(self.reader, frame(90)))

    def test_single_selection_and_receipt(self):
        controller = Replay([frame(10), frame(60), frame(90)])
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        session = Mock()
        session.controller = controller
        session.preparation_reader.return_value = self.reader
        session.preparation_frame.side_effect = lambda: controller.image
        session.save_image.return_value = {"screenshot": "double.png"}
        result = double_dragons.run(session, "连击")
        self.assertEqual(result["result"], "success", result)
        self.assertEqual(result["joined_trait"], "连击")
        self.assertEqual(controller.clicks, [(1166, 270), (1490, 597)])

    def test_auto_choice_uses_real_saved_frames_and_resumes(self):
        from flow.auto_choice import resolve
        controller = Replay([frame(10), frame(60), frame(90)])
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        session = Mock()
        session.stopping = False
        session.controller = controller
        session.preparation_reader.return_value = self.reader
        session.preparation_frame.side_effect = lambda: controller.image
        session.save_image.return_value = {"screenshot": "double.png"}
        session.enter_preparation.return_value = {"result": "success", "screen": "备战"}
        result = resolve(session, double_dragons.read(self.reader, frame(10)))
        self.assertEqual((result["result"], result["screen"]), ("success", "备战"))
        self.assertEqual(controller.clicks, [(1166, 270), (1490, 597)])
        session.enter_preparation.assert_called_once_with(stop_at_entry=False)

    def test_unknown_trait_stops_before_click(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        session.preparation_frame.return_value = frame(10)
        session.save_image.return_value = {"screenshot": "double.png"}
        result = double_dragons.run(session, "不存在")
        self.assertEqual(result["result"], "uncertain")
        session.controller.post_click.assert_not_called()
