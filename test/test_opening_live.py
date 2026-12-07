import unittest
from flow.opening_live import judge


def branch(target, mode="present"):
    return {"target": target, "mode": mode}


class OpeningLiveTests(unittest.TestCase):
    def test_candidate_names_are_scoped_to_supply_and_incomplete_is_uncertain(self):
        scene = {"screen": "补给", "options": [{"character": "角色" + str(i), "equipment": "装备" + str(i)} for i in range(5)]}
        self.assertEqual(judge(scene, "character_candidate", [branch("角色3")])["branch"], 0)
        self.assertEqual(judge(scene, "equipment_candidate", [branch("装备9")])["branch"], "otherwise")
        scene["options"][0]["equipment"] = ""
        self.assertEqual(judge(scene, "equipment_candidate", [branch("装备9")])["result"], "uncertain")
        self.assertEqual(judge({"screen": "备战"}, "character_candidate", [branch("角色")])["result"], "uncertain")

    def test_owned_character_requires_complete_slots_to_prove_absence(self):
        scene = {"screen": "备战", "shop": "closed", "backstage_count": 6,
                 "slots": {"front_1": {"name": "角色"}, "bench_1": None}, "inventory": None}
        self.assertEqual(judge(scene, "character_owned", [branch("角色")])["branch"], 0)
        self.assertEqual(judge(scene, "character_owned", [branch("其他", "absent")])["branch"], 0)
        scene["slots"]["bench_1"] = {"unknown": True}
        self.assertEqual(judge(scene, "character_owned", [branch("其他", "absent")])["result"], "uncertain")

    def test_equipment_bag_can_prove_presence_but_not_absence(self):
        scene = {"screen": "备战", "shop": "closed", "inventory": {"bag": {"id": "item1"}}}
        self.assertEqual(judge(scene, "equipment_owned", [branch("item1")])["branch"], 0)
        self.assertEqual(judge(scene, "equipment_owned", [branch("item2", "absent")])["result"], "uncertain")
