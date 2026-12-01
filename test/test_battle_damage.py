"""使用战斗伤害面板实机截图回放识别。"""

from pathlib import Path
from unittest import TestCase

import numpy as np
from PIL import Image

from screens.battle_damage import read
from screens.preparation import Preparation
from service import init_maa


class BattleDamageTests(TestCase):
    def test_visible_damage_rows_and_hidden_panel(self):
        init_maa()
        image = np.zeros((1080, 1920, 3), dtype="uint8")
        path = Path(__file__).parent / "fixtures" / "battle" / "damage-panel.webp"
        with Image.open(path) as source:
            image[197:670, 1616:1889] = np.asarray(source.convert("RGB"))[:, :, ::-1]
        reader = Preparation()
        self.addCleanup(reader.close)
        entries = read(reader, image)
        self.assertEqual(len(entries), 6)
        self.assertEqual([item["visible_index"] for item in entries], list(range(1, 7)))
        self.assertEqual(entries[0]["character"]["name"], "瓦尔特")
        self.assertEqual(entries[0]["damage"], "27105.0万")
        self.assertTrue(entries[1]["character"]["unknown"])
        self.assertEqual(entries[1]["damage"], "862.4万")
        self.assertEqual(entries[2]["character"]["name"], "刻律德菈")
        self.assertEqual(entries[4]["damage"], "0")
        self.assertIsNone(read(reader, np.zeros_like(image)))
