"""把当前方案的分支和去向写成只读的中文说明。"""
from html import escape

from PySide6.QtWidgets import QTextBrowser

from flow import logic
from flow.logic_run import blocked
from logic_editor import summary
from flow.opening_rules import ADVANCE_TARGETS, JUDGMENTS, LABELS, exits, layers, normalize, shop_policy, validate


BOARD_ACTIONS = {*ADVANCE_TARGETS, "shop", "character_owned", "equipment_owned", "restart"}
ENTRY = "程序会确认已进入 1-1 备战。若有奇遇介绍，会先关闭再核对。"
ADVANCE = "程序会自动备战、处理武装箱、补齐阵容并出战。推进期间不自动合成装备。"
CHOICES = "若有补给，选第 3 项；若有投资策略，选第 2 项；遭遇选难度最低的一项。"


def skips_to_restart(node, nodes):
    return node["kind"] in JUDGMENTS and bool(node["branches"]) and all(
        dest is not None and nodes[dest]["kind"] == "restart" for _, dest in exits(node))


def default_environment(reason, restarting):
    why = {"environment": "这条路线只检查了候选，尚未选定投资环境。",
           "environment_select": "刷新次数已用尽，仍未命中指定环境。"}.get(
               reason, "未指定投资环境。")
    purpose = "放弃本局前要先进入备战，" if restarting else ""
    return f"{why}{purpose}程序会选择当前列表的第一项并确认。"


def confirm_environment(name):
    extra = "揭示随机环境后，程序会先点中央卡片，再点确认。" if normalize(name) == "蓝海" else ""
    return f"程序会选择「{name}」并确认。{extra}{ENTRY}"


def purchase(order):
    text = f"程序会先查看当前货架，购买「{order['target']}」，本次买够 {order['quantity']} 张就停止。"
    if order.get("policy") == "required":
        text += "必须买够，未买够就重开。"
    elif order.get("policy") == "best_effort":
        text += "尽量购买，即使一张也没买到也继续下一步。"
    limit = order["refresh_limit"]
    if limit == 0:
        return text + "只看当前货架，不刷新。"
    return text + f"未买够时最多刷新 {limit} 次，免费和付费刷新都计次，付费刷新会消耗金币。"


def logic_lines(nodes, node, branch_label):
    equipment = getattr(getattr(branch_label, "__self__", None), "equipment_names", {})
    lines = {}
    numbers = {}
    if node["inputs"]:
        for ref in logic.dependencies(nodes, node["inputs"][0]):
            source = nodes[ref]
            text = summary(source, equipment)
            numbers[ref] = str(len(lines) + 1)
            refs = [numbers[k] for k in logic.inputs(source)]
            if source["kind"] in logic.INPUTS:
                text += " ← " + ("、".join(refs) or "缺少输入")
            lines[ref] = f"{len(lines)+1}. {text}"
    return lines


def render_plan(plan, names, branch_label):
    nodes = plan["nodes"]
    rows = []

    def line(text, color="#e3e7ef", *, heading=False):
        style = "font-size: 12pt; font-weight: bold; margin-top: 16px" if heading else "margin-top: 5px"
        rows.append(f'<p style="color: {color}; {style}; margin-bottom: 0">{escape(text)}</p>')

    line(plan["name"].strip() or "未命名方案", heading=True)
    try:
        start = validate(plan, names)
    except ValueError as error:
        line(f"草稿暂不能运行 · {error}", "#edb76d")
        # 未命名和未接线仍可预览，结构损坏时只显示校验提示。
        try:
            start = validate({**plan, "name": plan["name"].strip() or "未命名方案"}, names, ready=False)
        except ValueError:
            return "".join(rows)

    # 按出口顺序收集可达节点，同一节点即使有多个入口也只展开一次。
    order = [start]
    seen = {start}
    for key in order:
        for _, target in exits(nodes[key]):
            if target is not None and target not in seen:
                seen.add(target)
                order.append(target)
    levels = layers(nodes)
    actions = [k for k in order if nodes[k]["kind"] not in {"keep", "restart"}]
    steps = {key: i for i, key in enumerate(sorted(actions, key=levels.get), 1)}

    def destination(key):
        if key is None:
            return "未连接"
        kind = nodes[key]["kind"]
        if kind == "keep":
            return "保留开局，停止刷取"
        if kind == "restart":
            return "重开，回到第 1 步"
        return f"转到第 {steps[key]} 步「{LABELS[kind]}」"

    def route(condition, target, *, selected=False):
        line(f"{condition} → {destination(target)}", "#edb76d" if target is None else "#e3e7ef")
        if target is None or selected or kind not in {"start", "affix", "partner", "environment", "environment_select"}:
            return
        # 首领和环境节点执行后仍未选定环境，按具体出口说明下一步是否需要进入备战。
        following = nodes[target]
        action = "restart" if skips_to_restart(following, nodes) else following["kind"]
        if action in BOARD_ACTIONS:
            line("　↳ 走这条路线时，" + default_environment(kind, action == "restart") + ENTRY, "#73cbe6")
        elif action == "keep":
            page = "投资环境页" if kind in {"environment", "environment_select"} else "首领信息页"
            line(f"　↳ 走这条路线时，程序会停在{page}，不选择投资环境。", "#70cfaa")

    if any(nodes[k]["kind"] == "branch" for k in actions):
        line("条件分支按蓝线连接的计算结果选择出口。无法判断且未连线时默认重开。", "#a7b2c4")
    if any("branches" in nodes[k] for k in actions):
        line("同一节点内按顺序检查条件，只执行第一条命中的分支。", "#a7b2c4")
    retry = set()
    for key, number in steps.items():
        node = nodes[key]
        kind = node["kind"]
        line(f"{number:02}　{LABELS[kind]}", "#c6b5ff", heading=True)
        if kind == "start":
            route("确认入口，进入首领信息页", node["next"])
            continue
        if kind in ADVANCE_TARGETS:
            line(ADVANCE + CHOICES, "#a7b2c4")
            route(f"到达 {ADVANCE_TARGETS[kind]} 备战后", node["next"])
            continue
        if kind == "branch":
            formulas = logic_lines(nodes, node, branch_label)
            seen.update(formulas)
            for text in formulas.values():
                line(text, "#73cbe6")
            for port, target in exits(node):
                if port == "unknown" and target is None:
                    line("无法判断 → 默认重开")
                else:
                    route(logic.PORTS[port], target)
            continue
        if not node["branches"]:
            line("尚未添加条件", "#edb76d")
        elif skips_to_restart(node, nodes):
            line("所有出口都指向重开，跳过此判断，直接重开并回到第 1 步。")
            continue
        if kind in {"affix", "partner", "character_owned", "equipment_owned"} and node["branches"]:
            retry.add(LABELS[kind])
        if kind == "shop":
            if node["branches"]:
                order = node["branches"][0]
                line(purchase(order))
                route(branch_label(kind, order), order["next"])
            if not shop_policy(node):
                route("未买够", node["otherwise"])
            continue
        if kind == "environment":
            line("程序只读取三个候选并判断条件，不点击卡片。")
        selecting = kind == "environment_select"
        for i, branch in enumerate(node["branches"]):
            prefix = "如果" if i == 0 else "否则，如果"
            if selecting:
                condition = f"选中「{branch['target']}」并进入备战"
            else:
                mode, _, target = branch_label(kind, branch).partition(" ")
                condition = f"{mode}「{target}」"
            route(prefix + condition, branch["next"], selected=selecting)
            if selecting:
                line("　↳ 命中时，" + confirm_environment(branch["target"]), "#73cbe6")
        if selecting:
            line("未命中时尝试刷新，按原顺序重新选择。", "#a7b2c4")
        route("刷新次数用尽仍未命中" if selecting else "其他情况", node["otherwise"])

    if retry:
        line(f"{'、'.join(sorted(retry))}在当前页面多次识别后仍无法确认时，重开。", "#a7b2c4")
    if len(nodes) > len(seen):
        line(f"另有 {len(nodes) - len(seen)} 个节点从开始无法到达，未列入流程。", "#edb76d")
    return "".join(rows)


def route_html(plan, names, branch_label, choices):
    """沿模拟出口走一遍，只在首次需要备战的位置插入默认环境。"""
    nodes = plan["nodes"]
    rows = []
    links = []

    def card(title, detail, color="#bdadff", branches=""):
        rows.append(f'<tr><td width="56" bgcolor="#262b36" align="center">'
                    f'<b style="color:{color}">{len(rows)+1:02}</b></td>'
                    f'<td bgcolor="#303643"><b style="color:{color}">{escape(title)}</b>'
                    f'&nbsp;&nbsp; <span style="color:#c1cbdc">{escape(detail)}</span>{branches}</td></tr>')

    try:
        key = validate(plan, names)
    except ValueError as error:
        card("草稿暂不能运行", str(error), "#edb76d")
        try:
            key = validate({**plan, "name": plan["name"].strip() or "未命名方案"}, names, ready=False)
        except ValueError:
            key = None
    page = "首领信息页"
    stage = None
    reason = None
    restart = False
    while key is not None or restart:
        node = {"kind": "restart"} if restart else nodes[key]
        kind = node["kind"]
        targets = exits(node)
        if skips_to_restart(node, nodes):
            card(LABELS[kind], "全部出口都重开，跳过此判断")
            kind = "restart"
        if stage is None and kind in BOARD_ACTIONS:
            card("自动选择投资环境", default_environment(reason, kind == "restart"), "#73cbe6")
            card("确认入场", ENTRY, "#73cbe6")
            stage = "1-1"
            page = "1-1 备战"
        if kind == "keep":
            ending = "不选择投资环境，结束刷取" if stage is None else "结束刷取"
            card("保留开局", f"停在{page}，{ending}", "#70cfaa")
            break
        if kind == "restart":
            card("重开", "放弃本局，结算后从首页开始下一局", "#ff9995")
            break
        if kind == "start":
            card("开始", "进入首领信息页")
            key = node["next"]
        elif kind == "branch":
            formulas = logic_lines(nodes, node, branch_label)
            if not formulas:
                card("缺少条件", "将蓝色输出接到条件分支。", "#edb76d")
                break
            order = list(formulas)
            if any(len(logic.inputs(nodes[k])) < logic.minimum_inputs(nodes[k]["kind"])
                   for k in order if nodes[k]["kind"] in logic.INPUTS):
                card("逻辑门缺少输入", "请补全蓝色连线。", "#edb76d")
                break
            readings = {}
            for ref in order:
                source = nodes[ref]
                if source["kind"] == "condition" and source["field"] in {"affix", "partner"}:
                    readings[ref] = choices.get(ref)
            actions = []
            while True:
                result, values = logic.compute(nodes, order, readings)
                pending = logic.pending(nodes, order, values, readings)
                if not pending or result is not None:
                    break
                # 每次只取当前页面可读的条件；本次补齐数据或前进一个阶段。
                available = [ref for ref in pending if
                             (nodes[ref]["field"] == "environment" and page != "首领信息页") or
                             (stage and (nodes[ref]["field"] == "selected" or
                              nodes[ref]["field"] in logic.BOARD and
                              nodes[ref].get("stage", "current") in ("current", *logic.STAGES[:logic.STAGES.index(stage)+1])))]
                if available:
                    readings.update({ref: choices.get(ref) for ref in available})
                    continue
                if any(nodes[k]["field"] == "environment" for k in pending):
                    goal = "环境"
                elif stage is None:
                    goal = "备战"
                else:
                    goal = min(nodes[k]["stage"] for k in pending)
                if blocked(nodes, node, goal):
                    actions.append(("保留执行顺序", "继续推进将越过显式操作，走无法判断出口。"))
                    break
                if goal == "环境":
                    page, reason = "投资环境页", "environment"
                    actions.append(("读取投资环境", "只读取候选，不点击卡片。"))
                elif goal == "备战":
                    actions.append(("自动选择投资环境", default_environment(reason, False) + ENTRY))
                    stage, page = "1-1", "1-1 备战"
                else:
                    actions.append((f"自动推进至 {goal}", ADVANCE + CHOICES))
                    stage, page = goal, f"{goal} 备战"
            rows_text = []
            for ref, text in formulas.items():
                label = logic.PORTS[logic.port(values[ref])]
                if nodes[ref]["kind"] == "condition":
                    links.append((ref, {None: True, True: False, False: None}[choices.get(ref)]))
                    label = logic.PORTS[logic.port(choices.get(ref))]
                    label = f'<a href="route:{len(links)-1}" style="color:#73cbe6">〔{label}〕</a>'
                rows_text.append(f"{escape(text)}　{label}")
            card("条件分支", "点击蓝色状态切换模拟值。能确定结果时不再推进。",
                 branches='<p style="line-height:150%">' + "<br>".join(rows_text) + "</p>")
            for title, description in actions:
                card(title, description, "#73cbe6")
            port = logic.port(result)
            key = node[port]
            restart = port == "unknown" and key is None
            card(logic.PORTS[port], "默认重开" if restart else
                 "未连接" if key is None else f"继续执行「{LABELS[nodes[key]['kind']]}」")
            if restart:
                continue
        elif kind in ADVANCE_TARGETS:
            target = ADVANCE_TARGETS[kind]
            if stage > target:
                card("无法回退", f"已在{page}，无法返回 {target}", "#edb76d")
                break
            if stage == target:
                card(LABELS[kind], "已到达目标，不再出战。")
            else:
                path = " → ".join([stage, *(s for s in ADVANCE_TARGETS.values() if stage < s <= target)])
                card(LABELS[kind], f"{path}。{ADVANCE}")
                card("途中自动选择", CHOICES, "#73cbe6")
            stage = target
            page = f"{stage} 备战"
            key = node["next"]
        else:
            if kind in {"environment", "environment_select"} and stage is None:
                page = "投资环境页"
                reason = kind
            if ((kind in {"affix", "partner"} and page != "首领信息页")
                    or (kind in {"environment", "environment_select"} and stage is not None)):
                card("页面不匹配", f"已在{page}，无法执行「{LABELS[kind]}」", "#edb76d")
                break
            if not node["branches"]:
                card(LABELS[kind], "尚未设置购买目标" if kind == "shop" else "尚未添加条件", "#edb76d")
                break
            selected = choices.get(key, 0)
            lines = []
            if shop_policy(node) == "required":
                targets.append(("restart", None))
            for port, dest in targets:
                if port == "restart":
                    label = "未买够"
                elif port == "otherwise":
                    label = {"shop": "未买够", "environment_select": "刷新用尽仍未命中"}.get(kind, "其他情况")
                else:
                    label = branch_label(kind, node["branches"][port])
                destination = LABELS[nodes[dest]["kind"]] if dest is not None else "未连接"
                if port == "restart":
                    destination = "重开"
                color, marker = ("#d2c6ff", "●") if port == selected else ("#b2bed0", "○")
                links.append((key, port))
                lines.append(f'<a href="route:{len(links)-1}" style="color:{color}; text-decoration:none">'
                             f'{marker}　{escape(label)}　→　{destination}</a>')
            if kind == "shop":
                detail = f"{page}。{purchase(node['branches'][0])}"
            elif kind == "environment_select":
                detail = "程序按条件顺序选择第一个命中的环境。未命中时，有刷新次数就刷新并重新检查。"
            elif kind == "environment":
                detail = "程序只读取三个候选并判断条件，不点击卡片。"
            else:
                detail = f"程序在{page}按顺序检查条件，走第一条命中的分支。"
            card(LABELS[kind], detail, branches='<p style="line-height:150%">' + "<br>".join(lines) + "</p>")
            if kind == "environment_select" and selected != "otherwise":
                name = node["branches"][selected]["target"]
                card("确认投资环境", confirm_environment(name), "#73cbe6")
                stage = "1-1"
                page = "1-1 备战"
            if selected == "restart":
                restart = True
                continue
            key = dict(targets)[selected]
        if key is None:
            card("未连接", "请在画布上为该出口添加下一步", "#edb76d")
    return ('<table width="100%" cellspacing="5" cellpadding="11">' + "".join(rows) + "</table>", links)


def route_view(plan, names, branch_label):
    view = QTextBrowser()
    view.setObjectName("routeView")
    view.setOpenLinks(False)
    view.setStyleSheet("QTextBrowser { background: #191c23; border: none; padding: 8px; }")
    choices = {}

    def draw():
        html, links = route_html(plan, names, branch_label, choices)
        view.setHtml(f'<h3>{escape(plan["name"].strip() or "未命名方案")}</h3>'
                     '<span style="color:#b2bed0">点击分支或蓝色条件值模拟路线。仅预览，不操作游戏。</span>' + html)
        return links

    current = draw()

    def switch(url):
        key, port = current[int(url.path())]
        choices[key] = port
        scroll = view.verticalScrollBar()
        position = scroll.value()
        current[:] = draw()
        scroll.setValue(position)

    view.anchorClicked.connect(switch)
    return view
