"""按用户维护的配方顺序，从当前库存选择下一次合成。"""

import json
from pathlib import Path

from game.equipment import ASSETS

RECIPES = Path(__file__).resolve().parents[2] / "data" / "synthesis_recipes.json"


def recipes():
    catalog = json.loads(RECIPES.read_text(encoding="utf-8"))
    # 防：用户编辑配方文件时写错字段或素材 ID，必须在任何合成输入前报错。
    if not isinstance(catalog, list):
        raise ValueError("合成配方文件必须是数组")
    for index, recipe in enumerate(catalog, 1):
        if not isinstance(recipe, dict) or not isinstance(recipe.get("materials"), list) \
                or len(recipe["materials"]) != 2 or not isinstance(recipe.get("name"), str) \
                or not recipe["name"] or not isinstance(recipe.get("result"), str) \
                or any(not isinstance(item, str) or not item or Path(item).name != item
                       for item in [*recipe["materials"], recipe["result"]]):
            raise ValueError(f"合成配方第 {index} 项格式错误")
        if any(not (ASSETS / f"{item}.png").is_file() for item in [*recipe["materials"], recipe["result"]]):
            raise ValueError(f"合成配方第 {index} 项的装备素材不存在")
    return catalog


def next_recipe(inventory, catalog):
    for recipe in catalog:
        first, second = recipe["materials"]
        for source, item in inventory.items():
            if item.get("id") != first:
                continue
            for target, other in inventory.items():
                if source != target and other.get("id") == second:
                    return {"recipe": recipe, "from": source, "to": target}
    return None
