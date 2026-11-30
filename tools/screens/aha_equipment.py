"""阿哈装备的可见库存面具状态；激活与装备栏尚不能确认。"""

from screens.synthesis import MASK_SCORE, load_templates


def inspect(reader, image, inventory):
    """读取已定位库存的面具，activation 和阿哈装备栏保持未知。"""
    result = {"activation": "unknown", "bar": None, "marked_inventory": None}
    # 防：库存未定位时无法确认是否有阿哈装备。
    if inventory is None:
        return result
    load_templates(reader)
    marked = []
    for slot, item in inventory.items():
        x, y, width, height = item["box"]
        score = reader.score(image, "synthesis_aha_mask.png", (x+width-30, y+height-30, 30, 30))
        if score >= MASK_SCORE:
            marked.append({"slot": slot, **item, "aha_mask_score": round(score, 3)})
    result["marked_inventory"] = marked
    return result
