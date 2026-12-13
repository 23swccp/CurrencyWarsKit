"""开局方案及离线规则判断。"""
from collections import defaultdict, deque
import json
from pathlib import Path

from game.traits import roster
from flow import logic

AFFIX_DIR = Path(__file__).resolve().parents[2] / "asset" / "gui" / "affixes"
ENVIRONMENT_DIR = Path(__file__).resolve().parents[2] / "asset" / "gui" / "environments"
ADVANCE_TARGETS = {"advance_1_2": "1-2", "advance_1_3": "1-3"}
LABELS = {"start": "开始", "shop": "刷商店", "affix": "首领词条", "environment": "投资环境",
          "environment_select": "投资环境选择", "partner": "奇遇伙伴",
          "character_candidate": "角色候选", "character_owned": "已拥有角色",
          "equipment_candidate": "装备候选", "equipment_owned": "已获得装备",
          **{kind: f"打到 {target}" for kind, target in ADVANCE_TARGETS.items()},
          "restart": "重开", "keep": "保留开局"}
JUDGMENTS = frozenset(LABELS).difference(ADVANCE_TARGETS, ("start", "restart", "keep"))


LABELS.update(logic.LABELS)


def catalog():
    return json.loads((AFFIX_DIR / "index.json").read_text(encoding="utf-8"))


def environment_catalog():
    return json.loads((ENVIRONMENT_DIR / "index.json").read_text(encoding="utf-8"))


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        # 防：手工方案中重复的节点 ID 或出口字段会被 JSON 解析器静默覆盖。
        if key in fields:
            raise ValueError(f"JSON 字段 {key!r} 重复")
        fields[key] = value
    return fields


def read_json(path):
    text = Path(path).read_text(encoding="utf-8")
    try:
        return json.loads(text, object_pairs_hook=unique_fields)
    except RecursionError as error:
        # 防：外部文件过深时，JSON 解析器在校验结构前就会抛出递归错误。
        raise ValueError("JSON 嵌套过深") from error


SHOP_POLICIES = {"required": "必须买够", "best_effort": "尽量购买"}


def shop_policy(node):
    if node["kind"] == "shop" and node["branches"]:
        return node["branches"][0].get("policy")
    return None


def exits(node):
    if shop_policy(node):
        return [(0, node["branches"][0]["next"])]
    if node["kind"] == "branch":
        return [(port, node[port]) for port in logic.PORTS]
    if node["kind"] == "start" or node["kind"] in ADVANCE_TARGETS:
        return [("next", node["next"])]
    if node["kind"] in JUDGMENTS:
        return [(i, branch["next"]) for i, branch in enumerate(node["branches"])] + [
            ("otherwise", node["otherwise"])]
    return []


def layers(nodes):
    """按最长前驱路径分层，同时检查自连和循环。"""
    incoming = dict.fromkeys(nodes, 0)
    levels = dict.fromkeys(nodes, 0)
    following = defaultdict(list)
    for key, node in nodes.items():
        for _, target in exits(node):
            if target is not None:
                following[key].append(target)
                incoming[target] += 1
        for ref in logic.inputs(node):
            following[ref].append(key)
            incoming[key] += 1
    ready = deque(node_id for node_id, count in incoming.items() if count == 0)
    visited = 0
    while ready:
        node_id = ready.popleft()
        visited += 1
        for target in following[node_id]:
            levels[target] = max(levels[target], levels[node_id] + 1)
            incoming[target] -= 1
            if incoming[target] == 0:
                ready.append(target)
    # 防：方案文件或端口连线可引入无法到达终点的循环。
    if visited != len(nodes):
        raise ValueError("方案存在自连或循环")
    return levels


def validate(plan, names, *, ready=True):
    """校验文件结构。草稿可保留空出口和未接入的节点。"""
    # 防：导入的方案可能来自手工编辑、其他格式或未完成的草稿。
    if (not isinstance(plan, dict) or type(plan.get("version")) is not int or plan["version"] != 1
            or not isinstance(plan.get("name"), str) or not plan["name"].strip()
            or not isinstance(plan.get("nodes"), dict)):
        raise ValueError("方案需要版本 1、名称和节点对象")
    nodes = plan["nodes"]
    starts = []
    for node_id, node in nodes.items():
        if not isinstance(node, dict):
            raise ValueError(f"节点 {node_id} 需要对象")
        kind = node.get("kind")
        if not isinstance(kind, str) or kind not in LABELS:
            raise ValueError(f"节点 {node_id} 使用了不支持的类型 {kind!r}")
        # 防：旧方案仍可能包含 1-3 之后才能判断的补给候选。
        if ready and kind in {"character_candidate", "equipment_candidate"}:
            raise ValueError(f"刷开局截至 1-3 备战，请移除节点 {node_id}（{LABELS[kind]}）并重新连接分支")
        if "position" in node:
            position = node["position"]
            if (not isinstance(position, list) or len(position) != 2
                    or any(type(v) not in (int, float) or not -100000 <= v <= 100000 for v in position)):
                raise ValueError(f"节点 {node_id} 的坐标无效")
        if kind in logic.LABELS:
            logic.check(node_id, node, nodes, names, ready)
        if kind == "start":
            starts.append(node_id)
        if (kind == "start" or kind in ADVANCE_TARGETS) and "next" not in node:
            raise ValueError(f"{LABELS[kind]}节点 {node_id} 缺少出口")
        if kind in JUDGMENTS:
            branches = node.get("branches")
            if not isinstance(branches, list) or "otherwise" not in node:
                raise ValueError(f"节点 {node_id} 需要条件列表和其他情况出口")
            for i, branch in enumerate(branches, 1):
                if (not isinstance(branch, dict) or branch.get("mode") not in ("present", "absent")
                        or not isinstance(branch.get("target"), str) or not branch["target"].strip()
                        or (kind == "affix" and branch["target"] not in names)
                        or (kind == "environment_select" and branch["mode"] != "present")
                        or "next" not in branch):
                    raise ValueError(f"节点 {node_id} 的第 {i} 条条件无效")
            # 防：导入的商店节点会触发购买与付费刷新，必须明确唯一目标和次数。
            if kind == "shop" and branches:
                order = branches[0]
                # 防：购买方式决定未达标时的行为，不能同时指定另一条未买够连线。
                if "policy" in order and (order["policy"] not in tuple(SHOP_POLICIES) or node["otherwise"] is not None):
                    raise ValueError(f"节点 {node_id} 的购买方式无效或与未买够出口冲突")
                if (len(branches) != 1 or order["mode"] != "present" or order["target"] not in roster()[0]
                        or type(order.get("quantity")) is not int or not 1 <= order["quantity"] <= 2147483647
                        or type(order.get("refresh_limit")) is not int or not 0 <= order["refresh_limit"] <= 2147483647):
                    raise ValueError(f"节点 {node_id} 需要一个有效的刷商店角色、正数购买张数和非负刷新上限")
            if ready and not branches:
                raise ValueError(f"节点 {node_id} 至少需要一条条件")
    for node_id, node in nodes.items():
        for port, target in exits(node):
            if target is not None and (not isinstance(target, str) or target not in nodes):
                raise ValueError(f"节点 {node_id} 的出口 {port} 指向不存在的节点")
            if target is not None and nodes[target].get("kind") == "start":
                raise ValueError("开始节点不能接收连线")
            if target is not None and nodes[target]["kind"] in logic.DATA:
                raise ValueError("执行线不能连接布尔节点")
            if ready and target is None and port != "unknown":
                label = f"条件 {port + 1}" if isinstance(port, int) else "其他情况" if port == "otherwise" else "下一步"
                label = logic.PORTS.get(port, label)
                raise ValueError(f"{LABELS[node['kind']]}节点 {node_id} 的「{label}」出口未连接")
    if len(starts) != 1:
        raise ValueError("方案必须恰有一个开始节点")
    layers(nodes)
    if ready:
        reached = set()
        pending = starts.copy()
        while pending:
            node_id = pending.pop()
            if node_id not in reached:
                reached.add(node_id)
                pending.extend(target for _, target in exits(nodes[node_id]) if target is not None)
                pending.extend(logic.inputs(nodes[node_id]))
        if reached != nodes.keys():
            raise ValueError("方案存在从开始节点无法到达的节点")
    return starts[0]


def normalize(text):
    return "".join(char for char in text if not char.isspace() and char not in "·•")


def read_affixes(sample, names):
    # 防：离线样本来自外部，缺失完整标记或无法消歧的行不能用于证明缺席。
    if (not isinstance(sample, dict) or not isinstance(sample.get("observed"), list)
            or any(not isinstance(row, str) for row in sample["observed"])
            or type(sample.get("complete")) is not bool):
        raise ValueError("样本需要 observed 字符串列表和 complete 布尔值")
    known = defaultdict(list)
    for name in names:
        known[normalize(name)].append(name)
    found = set()
    complete = sample["complete"] and bool(sample["observed"])
    for text in sample["observed"]:
        row = normalize(text)
        matches = known.get(row, ())
        if len(matches) == 1:
            found.add(matches[0])
            continue
        complete = False
        # 防：去掉标点和空白后，同一行可能对应多个清单名称。
        if matches:
            continue
        # 仅容忍已观察到的单个前缀多字。短词条与长词条存在包含关系时保留待确认。
        tail = row[1:]
        matches = known.get(tail, ())
        if len(matches) == 1 and not any(tail in other for other in known if other != tail):
            found.add(matches[0])
    return found, complete


def shop_exit(order, bought):
    if bought >= order["quantity"] or order.get("policy") == "best_effort":
        return 0
    return "restart" if order.get("policy") == "required" else "otherwise"


def evaluate(plan, sample, names):
    node_id = validate(plan, names)
    nodes = plan["nodes"]
    path = []
    observations = sample if isinstance(sample, dict) and any(key in sample for key in JUDGMENTS | {"stages", "selected"}) else {"affix": sample}
    while True:
        node = nodes[node_id]
        step = {"node": node_id}
        path.append(step)
        kind = node["kind"]
        if kind in ("keep", "restart"):
            return {"result": "success", "decision": kind, "path": path}
        if kind == "start" or kind in ADVANCE_TARGETS:
            if kind in ADVANCE_TARGETS:
                step["target"] = ADVANCE_TARGETS[kind]
            port = "next"
            target = node["next"]
        elif kind == "branch":
            order = logic.dependencies(nodes, node["inputs"][0])
            readings = {ref: logic.sample_value(nodes[ref], observations, names)
                        for ref in order if nodes[ref]["kind"] == "condition"}
            value, step["values"] = logic.compute(nodes, order, readings)
            port = logic.port(value)
            target = node[port]
            if target is None:
                step["exit"] = port
                return {"result": "success", "decision": "restart", "path": path}
        elif kind == "shop":
            counts = observations.get("shop", {})
            # 防：商店样本按节点记录购买张数，不能用已有角色代替购买结果。
            if not isinstance(counts, dict) or type(counts.get(node_id)) is not int or counts[node_id] < 0:
                return {"result": "uncertain", "message": f"缺少刷商店节点 {node_id} 的购买张数", "path": path}
            order = node["branches"][0]
            port = shop_exit(order, counts[node_id])
            if port == "restart":
                step["exit"] = port
                return {"result": "success", "decision": "restart", "path": path}
            target = dict(exits(node))[port]
        else:
            # 防：不同阶段的样本不能互相证明目标未出现。
            observation_key = "environment" if kind == "environment_select" else kind
            if observation_key not in observations:
                return {"result": "uncertain", "message": f"缺少{LABELS[kind]}识别结果", "path": path}
            if kind == "affix":
                found, complete = read_affixes(observations[observation_key], names)
            elif kind in ("environment", "environment_select"):
                found, complete = read_environment(observations[observation_key])
            else:
                found, complete = read_names(observations[observation_key], kind)
            for index, branch in enumerate(node["branches"]):
                present = (branch["target"] if kind == "affix" else normalize(branch["target"])) in found
                if not present and not complete:
                    message = f"第 {index + 1} 条条件的「{branch['target']}」缺少完整识别结果"
                    return {"result": "uncertain", "message": message, "path": path}
                if present == (branch["mode"] == "present"):
                    port, target = index, branch["next"]
                    break
            else:
                if kind == "environment_select":
                    # 防：当前候选未命中，但离线样本未确认刷新次数已用尽。
                    if observations[observation_key].get("refresh_exhausted") is not True:
                        return {"result": "uncertain", "message": "未命中目标，需刷新后继续判断", "path": path}
                port, target = "otherwise", node["otherwise"]
            if kind == "environment_select" and isinstance(port, int):
                step["selection"] = branch["target"]
        step["exit"] = port
        node_id = target


def read_environment(sample):
    # 防：样本不完整或卡片名称漏读时不能确认未出现。
    if (not isinstance(sample, dict) or not isinstance(sample.get("observed"), list)
            or any(not isinstance(row, str) for row in sample["observed"])
            or type(sample.get("complete")) is not bool):
        raise ValueError("投资环境样本需要 observed 字符串列表和 complete 布尔值")
    rows = [normalize(row) for row in sample["observed"]]
    return set(rows) - {""}, sample["complete"] and len(rows) == 3 and all(rows)


def read_names(sample, kind):
    # 防：离线样本漏读或空行不能证明目标不存在。
    if (not isinstance(sample, dict) or not isinstance(sample.get("observed"), list)
            or any(not isinstance(row, str) for row in sample["observed"])
            or type(sample.get("complete")) is not bool):
        raise ValueError(f"{LABELS[kind]}样本需要 observed 字符串列表和 complete 布尔值")
    rows = [normalize(row) for row in sample["observed"]]
    complete = sample["complete"] and all(rows)
    if kind == "partner":
        complete = complete and len(rows) == 1
    return set(rows) - {""}, complete
