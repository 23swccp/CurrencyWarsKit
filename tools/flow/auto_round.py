"""复用备战、阵容和商店操作推进一场战斗。"""

from flow.auto_lineup import fill
from flow.auto_shop import run as shop
from flow.auto_choice import resolve
from flow.auto_armament import run as armament


def run(session, start_node=None, plan=None, equipment=None):
    steps = []
    for name, action in (("prepare", lambda: session.enter_preparation(stop_at_entry=start_node is not None)),
                         ("armament", lambda: armament(session, start_node=start_node, equipment=equipment)),
                         ("lineup", lambda: fill(session)),
                         ("shop", lambda: shop(session, plan) if plan is not None else shop(session)),
                         ("lineup-after-shop", lambda: fill(session))):
        # 防：用户在长流程中停止服务，不能继续启动下一项游戏操作。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "steps": steps}
        result = action()
        if name == "prepare":
            same_node = start_node is None or result.get("node") == start_node
            if (result["result"] == "success" and same_node and start_node is not None
                    and result["screen"] in {"选择主角", "幕后茶歇"} and result.get("stage") == "entry"):
                # 防：用户在读取入口期间停止服务，不再打开选择页。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "steps": steps}
                if result["screen"] == "选择主角":
                    result = session.protagonist_action("open")
                else:
                    result = session.tea_break_action("advance", None, stop_at_entry=True)
            if same_node:
                result = resolve(session, result, stop_at_entry=start_node is not None)
        steps.append({"step": name, "result": result["result"]})
        if name == "armament" and "opened" in result:
            steps[-1]["opened"] = result["opened"]
        if result["result"] != "success":
            return {**result, "steps": steps}
        # 茶歇等选择可能直接进入下一节点，交回刷局先检查目标。
        if name in {"prepare", "armament"} and start_node is not None and result.get("node") != start_node:
            return {**result, "steps": steps}
        if (name in {"prepare", "armament"} and start_node is not None and result["screen"] in {"选择主角", "幕后茶歇"}
                and result.get("stage") == "entry"):
            return {**result, "steps": steps}
        # 防：备战入口可能返回主角、补给或其他选择页，不能按备战处理。
        if result["screen"] != "备战":
            return {**result, "result": "uncertain", "steps": steps, "message": f"{name} 后需处理当前界面"}
    # 防：上阵结果为空或按钮是主角、茶歇等入口时不能自动出战。
    if (result["next_action"] != "start-battle"
            or not any(slot.startswith("front_") and card and "name" in card
                       for slot, card in result["slots"].items())):
        return {**result, "result": "uncertain", "steps": steps, "message": "出战按钮或前台角色待确认"}
    if session.stopping:
        return {"result": "failed", "message": "服务正在停止", "steps": steps}
    result = session.start_battle()
    steps.append({"step": "start-battle", "result": result["result"]})
    return {**result, "steps": steps}
