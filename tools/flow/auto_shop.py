"""按用户设置购买目标角色，并记录本局刷新与购买次数。"""

from flow.opening_rules import normalize


def bench_space(scene):
    bench = [card for slot, card in scene["slots"].items() if slot.startswith("bench_")]
    if any(card is None for card in bench):
        return "available"
    if any(card.get("unknown") for card in bench):
        return "unknown"
    return "full"


def run(session, plan=None):
    # 防：收到停止请求后不再打开商店。
    if session.stopping:
        return {"result": "failed", "message": "服务正在停止"}
    scene = session.observe()
    if plan is None or plan["bought"] >= plan["quantity"]:
        return scene
    if scene["result"] != "success":
        return scene
    # 防：商店坐标只适用于商店收起且已识别的备战页。
    if scene["screen"] != "备战" or scene["shop"] != "closed":
        return {**scene, "result": "uncertain", "message": "自动购买需要完整备战观察"}
    # 防：备战席已满或空位未确认时，购买操作不能接收新角色。
    space = bench_space(scene)
    if space != "available":
        return {**scene, "result": "uncertain" if space == "unknown" else "success", "shop_status": space,
                "message": "备战席空位待确认" if space == "unknown" else "备战席已满"}
    shop = session.shop("open")
    while shop["result"] == "success":
        # 防：用户停止服务后不再购买或刷新。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        offered = [slot for slot, name in shop["shop_slots"].items()
                   if name and normalize(name) == normalize(plan["character"]) and slot not in shop["shop_goods"]]
        if offered and plan["bought"] < plan["quantity"]:
            slot = offered[0]
            price = shop["shop_prices"][slot]
            # 防：目标价格漏读，不能判断能否购买。
            if price is None:
                return {**shop, "result": "uncertain", "message": "目标角色价格待确认"}
            if shop["gold"] < price:
                return session.shop("closed")
            bought = session.buy_character(slot, shop["shop_slots"][slot])
            if bought["result"] != "success":
                return bought
            plan["bought"] += 1
            plan["purchases"].append({"slot": slot, "name": plan["character"], "evidence": bought["evidence"]})
            # 防：购买期间收到停止请求，不再收起或打开商店。
            if session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
            # 重新观察空位及商店，避免沿用购买前的备战席。
            closed = session.shop("closed")
            if closed["result"] != "success":
                return closed
            scene = session.observe()
            if scene["result"] != "success":
                return scene
            if plan["bought"] >= plan["quantity"]:
                return scene
            # 防：购买后备战席满员或画面变化，不能继续使用旧商店。
            if scene["screen"] != "备战" or scene["shop"] != "closed":
                return {**scene, "result": "uncertain", "message": "购买后备战席或界面待确认"}
            space = bench_space(scene)
            if space != "available":
                return {**scene, "result": "uncertain" if space == "unknown" else "success", "shop_status": space,
                        "message": "备战席空位待确认" if space == "unknown" else "备战席已满"}
            shop = session.shop("open")
            continue
        # 防：角色名称漏读会被归为未知商品，不能当作目标不存在而刷新。
        if any(item["kind"] == "unknown" for item in shop["shop_goods"].values()):
            return {**shop, "result": "uncertain", "message": "商店商品未识别，目标角色待确认"}
        if plan["bought"] >= plan["quantity"] or plan["refreshed"] >= plan["refresh_limit"]:
            return session.shop("closed")
        mode = shop["refresh_mode"]
        if mode == "paid" and shop["gold"] < shop["refresh_cost"]:
            return session.shop("closed")
        shop = session.refresh_shop(expected_mode=mode)
        if shop["result"] == "success":
            plan["refreshed"] += 1
    return shop
