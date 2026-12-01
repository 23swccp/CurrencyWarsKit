"""根据同一张截图只读观察当前游戏界面。"""

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from flow.preparation_scene import identify, read_choice
from game.slots import BENCH_CARDS, CARDS_BY_BACKSTAGE, FRONT_CARDS
from screens import armament, battle_damage
from screens.preparation import progress
from screens.shop import CARD_CENTERS, complete as shop_complete, read_cards, read_refresh


def annotate(image, result):
    if result["screen"] != "备战":
        return image
    if result["shop"] == "open":
        labels = {f"shop_{index}": (center - 42, 70) for index, center in enumerate(CARD_CENTERS, 1)}
    else:
        cards = {**FRONT_CARDS, **BENCH_CARDS}
        if result["backstage_count"] in CARDS_BY_BACKSTAGE:
            cards = CARDS_BY_BACKSTAGE[result["backstage_count"]]
        labels = {slot: (quad[0], quad[1]) for slot, quad in cards.items()}
    canvas = Image.fromarray(image[:, :, ::-1])
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=19)
    for label, (x, y) in labels.items():
        bounds = draw.textbbox((x + 4, y + 2), label, font=font)
        draw.rectangle((x, y, bounds[2] + 4, bounds[3] + 3), fill=(0, 0, 0))
        draw.text((x + 4, y + 2), label, font=font, fill=(255, 255, 255))
    return np.asarray(canvas)[:, :, ::-1].copy()


def observe(session):
    image = session.preparation_frame()
    result = inspect(session, image)
    return {**session.save_image(annotate(image, result)), **result}


def inspect(session, image):
    scene = identify(session, image)
    if scene is None:
        result = session.battle_reader().recognize(image)
        if result["screen"] == "战斗":
            result["damage_ranking"] = battle_damage.read(session.preparation_reader(), image)
        if result["screen"] == "未知":
            result["needs_ai"] = True
        return result
    result = read_choice(session, image, scene)
    if result["screen"] != "备战":
        if result["screen"] in {"幕后茶歇", "选择主角"} and result["stage"] == "entry":
            result = {**result, **session.preparation_reader().observe(image)}
        if result["screen"] == "选择主角" and result["stage"] == "entry":
            preparation = session.preparation_reader()
            result["armament_slots"] = [slot for slot in armament.BENCH if armament.is_box(preparation, image, slot)]
        return result

    preparation = session.preparation_reader()
    if scene["shop"] == "closed":
        return {**scene, **preparation.observe(image)}

    # 防：展开的商店遮住备战顶部生命值。
    result = {**scene, **progress(scene["node"]), "health": None,
              **read_refresh(image, preparation), **read_cards(image, preparation)}
    # 防：商店已展开，但 OCR 未读全刷新信息。
    if not shop_complete(result):
        result.update(result="uncertain", needs_ai=True, message="商店刷新信息待确认")
    return result
