"""按配方顺序合成库存装备，并核对预览和库存变化。"""

from collections import Counter
from pathlib import Path
from time import monotonic, sleep

import numpy as np
from PIL import Image
from maa.pipeline import JRecognitionType, JTemplateMatch
from maa.resource import Resource
from maa.tasker import Tasker

from game.input import ERRORS, InputUncertain, uncertain
from game.synthesis import next_recipe, recipes
from maa_pipeline import run_pipeline
from recognition import recognize
from screens.preparation import ASSETS


ASSET = Path(__file__).resolve().parents[2] / "asset" / "synthesis"
PREVIEW_AREA = (300, 200, 1600, 600)
PREVIEW_SCORE = 0.9
MASK_SCORE = 0.82
WAIT = 5
INTERVAL = 0.3
# 相对于绿勾左上角：两张材料图与产物图。普通及阿哈预览样本均使用该布局。
ICON_OFFSETS = ((-207, -96), (-102, -96), (3, -98))
ICON_SIZE = 67
MASK_OFFSET = (41, 39)
MASK_SIZE = 30


def load_templates(reader):
    for name in ("confirm", "aha_mask"):
        with Image.open(ASSET / f"{name}.png") as source:
            reader.resource.override_image(f"synthesis_{name}.png",
                                           np.asarray(source.convert("RGB"))[:, :, ::-1].copy())


def preview(reader, image, recipe):
    param = JTemplateMatch(template=["synthesis_confirm.png"], roi=PREVIEW_AREA,
                           threshold=[PREVIEW_SCORE], method=5)
    detail = recognize(reader.tasker, JRecognitionType.TemplateMatch, param, image).wait().get()
    # 防：识别任务未返回详情，不能当成没出现确认框。
    if detail is None or not detail.nodes or detail.nodes[0].recognition is None:
        raise RuntimeError("合成预览识别详情缺失")
    hits = detail.nodes[0].recognition.filtered_results
    # 防：拖动后未出现唯一确认框，不能决定点击位置。
    if len(hits) != 1:
        return None
    x, y, w, h = hits[0].box
    boxes = [(x+dx, y+dy, ICON_SIZE, ICON_SIZE) for dx, dy in ICON_OFFSETS]
    # 防：确认框位于画面边缘，图标或面具区域被裁切时无法确认内容。
    if any(left < 0 or top < 0 or left+max(width, MASK_OFFSET[0]+MASK_SIZE) > image.shape[1]
           or top+max(height, MASK_OFFSET[1]+MASK_SIZE) > image.shape[0]
           for left, top, width, height in boxes):
        return None
    expected = [*recipe["materials"], recipe["result"]]
    found = []
    for (left, top, width, height), item_id in zip(boxes, expected):
        patch = image[top:top+height, left:left+width]
        match = reader.inventory.equipment.match(patch)
        mask = reader.score(image, "synthesis_aha_mask.png",
                            (left+MASK_OFFSET[0], top+MASK_OFFSET[1], MASK_SIZE, MASK_SIZE))
        found.append({"id": match.get("id"), "aha_score": round(mask, 3)})
        # 防：阿哈装备有专用栏；图标不匹配时也不能确认该配方。
        if match.get("id") != item_id or mask >= MASK_SCORE:
            return None
    return {"button": [x, y, w, h], "items": found}


def confirm(controller, image, button):
    x, y, w, h = button
    resource = Resource()
    pipeline = {}
    # preview 已核实配方与面具。点击前同帧复核三件图标和绿勾未变，避开底板动画。
    regions = [(x+dx, y+dy, ICON_SIZE, ICON_SIZE) for dx, dy in ICON_OFFSETS]
    for index, (left, top, width, height) in enumerate([*regions, button]):
        # 贴边时仅裁去搜索余量，图标完整性已由 preview 核对。
        x0, y0 = max(0, left-5), max(0, top-5)
        x1, y1 = min(image.shape[1], left+width+5), min(image.shape[0], top+height+5)
        name = f"SynthesisIcon{index}" if index < len(regions) else "SynthesisCheckmark"
        resource.override_image(f"{name}.png", image[top:top+height, left:left+width].copy())
        pipeline[name] = {"recognition": {"type": "TemplateMatch", "param": {
            "template": [f"{name}.png"], "roi": [x0, y0, x1-x0, y1-y0],
            "threshold": [0.95], "method": 5}}}
    with Image.open(ASSETS / "preparation" / "shop.png") as source:
        resource.override_image("board.png", np.asarray(source.convert("RGB"))[:, :, ::-1].copy())
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError("合成确认 Pipeline 初始化失败")
    pipeline.update({
        "SynthesisPreview": {"post_delay": 0, "timeout": int(WAIT * 1000), "next": ["SynthesisConfirm"]},
        "SynthesisConfirm": {"recognition": {"type": "And", "param": {"all_of": list(pipeline)}},
            "action": {"type": "Click", "param": {"target": [x+w//2, y+h//2, 1, 1]}},
            "post_delay": 350, "timeout": int(WAIT * 1000), "next": ["SynthesisBoard"]},
        "SynthesisBoard": {"recognition": {"type": "TemplateMatch", "param": {
            "template": ["board.png"], "roi": [1520, 800, 220, 260], "threshold": [0.9], "method": 5}}},
    })
    job = run_pipeline(tasker, "SynthesisPreview", pipeline)
    detail = job.get()
    nodes = [(node.name, node.completed) for node in detail.nodes] if detail else None
    stage = "SynthesisPreview"
    for name, completed in nodes or ():
        if completed and name in pipeline and "next" in pipeline[name]:
            stage = pipeline[name]["next"][0]
    return {"succeeded": job.succeeded, "nodes": nodes, "stage": stage}


def counts(inventory):
    return Counter(item["id"] for item in inventory.values())


def run(session, image, inventory):
    """返回最新帧、库存、操作记录和可能已发送输入的标记。"""
    reader = session.preparation_reader()
    catalog = recipes()
    done = []
    clicked = False
    # 防：空库存和未定位库存暂无法区分，不推断是否有可合成物品。
    if inventory is None:
        return image, inventory, {"result": "success", "status": "inventory_unknown", "completed": done}, clicked
    if next_recipe(inventory, catalog) is None:
        # 防：其他物品未识别时，不能声称库存中没有其他可合成组合。
        if any("unknown" in item for item in inventory.values()):
            return image, inventory, {"result": "success", "status": "inventory_partial", "completed": done}, clicked
        return image, inventory, {"result": "success", "completed": done}, clicked
    # 防：某件图标未知，合成后无法核对整份库存变化。
    if any("unknown" in item for item in inventory.values()):
        return image, inventory, {"result": "uncertain", "message": "库存未完全识别，自动合成待核对", "completed": done}, clicked
    load_templates(reader)
    choice = None
    try:
        while True:
            normal = {}
            excluded = []
            for slot, item in inventory.items():
                x, y, w, h = item["box"]
                # 防：阿哈专用装备不能按普通库存配方处理。
                if reader.score(image, "synthesis_aha_mask.png", (x+w-30, y+h-30, 30, 30)) < MASK_SCORE:
                    normal[slot] = item
                else:
                    excluded.append({"slot": slot, "id": item["id"]})
            choice = next_recipe(normal, catalog)
            if choice is None:
                break
            recipe = choice["recipe"]
            before = counts(inventory)
            expected = before.copy()
            expected.subtract(recipe["materials"])
            expected[recipe["result"]] += 1
            points = []
            for slot in (choice["from"], choice["to"]):
                x, y, w, h = inventory[slot]["box"]
                points.append((x+w//2, y+h//2))
            clicked = True
            if not session.controller.post_swipe(*points[0], *points[1], 700).wait().succeeded:
                raise InputUncertain("合成拖动结果待核对")
            deadline = monotonic() + WAIT
            checked = None
            while monotonic() < deadline:
                sleep(INTERVAL)
                image = session.preparation_frame()
                checked = preview(reader, image, recipe)
                if checked is not None:
                    break
            # 防：预览未能确认材料和产物，不发送确认。
            if checked is None:
                return image, inventory, {"result": "uncertain", "message": "合成预览待核对", "completed": done,
                                          "pending": choice}, clicked
            task = confirm(session.controller, image, checked["button"])
            if not task["succeeded"]:
                image = session.preparation_frame()
                return image, inventory, {"result": "uncertain", "message": f"合成待核对：{task['stage']}，节点：{task['nodes']}",
                                          "completed": done, "pending": choice, "pipeline": task}, clicked
            deadline = monotonic() + WAIT
            while True:
                image = session.preparation_frame()
                inventory = reader.inventory.read(image)
                if inventory is not None and all("id" in item for item in inventory.values()) and counts(inventory) == +expected:
                    break
                # 防：确认后库存变化不完整或不符，不能继续合成。
                if monotonic() >= deadline:
                    return image, inventory, {"result": "uncertain", "message": "合成后库存变化待核对",
                                              "completed": done, "pending": choice}, clicked
                sleep(INTERVAL)
            done.append({"materials": recipe["materials"], "result": recipe["result"], "name": recipe["name"]})
        return image, inventory, {"result": "success", "completed": done, "excluded_aha": excluded}, clicked
    except ERRORS as error:
        return image, inventory, {**uncertain(error, "自动合成操作待核对"), "completed": done,
                                  "pending": choice}, clicked
