"""备战入场、奖励收集与观察编排。"""

from time import sleep

from flow.preparation_scene import identify, read_choice
from flow.rewards import sweep
from game.input import ERRORS, InputUncertain, uncertain
from game.slots import BLANK, SHOP_TOGGLE
from screens.protagonist import ProtagonistOperation
from screens.tea_break import SCREEN as TEA_BREAK, TeaBreak
from screens.trail_shop import SCREEN as TRAIL_SHOP, TrailShop
from screens.dreamweave import run as dance
from screens.aha_equipment import inspect as inspect_aha
from screens.synthesis import run as synthesize


ATTEMPTS = 3
INTERVAL = 2
BLANK_CLICKS = 3


class PreparationFlow:
    def __init__(self, session):
        self.session = session
        self.reader = session.preparation_reader()
        self.collected = False
        self.image = None
        self.clicked = False
        self.blank_clicks = 0
        self.stop_at_entry = False

    def capture(self):
        job = self.session.controller.post_screencap().wait()
        if not job.succeeded:
            raise RuntimeError("备战入场截图失败")
        return job.get()

    def inspect(self, image):
        scene = identify(self.session, image)
        if scene is None:
            return {"result": "uncertain", "screen": "未知"}
        return read_choice(self.session, image, scene)

    def dismiss(self):
        if self.blank_clicks == BLANK_CLICKS:
            return
        self.blank_clicks += 1
        self.clicked = True
        if not self.session.controller.post_click(*BLANK).wait().succeeded:
            raise InputUncertain("右下空白点击结果待核对")

    def wait(self, delay):
        for elapsed in range(INTERVAL, delay, INTERVAL):
            sleep(INTERVAL)
            self.image = self.capture()
            if identify(self.session, self.image) is not None:
                sleep(delay - elapsed)
                return
            self.dismiss()
        sleep(INTERVAL)

    def confirm(self, image=None, closed=False):
        for attempt in range(ATTEMPTS):
            self.image = self.capture() if image is None else image
            result = self.inspect(self.image)
            if result["result"] == "success":
                if result["screen"] != "备战" or not closed or result["shop"] == "closed":
                    return result
            if attempt + 1 < ATTEMPTS:
                if result["screen"] == "未知":
                    self.dismiss()
                sleep(INTERVAL)
                image = None
        message = "商店收起仍待确认" if closed else "备战或选择界面仍待确认"
        return {**result, "result": "uncertain", "needs_ai": True,
                "message": f"{message}，已确认 {ATTEMPTS} 次"}

    def close_shop(self, result):
        if result["result"] != "success" or result["screen"] != "备战" or result["shop"] == "closed":
            return result
        self.clicked = True
        if not self.session.controller.post_click(*SHOP_TOGGLE).wait().succeeded:
            raise InputUncertain("收起商店点击结果待核对")
        sleep(INTERVAL)
        return self.confirm(closed=True)

    def open_protagonist(self, result):
        if not self.stop_at_entry and result["screen"] == "选择主角" and result.get("stage") == "entry":
            operation = ProtagonistOperation(self.session, self.session.protagonist_reader())
            result = operation.execute("open", image=self.image, observation=result)
            self.image = operation.image
            self.clicked = self.clicked or operation.clicked
        return result

    def advance_tea_break(self, result):
        if self.stop_at_entry and result["screen"] == TEA_BREAK and result["stage"] == "entry":
            return result, {}
        if result["screen"] != TEA_BREAK or result["stage"] not in {"entry", "dialogue", "reward", "settlement"}:
            return result, {}
        operation = TeaBreak(self.session, self.image)
        result = operation.execute("advance", current=result["stage"])
        self.image = operation.image
        self.clicked = self.clicked or operation.clicked
        if result["stage"] != "complete":
            return result, {}
        self.collected = False
        return self.confirm(self.image), {"tea_break": result["tea_break"]}

    def close_trail_shop(self, result):
        """关掉羁绊触发的开拓商店面板。它盖住备战界面，不关就没法继续。"""
        if result["result"] != "success" or result["screen"] != TRAIL_SHOP:
            return result
        operation = TrailShop(self.session)
        closed = operation.run("close")
        self.image = operation.image
        self.clicked = self.clicked or operation.clicked
        if closed["result"] != "success":
            return {**result, **closed, "result": "uncertain"}
        return closed

    def advance_dreamweave(self, result):
        if result["screen"] != "梦境交织" or result["result"] != "success":
            return result
        self.image, result, clicked = dance(self.session, self.image)
        self.clicked = self.clicked or clicked
        return result

    def enter(self, image=None, delay=0, stop_at_entry=False):
        self.collected = False
        return self.resume(image, delay, stop_at_entry)

    def resume(self, image=None, delay=0, stop_at_entry=False):
        self.image = image
        self.clicked = False
        self.blank_clicks = 0
        self.stop_at_entry = stop_at_entry
        tea_break = {}
        try:
            if delay:
                self.wait(delay)
                image = None
            result, tea_break = self.advance_tea_break(self.confirm(image))
            result = self.close_trail_shop(result)
            result = self.advance_dreamweave(result)
            shop_clicked = (result["result"] == "success" and result["screen"] == "备战"
                            and result["shop"] == "open")
            result = self.close_shop(self.open_protagonist(result))
            if result["result"] == "success" and result["screen"] == "备战" and not self.collected:
                self.clicked = True
                sweep(self.session.controller)
                self.collected = True
                result = self.open_protagonist(self.confirm(closed=shop_clicked))
                if not shop_clicked:
                    result = self.close_shop(result)
                result = self.advance_dreamweave(result)
            if result["result"] == "success" and result["screen"] == "备战":
                result = {**result, **self.reader.observe(self.image), "needs_ai": True}
                aha = inspect_aha(self.reader, self.image, result["inventory"])
                # 防：刷开局到目标节点就放弃对局，合成只会改变库存并多一条待核对分支。
                if not self.session.synthesize_equipment:
                    result["aha_equipment"] = aha
                else:
                    self.image, inventory, synthesis, clicked = synthesize(self.session, self.image, result["inventory"])
                    self.clicked = self.clicked or clicked
                    if clicked and synthesis["result"] == "success":
                        result = {**result, **self.reader.observe(self.image), "needs_ai": True}
                        aha = inspect_aha(self.reader, self.image, result["inventory"])
                    if synthesis["result"] != "success":
                        # 防：拖动后可能停在合成预览，不能把拖动前的槽位与数值当成当前画面。
                        if clicked:
                            result = {"result": "uncertain", "screen": "未知", "needs_ai": True,
                                      "message": synthesis["message"]}
                        else:
                            result = {**result, "result": "uncertain", "needs_ai": True,
                                      "message": synthesis["message"], "inventory": inventory}
                    result["synthesis"] = synthesis
                    if not clicked or synthesis["result"] == "success":
                        result["aha_equipment"] = aha
            if (stop_at_entry and result["screen"] in {"选择主角", TEA_BREAK}
                    and result.get("stage") == "entry"):
                result = {**result, **self.reader.observe(self.image), "needs_ai": True}
        except ERRORS as error:
            if self.image is None:
                raise
            result = uncertain(error, "备战入场出错，附最近观察截图")
        try:
            return {**self.session.save_image(self.image), **result, **tea_break, "action": "prepare"}
        except ERRORS as error:
            if self.clicked:
                raise InputUncertain(f"备战输入后保存截图出错：{type(error).__name__}: {error}") from error
            raise
