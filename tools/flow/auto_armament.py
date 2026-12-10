"""按阵容装备目标打开备战席武装箱。"""

from flow.auto_choice import resolve

EQUIPMENT = ("high_frequency_chainsaw", "counter_spiral_dance", "firepower_storm",
             "folding_knife", "lucky_star", "roller_skates", "flower_of_life")


def priority(equipment=None):
    """用户指定的装备排在默认优先级前面，重复的只留一次。"""
    return tuple(dict.fromkeys((*(equipment or ()), *EQUIPMENT)))


def run(session, start_node=None, equipment=None):
    wanted = priority(equipment)
    opened = []
    missed = []
    skipped = set()
    scene = session.observe()
    while True:
        # 防：用户停止服务后不再开始开箱或选择。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "opened": opened, "missed": missed}
        # 防：开箱坐标仅适用于商店收起且已识别的备战页。
        if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
            return {**scene, "result": "uncertain", "opened": opened, "missed": missed,
                "message": "自动开箱需要完整备战观察"}
        # 防：备战入场与开箱观察之间节点变化或漏读，不能在新节点操作。
        if start_node is not None and scene.get("node") != start_node:
            return {**scene, "opened": opened, "missed": missed}
        boxes = [slot for slot, card in scene["slots"].items()
                 if slot.startswith("bench_") and card and card.get("kind") == "armament"
                 and slot not in skipped]
        if not boxes:
            return {**scene, "opened": opened, "missed": missed, "message": "已处理已识别武装箱"}
        slot = min(boxes, key=lambda value: int(value.split("_")[1]))
        panel = session.armament_action("open", slot)
        if panel["result"] != "success":
            return {**panel, "opened": opened, "missed": missed}
        # 防：用户在开箱时停止服务，不再选择装备。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "opened": opened, "missed": missed, "pending_box": slot}
        chosen = session.armament_action("priority", wanted)
        # 防：箱内没有想要的装备时关掉面板保留箱子（点左下角，维护者实机确认），留给后续节点。
        if chosen["result"] != "success" and chosen.get("reason") == "no_match" and wanted != EQUIPMENT:
            closed = session.armament_action("close", None)
            if closed["result"] != "success":
                return {**closed, "opened": opened, "missed": missed, "pending_box": slot}
            skipped.add(slot)
            missed.append({"slot": slot, "skipped": True})
            scene = session.observe()
            continue
        if chosen["result"] != "success":
            return {**chosen, "opened": opened, "missed": missed, "pending_box": slot}
        opened.append({"slot": slot, "name": chosen["name"]})
        # 防：用户在选择后停止服务，不再收取后续奖励。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "opened": opened, "missed": missed}
        scene = session.enter_preparation(stop_at_entry=start_node is not None)
        scene = resolve(session, scene, stop_at_entry=start_node is not None)
        if scene["result"] != "success":
            return {**scene, "opened": opened, "missed": missed}
        if (start_node is not None and scene["screen"] in {"选择主角", "幕后茶歇"}
                and scene.get("stage") == "entry"):
            return {**scene, "opened": opened, "missed": missed}
        # 茶歇等选择可能推进节点，先交回刷局核对目标。
        if start_node is not None and scene.get("node") != start_node:
            return {**scene, "opened": opened, "missed": missed}
