"""按现有角色站位资料填充空上阵位。"""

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
    for slot, card in slots.items():
        if not slot.startswith("bench_") or not card or "name" not in card or not card.get("positions"):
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
        moved = session.move_character(choice["source"], choice["target"])
        # 防：移动入口可能在发送输入前因后台布局未确认而停止。
        if moved.get("action") != "move":
            return {**moved, "moves": moves}
        after = session.observe()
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
