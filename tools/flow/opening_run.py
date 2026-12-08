"""从首页执行节点式开局方案。"""

from flow.auto_advance import run as advance
from flow.auto_choice import resolve
from flow.navigation import Navigator
from flow.opening_live import judge
from flow.opening_rules import normalize
from flow.withdraw import withdraw
import service_log
from time import sleep


def branch_for_names(branches, names):
    observed = {normalize(name) for name in names}
    for index, branch in enumerate(branches):
        if (normalize(branch["target"]) in observed) == (branch["mode"] == "present"):
            return index
    return "otherwise"


def run(session, plan):
    nodes = plan["nodes"]
    start = next(key for key, node in nodes.items() if node["kind"] == "start")
    attempt = 0
    path = []
    while not session.stopping:
        attempt += 1
        path = [{"node": start, "exit": "next"}]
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
        node_id = nodes[start]["next"]
        forced_restart = False

        def environment():
            return navigator.run()

        def after_selection(selected):
            if selected["result"] == "failed":
                return selected
            if not selected.get("input_sent") or ("pipeline" in selected and not selected["pipeline"]["succeeded"]):
                return {**selected, "result": "uncertain"}
            # 防：环境选择期间用户停止服务，不再观察或关闭介绍。
            if session.stopping:
                return {"result": "failed", "screen": "投资环境", "message": "服务正在停止"}
            result = session.observe()
            if result["result"] != "success" or result["screen"] != "备战" or result["shop"] != "closed":
                # 防：确认备战期间停止服务，不再关闭介绍。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止"}
                intro = navigator.dismiss_adventure_intro()
                if intro is not None:
                    if intro["result"] != "success":
                        return intro
                    result = session.observe()
            return result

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
                service_log.event("opening_restart", attempt=attempt, node=node_id, path=path)
                break
            destinations = [branch["next"] for branch in node["branches"]] + [node["otherwise"]]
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
                                    "message": "选择投资环境后备战待确认"}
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
                target = "补给" if kind.endswith("candidate") else "备战"
                if scene["screen"] in {"首领信息", "投资环境"}:
                    scene = board(scene)
                while scene["result"] == "success" and scene["screen"] != target and not session.stopping:
                    if scene["screen"] in {"补给", "遭遇", "投资策略", "选择主角", "幕后茶歇"}:
                        scene = resolve(session, scene, stop_at_entry=False)
                    else:
                        break
                while scene["result"] == "success" and scene["screen"] == "备战" and target == "补给" and not session.stopping:
                    previous_node = scene["node"]
                    scene = advance(session, start_node=scene["node"])
                    # 防：推进返回同一备战节点时无法证明已前进，不能反复出战。
                    if scene["result"] == "success" and scene["screen"] == "备战" and scene["node"] == previous_node:
                        return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                                "message": "推进后节点未变化"}
                    if scene["result"] == "success" and scene["screen"] in {"遭遇", "投资策略", "选择主角", "幕后茶歇"}:
                        scene = resolve(session, scene, stop_at_entry=False)
                # 防：推进期间停止服务，不再运行节点判断。
                if session.stopping:
                    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
                if scene["result"] != "success":
                    return {**scene, "attempt": attempt, "path": path}
                if scene["screen"] != target:
                    return {**scene, "result": "uncertain", "attempt": attempt, "path": path,
                            "message": f"未确认{target}页面"}
                result = judge(scene, kind, node["branches"])
                for _ in range(2):
                    # 防：候选或槽位漏读时，用新截图重读当前页面。
                    if result["result"] != "uncertain" or session.stopping:
                        break
                    sleep(0.3)
                    observed = session.observe()
                    if observed["result"] != "success" or observed["screen"] != target:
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
                if (kind in {"character_candidate", "equipment_candidate", "character_owned", "equipment_owned"}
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
            node_id = node["otherwise"] if port == "otherwise" else node["branches"][port]["next"]
        if session.stopping:
            break
    return {"result": "failed", "message": "服务正在停止", "attempt": attempt, "path": path}
