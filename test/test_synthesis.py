"""自动合成配方优先级与材料槽选择。"""

import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from game.synthesis import next_recipe, recipes
from ocr import ImageController
from screens import synthesis
from screens.preparation import Preparation
from service import Session


FIXTURES = Path(__file__).parent / "fixtures" / "synthesis"


def frame(name):
    with Image.open(FIXTURES / f"{name}.png") as source:
        return np.asarray(source.convert("RGB"))[:, :, ::-1].copy()


class Replay(ImageController):
    def __init__(self):
        super().__init__(frame("before"))
        self.swipes = []
        self.clicks = []

    def swipe(self, x1, y1, x2, y2, duration):
        self.swipes.append((x1, y1, x2, y2, duration))
        self.image = frame("confirm")
        return True

    def click(self, x, y):
        self.clicks.append((x, y))
        self.image = frame("after")
        return True

    def touch_down(self, contact, x, y, pressure):
        if not self.swipes:
            self.start = (x, y)
            return True
        return self.click(x, y)

    def touch_move(self, contact, x, y, pressure):
        self.end = (x, y)
        return True

    def touch_up(self, contact):
        if not self.swipes:
            self.swipes.append((*self.start, *self.end, 700))
            self.image = frame("confirm")
        return True


class RecipeTests(unittest.TestCase):
    def test_priority_selects_first_available_recipe_with_shared_material(self):
        inventory = {"bag_r1_c1": {"id": "folding_knife"},
                     "bag_r2_c1": {"id": "lucky_star"},
                     "bag_r3_c1": {"id": "roller_skates"}}
        choice = next_recipe(inventory, recipes())
        self.assertEqual((choice["from"], choice["to"], choice["recipe"]["result"]),
                         ("bag_r1_c1", "bag_r3_c1", "firepower_storm"))

    def test_unknown_and_single_item_do_not_supply_two_materials(self):
        catalog = [{"materials": ["folding_knife", "folding_knife"], "result": "example"}]
        self.assertIsNone(next_recipe({"a": {"id": "folding_knife"}, "b": {"unknown": True}}, catalog))
        self.assertEqual(next_recipe({"a": {"id": "folding_knife"}, "b": {"id": "folding_knife"}},
                                     catalog)["to"], "b")

    def test_edited_recipes_are_checked_before_selecting_any_pair(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "recipes.json"
            valid = recipes()[0]
            invalid = {"materials": ["folding_knife"], "result": "missing", "name": "错误"}
            path.write_text(json.dumps([valid, invalid], ensure_ascii=False), encoding="utf-8")
            with patch("game.synthesis.RECIPES", path), self.assertRaisesRegex(ValueError, "第 2 项格式错误"):
                recipes()
            invalid["materials"] = ["folding_knife", "lucky_star"]
            path.write_text(json.dumps([invalid], ensure_ascii=False), encoding="utf-8")
            with patch("game.synthesis.RECIPES", path), self.assertRaisesRegex(ValueError, "素材不存在"):
                recipes()


class SynthesisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Preparation()
        synthesis.load_templates(cls.reader)

    @classmethod
    def tearDownClass(cls):
        cls.reader.close()

    def test_preview_requires_actual_materials_and_result(self):
        choice = recipes()[2]
        self.assertIsNotNone(synthesis.preview(self.reader, frame("confirm"), choice))
        self.assertIsNone(synthesis.preview(self.reader, frame("before"), choice))
        self.assertIsNone(synthesis.preview(self.reader, frame("aha-preview"), choice))
        self.assertIsNone(synthesis.preview(self.reader, frame("confirm"), recipes()[0]))

    def test_live_counter_spiral_preview_matches_recipe(self):
        with Image.open(FIXTURES / "counter-spiral-preview.png") as source:
            crop = np.asarray(source.convert("RGB"))[:, :, ::-1]
        image = np.zeros((1080, 1920, 3), dtype=np.uint8)
        image[350:520, 1580:1890] = crop
        recipe = next(item for item in recipes() if item["result"] == "counter_spiral_dance")
        result = synthesis.preview(self.reader, image, recipe)
        self.assertIsNotNone(result)
        self.assertEqual([item["id"] for item in result["items"]],
                         ["flower_of_life", "roller_skates", "counter_spiral_dance"])

    def test_aha_preview_mask_blocks_even_when_three_icons_match(self):
        choice = {"materials": ["a", "b"], "result": "c"}
        with patch.object(self.reader.inventory.equipment, "match", side_effect=[{"id": "a"}, {"id": "b"}, {"id": "c"}]):
            self.assertIsNone(synthesis.preview(self.reader, frame("aha-preview"), choice))

    def test_preview_rejects_mask_region_outside_frame(self):
        image = frame("confirm")[:, :1874]
        with patch.object(self.reader, "score") as score:
            self.assertIsNone(synthesis.preview(self.reader, image, recipes()[2]))
        score.assert_not_called()

    def test_aha_inventory_mask_distinguishes_observed_sample(self):
        image = frame("aha-inventory")
        self.assertGreaterEqual(self.reader.score(image, "synthesis_aha_mask.png", (1852, 280, 30, 30)),
                                synthesis.MASK_SCORE)
        image = frame("before")
        self.assertLess(self.reader.score(image, "synthesis_aha_mask.png", (1852, 454, 30, 30)),
                        synthesis.MASK_SCORE)

    def test_prepare_synthesizes_from_saved_frames_and_checks_stock(self):
        session = Session(1, "framepool")
        session.controller = Replay()
        self.assertTrue(session.controller.set_screenshot_use_raw_size(True))
        self.assertTrue(session.controller.post_connection().wait().succeeded)
        session.preparation = self.reader
        session.save_image = Mock(return_value={"screenshot": "saved.png"})
        with patch("flow.prepare.sweep"), patch("screens.synthesis.sleep"), \
                patch("screens.synthesis.recipes", return_value=[recipes()[2]]):
            result = session.enter_preparation(frame("before"))
        self.assertEqual(result["result"], "success", result)
        self.assertEqual(result["aha_equipment"]["activation"], "unknown")
        self.assertEqual(result["aha_equipment"]["marked_inventory"], [])
        self.assertEqual(result["synthesis"]["completed"][0]["result"], "high_frequency_chainsaw")
        self.assertEqual(len(session.controller.swipes), 1)
        self.assertEqual(len(session.controller.clicks), 1)
        self.assertEqual(result["inventory"]["bag_r4_c1"]["id"], "high_frequency_chainsaw")

    def test_failed_preview_never_confirms(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        session.controller.post_swipe.return_value.wait.return_value.succeeded = True
        session.preparation_frame.return_value = frame("before")
        inventory = self.reader.inventory.read(frame("before"))
        with patch("screens.synthesis.monotonic", side_effect=[0, 0, 6]), \
                patch("screens.synthesis.sleep"), patch("screens.synthesis.confirm") as confirm:
            _, _, result, clicked = synthesis.run(session, frame("before"), inventory)
        self.assertTrue(clicked)
        self.assertEqual(result["result"], "uncertain")
        self.assertEqual(result["message"], "合成预览待核对")
        confirm.assert_not_called()

    def test_shifted_preview_clicks_once(self):
        controller = Replay()
        controller.swipes.append((0, 0, 0, 0, 0))
        controller.image = np.roll(frame("confirm"), 4, axis=0)
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        result = synthesis.confirm(controller, frame("confirm"), [1802, 542, 36, 31])
        self.assertTrue(result["succeeded"], result)
        self.assertEqual(controller.clicks, [(1820, 557)])

    def test_missing_checkmark_never_confirms(self):
        controller = Replay()
        controller.image = frame("confirm")
        controller.image[542:573, 1802:1838] = 0
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        with patch("screens.synthesis.WAIT", 0.3):
            result = synthesis.confirm(controller, frame("confirm"), [1802, 542, 36, 31])
        self.assertFalse(result["succeeded"])
        self.assertEqual(result["stage"], "SynthesisConfirm")
        self.assertEqual(controller.clicks, [])
        self.assertEqual(controller.swipes, [])

    def test_changed_product_before_confirmation_does_not_click(self):
        controller = Replay()
        controller.swipes.append((0, 0, 0, 0, 0))
        changed = frame("confirm")
        changed[443:515, 1800:1878] = 0
        controller.image = changed
        self.assertTrue(controller.set_screenshot_use_raw_size(True))
        self.assertTrue(controller.post_connection().wait().succeeded)
        with patch("screens.synthesis.WAIT", 0.3):
            result = synthesis.confirm(controller, frame("confirm"), [1802, 542, 36, 31])
        self.assertFalse(result["succeeded"])
        self.assertIsNotNone(result["nodes"])
        self.assertEqual(result["stage"], "SynthesisConfirm")
        self.assertFalse(result["nodes"][-1][1])
        self.assertEqual(controller.clicks, [])

    def test_confirmation_failure_stops_and_preserves_pending_recipe(self):
        session = Mock()
        reader = session.preparation_reader.return_value
        reader.score.return_value = 0
        session.controller.post_swipe.return_value.wait.return_value.succeeded = True
        inventory = {"a": {"id": "folding_knife", "box": [10, 20, 70, 70]},
                     "b": {"id": "lucky_star", "box": [10, 100, 70, 70]}}
        task = {"succeeded": False, "stage": "SynthesisBoard", "nodes": [("SynthesisConfirm", True)]}
        with patch("screens.synthesis.load_templates"), patch("screens.synthesis.sleep"), \
                patch("screens.synthesis.preview", return_value={"button": [1, 2, 3, 4]}), \
                patch("screens.synthesis.confirm", return_value=task) as confirm:
            _, _, result, clicked = synthesis.run(session, "before", inventory)
        self.assertTrue(clicked)
        self.assertEqual(result["pending"]["recipe"]["result"], "high_frequency_chainsaw")
        self.assertIn("SynthesisBoard", result["message"])
        self.assertEqual(result["pipeline"], task)
        confirm.assert_called_once()

    def test_unknown_inventory_stops_before_swipe_when_a_pair_exists(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        inventory = self.reader.inventory.read(frame("before"))
        inventory["bag_r6_c1"] = {"unknown": True, "candidates": []}
        _, _, result, clicked = synthesis.run(session, frame("before"), inventory)
        self.assertFalse(clicked)
        self.assertEqual(result["result"], "uncertain")
        session.controller.post_swipe.assert_not_called()

    def test_partial_or_unlocated_inventory_does_not_claim_no_recipes(self):
        session = Mock()
        session.preparation_reader.return_value = self.reader
        for inventory, status in ((None, "inventory_unknown"),
                                  ({"a": {"unknown": True}}, "inventory_partial")):
            with self.subTest(status=status):
                _, _, result, clicked = synthesis.run(session, frame("before"), inventory)
                self.assertFalse(clicked)
                self.assertEqual(result["status"], status)
        session.controller.post_swipe.assert_not_called()

    def test_aha_marked_material_does_not_trigger_a_normal_recipe(self):
        session = Mock()
        reader = session.preparation_reader.return_value
        reader.score.side_effect = [0.0, 0.95]
        inventory = {"a": {"id": "folding_knife", "box": [10, 20, 70, 70]},
                     "b": {"id": "lucky_star", "box": [10, 100, 70, 70]}}
        with patch("screens.synthesis.load_templates"):
            _, _, result, clicked = synthesis.run(session, "before", inventory)
        self.assertFalse(clicked)
        self.assertEqual(result["completed"], [])
        self.assertEqual(result["excluded_aha"], [{"slot": "b", "id": "lucky_star"}])
        session.controller.post_swipe.assert_not_called()

    def test_replans_after_each_verified_synthesis(self):
        session = Mock()
        reader = session.preparation_reader.return_value
        reader.score.return_value = 0
        session.controller.post_swipe.return_value.wait.return_value.succeeded = True
        catalog = [{"materials": ["a", "b"], "result": "c", "name": "丙"},
                   {"materials": ["c", "d"], "result": "e", "name": "戊"}]
        before = {"p": {"id": "a", "box": [10, 20, 70, 70]},
                  "q": {"id": "b", "box": [10, 100, 70, 70]},
                  "r": {"id": "d", "box": [10, 180, 70, 70]}}
        after_first = {"p": {"id": "c", "box": [10, 20, 70, 70]},
                       "q": {"id": "d", "box": [10, 100, 70, 70]}}
        after_second = {"p": {"id": "e", "box": [10, 20, 70, 70]}}
        reader.inventory.read.side_effect = [after_first, after_second]
        with patch("screens.synthesis.recipes", return_value=catalog), \
                patch("screens.synthesis.load_templates"), patch("screens.synthesis.sleep"), \
                patch("screens.synthesis.preview", return_value={"button": [1, 2, 3, 4]}), \
                patch("screens.synthesis.confirm", return_value={"succeeded": True, "nodes": []}):
            _, result_inventory, result, clicked = synthesis.run(session, "before", before)
        self.assertTrue(clicked)
        self.assertEqual([item["result"] for item in result["completed"]], ["c", "e"])
        self.assertEqual(result_inventory, after_second)
        self.assertEqual(session.controller.post_swipe.call_count, 2)

    def test_mismatched_stock_stops_without_second_attempt(self):
        session = Mock()
        reader = session.preparation_reader.return_value
        reader.score.return_value = 0
        session.controller.post_swipe.return_value.wait.return_value.succeeded = True
        inventory = {"a": {"id": "folding_knife", "box": [10, 20, 70, 70]},
                     "b": {"id": "lucky_star", "box": [10, 100, 70, 70]}}
        reader.inventory.read.return_value = inventory
        with patch("screens.synthesis.load_templates"), patch("screens.synthesis.sleep"), \
                patch("screens.synthesis.preview", return_value={"button": [1, 2, 3, 4]}), \
                patch("screens.synthesis.confirm", return_value={"succeeded": True, "nodes": []}), \
                patch("screens.synthesis.monotonic", side_effect=[0, 0, 0, 6]):
            _, _, result, clicked = synthesis.run(session, "before", inventory)
        self.assertTrue(clicked)
        self.assertEqual(result["message"], "合成后库存变化待核对")
        self.assertEqual(session.controller.post_swipe.call_count, 1)
