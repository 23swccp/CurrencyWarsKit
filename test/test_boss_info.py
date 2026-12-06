import unittest
from unittest.mock import Mock

from screens.boss_info import read


class BossInfoTests(unittest.TestCase):
    def test_partner_uses_same_frame(self):
        image = object()
        reader = Mock()
        reader.text.side_effect = ["本场对局首领", "珠珠鱼"]
        self.assertEqual(read(reader, image),
                         {"result": "success", "screen": "首领信息", "partner": "珠珠鱼"})
        self.assertTrue(all(call.args[0] is image for call in reader.text.call_args_list))

    def test_unknown_partner_does_not_claim_absence(self):
        for raw in ("", "其他伙伴"):
            reader = Mock()
            reader.text.side_effect = ["本场对局首领", raw]
            result = read(reader, object())
            self.assertEqual(result["result"], "uncertain")
            self.assertIsNone(result["partner"])
            self.assertEqual(result["partner_text"], raw)

    def test_wrong_page_does_not_read_partner(self):
        reader = Mock()
        reader.text.return_value = "其他页面"
        self.assertIsNone(read(reader, object()))
        self.assertEqual(reader.text.call_count, 1)
