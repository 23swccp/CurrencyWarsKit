"""自主备战后，沿用战斗监测推进到下一次备战。"""

from time import sleep

from flow.auto_round import run as round_once
from game.input import ERRORS
from screens.battle import INTERVAL, capture


def run(session, start_node=None, plan=None):
    result = round_once(session, start_node, plan) if plan is not None else round_once(session, start_node)
    if result["result"] != "success" or result["screen"] not in {"战斗", "本场结算"}:
        return result
    steps = result["steps"]
    reader = session.battle_reader()
    while not session.stopping:
        try:
            image = capture(session.controller)
            screen = reader.current()["screen"]
            result = reader.observe(image) if screen == "战斗" else reader.recognize(image)
            if screen == "本场结算":
                reader.begin(result)
            # 防：结算画面发生变化或识别结果不确定，不能继续点击或无限等待。
            if result["result"] != "success":
                return {**session.save_image(image), **result, "steps": steps,
                        "message": "战斗阶段待确认，请查看现场"}
            if result["screen"] == "战斗":
                reader.sample_progress(image, session.preparation, hwnd=session.hwnd)
            elif result["screen"] == "本场结算":
                # 防：用户在识别期间停止服务，不再点击继续挑战。
                if session.stopping:
                    break
                result = session.finish_battle(image, stop_at_entry=True)
                steps.append({"step": "continue-battle", "result": result["result"]})
                return {**result, "steps": steps}
        # 防：战斗监测截图或识别失败时记录异常并停止，不把错误当战斗结束。
        except ERRORS as error:
            message = reader.fail(error)
            return {"result": "uncertain", "screen": "未知", "message": message, "steps": steps}
        sleep(INTERVAL)
    return {"result": "failed", "message": "服务正在停止", "steps": steps}
