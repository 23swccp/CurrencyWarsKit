"""阿哈库存面具的只读状态，不推断欢愉激活或装备栏内容。"""
from pathlib import Path
import unittest

import numpy as np
from PIL import Image

from screens.aha_equipment import inspect
from screens.preparation import Preparation

FIXTURES = Path(__file__).parent / "fixtures" / "synthesis"


def frame(name):
    with Image.open(FIXTURES / f"{name}.png") as source:
        return np.asarray(source.convert("RGB"))[:, :, ::-1].copy()


class AhaEquipmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reader = Preparation()

    @classmethod
    def tearDownClass(cls):
        cls.reader.close()

    def test_live_aha_mask_is_reported_even_when_item_identity_is_unknown(self):
        image = frame("aha-inventory")
        inventory = self.reader.inventory.read(image)
        state = inspect(self.reader, image, inventory)
        self.assertEqual(state["activation"], "unknown")
        self.assertIsNone(state["bar"])
        self.assertEqual([item["slot"] for item in state["marked_inventory"]], ["bag_r1_c1"])
        self.assertTrue(state["marked_inventory"][0]["unknown"])
        self.assertEqual(state["marked_inventory"][0]["candidates"][0]["id"], "lucky_star")

    def test_normal_inventory_does_not_claim_any_aha_mask(self):
        image = frame("before")
        state = inspect(self.reader, image, self.reader.inventory.read(image))
        self.assertEqual(state, {"activation": "unknown", "bar": None, "marked_inventory": []})

    def test_unlocated_inventory_remains_unknown(self):
        self.assertEqual(inspect(self.reader, None, None),
                         {"activation": "unknown", "bar": None, "marked_inventory": None})


if __name__ == "__main__":
    unittest.main()
