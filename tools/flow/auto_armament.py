"""按阵容装备目标打开备战席武装箱。"""

from flow.auto_choice import resolve

EQUIPMENT = ("high_frequency_chainsaw", "counter_spiral_dance", "firepower_storm",
             "folding_knife", "lucky_star", "roller_skates", "flower_of_life")


def run(session, start_node=None):
    opened = []
    scene = session.observe()
    while True:
        # 防：用户停止服务后不再开始开箱或选择。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "opened": opened}
        # 防：开箱坐标仅适用于商店收起且已识别的备战页。
        if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
            return {**scene, "result": "uncertain", "opened": opened, "message": "自动开箱需要完整备战观察"}
        # 防：备战入场与开箱观察之间节点变化或漏读，不能在新节点操作。
        if start_node is not None and scene.get("node") != start_node:
            return {**scene, "opened": opened}
        boxes = [slot for slot, card in scene["slots"].items()
                 if slot.startswith("bench_") and card and card.get("kind") == "armament"]
        if not boxes:
            return {**scene, "opened": opened, "message": "已处理已识别武装箱"}
        slot = min(boxes, key=lambda value: int(value.split("_")[1]))
        panel = session.armament_action("open", slot)
        if panel["result"] != "success":
            return {**panel, "opened": opened}
        # 防：用户在开箱时停止服务，不再选择装备。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "opened": opened, "pending_box": slot}
        chosen = session.armament_action("priority", EQUIPMENT)
        if chosen["result"] != "success":
            return {**chosen, "opened": opened, "pending_box": slot}
        opened.append({"slot": slot, "name": chosen["name"]})
        # 防：用户在选择后停止服务，不再收取后续奖励。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "opened": opened}
        scene = session.enter_preparation(stop_at_entry=start_node is not None)
        scene = resolve(session, scene, stop_at_entry=start_node is not None)
        if scene["result"] != "success":
            return {**scene, "opened": opened}
        if (start_node is not None and scene["screen"] in {"选择主角", "幕后茶歇"}
                and scene.get("stage") == "entry"):
            return {**scene, "opened": opened}
        # 茶歇等选择可能推进节点，先交回刷局核对目标。
        if start_node is not None and scene.get("node") != start_node:
            return {**scene, "opened": opened}
