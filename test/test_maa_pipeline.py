"""用离线控制器验证 Pipeline 实际执行的识别节点及其帧归属。"""

import unittest
from unittest.mock import Mock

from maa.resource import Resource
from maa.tasker import Tasker
import numpy as np

from maa_pipeline import run_pipeline, search_regions
from ocr import ImageController
from recognition_debug import trace
from service import init_maa


def color(roi, value=255):
    return {"recognition": {"type": "ColorMatch", "param": {
        "method": 4, "lower": [[value] * 3], "upper": [[value] * 3],
        "roi": roi, "connected": True}}}


class ResizingController(ImageController):
    def __init__(self, image):
        super().__init__(image)
        self.screencaps = 0

    def screencap(self):
        self.screencaps += 1
        # Maa 5.14.3 预取一张，随后每轮候选共用一张截图。
        if self.screencaps == 3:
            self.image = np.pad(self.image, ((0, 10), (0, 20), (0, 0)))
        return self.image


class PipelineTests(unittest.TestCase):
    def test_native_pipeline_marks_attempted_static_regions_per_frame(self):
        init_maa()
        image = np.zeros((120, 160, 3), dtype=np.uint8)
        image[30:40, 35:45] = 255
        controller = ResizingController(image)
        self.assertTrue(controller.post_connection().wait().succeeded)
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_screencap().wait().succeeded)
        resource = Resource()
        tasker = Tasker()
        self.assertTrue(tasker.bind(resource, controller) and tasker.inited)
        pipeline = {
            "Locate": {**color([10, 15, 100, 70]), "next": ["Rejected", "Arrive"], "timeout": 300},
            "Rejected": {"recognition": {"type": "And", "param": {
                "all_of": ["First", "Miss", "NotRun"], "box_index": 0}}},
            "First": color([15, 20, 100, 70]),
            "Miss": color([1, 2, 56, 40], 127),
            "NotRun": color([20, 25, 100, 70]),
            "Arrive": {**color([0, 0, 0, 0]), "next": ["Dynamic"], "timeout": 300},
            "Dynamic": {**color("Arrive"), "next": ["ActionOnly"], "timeout": 300},
            "ActionOnly": {"action": "DoNothing", "next": ["Edge"], "timeout": 300},
            "Edge": color([-150, -104, 250, 120]),
        }
        observer = Mock()
        with trace(observer):
            self.assertTrue(run_pipeline(tasker, "Locate", pipeline).succeeded)
        locate, first, miss, arrive, edge = [call.args for call in observer.mark.call_args_list]
        self.assertEqual([event[1:] for event in (locate, first, miss, arrive, edge)], [
            ((10, 15, 100, 70), "Locate", "color"), ((15, 20, 100, 70), "First", "color"),
            ((1, 2, 56, 40), "Miss", "color"), ((0, 0, 180, 130), "Arrive", "color"),
            ((30, 26, 150, 104), "Edge", "color"),
        ])
        self.assertIsNot(locate[0], first[0])
        self.assertIs(first[0], miss[0])
        self.assertIs(miss[0], arrive[0])
        self.assertEqual((locate[0].width, locate[0].height), (160, 120))
        self.assertEqual((arrive[0].width, arrive[0].height), (180, 130))

    def test_recognition_defaults_match_maa_pipeline(self):
        pipeline = {
            "ActionOnly": {"action": "DoNothing"},
            "ReadText": {"recognition": {"type": "OCR"}},
        }
        self.assertEqual(search_regions(pipeline), {"ReadText": ((0, 0, 0, 0), "ocr")})

    def test_listener_is_removed_on_submission_or_wait_error(self):
        for stage in ("提交", "等待"):
            with self.subTest(stage=stage):
                tasker = Mock()
                tasker.add_context_sink.return_value = 123
                fail = tasker.post_task if stage == "提交" else tasker.post_task.return_value.wait
                fail.side_effect = RuntimeError(f"任务{stage}失败")
                with trace(Mock()), self.assertRaisesRegex(RuntimeError, f"任务{stage}失败"):
                    run_pipeline(tasker, "Locate", {"Locate": color([10, 15, 100, 70])})
                tasker.remove_context_sink.assert_called_once_with(123)

    def test_disabled_pipeline_submits_without_listener(self):
        tasker = Mock()
        pipeline = {"Locate": color([10, 15, 100, 70])}
        self.assertIs(run_pipeline(tasker, "Locate", pipeline), tasker.post_task.return_value.wait.return_value)
        tasker.post_task.assert_called_once_with("Locate", pipeline)
        tasker.add_context_sink.assert_not_called()
