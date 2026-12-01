"""读取战斗画面右侧可见的伤害排行。"""

import re

from recognition_debug import crop


TAB = (1780, 200, 70, 45)
ROWS = 6


def read(reader, image):
    # 防：右侧面板可能收起或切到羁绊页，只有选中伤害页才读取数值。
    if reader.score(image, "damage_tab.png", TAB) < 0.90:
        return None
    reader.load_ocr()
    entries = []
    for index in range(ROWS):
        y = 252 + index * 70
        portrait = crop(image, (1648, y + 10, 40, 32), f"伤害排行{index + 1}头像")
        character = reader.match(portrait)
        text = reader.enlarged_text(image, f"伤害排行{index + 1}数值", (1700, y, 155, 38)).strip()
        # 防：特效遮挡或空行可能使 OCR 返回非伤害文字。
        value = text if re.fullmatch(r"\d+(?:\.\d+)?(?:万|亿)?", text) else None
        # 防：面板中不足六行时，不把空白位置当作排行。
        if value is not None or not character.get("unknown"):
            entries.append({"visible_index": index + 1, "character": character, "damage": value})
    return entries
