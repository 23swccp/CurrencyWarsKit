"""梦境交织弹窗识别、短 Pipeline 与真实帧回放。"""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from ocr import ImageController
from screens import dreamweave
from screens.preparation import Preparation
from service import Session

FIXTURES = Path(__file__).parent / 'fixtures' / 'dreamweave'


def frame(name):
    with Image.open(FIXTURES / f'{name}.png') as source:
        return np.asarray(source.convert('RGB'))[:, :, ::-1].copy()


class Replay(ImageController):
    def __init__(self, images):
        super().__init__(images[0])
        self.images = iter(images[1:])
        self.clicks = []

    def click(self, x, y):
        self.clicks.append((x, y))
        self.image = next(self.images, self.image)
        return True

    def touch_down(self, contact, x, y, pressure):
        return self.click(x, y)

    def touch_up(self, contact):
        return True


class DreamweaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Preparation()

    @classmethod
    def tearDownClass(cls):
        cls.reader.close()

    def test_saved_frames_distinguish_hover_from_selection(self):
        for name, expected in [('live', (False, False)), ('live-left', (True, False)),
                               ('live-both', (True, True)), ('02.50', (False, False)),
                               ('03.80', (False, True)), ('07.50', (True, True))]:
            with self.subTest(name=name):
                image = frame(name)
                self.assertTrue(dreamweave.page(self.reader, image))
                result = dreamweave.read(self.reader, image)
                self.assertEqual(result['result'], 'success', result)
                self.assertEqual(tuple(option['selected'] for option in result['options']), expected)

    def test_linked_icon_follows_ocr_row_in_two_layouts(self):
        for name in ('live-after', '10.00', '13.00'):
            with self.subTest(name=name):
                self.assertTrue(dreamweave.linked(self.reader, frame(name)))
        self.assertFalse(dreamweave.linked(self.reader, frame('00.50')))

    def test_preparation_frame_is_not_the_choice_panel(self):
        self.assertFalse(dreamweave.page(self.reader, frame('live-after')))

    def test_disagreement_between_selection_label_and_check_stops(self):
        image = frame('live-left')
        unselected = frame('live')
        image[165:205, 1011:1053] = unselected[165:205, 1011:1053]
        result = dreamweave.read(self.reader, image)
        self.assertEqual(result['result'], 'uncertain')
        self.assertIsNone(result['options'][0]['selected'])
        session = Mock()
        session.preparation_reader.return_value = self.reader
        _, result, clicked = dreamweave.run(session, image)
        self.assertEqual(result['result'], 'uncertain')
        self.assertFalse(clicked)
        session.controller.post_click.assert_not_called()

    def test_session_observe_is_read_only_for_live_panel(self):
        session = Session(1, 'framepool')
        session.preparation = self.reader
        session.preparation_frame = Mock(return_value=frame('live'))
        session.save_image = Mock(return_value={'screenshot': 'live.png'})
        result = session.observe()
        self.assertEqual(result['screen'], '梦境交织')
        self.assertEqual([option['name'] for option in result['options']], ['黑天鹅', '花火'])
        self.assertFalse(any(option['selected'] for option in result['options']))

    def test_prepare_replays_real_frames_and_resumes(self):
        session = Session(1, 'framepool')
        session.controller = Replay([frame(name) for name in ('live', 'live-left', 'live-both', 'live-after')])
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.preparation = self.reader
        session.save_image = Mock(return_value={'screenshot': 'saved.png'})
        with patch('flow.prepare.sweep') as sweep, \
                patch('flow.prepare.synthesize', side_effect=lambda session, image, inventory:
                      (image, inventory, {'result': 'success', 'completed': []}, False)):
            result = session.enter_preparation()
        self.assertEqual(result['result'], 'success', result)
        self.assertEqual(result['screen'], '备战')
        self.assertEqual(session.controller.clicks, [(927, 270), (1165, 270), (1490, 575)])
        sweep.assert_called_once()

    def test_unrecognized_layout_never_clicks(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        with patch('screens.dreamweave.lines', return_value=[]):
            image, result, clicked = dreamweave.run(session, frame('live'))
        self.assertFalse(clicked)
        self.assertEqual(result['result'], 'uncertain')
        session.controller.post_click.assert_not_called()

    def test_selected_card_is_skipped_and_remaining_card_is_confirmed(self):
        session = Session(1, 'framepool')
        session.controller = Replay([frame(name) for name in ('live-left', 'live-both', 'live-after')])
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.preparation = self.reader
        image, result, clicked = dreamweave.run(session, frame('live-left'))
        self.assertTrue(clicked)
        self.assertEqual(result['result'], 'success', result)
        self.assertEqual(session.controller.clicks, [(1165, 270), (1490, 575)])

    def test_selection_timeout_does_not_send_confirmation(self):
        session = Session(1, 'framepool')
        session.controller = Replay([frame('live')])
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.preparation = self.reader
        with patch('screens.dreamweave.WAIT', 300):
            image, result, clicked = dreamweave.run(session, frame('live'))
        self.assertTrue(clicked)
        self.assertEqual(result['result'], 'uncertain')
        self.assertEqual(session.controller.clicks, [(927, 270)])

    def test_disabled_confirmation_never_clicks(self):
        both, disabled = frame('live-both'), frame('live')
        both[540:610, 1300:1680] = disabled[540:610, 1300:1680]
        session = Session(1, 'framepool')
        session.controller = Replay([both])
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.preparation = self.reader
        with patch('screens.dreamweave.WAIT', 300):
            _, result, clicked = dreamweave.run(session, both)
        self.assertEqual(result['result'], 'uncertain')
        self.assertFalse(clicked)
        self.assertEqual(session.controller.clicks, [])
        self.assertFalse(result['pipeline']['clicked'])

    def test_missing_link_icon_timeout_preserves_closed_board_details(self):
        before, after = frame('live-both'), frame('live-after')
        after[320:370, 202:252] = 0
        session = Session(1, 'framepool')
        session.controller = Replay([before, after])
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.preparation = self.reader
        with patch('screens.dreamweave.monotonic', side_effect=[0, 6]):
            _, result, clicked = dreamweave.run(session, before)
        self.assertTrue(clicked)
        self.assertEqual(result['result'], 'uncertain')
        self.assertEqual((result['screen'], result['shop'], result['node']), ('备战', 'closed', '1-4'))
        self.assertEqual(session.controller.clicks, [(1490, 575)])

    def test_open_shop_is_not_treated_as_confirmed_closed_board(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        session.preparation_frame.return_value = frame('live-after')
        opened = {'result': 'success', 'screen': '备战', 'shop': 'open', 'node': '1-4'}
        with patch('screens.dreamweave.pipeline', return_value={'succeeded': True, 'clicked': True, 'nodes': []}), \
                patch('screens.dreamweave.layout', return_value=opened), \
                patch('screens.dreamweave.linked') as linked, \
                patch('screens.dreamweave.monotonic', side_effect=[0, 6]):
            _, result, clicked = dreamweave.run(session, frame('live-both'))
        self.assertTrue(clicked)
        self.assertEqual(result['result'], 'uncertain')
        self.assertEqual((result['screen'], result['shop'], result['node']), ('备战', 'open', '1-4'))
        linked.assert_not_called()

    def test_ocr_failure_before_input_propagates(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        with patch('screens.dreamweave.read', side_effect=RuntimeError('OCR失败')):
            with self.assertRaisesRegex(RuntimeError, 'OCR失败'):
                dreamweave.run(session, frame('live'))

    def test_pipeline_error_marks_input_as_possible(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        with patch('screens.dreamweave.pipeline', side_effect=RuntimeError('任务错误')):
            _, result, clicked = dreamweave.run(session, frame('live-both'))
        self.assertTrue(clicked)
        self.assertEqual(result['result'], 'uncertain')
        self.assertIn('RuntimeError: 任务错误', result['message'])

    def test_missing_pipeline_details_marks_input_as_possible(self):
        with patch('screens.dreamweave.Tasker') as tasker:
            tasker.return_value.bind.return_value = True
            tasker.return_value.inited = True
            job = tasker.return_value.post_task.return_value.wait.return_value
            job.succeeded = False
            job.get.return_value = None
            result = dreamweave.pipeline(Mock(), dreamweave.choose_pipeline(817, (927, 270)))
            job.get.return_value = Mock(nodes=[])
            empty = dreamweave.pipeline(Mock(), dreamweave.choose_pipeline(817, (927, 270)))
        self.assertFalse(result['succeeded'])
        self.assertTrue(result['clicked'])
        self.assertIsNone(result['nodes'])
        self.assertTrue(empty['clicked'])
        self.assertEqual(empty['nodes'], [])


if __name__ == '__main__':
    unittest.main()
