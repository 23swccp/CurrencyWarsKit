"""按方案和执行出口汇总刷取结果，不保留逐帧或逐局记录。"""
from copy import deepcopy
from hashlib import sha256
import json
from time import monotonic_ns

from flow import logic


def signature(plan):
    nodes = {key: {k: v for k, v in node.items() if k != "position"}
             for key, node in plan["nodes"].items()}
    return sha256(json.dumps(nodes, sort_keys=True).encode()).hexdigest()


def saved(plan):
    stats = plan.get("statistics")
    if stats is None:
        return None
    # 防：导入的 JSON 可能含损坏的计数，不能直接参与累计或除法。
    try:
        if stats["signature"] != signature(plan):
            return None
        if "last" in stats and not all(isinstance(stats["last"][k], str) for k in ("time", "result", "summary")):
            raise ValueError("最近一次结果无效")
        counts = [stats[k] for k in ("attempts", "restarts", "kept", "elapsed_ms", "unconfirmed_restarts")]
        for node in stats["nodes"].values():
            counts.extend([node["visits"], node["elapsed_ms"], *node["exits"].values()])
            if not node["visits"]:
                raise ValueError("节点经过次数为零")
        if any(type(n) is not int or not 0 <= n < 2**63 for n in counts):
            raise ValueError("计数无效")
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"刷取统计格式错误：{error}") from error
    return stats


def summary(stats):
    attempts = stats["attempts"]
    seconds = stats["elapsed_ms"] / 1000
    return (f"{attempts} 局 · 重开 {stats['restarts']} · 保留 {stats['kept']}\n"
            f"其中出现未确认判断 {stats['unconfirmed_restarts']} 局\n"
            f"耗时 {int(seconds // 60)} 分 {seconds % 60:.1f} 秒 · 平均 {seconds / max(1, attempts):.1f} 秒/局")


def empty(plan):
    return {"signature": signature(plan), "attempts": 0, "restarts": 0, "kept": 0,
            "elapsed_ms": 0, "nodes": {}, "unconfirmed_restarts": 0}


def record(stats, key, ms, exits):
    node = stats["nodes"].setdefault(key, {"visits": 0, "elapsed_ms": 0, "exits": {}})
    node["visits"] += 1
    node["elapsed_ms"] += ms
    for port in exits:
        name = str(port)
        node["exits"][name] = node["exits"].get(name, 0) + 1


def merge(previous, batch):
    total = deepcopy(batch)
    if previous and previous["signature"] == batch["signature"]:
        for field in ("attempts", "restarts", "kept", "elapsed_ms", "unconfirmed_restarts"):
            total[field] += previous[field]
        for key, old in previous["nodes"].items():
            if key not in total["nodes"]:
                total["nodes"][key] = deepcopy(old)
                continue
            node = total["nodes"][key]
            node["visits"] += old["visits"]
            node["elapsed_ms"] += old["elapsed_ms"]
            for port, count in old["exits"].items():
                node["exits"][port] = node["exits"].get(port, 0) + count
    return total


class RunStats:
    def __init__(self, plans):
        self.batches = [empty(plan) for plan in plans]
        self.current = None
        self.step = None

    def begin(self, index, start):
        self.unconfirmed = False
        self.current = self.batches[index]
        self.current["attempts"] += 1
        self.enter(start)

    def enter(self, step):
        now = monotonic_ns()
        if self.step is not None:
            self.leave(now)
        self.step = step
        self.since = now

    def leave(self, now):
        ms = (now - self.since) // 1_000_000
        self.current["elapsed_ms"] += ms
        if self.step is not None:
            if self.step.get("exit") in ("unknown", "uncertain_restart"):
                self.unconfirmed = True
            record(self.current, self.step["node"], ms,
                   [self.step["exit"]] if "exit" in self.step else [])
            for key, value in self.step.get("values", {}).items():
                record(self.current, key, 0, [logic.port(value)])
        self.step = None

    def restart(self):
        self.leave(monotonic_ns())
        self.current["restarts"] += 1
        self.current["unconfirmed_restarts"] += int(self.unconfirmed)
        self.current = None

    def finish(self, result):
        if self.current is not None:
            self.leave(monotonic_ns())
            if result.get("decision") == "keep":
                self.current["kept"] += 1
        return self.batches
