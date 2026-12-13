"""货币战争 CLI：命令解析、调用本机服务、输出 JSON。"""

import argparse
import json
import sys


VERSION = "0.3.0"


def output(data):
    print(json.dumps(data, ensure_ascii=False))


def window_handle(value):
    try:
        handle = int(value, 16 if value.lower().startswith("0x") else 10)
    except ValueError:
        raise argparse.ArgumentTypeError("窗口句柄必须是十进制或十六进制整数") from None
    if not 0 < handle < 2 ** 64:
        raise argparse.ArgumentTypeError("窗口句柄必须是非零的 64 位无符号整数")
    return handle


def equipment_ids(text, names):
    """把逗号分隔的图鉴名称或素材 ID 转成素材 ID。返回 (可用, 无法识别)。"""
    reverse = {name: key for key, name in names.items()}
    resolved, unknown = [], []
    for token in text.replace("，", ",").split(","):
        key = token.strip()
        if not key:
            continue
        if key in names:
            resolved.append(key)
        elif key in reverse:
            resolved.append(reverse[key])
        else:
            unknown.append(key)
    return resolved, unknown


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="货币战争 CLI：窗口连接与常驻服务")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("connect-game", help="自动查找星穹铁道并连接服务")
    commands.add_parser("status", help="查询后台服务状态")
    commands.add_parser("battle-result", help="查询最近一场战斗回执")
    commands.add_parser("stop", help="等待当前操作结束，释放连接并停止服务")
    commands.add_parser("resync", help="重新截图")
    commands.add_parser("version", help="查看程序版本")
    echo = commands.add_parser("echo", help="原样返回测试文字，不执行游戏操作")
    echo.add_argument("text", help="要返回的测试文字")
    find = commands.add_parser("windows", help="通过 MaaFramework 列出窗口")
    find.add_argument("--title", default="", help="按窗口标题包含的文字筛选")
    start = commands.add_parser("start", help="在后台启动服务并连接指定窗口")
    start.add_argument("--hwnd", type=window_handle, required=True, help="windows 返回的窗口句柄")
    start.add_argument("--method", choices=["framepool", "screendc", "printwindow"],
                       default="framepool", help="截图方式；默认 framepool，不自动切换")
    start.add_argument("--input", choices=["foreground", "background"], default="foreground",
                       help="输入方式；background 为实验性后台输入")
    commands.add_parser("screenshot", help="截图到 .runtime/screenshots，返回编号后的文件路径")
    navigate = commands.add_parser("navigate", help="进入标准博弈，复位最高职级并开始对局")
    navigate.add_argument("--stop-at-boss", action="store_true", help="停在首领信息页")
    from game.nodes import ROUTES
    native = commands.add_parser("reroll", aliases=["native-reroll"], help="使用本项目操作刷局至指定备战页")
    native.add_argument("--until-node", dest="node", required=True,
                        choices=[f"{p}-{i}" for p, route in ROUTES.items() for i in range(1, len(route)+1)])
    native.add_argument("--affix", default="", help="词条正则表达式，多个以空格分隔，! 表示排除")
    native.add_argument("--environment", default="", help="投资环境正则，? 前缀表示可选")
    native.add_argument("--min-hp", dest="minimum", type=int, default=0)
    native.add_argument("--attempts", type=int, default=1, help="最多尝试局数")
    native.add_argument("--character", default="", help="需要购买的目标角色")
    native.add_argument("--quantity", type=int, default=1, help="每局需要成功购买的数量")
    native.add_argument("--refresh-limit", type=int, default=0, help="每局商店刷新次数上限")
    native.add_argument("--equipment", default="", help="已获得装备：武装箱出现时优先选择，逗号分隔，可写图鉴中文名或素材 ID")
    opening = commands.add_parser("opening-check", help="离线校验节点式开局方案，可用样本演练")
    opening.add_argument("plan", help="方案 JSON 文件")
    opening.add_argument("--sample", help="词条识别样本 JSON 文件")
    opening_run = commands.add_parser("opening-run", help="运行节点式开局方案")
    opening_run.add_argument("plan", help="方案 JSON 文件")
    opening_run.add_argument("--then", action="append", default=[], help="重开后轮换的方案，可重复添加")
    opening_read = commands.add_parser("opening-read", help="离线读取首领截图中的奇遇伙伴")
    opening_read.add_argument("image", help="1920×1080 首领信息截图")
    partner = commands.add_parser("opening-partner", help="按条件只读判断当前首领信息页的伙伴")
    partner.add_argument("--branch", action="append", required=True, help="JSON 条件，含 mode 和 target")
    affix = commands.add_parser("opening-affix", help="按条件只读判断当前首领词条")
    affix.add_argument("--branch", action="append", required=True, help="JSON 条件，含 mode 和 target")
    judge = commands.add_parser("opening-judge", help="按条件只读判断当前角色或装备")
    judge.add_argument("--kind", required=True, choices=("character_candidate", "character_owned", "equipment_candidate", "equipment_owned"))
    judge.add_argument("--branch", action="append", required=True, help="JSON 条件，含 mode 和 target")
    commands.add_parser("observe", help="只读识别当前界面并返回局势")
    commands.add_parser("prepare", help="进入备战流程，收奖励并返回观察")
    commands.add_parser("rewards", help="读取最近一次后台补领结果")
    overlay = commands.add_parser("overlay", help="开关运行时识别区域显示")
    overlay.add_argument("state", choices=("on", "off"), help="on 开启，off 关闭")
    act = commands.add_parser("act", help="执行基础输入")
    actions = act.add_subparsers(dest="action", required=True)
    actions.add_parser("collect", help="按住鼠标沿右侧奖励区遍历一轮并截图")
    actions.add_parser("withdraw", help="从备战页放弃对局并返回首页")
    actions.add_parser("auto-lineup", help="按角色站位填充空上阵位")
    actions.add_parser("auto-shop", help="购买阵容目标并使用免费刷新")
    actions.add_parser("auto-round", help="自动备战并开始一场战斗")
    actions.add_parser("auto-advance", help="自动备战并推进到下一次备战")
    actions.add_parser("shop-open", help="打开商店并确认布局")
    actions.add_parser("shop-close", help="收起商店并确认布局")
    buy = actions.add_parser("buy", help="购买一个商店角色并核对成交")
    buy.add_argument("--slot", required=True, choices=[f"shop_{i}" for i in range(1, 6)])
    actions.add_parser("trail-shop-open", help="打开开拓商店并读取货架")
    actions.add_parser("trail-shop-close", help="关闭开拓商店并确认备战")
    double_dragons = actions.add_parser("double-dragons", help="选择双龙吟羁绊并确认")
    double_dragons.add_argument("--trait", required=True, help="候选羁绊名称")
    trail_buy = actions.add_parser("trail-shop-buy", help="购买一个开拓商品并确认扣款换货")
    trail_buy.add_argument("--slot", required=True, type=int, choices=range(1, 5))
    actions.add_parser("refresh", help="按当前免费次数或费用刷新商店一次")
    actions.add_parser("supply-refresh", help="有刷新按钮且次数可用时刷新补给一次")
    supply = actions.add_parser("supply", help="选择一项补给并确认")
    supply.add_argument("--option", type=int, choices=range(1, 6), required=True, help="从左到右的选项编号")
    actions.add_parser("encounter-refresh", help="刷新所有遭遇选项一次")
    encounter = actions.add_parser("encounter", help="选择一项遭遇并确认")
    encounter.add_argument("--option", type=int, choices=(1, 2), required=True, help="从左到右的选项编号")
    tea_break = actions.add_parser("tea-break-choose", help="选择当前茶歇的一张事件卡")
    tea_break.add_argument("--option", type=int, choices=(1, 2), required=True, help="从左到右的选项编号")
    commission = actions.add_parser("tea-break-commission", help="选择并确认茶歇委托")
    commission.add_argument("--option", type=int, choices=(1, 2), required=True, help="从上到下的选项编号")
    box = actions.add_parser("armament-open", help="打开指定备战席武装箱")
    box.add_argument("--slot", required=True, choices=[f"bench_{i}" for i in range(1, 10)])
    reward = actions.add_parser("armament-choose", help="领取指定武装箱装备并核对到账")
    reward.add_argument("--option", required=True, type=int, choices=range(1, 5))
    priority = actions.add_parser("armament-priority", help="按装备 ID 的顺序选择武装箱选项")
    priority.add_argument("--equipment", nargs="+", required=True, help="装备 ID，按优先级从高到低排列")
    actions.add_parser("armament-close", help="关闭武装箱选择面板并保留箱子")
    special = actions.add_parser("special-use", help="对角色使用特殊道具")
    special.add_argument("--item", choices=("privilege", "luck"), required=True)
    special.add_argument("--target", choices=[f"{area}_{i}" for area, count in (("front", 4), ("back", 7)) for i in range(1, count + 1)], required=True)
    choice = actions.add_parser("special-choose", help="选择特殊道具的装备选项")
    choice.add_argument("--option", type=int, choices=range(1, 5), required=True)
    experience = actions.add_parser("buy-experience", help="按经验量分次购买并核对到账")
    experience.add_argument("--xp", type=int, required=True, help="要购买的经验，须为 4 的正整数倍")
    sell = actions.add_parser("sell", help="出售指定备战席角色，可一次指定多个；确认后排入后台补领")
    sell.add_argument("--from", dest="source", nargs="+", choices=[f"bench_{i}" for i in range(1, 10)],
                      required=True, help="一个或多个备战席槽位，按给出顺序依次出售")
    actions.add_parser("start-battle", help="点击出战一次，最多等待十秒确认战斗")
    actions.add_parser("continue-battle", help="点击继续挑战，等待并进入备战流程")
    actions.add_parser("settle", help="从挑战成功逐页读取并点击，回到货币战争首页")
    actions.add_parser("protagonist-open", help="打开主角选择页")
    actions.add_parser("protagonist-confirm", help="确认主角与光环，继续备战")
    character = actions.add_parser("protagonist-character", help="拖选主角角色")
    character.add_argument("--slot", choices=[f"{area}_{i}" for area, count in (("front", 4), ("back", 6))
                                            for i in range(1, count + 1)], required=True)
    for name in ("protagonist-aura", "protagonist-refresh"):
        aura = actions.add_parser(name, help="选择或刷新指定侧光环")
        aura.add_argument("--option", type=int, choices=(1, 2), required=True)
    click = actions.add_parser("click", help="按截图像素坐标单击一次并重新截图")
    click.add_argument("--x", type=int, required=True)
    click.add_argument("--y", type=int, required=True)
    drag = actions.add_parser("drag", help="按截图坐标拖动一次并重新截图")
    for flag in ("from-x", "from-y", "to-x", "to-y"):
        drag.add_argument("--" + flag, type=int, required=True)
    drag.add_argument("--duration", type=int, default=500, help="拖动时长，毫秒；1 至 10000，默认 500")
    press = actions.add_parser("press", help="按下并释放一个按键，再重新截图")
    press.add_argument("--key", required=True, type=str.lower, help="按键名，如 escape、enter、a 或 1")
    move = actions.add_parser("move", help="在备战槽位之间拖动，结果需检查截图")
    move.add_argument("--from", dest="source", required=True, help="来源槽位，如 bench_1")
    move.add_argument("--to", dest="target", required=True, help="目标槽位，如 front_1")
    environment = actions.add_parser("environment", help="选择投资环境并点击确认")
    environment.add_argument("--option", type=int, choices=(1, 2, 3), required=True, help="从左到右的选项编号")
    environment_priority = actions.add_parser("environment-priority", help="按目标顺序选择当前投资环境")
    environment_priority.add_argument("--target", dest="targets", action="append", required=True, help="环境名称，可重复，按优先顺序排列")
    for name, help_text in (("strategy", "选择投资策略并确认"), ("strategy-refresh", "刷新指定投资策略一次")):
        strategy = actions.add_parser(name, help=help_text)
        strategy.add_argument("--option", type=int, choices=(1, 2, 3), required=True, help="从左到右的选项编号")
    args = parser.parse_args()
    # 防：游戏按 4 经验一笔购买。
    if args.command == "act" and args.action == "buy-experience" and (args.xp <= 0 or args.xp % 4):
        experience.error("--xp 须为 4 的正整数倍")
    # 防：出售槽位重复，批量时会在同一格重复拖动。
    if args.command == "act" and args.action == "sell" and len(set(args.source)) != len(args.source):
        sell.error("出售槽位不能重复")
    if args.command == "act" and args.action == "environment-priority" and any(not value.strip() for value in args.targets):
        environment_priority.error("环境名称不能为空")
    if args.command in {"reroll", "native-reroll"}:
        import re
        from flow.opening_rules import normalize
        if args.attempts < 1 or args.minimum < 0:
            native.error("尝试局数须为正整数，最低生命值须非负")
        from game.traits import roster
        # 防：目标来自用户输入，名称不在角色资料中时无法识别购买。
        if (args.character and args.character not in roster()[0]) or args.quantity < 1 or args.refresh_limit < 0:
            native.error("目标角色须为已收录角色，购买数量须为正数，刷新次数须非负")
        for expression, prefixes in ((args.affix, "!！"), (args.environment, "?？")):
            for token in expression.split():
                pattern = normalize(token[1:] if token.startswith(tuple(prefixes)) else token)
                # 防：命令行中的空表达式或无效正则不能用于选择游戏动作。
                if not pattern:
                    native.error("筛选表达式不能为空")
                try:
                    re.compile(pattern)
                except re.error as error:
                    native.error(f"筛选表达式无效：{error}")
        # 防：装备名或素材 ID 不在图鉴中时，武装箱永远选不到它。
        if args.equipment:
            from game.equipment import equipment_names
            resolved, unknown = equipment_ids(args.equipment, equipment_names())
            if not resolved or unknown:
                native.error(f"武装箱装备须为图鉴中的名称或素材 ID：{'、'.join(unknown) or '空'}")
            args.equipment = resolved
    # 防：ScreenDC 截取屏幕可见内容，遮挡时不能作为后台截图。
    if args.command == "start" and args.input == "background" and args.method == "screendc":
        start.error("后台输入须使用 framepool 或 printwindow 截图")
    if args.command == "opening-run":
        from flow.opening_rules import catalog, read_json, validate
        # 防：方案文件来自命令行，执行前校验结构与出口。
        try:
            names = {entry["name"] for entry in catalog()}
            plans = []
            for path in [args.plan, *args.then]:
                current = read_json(path)
                validate(current, names)
                plans.append(current)
            args.opening_plan = plans if args.then else plans[0]
        except (OSError, ValueError) as error:
            opening_run.error(f"方案无效：{error}")
    if args.command in ("opening-partner", "opening-affix", "opening-judge"):
        # 防：条件来自命令行文本，必须是可用的伙伴条件。
        try:
            args.branches = [json.loads(value) for value in args.branch]
        except json.JSONDecodeError:
            parser.error("条件必须是 JSON 对象")
        if any(not isinstance(value, dict) or value.get("mode") not in ("present", "absent")
               or not isinstance(value.get("target"), str) or not value["target"].strip() for value in args.branches):
            parser.error("条件需要 present/absent 模式和非空名称")
    if args.command == "version":
        data = {"result": "success", "version": VERSION}
    elif args.command == "echo":
        data = {"result": "success", "text": args.text}
    elif args.command == "opening-read":
        from screens.boss_info import read_file
        try:
            data = read_file(args.image)
        # 防：图片无法读取或 OCR 初始化、识别失败时返回失败原因。
        except (OSError, ValueError, RuntimeError) as error:
            data = {"result": "failed", "message": f"{type(error).__name__}: {error}"}
    elif args.command == "opening-check":
        from flow.opening_rules import catalog, evaluate, read_json, validate
        # 防：命令行传入的方案与样本可能无法读取或格式无效。
        stage = args.plan
        try:
            names = {entry["name"] for entry in catalog()}
            plan = read_json(args.plan)
            if args.sample is None:
                validate(plan, names)
                data = {"result": "success", "name": plan["name"]}
            else:
                stage = args.sample
                sample = read_json(args.sample)
                stage = f"方案 {args.plan}，样本 {args.sample}"
                data = evaluate(plan, sample, names)
        except (OSError, ValueError) as error:
            data = {"result": "failed", "message": f"{type(error).__name__}: {error}"}
        if data["result"] != "success":
            if data["result"] == "uncertain":
                stage = data["path"][-1]["node"]
            # 防：外部方案的节点 ID 或字段含换行、终端控制字符时破坏诊断行。
            print(f"opening-check stage={stage!r} message={data['message']!r}", file=sys.stderr)
    else:
        try:
            if sys.platform != "win32":
                raise RuntimeError("窗口与运行控制目前仅支持 Windows")
            from game import input as game_input
            import service
            from game.slots import SLOTS_BY_BACKSTAGE

            # 防：未支持的按键、超出通信时限的拖动时长。
            if args.command == "act" and args.action == "press" and args.key not in game_input.KEYS:
                parser.error("不支持的按键；支持 escape、enter、space、tab、backspace、方向键、字母和数字")
            if args.command == "act" and args.action == "drag" and not 1 <= args.duration <= 10000:
                parser.error("拖动时长必须为 1 至 10000 毫秒")
            # 防：商店槽位、无效槽位或相同起终点。
            if args.command == "act" and args.action == "move" and (
                    args.source not in SLOTS_BY_BACKSTAGE[7] or args.target not in SLOTS_BY_BACKSTAGE[7]
                    or args.source == args.target):
                parser.error("来源和目标须为不同的备战席、前台或后台槽位")

            if args.command == "windows":
                service.init_maa()
                data = service.windows(args.title)
            elif args.command == "connect-game":
                data = service.connect_game()
            elif args.command == "start":
                data = service.start(args.hwnd, args.method, args.input)
            elif args.command == "status":
                data = service.status()
            elif args.command == "stop":
                data = service.stop()
            else:
                if not service.INFO.exists():
                    raise RuntimeError("服务未启动；请先运行 start --hwnd 窗口句柄")
                if args.command == "overlay":
                    data = service.request("overlay", data={"enabled": args.state == "on"})
                elif args.command == "opening-judge":
                    data = service.request("opening-judge", data={"kind": args.kind, "branches": args.branches})
                elif args.command == "opening-partner":
                    data = service.request("opening-partner", data={"branches": args.branches})
                elif args.command == "opening-affix":
                    data = service.request("opening-affix", data={"branches": args.branches})
                elif args.command == "opening-run":
                    data = service.request("opening-run", data={"plan": args.opening_plan})
                elif args.command == "navigate":
                    data = service.request("navigate", data={"stop_at_boss": args.stop_at_boss})
                elif args.command in {"reroll", "native-reroll"}:
                    data = service.request(args.command, data={key: value for key, value in vars(args).items()
                                                             if key != "command"})
                elif args.command == "act":
                    fields = {"click": ("x", "y"), "drag": ("from_x", "from_y", "to_x", "to_y", "duration"),
                              "press": ("key",), "move": ("source", "target"), "environment": ("option",),
                              "environment-priority": ("targets",),
                              "strategy": ("option",), "strategy-refresh": ("option",), "collect": (), "withdraw": (), "auto-lineup": (), "auto-shop": (), "auto-round": (), "auto-advance": (),
                              "supply": ("option",), "supply-refresh": (), "encounter": ("option",),
                              "encounter-refresh": (), "tea-break-choose": ("option",),
                              "tea-break-commission": ("option",),
                              "start-battle": (), "continue-battle": (), "settle": (), "protagonist-open": (),
                              "protagonist-confirm": (), "protagonist-character": ("slot",),
                              "protagonist-aura": ("option",), "protagonist-refresh": ("option",),
                              "armament-open": ("slot",), "armament-choose": ("option",),
                              "armament-priority": ("equipment",), "armament-close": (),
                              "special-use": ("item", "target"), "special-choose": ("option",),
                              "buy": ("slot",),
                              "buy-experience": ("xp",), "sell": ("source",), "shop-open": (), "shop-close": (),
                              "trail-shop-open": (), "trail-shop-close": (), "trail-shop-buy": ("slot",),
                              "double-dragons": ("trait",),
                              "refresh": ()}[args.action]
                    payload = {field: getattr(args, field) for field in fields}
                    if args.action == "move":
                        payload = {"from": payload["source"], "to": payload["target"]}
                    elif args.action == "sell":
                        payload = {"from": payload["source"]}
                    command = args.action + "-choose" if args.action in {"strategy", "supply", "encounter"} else args.action
                    data = service.request(command, data=payload)
                else:
                    data = service.request(args.command)
        except ModuleNotFoundError as error:
            data = {"result": "failed", "message": f"{error}；请用当前 Python 安装 requirements.txt"}
        except (OSError, RuntimeError, ValueError) as error:
            data = {"result": "failed", "message": str(error)}
    output(data)
    return 0 if data["result"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
