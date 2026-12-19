"""从备战页放弃对局，确认结算后返回首页。"""

from pathlib import Path

import numpy as np
from PIL import Image
from maa.resource import Resource
from maa.tasker import Tasker

from flow.settlement import HOME, HOME_STRIP, PAGE, PAGE_AT, RETURN, STRIP, node, run
from game.input import ERRORS, InputUncertain
from ocr import MODEL
from screens.preparation import ASSETS


QUIT = "withdraw_quit.png"
QUIT_ASSET = Path(__file__).resolve().parents[2] / "asset" / "withdraw" / "quit.png"


def ocr_node(text, roi, target, following, timeout=8000):
    return {"recognition": {"type": "OCR", "param": {"expected": [text], "roi": list(roi)}},
            "action": {"type": "Click", "param": {"target": [*target, 1, 1]}},
            "post_delay": 800, "timeout": timeout, "next": [following]}


def pipeline():
    return {
        # 防：入场发牌动画中已显示退出图标，立即点击可能没有弹窗。
        "Quit": {**node(QUIT, (0, 0, 115, 105), (58, 68), "Confirm"),
                 "pre_wait_freezes": {"target": [375, 840, 480, 140], "time": 500,
                                      "rate_limit": 100, "timeout": 2500}},
        "Confirm": ocr_node("放弃并结算", (550, 650, 450, 180), (769, 742), "Next", timeout=120000),
        "Next": ocr_node("下一步", STRIP, (960, 897), "Summary"),
        "Summary": node(PAGE, STRIP, PAGE_AT, "Damage"),
        "Damage": node(RETURN, STRIP, PAGE_AT, "Home"),
        "Home": node(HOME, HOME_STRIP),
    }


def tasker_for(controller):
    resource = Resource()
    # 防：放弃确认和下一步需要本机 OCR 模型。
    if not resource.use_cpu() or not resource.post_ocr_model(MODEL).wait().succeeded:
        raise RuntimeError(f"放弃对局 OCR 模型加载失败：{MODEL}")
    for name, path in ((QUIT, QUIT_ASSET), *((name, ASSETS / "settlement" / name) for name in (PAGE, RETURN, HOME))):
        with Image.open(path) as source:
            resource.override_image(name, np.asarray(source.convert("RGB"))[:, :, ::-1].copy())
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError("放弃对局 Pipeline 初始化失败")
    return tasker


def withdraw(session, *, close_shop=False):
    image = session.preparation_frame()
    scene = session.preparation_scene(image)
    # 防：到达 1-3 后商店可能在交接期间自动展开，重开只收店一次。
    if close_shop and scene["screen"] == "备战" and scene["shop"] == "open":
        if session.stopping:
            return {"result": "failed", "message": "服务正在停止"}
        scene = session.shop("closed")
        if scene["result"] != "success":
            return scene
    # 防：收店或复核现场期间收到停止请求，不再发起放弃。
    if close_shop and session.stopping:
        return {"result": "failed", "message": "服务正在停止"}
    # 防：其他页面可能有相似的返回图标，不能从那里放弃对局。
    board = scene["screen"] == "备战" or (scene["screen"] == "幕后茶歇" and scene["stage"] == "entry")
    if not board or scene["shop"] != "closed":
        return {**session.save_image(image), "result": "uncertain", "message": "请在商店收起的备战页放弃对局"}
    tasker = tasker_for(session.controller)
    steps = pipeline()
    try:
        task = run(tasker, "Quit", steps)
        image = session.preparation_frame()
        result = {**session.save_image(image), "nodes": task["nodes"]}
    # 防：任务发起后截图或任务读取失败时，游戏可能已收到点击。
    except ERRORS as error:
        raise InputUncertain(f"放弃对局执行或截图失败：{type(error).__name__}: {error}") from error
    if not task["succeeded"]:
        stage = "Quit"
        for name, completed in task["nodes"] or ():
            if completed and name in steps:
                stage = steps[name]["next"][0]
            elif name:
                stage = name
        return {**result, "result": "uncertain" if task["clicked"] else "failed",
                "message": f"放弃对局未完成：等待 {stage}，请根据节点与截图核对现场"}
    result.update(result="success", screen="货币战争首页", message="已放弃对局并返回货币战争首页")
    if session.battle is not None:
        session.battle.begin(result)
    return result
