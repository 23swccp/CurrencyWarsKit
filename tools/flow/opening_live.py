"""从当前已识别界面判断开局节点。"""
from flow.opening_rules import LABELS, normalize


def judge(scene, kind, branches):
    if kind in ("character_candidate", "equipment_candidate"):
        # 防：候选数据来自补给页，不能用其他页面证明缺席。
        if scene.get("screen") != "补给":
            return {**scene, "result": "uncertain", "message": "请在补给界面判断候选"}
        field = "character" if kind == "character_candidate" else "equipment"
        options = scene["options"]
        values = [option[field] for option in options if option[field]]
        complete = len(options) == 5 and len(values) == 5
    else:
        # 防：商店展开遮挡备战槽位与库存。
        if scene.get("screen") != "备战" or scene.get("shop") != "closed":
            return {**scene, "result": "uncertain", "message": "请在商店收起的备战界面判断"}
        if kind == "character_owned":
            slots = scene["slots"].values()
            values = [slot["name"] for slot in slots if slot and "name" in slot]
            complete = (scene.get("backstage_count") is not None
                        and all(slot is None or "name" in slot or slot.get("kind") == "armament"
                                for slot in scene["slots"].values()))
        else:
            inventory = scene["inventory"]
            values = [item["id"] for item in inventory.values() if "id" in item] if inventory else []
            complete = False  # 已穿戴装备不在库存结果中，不能证明未获得。
    found = {normalize(value) for value in values}
    for index, branch in enumerate(branches):
        present = normalize(branch["target"]) in found
        # 防：候选漏读或槽位未覆盖时，不能把未识别到当作不存在。
        if not present and not complete:
            return {**scene, "result": "uncertain", "message": f"{LABELS[kind]}未完整识别：{branch['target']}"}
        if present == (branch["mode"] == "present"):
            return {**scene, "result": "success", "branch": index,
                    "message": f"{LABELS[kind]}命中第 {index + 1} 条条件"}
    return {**scene, "result": "success", "branch": "otherwise", "message": f"{LABELS[kind]}走其他情况"}
