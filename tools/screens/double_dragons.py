"""双龙吟候选读取与单次选择。"""

import re
from time import monotonic, sleep

import numpy as np
from PIL import Image
from maa.resource import Resource
from maa.tasker import Tasker

from game.input import ERRORS, uncertain
from maa_pipeline import run_pipeline
from screens.preparation import ASSETS, layout

TITLE = (975, 52, 145, 49)
LEFTS = (576, 816, 1056, 1296)
BUTTON = (1375, 576, 235, 43)
SCORE = 0.88


def page(reader, image):
    return reader.score(image, "double_dragons_title.png", TITLE) >= SCORE


def gold(image, area):
    x, y, w, h = area
    patch = image[y:y+h, x:x+w].astype(int)
    b, g, r = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    return bool(np.mean((r > 175) & (g > 145) & (r - b > 45) & (g - b > 30)) >= 0.6)


def read(reader, image):
    reader.load_ocr()
    options = []
    for index, x in enumerate(LEFTS, 1):
        name = re.sub(r"\s+", "", reader.text(image, f"双龙吟候选{index}", (x+29, 330, 162, 42)))
        selected = gold(image, (x+10, 205, 24, 87)) and gold(image, (x+188, 205, 24, 87))
        options.append({"slot": f"option_{index}", "trait": name or None, "selected": selected})
    selected = [item["trait"] for item in options if item["selected"]]
    x, y, w, h = BUTTON
    lit = bool(np.mean(np.all(image[y:y+h, x:x+w] > 200, axis=2)) >= 0.6)
    # 防：候选名称漏读或多个卡面同时显示金底，不能确定目标。
    complete = all(item["trait"] for item in options) and len(selected) <= 1
    return {"result": "success" if complete else "uncertain", "screen": "双龙吟", "needs_ai": True,
            "options": options, "selected_trait": selected[0] if len(selected) == 1 else None,
            "can_confirm": lit}


def click(session, image, point, areas):
    resource = Resource()
    nodes = {}
    for index, area in enumerate(areas):
        x, y, w, h = area
        name = f"DoubleDragonsCheck{index}"
        resource.override_image(name + ".png", image[y:y+h, x:x+w].copy())
        nodes[name] = {"recognition": {"type": "TemplateMatch", "param": {
            "template": [name + ".png"], "roi": list(area), "threshold": [0.90], "method": 5}}}
    nodes["DoubleDragonsClick"] = {
        "recognition": {"type": "And", "param": {"all_of": list(nodes), "box_index": 0}},
        "action": {"type": "Click", "param": {"target": [*point, 1, 1]}}, "timeout": 1000,
        "post_delay": 350}
    tasker = Tasker()
    if not tasker.bind(resource, session.controller) or not tasker.inited:
        raise RuntimeError("双龙吟 Pipeline 初始化失败")
    job = run_pipeline(tasker, "DoubleDragonsClick", nodes)
    detail = job.get()
    return {"succeeded": job.succeeded, "nodes": [(node.name, node.completed) for node in detail.nodes]
            if detail else None}


def run(session, trait):
    reader = session.preparation_reader()
    image = session.preparation_frame()
    clicked = False
    try:
        if not page(reader, image):
            return {**session.save_image(image), "result": "failed", "message": "未确认双龙吟选择页"}
        result = read(reader, image)
        matches = [i for i, option in enumerate(result["options"]) if option["trait"] == trait]
        # 防：候选漏读或重名时无法唯一定位所选羁绊。
        if result["result"] != "success" or len(matches) != 1:
            return {**session.save_image(image), **result, "result": "uncertain", "message": "候选羁绊待确认"}
        index = matches[0]
        left = LEFTS[index]
        if result["selected_trait"] != trait:
            clicked = True
            task = click(session, image, (left+110, 270), [TITLE, (left+29, 330, 162, 42)])
            if not task["succeeded"]:
                return {**session.save_image(session.preparation_frame()), "result": "uncertain", "needs_ai": True,
                        "message": "双龙吟选中待确认", "pipeline": task}
            deadline = monotonic() + 3
            while True:
                image = session.preparation_frame()
                result = read(reader, image) if page(reader, image) else {"result": "uncertain"}
                if result.get("selected_trait") == trait and result.get("can_confirm"):
                    break
                if monotonic() >= deadline:
                    return {**session.save_image(image), **result, "result": "uncertain", "needs_ai": True,
                            "message": "双龙吟选中或确认按钮待核对"}
                sleep(0.3)
        # 防：已选卡但确认按钮未亮，不能提交。
        if not result["can_confirm"]:
            return {**session.save_image(image), **result, "result": "uncertain", "message": "确认按钮未点亮"}
        clicked = True
        task = click(session, image, (1490, 597), [TITLE, BUTTON, (left+10, 205, 24, 87)])
        if not task["succeeded"]:
            return {**session.save_image(session.preparation_frame()), "result": "uncertain", "needs_ai": True,
                    "message": "双龙吟提交待确认", "pipeline": task}
        deadline = monotonic() + 5
        joined = None
        while True:
            image = session.preparation_frame()
            boxes = reader.text_boxes(image, "双龙吟加入提示", (808, 178, 320, 46))
            text = re.sub(r"\s+", "", "".join(box["text"] for box in sorted(boxes, key=lambda box: box["box"][0])))
            match = re.search(r"已加入[：:]【(.+?)】羁绊", text)
            if match:
                joined = match[1]
            scene = layout(image, reader)
            names = [box for box in reader.text_boxes(image, "双龙吟羁绊行", (102, 228, 147, 542))
                     if box["text"].strip() == "双龙吟"]
            linked = len(names) == 1 and reader.score(image, "double_dragons_linked.png",
                                                       (175, names[0]["box"][1], 54, 50)) >= SCORE
            if scene and scene["shop"] == "closed" and linked and joined == trait:
                return {**session.save_image(image), **scene, "joined_trait": joined, "message": "已确认双龙吟羁绊"}
            if monotonic() >= deadline:
                return {**session.save_image(image), "result": "uncertain", "screen": scene["screen"] if scene else "未知",
                        "needs_ai": True, "joined_trait": joined, "message": "双龙吟提交结果待确认"}
            sleep(0.3)
    except ERRORS as error:
        if not clicked:
            raise
        return {**session.save_image(image), **uncertain(error, "双龙吟操作后出错")}
