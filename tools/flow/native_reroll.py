"""以本项目的界面操作、策略和战斗监测执行刷局。"""

import re

from flow.auto_advance import run as advance
from flow.auto_choice import resolve
from flow.navigation import Navigator
from flow.opening_rules import normalize
from flow.checkpoint import checkpoint
from flow.withdraw import withdraw
from flow.auto_shop import run as shop
from flow.auto_lineup import fill
import service_log


def affix_decision(expression, found):
    required, excluded = [], []
    for token in expression.split():
        negative = token.startswith(("!", "！"))
        pattern = re.compile(normalize(token[1:] if negative else token))
        (excluded if negative else required).append(pattern)
    for pattern in excluded:
        if any(pattern.search(normalize(name)) for name in found):
            return "restart", f"命中排除词条：{pattern.pattern}"
    # 防：首领页 OCR 尚不能确认所有词条均已读全。
    for pattern in required:
        if not any(pattern.search(normalize(name)) for name in found):
            return "uncertain", f"要求的词条待确认：{pattern.pattern}"
    if excluded:
        return "uncertain", "排除词条是否缺席待确认"
    return "advance", ""


def environment_patterns(expression):
    tokens = expression.split()
    ordered = [token for token in tokens if not token.startswith(("?", "？"))]
    ordered += [token for token in tokens if token.startswith(("?", "？"))]
    return [normalize(token[1:] if token.startswith(("?", "？")) else token) for token in ordered]


def run(session, options):
    previous = session.synthesize_equipment
    # 防：刷开局到达目标节点就放弃对局，合成装备只会改变库存并多一条待核对分支。
    session.synthesize_equipment = False
    try:
        return reroll(session, options)
    finally:
        session.synthesize_equipment = previous


def reroll(session, options):
    target = tuple(map(int, options["node"].split("-")))
    for attempt in range(1, options["attempts"] + 1):
        plan = ({"character": options["character"], "quantity": options["quantity"],
                 "refresh_limit": options["refresh_limit"], "bought": 0, "refreshed": 0, "purchases": []}
                if options.get("character") else None)
        # 防：用户停止服务后不再开始新局。
        if session.stopping:
            return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
        navigator = Navigator(session)
        buttons, _ = navigator.observe()
        # 防：已有未完成对局或不在首页时不能自行开始新局。
        if not any("开始" in text and "货币战争" in text for text in buttons):
            return {**session.capture(), "result": "uncertain", "attempt": attempt, "message": "请从货币战争首页开始"}
        boss = navigator.run(stop_at_boss=True)
        if boss["result"] != "success":
            return {**boss, "attempt": attempt}
        # 防：导航返回成功但停在其他页面，不能当成完成刷局。
        if boss["screen"] != "首领信息":
            return {**boss, "result": "uncertain", "attempt": attempt, "message": "未确认首领信息页"}
        # 防：用户在导航期间停止服务，不再读取条件或推进开局。
        if session.stopping:
            return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
        restart_reason = ""
        if options["affix"]:
            boss = navigator.read_affixes([])
            if boss["result"] != "success":
                return {**boss, "attempt": attempt}
            decision, message = affix_decision(options["affix"], boss["affixes"])
            if decision == "uncertain":
                return {**boss, "result": decision, "attempt": attempt, "message": message}
            if decision == "restart":
                restart_reason = message
                if attempt == options["attempts"]:
                    return {**boss, "result": "failed", "attempt": attempt, "message": f"达到尝试上限：{message}"}
        # 防：用户在识别词条期间停止服务，不再进入投资环境。
        if session.stopping:
            return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
        environment = navigator.run()
        if environment.get("result") in {"failed", "uncertain"}:
            return {**environment, "attempt": attempt}
        if environment.get("screen") != "投资环境":
            return {**environment, "result": "uncertain", "attempt": attempt}
        expression = options["environment"] if not restart_reason else ""
        required_environment = any(not token.startswith(("?", "？")) for token in expression.split())
        patterns = environment_patterns(expression)
        # 防：用户在环境识别期间停止服务，不再选择环境。
        if session.stopping:
            return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
        selected = navigator.run(patterns=patterns) if patterns else navigator.run(option=1)
        if selected.get("reason") == "no_match":
            if required_environment:
                restart_reason = selected["message"]
                if attempt == options["attempts"]:
                    return {**selected, "attempt": attempt, "message": f"达到尝试上限：{restart_reason}"}
            # 防：确认环境未命中后停止服务，不再选择环境进入待放弃的对局。
            if session.stopping:
                return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
            selected = navigator.run(option=1)
        # 防：环境选择可能在输入前失败，不能按已选择继续。
        if selected["result"] == "failed":
            return {**selected, "attempt": attempt}
        if not selected.get("input_sent"):
            return {**selected, "result": "uncertain", "attempt": attempt, "message": "投资环境未确认选择"}
        # 防：蓝海随机环境确认 Pipeline 失败时可能仍停留在揭示页。
        if "pipeline" in selected and not selected["pipeline"]["succeeded"]:
            return {**selected, "result": "uncertain", "attempt": attempt}
        # 环境选择当前返回待确认；只读观察确认备战后才能继续。
        scene = session.observe()
        if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
            # 防：备战识别期间服务停止，不再读取或关闭介绍。
            if session.stopping:
                return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
            intro = navigator.dismiss_adventure_intro()
            if intro is not None:
                if intro["result"] != "success":
                    return {**intro, "attempt": attempt}
                scene = session.observe()
        if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
            return {**scene, "result": "uncertain", "attempt": attempt,
                    "message": f"投资环境选择后备战待确认：{selected.get('message', '')}"}
        if restart_reason:
            decision, message = "restart", restart_reason
        else:
            decision, message = checkpoint(scene, target, options["minimum"])
        while decision == "advance" and not session.stopping:
            scene = advance(session, start_node=scene["node"], plan=plan,
                            equipment=options.get("equipment") or None)
            if scene["result"] == "success" and scene["screen"] in {"补给", "遭遇", "投资策略"}:
                scene = resolve(session, scene)
            if scene["result"] != "success":
                return {**scene, "attempt": attempt, **({"shop_plan": plan} if plan is not None else {})}
            decision, message = checkpoint(scene, target, options["minimum"])
        if decision == "success" and plan is not None and plan["bought"] < plan["quantity"]:
            if scene["screen"] != "备战":
                return {**scene, "result": "uncertain", "attempt": attempt, "shop_plan": plan,
                        "message": "目标节点的商店尚未可用"}
            scene = shop(session, plan)
            if scene["result"] != "success":
                return {**scene, "attempt": attempt, "shop_plan": plan}
            while plan["bought"] < plan["quantity"] and scene.get("shop_status") == "full":
                scene = fill(session)
                if scene["result"] != "success":
                    return {**scene, "attempt": attempt, "shop_plan": plan}
                if not scene["moves"]:
                    break
                scene = shop(session, plan)
                if scene["result"] != "success":
                    return {**scene, "attempt": attempt, "shop_plan": plan}
            if plan["bought"] < plan["quantity"]:
                decision, message = "restart", f"目标角色购买 {plan['bought']}/{plan['quantity']}"
            scene = {**scene, "shop_plan": plan}
        elif decision == "success" and plan is not None:
            scene = {**scene, "shop_plan": plan}
        # 防：用户在战斗推进期间停止服务，不再重开。
        if session.stopping:
            return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
        if decision != "restart":
            return {**scene, "result": decision, "attempt": attempt, "message": message}
        service_log.event("reroll_restart", attempt=attempt, reason=message)
        if attempt == options["attempts"]:
            return {**scene, "result": "failed", "attempt": attempt, "message": f"达到尝试上限：{message}"}
        # 防：用户在记录重开原因期间停止服务，不再放弃本局。
        if session.stopping:
            return {"result": "failed", "attempt": attempt, "message": "服务正在停止"}
        outcome = withdraw(session)
        if outcome["result"] != "success":
            return {**outcome, "attempt": attempt}
