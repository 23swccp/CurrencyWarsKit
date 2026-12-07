"""为自主流程处理已支持的补给和遭遇选择。"""

from screens.double_dragons import run as double_dragons

AURAS = ("逐日", "一瞬提拔", "灵魂打击者", "天选幸运儿")


def protagonist(session, scene):
    if scene["stage"] == "entry":
        return session.protagonist_action("open")
    if scene["character"] is None:
        choices = [(slot, card["name"]) for slot, card in scene["characters"].items()
                   if slot.startswith("front_") and card and card.get("name")]
        # 防：没有已识别的阵容目标，不能凭未知头像选择主角。
        if not choices:
            return {**scene, "result": "uncertain", "message": "主角候选未识别到可用角色"}
        slot, name = min(choices)
        return session.protagonist_action("character", slot=slot, expected=name)
    # 防：中央头像识别不清时不能选择光环或确认。
    if "name" not in scene["character"]:
        return {**scene, "result": "uncertain", "message": "已选择的主角待确认"}
    if scene["confirm_enabled"]:
        return session.protagonist_action("confirm")
    choices = [(AURAS.index(item["name"]), int(item["slot"].split("_")[1]), item)
               for item in scene["options"] if item["name"] in AURAS]
    if choices:
        _, option, expected = min(choices, key=lambda item: (item[0], item[1]))
    else:
        option, expected = 1, scene["options"][0]
    result = session.protagonist_action("aura", option=option, expected=expected)
    # 防：两次点击后确认按钮未亮，不能重复选择光环。
    if result["result"] == "success" and not result["confirm_enabled"]:
        return {**result, "result": "uncertain", "message": "光环选择后确认按钮未亮"}
    return result


def resolve(session, scene, stop_at_entry=False):
    while scene["result"] == "success" and scene["screen"] in {"补给", "遭遇", "投资策略", "选择主角", "幕后茶歇", "双龙吟"}:
        # 防：用户停止服务后不再进行界面选择。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        if stop_at_entry and scene.get("stage") == "entry" and scene["screen"] in {"选择主角", "幕后茶歇"}:
            return scene
        if scene["screen"] == "双龙吟":
            # 防：当前候选没有连击时不能推断其他羁绊适合阵容。
            if not any(item["trait"] == "连击" for item in scene["options"]):
                return {**scene, "result": "uncertain", "message": "双龙吟未出现连击，请选择羁绊"}
            chosen = double_dragons(session, "连击")
            if chosen["result"] != "success":
                return chosen
            # 防：用户在确认羁绊期间停止服务，不再进入备战操作。
            if session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
            scene = session.enter_preparation(stop_at_entry=stop_at_entry)
        elif scene["screen"] == "补给":
            option = 3
            expected = scene["options"][option - 1]
            scene = session.supply_action("choose", option, expected=expected)
        elif scene["screen"] == "遭遇":
            # 防：难度漏读时不能比较遭遇风险。
            if any(item["difficulty"] is None for item in scene["options"]):
                return {**scene, "result": "uncertain", "message": "遭遇难度待确认"}
            option = min((item["difficulty"], int(item["slot"].split("_")[1]))
                         for item in scene["options"])[1]
            expected = scene["options"][option - 1]
            scene = session.encounter_action("choose", option, expected=expected)
        elif scene["screen"] == "投资策略":
            scene = session.investment_strategy("choose", 2, expected=scene["options"][1])
        elif scene["screen"] == "选择主角":
            scene = protagonist(session, scene)
        else:
            if scene["stage"] == "menu":
                # 防：生命值漏读时无法决定是否需要回血。
                if scene["health"] is None:
                    return {**scene, "result": "uncertain", "message": "茶歇生命值待确认"}
                recovery = [item for item in scene["options"] if "health_recovery" in item]
                # 防：低血量时回血选项未读出，不能按普通事件处理。
                if scene["health"] <= 40 and not recovery:
                    return {**scene, "result": "uncertain", "message": "茶歇回血选项待确认"}
                chosen = recovery[0] if scene["health"] <= 40 else scene["options"][0]
                scene = session.tea_break_action("choose", chosen["slot"], expected=chosen, stop_at_entry=stop_at_entry)
            elif scene["stage"] == "commission":
                chosen = scene["options"][-1]
                scene = session.tea_break_action("commission", chosen["slot"], expected=chosen, stop_at_entry=stop_at_entry)
            elif scene["stage"] in {"dialogue", "reward", "settlement"}:
                scene = session.tea_break_action("advance", None, stop_at_entry=stop_at_entry)
            else:
                return {**scene, "result": "uncertain", "message": "茶歇阶段待确认"}
    return scene
