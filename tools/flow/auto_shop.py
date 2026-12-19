"""按用户设置购买目标角色，并记录本局刷新与购买次数。"""

import service_log
from flow.opening_rules import normalize
from screens.trail_shop import SCREEN as TRAIL_SHOP, TrailShop


def bench_space(scene):
    bench = [card for slot, card in scene["slots"].items() if slot.startswith("bench_")]
    if any(card is None for card in bench):
        return "available"
    if any(card.get("unknown") for card in bench):
        return "unknown"
    return "full"


def refresh_usable(shop):
    """刷新按钮和这次刷新真正用到的数字都在场，才有刷新资格。"""
    if shop.get("result") != "success" or shop.get("refresh_mode") not in {"free", "paid"}:
        return False
    if shop["refresh_mode"] == "paid":
        # 付费刷新要知道费用和付得起；免费刷新不需要金币。
        return shop.get("refresh_cost") is not None and shop.get("gold") is not None
    return shop.get("free_refreshes") is not None


def refresh_gap(shop):
    """指出刷新读不全的具体一项，便于日志区分按钮、次数、费用和金币。"""
    if shop.get("result") != "success":
        return "frame"
    if shop.get("refresh_mode") not in {"free", "paid"}:
        return "mode"
    if shop["refresh_mode"] == "paid":
        return "cost" if shop.get("refresh_cost") is None else "gold"
    return "count"


def degrade(plan, field, message):
    """记录一次读数降级，供刷局结束时汇总，不静默继续。"""
    plan.setdefault("degraded", []).append({"field": field, "message": message})
    service_log.event("reroll_degrade", field=field, message=message)


def run(session, plan=None):
    # 防：收到停止请求后不再打开商店。
    if session.stopping:
        return {"result": "failed", "message": "服务正在停止"}
    scene = session.observe()
    # 防：上阵触发羁绊后，开拓商店可能延迟到购买阶段才出现。
    if scene["result"] == "success" and scene["screen"] == TRAIL_SHOP:
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        closed = TrailShop(session).run("close")
        if closed["result"] != "success":
            return closed
        scene = session.observe()
    if plan is None or plan["bought"] >= plan["quantity"]:
        return scene
    if scene["result"] != "success":
        return scene
    # 防：投资策略结束后商店可能自动展开，先收起一次才能核对备战席。
    if scene["screen"] == "备战" and scene["shop"] == "open":
        # 防：观察期间停止服务，不再点击收起。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        closed = session.shop("closed")
        if closed["result"] != "success":
            return closed
        scene = session.observe()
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
    # 防：重新观察期间停止服务，不再开店。
    if session.stopping:
        return {"result": "failed", "message": "服务正在停止"}
    shop = session.shop("open")
    while shop["result"] == "success":
        # 防：用户停止服务后不再购买或刷新。
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        offered = [slot for slot, name in shop["shop_slots"].items()
                   if name and normalize(name) == normalize(plan["character"]) and slot not in shop["shop_goods"]]
        if offered and plan["bought"] < plan["quantity"]:
            # 防：售价或金币在本帧读不到时购买判定降级过一次，本局不再重复盲点同一角色。
            if plan.get("buy_disabled"):
                return session.shop("closed")
            slot = offered[0]
            price = shop["shop_prices"][slot]
            # 防：售价或金币在本帧漏读（12-08 实机帧小字读到 '+'）。已知的条件仍先核对，
            # 读不全时交给购买动作按画面核对，不因为读数缺失停车。
            if price is not None and shop["gold"] is not None and shop["gold"] < price:
                return session.shop("closed")
            bought = session.buy_character(slot, shop["shop_slots"][slot])
            if bought["result"] != "success":
                if bought.get("reason") == "readings_unknown":
                    # 防：读数缺失导致没买到，本局不再重复盲点，交回节点判定继续推进。
                    degrade(plan, "buy", bought.get("message", "购买条件未读到"))
                    plan["buy_disabled"] = True
                    return session.shop("closed")
                # 防：金币不足是业务结论不是读数问题；只计数，不当作降级，也不再本次尝试。
                if bought.get("reason") == "insufficient_gold":
                    plan["unaffordable"] = plan.get("unaffordable", 0) + 1
                    service_log.event("reroll_unaffordable", slot=slot, message=bought.get("message", ""))
                    return session.shop("closed")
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
        # 防：刷新条件在本帧读不全时已重读过一次，本局不再重复尝试刷新。
        if plan.get("refresh_disabled"):
            return session.shop("closed")
        # 防：刷新按钮、免费次数或费用在本帧漏读（12-08 实机帧 28.png 读到 '+'）。
        # 商店已展开时 session.shop("open") 只重读判定，不会重复点击开店；仍读不全就本局不再刷新。
        if not refresh_usable(shop):
            retry = session.shop("open")
            if refresh_usable(retry):
                shop = retry
            else:
                degrade(plan, refresh_gap(retry), retry.get("message", "刷新条件未读到"))
                plan["refresh_disabled"] = True
                return session.shop("closed")
        mode = shop["refresh_mode"]
        if mode == "paid" and shop["gold"] < shop["refresh_cost"]:
            return session.shop("closed")
        shop = session.refresh_shop(expected_mode=mode)
        if shop["result"] != "success":
            # 防：刷新已发出但结果核对不全，或免费次数/金币判断不足（12-10 实机帧 22.png
            # 金币个位数漏读时停在「刷新结果待确认」）。本局不再刷新，收起商店继续推进节点。
            degrade(plan, "refresh_result", shop.get("message", "刷新结果未确认"))
            plan["refresh_disabled"] = True
            return session.shop("closed")
        plan["refreshed"] += 1
    return shop
