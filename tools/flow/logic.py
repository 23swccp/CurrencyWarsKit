'''独立的布尔连线与三值计算。None 表示尚不能确认。'''
from collections import Counter

LABELS = {"condition": "条件", "and": "AND · 全部", "or": "OR · 任一", "not": "NOT · 取反",
          "xor": "XOR · 恰好一个", "count": "数量门", "branch": "条件分支"}
DATA = set(LABELS) - {"branch"}
INPUTS = set(LABELS) - {"condition"}
PORTS = {"yes": "满足", "no": "不满足", "unknown": "无法判断"}
FIELDS = {"affix": "首领词条", "partner": "奇遇伙伴", "environment": "投资环境候选",
          "selected": "已选投资环境", "character_owned": "拥有角色", "equipment_owned": "拥有装备"}
BOARD = {"character_owned", "equipment_owned"}
STAGES = ("1-1", "1-2", "1-3")
OPS = {"ge": "至少", "le": "至多", "eq": "恰好"}


def inputs(node):
    return node["inputs"] if node["kind"] in INPUTS else ()


def minimum_inputs(kind):
    return 2 if kind in ("and", "or", "xor") else 1


def check(key, node, nodes, names, ready):
    # 防：外部方案可缺少条件、端口或引用不兼容的节点。
    kind = node["kind"]
    if kind == "condition":
        field, target = node.get("field"), node.get("target")
        if (not isinstance(field, str) or field not in FIELDS or not isinstance(target, str)
                or not target.strip() or (field == "affix" and target not in names)
                or (field == "character_owned" and
                    (type(node.get("quantity", 1)) is not int or not 1 <= node.get("quantity", 1) <= 2147483647))
                or (node.get("stage", "current") != "current" and
                    (field not in BOARD or node["stage"] not in STAGES))):
            raise ValueError(f"条件 {key} 的目标、数量或观察时机无效")
        return
    refs = node.get("inputs")
    if (not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in nodes
            or not isinstance(nodes[ref], dict) or not isinstance(nodes[ref].get("kind"), str)
            or nodes[ref]["kind"] not in DATA for ref in refs) or len(set(refs)) != len(refs)):
        raise ValueError(f"{key} 的输入必须引用不同的条件或逻辑门")
    minimum = minimum_inputs(kind)
    if (ready and len(refs) < minimum) or (kind in ("branch", "not") and len(refs) > 1):
        raise ValueError(f"{LABELS[kind]} {key} 需要{'恰好' if kind in ('branch','not') else '至少'} {minimum} 个输入")
    if kind == "branch" and not PORTS.keys() <= node.keys():
        raise ValueError(f"条件分支 {key} 缺少出口")
    if kind == "count" and (not isinstance(node.get("op"), str) or node["op"] not in OPS
                            or type(node.get("threshold")) is not int or not 0 <= node["threshold"] <= 2147483647):
        raise ValueError(f"数量门 {key} 的比较或数量无效")


def gate(node, values):
    kind = node["kind"]
    if kind == "not":
        return None if values[0] is None else not values[0]
    low = values.count(True)
    high = low + values.count(None)
    if kind == "count":
        op, number = node["op"], node["threshold"]
    else:
        op, number = {"and": ("ge", len(values)), "or": ("ge", 1), "xor": ("eq", 1)}[kind]
    if op == "ge":
        return True if low >= number else False if high < number else None
    if op == "le":
        return True if high <= number else False if low > number else None
    return False if not low <= number <= high else True if low == high else None


def dependencies(nodes, root):
    '''按输入先于使用者的顺序展开共享子图。'''
    order, seen = [], set()
    stack = [(root, False)]
    while stack:
        key, expanded = stack.pop()
        if expanded:
            order.append(key)
        elif key not in seen:
            seen.add(key)
            stack.append((key, True))
            stack.extend((ref, False) for ref in reversed(inputs(nodes[key])))
    return order


def pending(nodes, order, values, readings):
    """只追踪仍可能改变结论的输入，已确定的子表达式不触发推进。"""
    needed = {order[-1]}
    for key in reversed(order):
        if key in needed and values[key] is None:
            needed.update(inputs(nodes[key]))
    return [key for key in order if key in needed and key not in readings and nodes[key]["kind"] == "condition"]


def compute(nodes, order, readings):
    values = {}
    for key in order:
        node = nodes[key]
        values[key] = (readings.get(key) if node["kind"] == "condition"
                       else gate(node, [values[ref] for ref in inputs(node)]))
    return values[order[-1]], values


def port(value):
    return "unknown" if value is None else "yes" if value else "no"


def match(node, names, complete):
    from flow.opening_rules import normalize
    count = Counter(normalize(name) for name in names)[normalize(node["target"])]
    if count >= (node.get("quantity", 1) if node["field"] == "character_owned" else 1):
        return True
    return False if complete else None


def sample_value(node, sample, names):
    from flow.opening_rules import read_affixes, read_environment, read_names
    stage = node.get("stage", "current")
    field = node["field"]
    if stage != "current":
        stages = sample.get("stages", {})
        # 防：导入的阶段样本应按关卡分组。
        if not isinstance(stages, dict) or not isinstance(stages.get(stage, {}), dict):
            raise ValueError("stages 需要按关卡提供观察对象")
        sample = stages.get(stage, {})
    if field not in sample:
        return None
    row = sample[field]
    if field == "affix":
        found, complete = read_affixes(row, names)
        return True if node["target"] in found else False if complete else None
    if field == "environment":
        return match(node, *read_environment(row))
    _, complete = read_names(row, field)
    return match(node, row["observed"], complete)
