"""以 SRA 推进对局，在备战操作前读取本项目的局势。"""
import json
import os
from pathlib import Path
import subprocess

import service_log


def checkpoint(scene, target, minimum):
    node = scene.get("node")
    # 防：过场、未知节点或已越过指定备战页时不能继续出战。
    board = scene.get("screen") == "备战" or (
        scene.get("screen") in {"选择主角", "幕后茶歇"} and scene.get("stage") == "entry")
    if scene.get("result") in {"uncertain", "failed"} or not board or not node:
        return "uncertain", scene.get("message", "当前备战节点待确认")
    position = tuple(map(int, node.split("-")))
    if position < target:
        return "advance", ""
    if position > target:
        return "uncertain", f"当前节点 {node} 已越过目标"
    health = scene.get("health")
    # 防：商店遮挡或 OCR 漏读时不能按低血量重开。
    if minimum and health is None:
        return "uncertain", f"{node} 生命值待确认"
    if minimum and health < minimum:
        return "restart", f"{node} 生命值 {health} 低于 {minimum}"
    return "success", f"到达 {node}，已停止推进"


def reroll(session, options):
    root = os.environ.get("CW_SRA_ROOT")
    # 防：SRA 是独立安装的可选运行环境。
    if not root:
        raise RuntimeError("启动服务前请将 CW_SRA_ROOT 设为 SRA 完整包目录")
    root = Path(root).resolve()
    worker = Path(__file__).with_name("sra_worker.py")
    target = tuple(map(int, options["node"].split("-")))
    process = subprocess.Popen([root / "python/python.exe", "-X", "utf8", worker],
                               cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        with session.metadata_lock:
            session.reroll_process = process
            if session.stopping:
                return {"result": "failed", "message": "服务正在停止"}
        def send(value):
            process.stdin.write(json.dumps(value) + "\n")
            process.stdin.flush()

        send({**options, "hwnd": session.hwnd})
        for line in process.stdout:
            event = json.loads(line)
            attempt = event["attempt"]
            kind = event["kind"]
            if kind == "checkpoint":
                scene = session.observe()
                decision, message = checkpoint(scene, target, options["minimum"])
            else:
                scene = {}
                decision, message = kind, event["message"]
            if decision == "restart":
                service_log.event("reroll_restart", attempt=attempt, reason=message)
                if attempt >= options["attempts"]:
                    if not scene:
                        scene = session.capture()
                    return {**scene, "result": "failed", "attempt": attempt,
                            "message": f"达到尝试上限：{message}"}
            if decision in {"advance", "restart"}:
                send(decision)
            else:
                if not scene:
                    scene = session.capture()
                return {**scene, "result": decision, "attempt": attempt, "message": message}
        raise RuntimeError(f"SRA 刷局进程中断，退出码 {process.wait()}")
    finally:
        with session.metadata_lock:
            session.reroll_process = None
        process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()
