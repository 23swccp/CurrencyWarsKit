"""根据节点和生命值判断刷局是否继续、重开或停止。"""


def checkpoint(scene, target, minimum):
    node = scene.get("node")
    # 防：过场、未知节点或已越过指定备战页时不能继续出战。
    board = scene.get("screen") == "备战" or (
        scene.get("screen") in {"选择主角", "幕后茶歇"} and scene.get("stage") == "entry")
    if scene.get("result") in {"uncertain", "failed"} or not board or not node:
        return "uncertain", scene.get("message", "当前备战节点待确认")
    position = tuple(map(int, node.split("-")))
    if position < target:
        return "advance", ""
    if position > target:
        return "uncertain", f"当前节点 {node} 已越过目标"
    health = scene.get("health")
    # 防：商店遮挡或 OCR 漏读时不能按低血量重开。
    if minimum and health is None:
        return "uncertain", f"{node} 生命值待确认"
    if minimum and health < minimum:
        return "restart", f"{node} 生命值 {health} 低于 {minimum}"
    return "success", f"到达 {node}，已停止推进"
