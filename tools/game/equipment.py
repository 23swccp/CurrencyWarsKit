"""装备素材加载与图标匹配。"""

import json
from pathlib import Path

import numpy as np
from PIL import Image


ASSETS = Path(__file__).resolve().parents[2] / "asset" / "equipment"
SAMPLES = ASSETS.parent / "equipment_samples"
NAMES = ASSETS.parents[1] / "data" / "equipment_names.json"


def equipment_names():
    """用图鉴中文名显示装备。图鉴尚未整理的素材显示其识别 ID。"""
    names = json.loads(NAMES.read_text(encoding="utf-8"))
    return {path.stem: names.get(path.stem, path.stem) for path in sorted(ASSETS.glob("*.png"))}


class Equipment:
    def __init__(self):
        paths = sorted(ASSETS.glob("*.png"))
        samples = sorted(SAMPLES.rglob("*.png"))
        self.paths = paths + [ASSETS / path.name for path in samples]
        vectors = np.stack([np.asarray(Image.open(path).convert("RGB").resize((60, 60)),
                                       dtype=np.float32).ravel() for path in paths + samples])
        vectors -= vectors.mean(axis=1, keepdims=True)
        self.vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def match(self, image, *, min_score=0.8, margin=0.1):
        vector = np.asarray(Image.fromarray(image[:, :, ::-1]).resize((60, 60)), dtype=np.float32).ravel()
        vector -= vector.mean()
        norm = np.linalg.norm(vector)
        # 防：图标区域无像素变化。
        if norm == 0:
            return {"unknown": True, "candidates": []}
        scores = self.vectors @ (vector / norm)
        # 同名素材与实机样本各自打分，候选按装备去重。
        best = []
        for index in np.argsort(scores)[::-1]:
            if all(self.paths[index] != self.paths[previous] for previous in best):
                best.append(index)
                if len(best) == 2:
                    break
        candidates = [{"id": self.paths[index].stem, "score": round(float(scores[index]), 3)} for index in best]
        # 防：库外图标或相似候选分数接近。
        if scores[best[0]] < min_score or scores[best[0]] - scores[best[1]] < margin:
            return {"unknown": True, "candidates": candidates}
        path = self.paths[best[0]]
        return {"id": path.stem, "asset": str(path), "score": candidates[0]["score"]}
