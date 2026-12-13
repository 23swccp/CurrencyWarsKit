'''一局内的条件快照与按需推进。'''
from time import sleep

from flow import logic
from flow.opening_rules import ADVANCE_TARGETS, exits
from flow.auto_choice import resolve


def blocked(nodes, branch, goal):
    '''只检查尚未执行的路线，不跨过需要在原页面完成的操作。'''
    pending = [target for _, target in exits(branch) if target is not None]
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        node = nodes[key]
        kind = node["kind"]
        if kind in {"affix", "partner"}:
            return True
        if goal != "环境" and kind in {"environment", "environment_select"}:
            return True
        if goal in logic.STAGES and (kind == "shop" or
                                     (kind in ADVANCE_TARGETS and ADVANCE_TARGETS[kind] < goal)):
            return True
        if kind not in ADVANCE_TARGETS:
            pending.extend(target for _, target in exits(node) if target is not None)
    return False


def board_value(scene, condition):
    if condition["field"] == "character_owned":
        cards = list(scene["slots"].values())
        complete = scene.get("backstage_count") is not None and all(
            not card or "name" in card or card.get("kind") == "armament" for card in cards)
        return logic.match(condition, [card["name"] for card in cards if card and "name" in card], complete)
    # 防：已穿戴装备不在库存里，未看到图标不能证明未获得。
    items = scene["inventory"]
    return logic.match(condition, [item["id"] for item in items.values() if "id" in item] if items else [], False)


class Observations:
    def __init__(self, nodes, session):
        self.nodes = nodes
        self.session = session
        self.conditions = {k: n for k, n in nodes.items() if n["kind"] == "condition"}
        self.known = {}

    def record(self, field, names, complete):
        for key, condition in self.conditions.items():
            if condition["field"] == field:
                self.known[key] = logic.match(condition, names, complete)

    def boss(self, nav):
        fields = {n["field"] for n in self.conditions.values()}
        if "affix" in fields:
            result = nav.read_affixes([])
            if result["result"] != "success":
                return result
            self.record("affix", result["affixes"], result["affix_complete"])
        if "partner" in fields:
            for attempt in range(3):
                if self.session.stopping:
                    return {"result": "failed", "message": "服务正在停止"}
                result = nav.read_partner([])
                if result.get("screen") != "首领信息" or result["result"] == "failed":
                    return result
                if result["result"] == "success":
                    self.record("partner", [result["partner"]], True)
                    break
                if attempt < 2:
                    sleep(0.3)

    def remember(self, scene, current=()):
        '''关卡条件记录首次备战；同一批当前条件共用最多三帧。'''
        stage = scene.get("node")
        keys = [k for k, n in self.conditions.items() if n["field"] in logic.BOARD and
                (k in current or (n.get("stage", "current") == stage and k not in self.known))]
        if not keys or scene["result"] != "success" or scene["screen"] != "备战" or scene["shop"] != "closed":
            return scene
        for attempt in range(3):
            self.known.update({key: board_value(scene, self.nodes[key]) for key in keys})
            if attempt == 2 or all(self.known[key] is not None for key in keys):
                break
            sleep(0.3)
            if self.session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
            scene = self.session.observe()
            if scene["result"] != "success":
                return scene
            # 防：重读时已切页，不能把新关卡的数据归给旧关卡。
            if scene["screen"] != "备战" or scene["shop"] != "closed" or scene.get("node") != stage:
                return {**scene, "result": "uncertain", "message": "逻辑条件重读时备战页面变化"}
        return scene

    def decide(self, node, scene, step, environment, board, advance):
        order = logic.dependencies(self.nodes, node["inputs"][0])
        refs = [k for k in order if k in self.conditions]
        current = {k for k in refs if self.nodes[k]["field"] in logic.BOARD
                   and self.nodes[k].get("stage", "current") == "current"}
        for key in current:
            self.known.pop(key, None)
        while scene["result"] == "success" and not self.session.stopping:
            value, values = logic.compute(self.nodes, order, self.known)
            step["values"] = values
            if value is not None:
                return scene, logic.port(value)
            pending = [self.nodes[k] for k in logic.pending(self.nodes, order, values, self.known)]
            if not pending:
                break
            if scene["screen"] == "首领信息" and any(n["field"] == "environment" for n in pending):
                goal = "环境"
            elif not any(n["field"] in logic.BOARD | {"selected"} for n in pending):
                break
            elif scene["screen"] in {"首领信息", "投资环境"}:
                goal = "备战"
            elif scene["screen"] in {"选择主角", "幕后茶歇", "补给", "遭遇", "投资策略"}:
                goal = scene["screen"]
            elif scene["screen"] == "备战" and scene["shop"] == "closed":
                # 防：关卡号漏读，无法判断应推进还是读取历史。
                if not scene.get("node"):
                    return {**scene, "result": "uncertain", "message": "条件分支未确认当前关卡"}, "unknown"
                prior = len(self.known)
                scene = self.remember(scene, current - self.known.keys())
                if scene["result"] != "success":
                    return scene, "unknown"
                if len(self.known) != prior:
                    continue
                stages = [n["stage"] for n in pending if n.get("stage", "current") in logic.STAGES
                          and n["stage"] > scene["node"]]
                if not stages:
                    break
                goal = min(stages)
            else:
                break
            if blocked(self.nodes, node, goal):
                step["reason"] = "自动推进会越过显式操作"
                break
            actions = step.setdefault("automatic", [])
            # 防：当前入口处理完仍回到同一页面，不能重复选择或推进。
            if goal in actions and goal in {"环境", "备战", *logic.STAGES}:
                return {**scene, "result": "uncertain", "message": f"条件分支未能推进至{goal}"}, "unknown"
            actions.append(goal)
            if goal == "环境":
                scene = environment()
            elif goal == "备战":
                scene = board(scene)
            elif goal in logic.STAGES:
                scene = advance(self.session, scene, goal, self.remember)
            else:
                scene = resolve(self.session, scene)
                if scene["result"] != "success":
                    return scene, "unknown"
                if scene["screen"] != "备战":
                    return {**scene, "result": "uncertain", "message": "自动选择后备战待确认"}, "unknown"
        return scene, "unknown"
