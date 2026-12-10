"""按现有角色站位资料填充空上阵位。"""

from time import monotonic, sleep

from game.input import execute

def next_move(scene):
    slots = scene["slots"]
    deployment = scene["deployment"]
    current, limit = deployment["current"], deployment["limit"]
    # 防：人口 OCR 漏读，不能判断是否还有空人口。
    if current is None or limit is None:
        return {"result": "uncertain", "message": "上阵人数待确认"}
    if current >= limit:
        return {"result": "success", "message": "上阵人数已满"}
    candidates = []
    deployed = {card["name"] for slot, card in slots.items()
                if slot.startswith(("front_", "back_")) and card and "name" in card}
    for slot, card in slots.items():
        if not slot.startswith("bench_") or not card or "name" not in card or not card.get("positions"):
            continue
        # 防：实机已有灵砂上阵时，再拖另一张灵砂未能上阵。
        if card["name"] in deployed:
            continue
        candidates.append((int(slot.split("_")[1]), slot, card))
    for _, source, card in sorted(candidates):
        for position in ("front", "back"):
            if position not in card["positions"]:
                continue
            for target, occupant in slots.items():
                if target.startswith(position + "_") and occupant is None:
                    return {"result": "move", "source": source, "target": target, "name": card["name"]}
    # 防：合适的上阵槽识别成未知时，无法确认它是否为空。
    if any(occupant and occupant.get("unknown")
           for _, _, card in candidates for position in card["positions"]
           for slot, occupant in slots.items() if slot.startswith(position + "_")):
        return {"result": "uncertain", "message": "合适的上阵槽位待确认"}
    # 防：备战席有未识别角色或站位未知时，不能断言没有可上阵角色。
    if any(slot.startswith("bench_") and card and card.get("kind") != "armament"
           and ("name" not in card or not card.get("positions")) for slot, card in slots.items()):
        return {"result": "uncertain", "message": "备战席角色或站位待确认"}
    return {"result": "success", "message": "没有可填充的已识别角色或合适空槽"}


def fill(session):
    scene = session.observe()
    moves = []
    while True:
        # 防：用户停止服务后不再发送下一次上阵输入。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "moves": moves}
        # 防：界面不符或备战识别不完整时不能使用槽位坐标。
        if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
            return {**scene, "result": "uncertain", "moves": moves, "message": "自动上阵需要完整识别的备战页"}
        choice = next_move(scene)
        if choice["result"] != "move":
            return {**scene, **choice, "moves": moves}
        moved = session.move_character(choice["source"], choice["target"],
                                       backstage=scene.get("backstage_count"))
        # 防：移动入口可能在发送输入前因后台布局未确认而停止。
        if moved.get("action") != "move":
            return {**moved, "moves": moves}
        after = session.observe()
        deadline = monotonic() + 5
        cleared_hover = False
        # 防：实机拖动后角色暂时消失或目标槽显示未知，等待动画结束后核对。
        while (after["result"] == "success" and after["screen"] == "备战" and after["shop"] == "closed"
               and after["slots"][choice["source"]] is None
               and (after["slots"][choice["target"]] is None
                    or after["slots"][choice["target"]].get("unknown"))
               and not session.stopping and monotonic() < deadline):
            # 防：实机拖动后鼠标悬停使云璃卡片抬起，头像无法确认；点击空白取消悬停。
            if (after["slots"][choice["target"]] or {}).get("unknown") and not cleared_hover:
                cleared_hover = True
                after = execute("上阵取消悬停", lambda: session.controller.post_click(1450, 800), session.observe)
            else:
                sleep(0.3)
                after = session.observe()
        # 防：等待落位期间收到停止请求，不再处理可能出现的选择页。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "moves": moves}
        # 防：最后一帧识别耗时跨过期限时，悬停的未知头像尚未解除。
        if (not cleared_hover and after["result"] == "success" and after["screen"] == "备战"
                and after["shop"] == "closed" and after["slots"][choice["source"]] is None
                and (after["slots"][choice["target"]] or {}).get("unknown")):
            after = execute("上阵取消悬停", lambda: session.controller.post_click(1450, 800), session.observe)
        if after["result"] == "success" and after["screen"] == "双龙吟":
            from flow.auto_choice import resolve
            after = resolve(session, after, stop_at_entry=True)
            if after["result"] != "success":
                return {**after, "moves": moves}
        # 防：拖动可能未生效、目标被占用或识别失败，不能继续移动其他角色。
        target = after.get("slots", {}).get(choice["target"])
        if (after["result"] != "success" or after["screen"] != "备战" or after["shop"] != "closed"
                or after["slots"][choice["source"]] is not None or not target or target.get("name") != choice["name"]
                or after["deployment"]["current"] != scene["deployment"]["current"] + 1):
            return {**after, "result": "uncertain", "moves": moves,
                    "message": f"自动上阵结果待确认：{choice['source']} → {choice['target']}"}
        moves.append({"from": choice["source"], "to": choice["target"], "name": choice["name"]})
        scene = after
