"""从首页执行节点式开局方案。"""

import logging
from copy import deepcopy
from time import sleep

from flow.auto_advance import run as advance
from flow.auto_shop import run as shop
from flow.auto_choice import resolve
from flow.checkpoint import checkpoint
from flow.navigation import Navigator, observe_entry
from flow.opening_live import judge
from flow.logic_run import Observations
from flow.opening_rules import shop_exit, exits, ADVANCE_TARGETS, normalize
from flow.opening_stats import RunStats
from flow.withdraw import withdraw
from game import input as game_input
import service_log


def branch_for_names(branches, names):
    observed = {normalize(name) for name in names}
    for index, branch in enumerate(branches):
        if (normalize(branch["target"]) in observed) == (branch["mode"] == "present"):
            return index
    return "otherwise"


def advance_to(session, scene, target, remember=None):
    destination = tuple(map(int, target.split("-")))
    previous = session.synthesize_equipment
    # 防：刷开局时自动合成会消耗后续装备条件需要的基础装备。
    session.synthesize_equipment = False
    previous_step = None
    try:
        while not session.stopping:
            scene = resolve(session, scene, stop_at_entry=True)
            if scene["result"] != "success":
                return scene
            if remember is not None:
                scene = remember(scene)
                if scene["result"] != "success":
                    return scene
            decision, message = checkpoint(scene, destination, 0)
            if decision == "success":
                return scene
            if decision != "advance":
                return {**scene, "result": "uncertain", "message": message}
            if session.stopping:
                break
            # 防：战后截图可能停留在原帧；同关首次出现主角或茶歇入口仍需交给备战流程。
            step = (scene["node"], scene["screen"])
            if previous_step and (step == previous_step or
                                  (step[0] == previous_step[0] and step[1] == "备战")):
                return {**scene, "result": "uncertain", "message": f"推进后仍在 {step[0]}，请核对当前关卡"}
            previous_step = step
            scene = advance(session, start_node=scene["node"])
        return {"result": "failed", "message": "服务正在停止"}
    finally:
        session.synthesize_equipment = previous


def shop_step(session, order, step):
    state = {"character": order["target"], "quantity": order["quantity"], "refresh_limit": order["refresh_limit"],
             "bought": 0, "refreshed": 0, "purchases": []}
    result = shop(session, state)
    step.update(character=state["character"], bought=state["bought"], refreshed=state["refreshed"])
    if result["result"] != "success":
        return {**result, "shop_plan": state}
    # 防：刷新结果或购买条件漏读时，不将待核对的购买判为未买够后重开。
    if state.get("degraded"):
        return {**result, "result": "uncertain", "shop_plan": state,
                "message": f"刷商店待核对：{state['degraded'][-1]['message']}"}
    if session.stopping:
        return {"result": "failed", "message": "服务正在停止"}
    scene = session.observe()
    # 防：收店回执不含完整槽位，后续判断必须使用新备战画面。
    if scene["result"] != "success":
        return {**scene, "shop_plan": state}
    if scene["screen"] != "备战" or scene["shop"] != "closed":
        return {**scene, "result": "uncertain", "shop_plan": state, "message": "刷商店后未确认收起的备战页面"}
    return {**scene, "branch": shop_exit(order, state["bought"])}


def run(session, plan, publish=None):
    plans = plan if isinstance(plan, list) else [plan]
    stats = RunStats(plans)
    # 防：游戏截图或输入异常由服务统一记日志，交回中断前的统计。
    try:
        result = execute(session, plans, stats, publish)
    except game_input.ERRORS:
        if publish is not None:
            publish(stats.finish({}))
        raise
    return {**result, "statistics": stats.finish(result)}


def execute(session, plans, stats, publish):
    attempt = 0
    path = []
    while not session.stopping:
        active = plans[attempt % len(plans)]
        nodes = active["nodes"]
        start = next(key for key, node in nodes.items() if node["kind"] == "start")
        attempt += 1
        path = [{"node": start}]
        stats.begin((attempt - 1) % len(plans), path[0])
        if len(plans) > 1:
            path[0]["plan"] = active["name"]
            service_log.event("opening_rotation", attempt=attempt, plan=active["name"])
        navigator = Navigator(session, preserve_on_timeout=True)
        initial = navigator.opening_start_page()
        # 防：首页识别期间停止服务，不再启动导航。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
        # 防：当前界面不属于已确认的入口，不能继续导航或假定方案进度。
        if initial["result"] != "success":
            if initial["result"] == "failed":
                return {**initial, "attempt": attempt, "path": path}
            return {**initial, "message": f"{initial['message']}；请进入货币战争首页、模式选择或首领信息页",
                    "attempt": attempt, "path": path}
        scene = initial if initial["screen"] == "首领信息" else navigator.run(stop_at_boss=True)
        # 防：导航期间停止服务，不再判断或操作后续节点。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
        if scene["result"] == "failed":
            return {**scene, "attempt": attempt, "path": path}
        if scene["result"] != "success" or scene["screen"] != "首领信息":
            return {**scene, "result": "uncertain", "attempt": attempt, "path": path}
        facts = Observations(nodes, session)
        failure = facts.boss(navigator)
        if failure is not None:
            return {**failure, "attempt": attempt, "path": path}
        path[0]["exit"] = "next"
        node_id = nodes[start]["next"]
        forced_restart = False

        def environment():
            result = navigator.run()
            if result["result"] == "success" and any(
                    n["field"] == "environment" for n in facts.conditions.values()):
                facts.record("environment", [item["texts"][0] for item in result["options"]], True)
            return result

        def after_selection(selected):
            if selected["result"] == "failed":
                return selected
            if not selected.get("input_sent") or ("pipeline" in selected and not selected["pipeline"]["succeeded"]):
                return {**selected, "result": "uncertain"}
            entry = observe_entry(session, navigator)
            if entry["result"] == "success":
                if "target" in selected:
                    facts.record("selected", [selected["target"]], True)
                entry = facts.remember(entry)
            return entry

        def board(current):
            if current["screen"] == "首领信息":
                current = environment()
            # 防：导航期间停止服务，不再选择投资环境。
            if session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
            if current["result"] != "success" or current["screen"] != "投资环境":
                return current
            return after_selection(navigator.run(option=1))

        while not session.stopping:
            node = {"kind": "restart"} if forced_restart else nodes[node_id]
            kind = node["kind"]
            if not forced_restart:
                path.append({"node": node_id})
            stats.enter(None if forced_restart else path[-1])
            if kind == "branch":
                step = path[-1]
                scene, port = facts.decide(node, scene, step, environment, board, advance_to)
                if session.stopping:
                    break
                if scene["result"] != "success":
                    return {**scene, "attempt": attempt, "path": path}
                step["exit"] = port
                if port == "unknown":
                    service_log.event("logic_unknown", level=logging.WARNING, attempt=attempt, node=node_id,
                                      reason=step.get("reason", "条件证据不足"), values=step["values"])
                if node[port] is None:
                    forced_restart = True
                else:
                    node_id = node[port]
                continue
            if kind in ADVANCE_TARGETS:
                target = ADVANCE_TARGETS[kind]
                path[-1]["target"] = target
                scene = advance_to(session, board(scene), target, facts.remember)
                if scene["result"] != "success":
                    return {**scene, "attempt": attempt, "path": path}
                path[-1]["exit"] = "next"
                node_id = node["next"]
                continue
            if kind == "keep":
                if scene["result"] != "success":
                    return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                            "message": "保留前当前界面待确认"}
                return {**scene, "result": "success", "decision": "keep", "attempt": attempt, "path": path,
                        "message": "已保留符合方案的开局"}
            if kind == "restart":
                if scene["screen"] in {"首领信息", "投资环境"}:
                    scene = board(scene)
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                if scene["result"] == "success" and scene["screen"] in {"补给", "遭遇", "投资策略", "选择主角", "幕后茶歇"}:
                    scene = resolve(session, scene, stop_at_entry=False)
                if scene["result"] == "failed":
                    return {**scene, "attempt": attempt, "path": path}
                if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
                    return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                            "message": "重开前未确认备战界面"}
                # 防：读取重开界面期间停止服务，不再放弃对局。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                outcome = withdraw(session)
                if outcome["result"] != "success":
                    return {**outcome, "attempt": attempt, "path": path}
                stats.restart()
                if publish is not None:
                    publish(deepcopy(stats.batches))
                service_log.event("opening_restart", attempt=attempt, node=node_id, path=path)
                break
            destinations = [target for _, target in exits(node)]
            if all(nodes[target]["kind"] == "restart" for target in destinations):
                path[-1]["exit"] = "same_restart"
                forced_restart = True
                continue
            if kind in {"affix", "partner"}:
                if scene["screen"] != "首领信息":
                    return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                            "message": "首领节点不在首领信息页"}
                result = (navigator.read_affixes(node["branches"]) if kind == "affix"
                          else navigator.read_partner(node["branches"]))
                if kind == "partner":
                    for _ in range(2):
                        if result["result"] != "uncertain" or result.get("screen") != "首领信息" or session.stopping:
                            break
                        sleep(0.3)
                        result = navigator.read_partner(node["branches"])
                if result["result"] == "success":
                    scene = {**scene, **result}
            elif kind in {"environment", "environment_select"}:
                if scene["screen"] == "首领信息":
                    scene = environment()
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                if scene["result"] == "failed":
                    return {**scene, "attempt": attempt, "path": path}
                if scene["result"] != "success" or scene["screen"] != "投资环境":
                    return {**scene, "result": "uncertain", "attempt": attempt, "path": path}
                # 防：进入环境页期间停止服务，不再选择或刷新。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                if kind == "environment_select":
                    result = navigator.run(targets=[branch["target"] for branch in node["branches"]])
                    # 选择器读到的三张卡片包含刷新后的最终候选。
                    if "observed_candidates" in result:
                        candidates = result["observed_candidates"]
                        facts.record("environment", candidates, True)
                        scene = {**scene, "options": [{"texts": [name]} for name in candidates]}
                    if result.get("reason") == "no_match":
                        result = {**result, "result": "success", "branch": "otherwise"}
                    elif result["result"] == "failed":
                        return {**result, "attempt": attempt, "path": path}
                    elif result.get("input_sent") and ("pipeline" not in result or result["pipeline"]["succeeded"]):
                        index = next(i for i, branch in enumerate(node["branches"]) if branch["target"] == result["target"])
                        scene = after_selection(result)
                        if session.stopping:
                            return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                        if scene["result"] == "failed":
                            return {**scene, "attempt": attempt, "path": path}
                        if scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
                            return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                                    "message": scene.get("message", "选择投资环境后备战待确认")}
                        result = {**result, "result": "success", "branch": index}
                    else:
                        result = {**result, "result": "uncertain"}
                else:
                    options = scene["options"]
                    names = [item["texts"][0] for item in options if item.get("texts")]
                    # 防：环境标题漏读不能用于判定缺席。
                    if len(names) != 3:
                        return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                                "message": "投资环境候选名称未读全"}
                    result = {**scene, "result": "success", "branch": branch_for_names(node["branches"], names)}
            else:
                if scene["screen"] in {"首领信息", "投资环境"}:
                    scene = board(scene)
                if (not session.stopping and scene["result"] == "success"
                        and scene["screen"] in {"补给", "遭遇", "投资策略", "选择主角", "幕后茶歇"}):
                    scene = resolve(session, scene, stop_at_entry=False)
                # 防：进入备战期间停止服务，不再运行节点判断。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                if scene["result"] != "success":
                    return {**scene, "attempt": attempt, "path": path}
                if scene["screen"] != "备战":
                    return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                            "message": "未确认备战页面"}
                if kind == "shop":
                    result = shop_step(session, node["branches"][0], path[-1])
                    scene = result
                else:
                    result = judge(scene, kind, node["branches"])
                    for _ in range(2):
                        # 防：槽位或库存漏读时，用新截图重读当前页面。
                        if result["result"] != "uncertain" or session.stopping:
                            break
                        sleep(0.3)
                        observed = session.observe()
                        if observed["result"] != "success" or observed["screen"] != "备战":
                            return {**observed, "result": "uncertain" if observed["result"] == "success" else observed["result"],
                                    "attempt": attempt, "path": path}
                        scene = observed
                        result = judge(scene, kind, node["branches"])
            # 防：节点判断期间收到停止请求，不再选择下一分支。
            if session.stopping:
                return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
            if result["result"] != "success":
                # 防：首领词条或伙伴反复漏读时按用户指定策略放弃本局。
                if kind in {"affix", "partner"} and result["result"] == "uncertain" and result.get("screen") == "首领信息":
                    path[-1]["exit"] = "uncertain_restart"
                    service_log.event("opening_unconfirmed_restart", attempt=attempt, node=node_id,
                                      reason=result["message"], screenshot=result.get("screenshot"), path=path)
                    forced_restart = True
                    continue
                if (kind in {"character_owned", "equipment_owned"}
                        and result["result"] == "uncertain" and scene["result"] == "success"
                        and result.get("screen") == scene["screen"]):
                    path[-1]["exit"] = "uncertain_restart"
                    service_log.event("opening_unconfirmed_restart", attempt=attempt, node=node_id,
                                      reason=result["message"], screenshot=result.get("screenshot"), path=path)
                    forced_restart = True
                    continue
                return {**result, "attempt": attempt, "path": path}
            port = result["branch"]
            path[-1]["exit"] = port
            if port == "restart":
                forced_restart = True
                continue
            node_id = node["otherwise"] if port == "otherwise" else node["branches"][port]["next"]
        if session.stopping:
            break
    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
