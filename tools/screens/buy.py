"""普通商店单次购买与成交核对。"""

import re
from time import monotonic, sleep

import numpy as np
from maa.resource import Resource
from maa.tasker import Tasker
from PIL import Image

from game.input import ERRORS, InputUncertain, uncertain
from game.slots import BENCH, NUMBERS
from maa_pipeline import run_pipeline
from screens.preparation import ASSETS
from screens.shop import CARD_CENTERS, EMPTY_SCORE, INTERVAL, TIMEOUT, read_cards, read_price, read_refresh


OFFER = "offer.png"
SOLD = "shop_empty.png"
TASK = "BuyCharacter"
SOLD_TASK = "SoldOut"
FACE = (-100, 90, 200, 180)
SOLD_AREA = (-40, 96, 80, 200)
CLICK_Y = 200
MATCH_SCORE = 0.9
POST_DELAY = 1000
WAIT = 5000


def region(center, box):
    """把相对槽位中心的横向偏移换算成截图内的区域。"""
    left, top, width, height = box
    return center + left, top, width, height


def gold(reader, image):
    value = reader.integer(image, "金币", NUMBERS["gold"])
    if value is not None:
        return value
    # 防：商店展开的实机截图中单个金币数字漏读。
    text = re.sub(r"\s+", "", reader.enlarged_text(image, "金币", NUMBERS["gold"]))
    return int(text) if re.fullmatch(r"[0-9]+", text) else None


def sold_slot(reader, image, center):
    """目标槽是否已售空。售前和售后各取一次，用来确认售空跳变。"""
    return reader.score(image, SOLD, region(center, SOLD_AREA)) >= EMPTY_SCORE


def purchase(controller, image, center):
    """以购前卡面为点击条件点击一次，并确认目标格售空。"""
    roi = list(region(center, FACE))
    x, y, width, height = roi
    resource = Resource()
    resource.override_image(OFFER, image[y:y+height, x:x+width].copy())
    with Image.open(ASSETS / "shop" / "empty.png") as source:
        resource.override_image(SOLD, np.asarray(source.convert("RGB"))[:, :, ::-1].copy())
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError("购买角色 Pipeline 初始化失败")
    pipeline = {
        TASK: {
            "recognition": {"type": "TemplateMatch", "param": {
                "template": [OFFER], "roi": roi, "threshold": [MATCH_SCORE], "method": 5}},
            "action": {"type": "Click", "param": {"target": [center, CLICK_Y, 1, 1]}},
            "post_delay": POST_DELAY, "timeout": WAIT, "next": [SOLD_TASK],
        },
        SOLD_TASK: {"recognition": {"type": "TemplateMatch", "param": {
            "template": [SOLD], "roi": list(region(center, SOLD_AREA)), "threshold": [EMPTY_SCORE], "method": 5}}},
    }
    job = run_pipeline(tasker, TASK, pipeline)
    detail = job.get()
    nodes = [(node.name, node.completed) for node in detail.nodes] if detail else None
    # 卡面锁定区的识别没有通过时 Pipeline 不会点击；节点带动作才说明点击已发出。
    clicked = detail is not None and any(node.name == TASK and node.action is not None for node in detail.nodes)
    return {"succeeded": job.succeeded, "clicked": clicked, "nodes": nodes}


def buy(session, slot, expected_name=None):
    reader = session.preparation_reader()
    image = session.preparation_frame()
    scene = session.preparation_scene(image)
    # 防：非备战或商店收起时，商店卡片坐标不适用。
    if scene["screen"] != "备战" or scene["shop"] != "open":
        return {**session.save_image(image), **scene, "result": "failed", "needs_ai": True,
                "action": "buy", "slot": slot, "message": "购买角色要求商店展开"}
    center = CARD_CENTERS[int(slot.split("_")[1])-1]
    cards = read_cards(image, reader)
    evidence = {"name": cards["shop_slots"][slot], "price": None,
                "gold_before": None, "gold_after": None, "shop_slot_empty": None}

    def rejected(result, message, reason=None):
        rejected_result = {**session.save_image(image), **scene, **cards, "result": result, "needs_ai": True,
                           "action": "buy", "slot": slot, "evidence": evidence, "message": message}
        # 防：只在本次拒绝有新原因时补 reason，其余拒绝路径保持原有键集。
        if reason is not None:
            rejected_result["reason"] = reason
        return rejected_result

    # 防：售空格、非角色商品或名称漏读。
    if slot in cards["shop_empty_slots"] or slot in cards["shop_goods"] or not evidence["name"]:
        return rejected("failed", "目标槽未确认角色")
    # 防：自动策略选定商品后，当前槽位的角色已经变化。
    if expected_name is not None and evidence["name"] != expected_name:
        return rejected("failed", f"目标角色已变化：期望 {expected_name}，当前 {evidence['name']}")
    # 售价和金币只在确认是角色卡之后才读，避免空槽、非角色槽多做一次放大识别。
    price = read_price(image, reader, slot, center)
    # 防：卡底价格字号小，可能读成 0 或空；角色售价不会低于 1 费，读到 0 按未读到处理。
    price = price if price and price > 0 else None
    gold_before = gold(reader, image)
    evidence.update(price=price, gold_before=gold_before)
    # 防：实际售价或购前金币漏读；已知的一项仍先核对，两项都读不到才交回现场。
    if price is None and gold_before is None:
        return rejected("uncertain", "售价与金币均待确认", reason="readings_unknown")
    # 防：购前金币少于实际售价。
    if price is not None and gold_before is not None and gold_before < price:
        return rejected("failed", "金币不足", reason="insufficient_gold")
    # 防：备战席没有空位时新角色无处落地，先不点击。
    if not any(reader.empty(image, bench) for bench in BENCH):
        return rejected("uncertain", "备战席没有确认的空位")
    # 防：售空判定同样依赖读卡结果，而本次改动的场景就是单帧读数不可靠。
    # 点击前先取一次售空基线，避免把本来就已售空的槽位当成成交。
    sold_before = sold_slot(reader, image, center)
    evidence["shop_slot_empty_before"] = sold_before
    if sold_before:
        return rejected("failed", "目标槽已售空", reason="slot_already_empty")
    result = {**scene, "result": "uncertain", "needs_ai": True, "message": "购买结果待确认"}
    try:
        task = purchase(session.controller, image, center)
        evidence["pipeline"] = task
        # 防：截图与点击之间卡面变化，Pipeline 未发出点击。
        if not task["clicked"]:
            return {**session.save_image(image), **scene, **cards, "result": "failed", "needs_ai": True,
                    "action": "buy", "slot": slot, "evidence": evidence,
                    "message": "目标卡面与购前不一致，未发送购买点击"}
        deadline = monotonic() + TIMEOUT
        while True:
            image = session.preparation_frame()
            scene = session.preparation_scene(image)
            result = {**scene, "result": "uncertain", "needs_ai": True, "message": "购买结果待确认"}
            if scene["screen"] == "备战" and scene["shop"] == "open":
                after = gold(reader, image)
                sold = sold_slot(reader, image, center)
                evidence.update(gold_after=after, shop_slot_empty=sold)
                # 防：售价、购前金币或购后金币任一在本帧漏读时，按售空跳变确认成交；
                # 三项都读到才按金币差核对，避免读不全时永远等不到确认。
                if price is not None and gold_before is not None and after is not None:
                    confirmed = sold and after == gold_before - price
                else:
                    confirmed = sold and not sold_before
                if confirmed:
                    result.update(read_refresh(image, reader), **read_cards(image, reader), result="success",
                                  gold=after, needs_ai=False, message="已确认购买角色")
                    break
            # 防：购买后出现其他界面，交回现场。
            elif scene["screen"] != "未知":
                break
            if monotonic() >= deadline:
                break
            sleep(INTERVAL)
    except ERRORS as error:
        result = uncertain(error, "购买角色待核对")
        try:
            image = session.preparation_frame()
        # 防：输入后再次截图失败，保留最近画面和错误。
        except ERRORS as capture_error:
            result["message"] += f"；补充截图失败：{type(capture_error).__name__}: {capture_error}"
    try:
        return {**session.save_image(image), **result, "action": "buy", "slot": slot, "evidence": evidence}
    except ERRORS as error:
        raise InputUncertain(f"购买后保存截图失败：{type(error).__name__}: {error}") from error
