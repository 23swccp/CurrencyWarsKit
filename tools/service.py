"""本机常驻服务：保留窗口连接，串行执行操作并保存截图。"""

import argparse
from game import input as game_input
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4
from maa_log import maintain_archives
from recognition_debug import trace
import service_log


RUNTIME = Path(__file__).resolve().parent / ".runtime"
DIRECTORY = RUNTIME / "service"
INFO = DIRECTORY / "server.json"
METHODS = ("framepool", "screendc", "printwindow")


class ServiceBusy(RuntimeError):
    pass


def init_maa():
    from maa.define import LoggingLevelEnum
    from maa.tasker import Tasker

    if not Tasker.set_stdout_level(LoggingLevelEnum.Off):
        raise RuntimeError("无法关闭 MaaFramework 标准输出日志")
    log_dir = RUNTIME / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if not Tasker.set_log_dir(log_dir):
        raise RuntimeError("无法设置 MaaFramework 日志目录")


def windows(title):
    from maa.toolkit import Toolkit

    return {"result": "success", "windows": [
        {"hwnd": w.hwnd, "title": w.window_name, "class_name": w.class_name}
        for w in Toolkit.find_desktop_windows()
        if title.casefold() in w.window_name.casefold()
    ]}


@contextmanager
def service_lock():
    """进程持有期间锁住一个字节，进程退出由系统释放。"""
    with (DIRECTORY / "server.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError as error:
            raise ServiceBusy("已有服务持有运行锁；请用 status 查询") from error
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def clear_screenshots():
    directory = RUNTIME / "screenshots"
    directory.mkdir(parents=True, exist_ok=True)
    for path in directory.glob("*.png"):
        path.unlink()


class Session:
    def __init__(self, hwnd, method, input_mode="foreground"):
        self.hwnd = hwnd
        self.method = method
        self.input_mode = input_mode
        self.controller = None
        self.title = None
        self.operation_lock = threading.Lock()
        self.metadata_lock = threading.Lock()
        self.condition = threading.Condition(self.metadata_lock)
        self.foreground_waiters = 0
        self.stopping = False
        self.opening_progress = None
        self.opening_screenshot = None
        self.port = None
        self.operation = None
        # 备战入场是否自动合成装备；刷开局到目标节点即放弃，由刷局入口临时关闭。
        self.synthesize_equipment = True
        self.screenshot_count = 0
        self.error = None
        self.image_size = None
        self.preparation = None
        self.preparation_flow = None
        self.strategy = None
        self.supply = None
        self.encounter = None
        self.armament = None
        self.special_item = None
        self.protagonist = None
        self.battle = None
        self.battle_monitor = None
        self.overlay = None
        self.overlay_error = None
        self.collector = None

    def connect(self):
        from maa.controller import Win32Controller
        from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

        init_maa()
        window = next((w for w in windows("")["windows"] if w["hwnd"] == self.hwnd), None)
        if window is None:
            raise RuntimeError(f"未找到窗口 {self.hwnd}；请重新运行 windows 获取句柄")
        self.title = window["title"]
        methods = {
            "framepool": MaaWin32ScreencapMethodEnum.FramePool,
            "screendc": MaaWin32ScreencapMethodEnum.ScreenDC,
            "printwindow": MaaWin32ScreencapMethodEnum.PrintWindow,
        }
        mouse, keyboard = {
            "foreground": (MaaWin32InputMethodEnum.Seize, MaaWin32InputMethodEnum.Seize),
            "background": (MaaWin32InputMethodEnum.SendMessage, MaaWin32InputMethodEnum.PostMessage),
        }[self.input_mode]
        controller = Win32Controller(
            self.hwnd, methods[self.method],
            mouse_method=mouse,
            keyboard_method=keyboard,
        )
        if not controller.post_connection().wait().succeeded:
            raise RuntimeError(f"连接窗口 {self.hwnd} 失败")
        if not controller.set_screenshot_use_raw_size(True):
            raise RuntimeError("无法设置原始截图尺寸")
        if self.input_mode == "background":
            from game.background import BackgroundController

            controller = BackgroundController(controller, self.hwnd, lambda: self.stopping)
            # 防：外层 Maa 控制器也须使用原始截图坐标，否则 Pipeline 点击会偏移。
            if not controller.post_connection().wait().succeeded or not controller.set_screenshot_use_raw_size(True):
                raise RuntimeError("后台输入控制器初始化失败")
        with self.metadata_lock:
            self.controller = controller

    def status(self):
        with self.metadata_lock:
            overlay = self.overlay
            result = {
                "result": "success",
                "status": "stopping" if self.stopping else "busy" if self.operation else "idle",
                "pid": os.getpid(), "hwnd": self.hwnd, "title": self.title,
                "connected": self.controller is not None, "method": self.method, "input_mode": self.input_mode,
                "operation": self.operation, "error": self.error,
                "overlay": overlay is not None,
                "overlay_status": overlay.status() if overlay is not None else {
                    "state": "disabled" if self.overlay_error is None else "error",
                    "last_event": None,
                    "error": self.overlay_error,
                },
                "battle_result_available": self.battle is not None and self.battle.receipt() is not None,
            }
            result["port"] = self.port
            if self.opening_screenshot is not None:
                result["opening_screenshot"] = self.opening_screenshot
            if self.opening_progress is not None:
                result["opening_progress"] = self.opening_progress
            if self.battle is not None:
                result["screen"] = self.battle.current()["screen"]
            if self.collector is not None:
                result["collection"] = self.collector.summary()
            return result

    def run(self, name, action):
        """串行执行截图和输入。"""
        with self.condition:
            self.foreground_waiters += 1
            try:
                while self.operation == "collect-background":
                    self.condition.wait()
                if not self.operation_lock.acquire(blocking=False):
                    return {"result": "busy", "message": "正在执行另一个操作"}
            finally:
                self.foreground_waiters -= 1
            self.operation = name
        try:
            with self.metadata_lock:
                if self.stopping:
                    return {"result": "failed", "reason": "stopping", "message": "服务正在停止"}
                self.error = None
            try:
                with trace(None if name == "overlay" else self.overlay):
                    data = action()
                if self.battle is not None and "screen" in data:
                    self.battle.update_receipt(data)
            except game_input.ERRORS as error:
                with self.metadata_lock:
                    self.error = str(error)
                outcome = "uncertain" if isinstance(error, game_input.InputUncertain) else "failed"
                service_log.operation(name, {"result": outcome}, hwnd=self.hwnd, error=error)
                if name == "opening-run" and self.opening_progress is not None:
                    return {"result": outcome, "message": str(error), "statistics": self.opening_progress}
                raise
            with self.metadata_lock:
                if self.stopping:
                    result = {"result": "failed", "reason": "stopping", "message": "服务正在停止，未发布新观察"}
                    if "statistics" in data:
                        result["statistics"] = data["statistics"]
                else:
                    result = {"result": "success", **data}
            service_log.operation(name, result, hwnd=self.hwnd)
            return result
        finally:
            with self.condition:
                self.opening_progress = None
                self.opening_screenshot = None
                self.operation = None
                self.operation_lock.release()
                self.condition.notify_all()
            if self.collector is not None:
                self.collector.wake()

    def set_overlay(self, enabled):
        from overlay import Overlay

        # /overlay 由 Session.run 串行执行，状态读取使用 metadata_lock。
        if enabled:
            if self.overlay is None:
                try:
                    overlay = Overlay(self.hwnd)
                except RuntimeError as error:
                    # 防：原生显示初始化失败后没有实例可供 status 查询。
                    with self.metadata_lock:
                        self.overlay_error = str(error)
                    raise
                with self.metadata_lock:
                    self.overlay = overlay
                    self.overlay_error = None
                service_log.event("overlay_enabled", hwnd=self.hwnd)
            else:
                self.overlay.check_error()
        else:
            with self.metadata_lock:
                overlay, self.overlay = self.overlay, None
                self.overlay_error = None
            if overlay is not None:
                overlay.close()
                service_log.event("overlay_disabled", hwnd=self.hwnd)
        return {"overlay": enabled}

    def capture(self):
        # 防：本次截图失败后仍沿用旧尺寸发输入。
        self.image_size = None
        job = self.controller.post_screencap().wait()
        if not job.succeeded:
            raise RuntimeError(f"窗口截图失败，截图方式：{self.method}；目标窗口可能已关闭")
        return self.save_image(job.get())

    def preparation_reader(self):
        from screens.preparation import Preparation

        if self.preparation is None:
            self.preparation = Preparation()
        return self.preparation

    def preparation_frame(self):
        self.preparation_reader()
        job = self.controller.post_screencap().wait()
        # 防：备战观察截图失败。
        if not job.succeeded:
            raise RuntimeError("备战截图失败")
        return job.get()

    def preparation_scene(self, image):
        from flow.preparation_scene import identify

        scene = identify(self, image)
        if scene is None:
            return {"result": "uncertain", "screen": "未知", "needs_ai": True}
        if scene["screen"] == "备战" and scene["shop"] == "closed":
            return {**scene, **self.preparation_reader().action_button(image)}
        return scene

    def armament_action(self, action, value):
        from screens.armament import Armament

        if self.armament is None:
            self.armament = Armament(self.controller)
        result = self.armament.execute(self, action, value)
        if action in {"choose", "priority"} and result["result"] == "success":
            self.queue_collection(result)
        return result

    def special_action(self, action, *args):
        from screens import special_items
        return getattr(special_items, action)(self, *args)

    def buy_character(self, slot, expected_name=None):
        from screens.buy import buy
        return buy(self, slot, expected_name)

    def sell_character(self, sources):
        from screens.sell import sell_many
        result = sell_many(self, sources)
        if result["result"] == "success":
            self.queue_collection(result)
        return result

    def queue_collection(self, result):
        from flow.rewards import Collector

        if self.collector is None:
            self.collector = Collector(self)
        self.collector.request()
        result["collection"] = {"state": "waiting", "pending": True}

    def move_character(self, source, target, backstage=None):
        from game.slots import SLOTS, SLOTS_BY_BACKSTAGE
        from screens.preparation import backstage_size

        size, positions = self.image_size, SLOTS
        if source.startswith("back_") or target.startswith("back_"):
            image = None
            count = backstage
            # 防：调用方没有背景格数（CLI 单次移动）时才重新截图判定。
            if count is None:
                image = self.preparation_frame()
                page = self.preparation_reader().page(image)
                # 防：展开商店或离开备战后，后台使用不同坐标。
                if page["result"] != "success":
                    return {**self.save_image(image), **page, "result": "failed", "needs_ai": True,
                            "message": "后台拖动要求商店收起的备战画面"}
                size = image.shape[1::-1]
                count = backstage_size(image)
                # 防：两套后台布局未分清，槽位坐标待确认。
                if count is None:
                    return {**self.save_image(image), "result": "uncertain", "screen": "备战", "needs_ai": True,
                            "message": "后台槽位布局待确认"}
            if source not in SLOTS_BY_BACKSTAGE[count] or target not in SLOTS_BY_BACKSTAGE[count]:
                # 防：CLI 可以接受 back_7，但六格后台没有这一格。格数由调用方传入时没有当前画面。
                detail = {"result": "failed", "screen": "备战", "needs_ai": True,
                          "message": "当前备战布局没有指定的槽位"}
                return detail if image is None else {**self.save_image(image), **detail}
            positions = SLOTS_BY_BACKSTAGE[count]
        return game_input.move(self.controller, size, self.capture, source, target, positions)

    def shop(self, target):
        from screens.shop import switch

        return switch(self, target)


    def refresh_shop(self, expected_mode=None):
        from screens.shop import refresh

        return refresh(self, expected_mode=expected_mode)

    def observe_rewards(self):
        with self.metadata_lock:
            if self.collector is None:
                return {"result": "success", "collection": {"state": "idle", "pending": False}}
            return {"result": "success", **(self.collector.latest or {}), "collection": self.collector.summary()}

    def observe(self):
        from flow.observe import observe

        return observe(self)


    def investment_strategy(self, action="read", option=None, image=None, expected=None):
        from screens.strategy import StrategyOperation

        operation = StrategyOperation(self, self.strategy_reader())
        result = operation.execute(action, option, image, expected)
        if action == "choose" and result["result"] == "success" and result["screen"] == "备战":
            if self.preparation_flow is None:
                result = self.enter_preparation(operation.image)
            else:
                result = self.preparation_flow.resume(operation.image)
            result = {**result, "action": "strategy", "option": option}
        else:
            result = operation.save(result)
        if self.battle is not None and result["result"] == "success":
            self.battle.begin(result)
        return result

    def strategy_reader(self):
        from screens.strategy import Strategy

        if self.strategy is None:
            self.strategy = Strategy(self.preparation_reader())
        return self.strategy

    def supply_reader(self):
        from screens.supply import Supply

        if self.supply is None:
            self.supply = Supply(self.preparation_reader())
        return self.supply

    def supply_action(self, action="read", option=None, image=None, expected=None):
        from screens.supply import SupplyOperation

        operation = SupplyOperation(self, self.supply_reader())
        result = operation.execute(action, option, image, expected)
        if action == "choose" and result["result"] == "success" and result["screen"] == "备战":
            if self.preparation_flow is None:
                result = self.enter_preparation(operation.image)
            else:
                result = self.preparation_flow.resume(operation.image)
        else:
            result = operation.save(result)
        if action != "read":
            result = {**result, "action": "supply" if action == "choose" else "supply-refresh"}
            if option is not None:
                result["option"] = option
        if self.battle is not None and result["result"] == "success":
            self.battle.begin(result)
        return result

    def protagonist_reader(self):
        from screens.protagonist import Protagonist

        if self.protagonist is None:
            self.protagonist = Protagonist(self.preparation_reader())
        return self.protagonist

    def encounter_reader(self):
        from screens.encounter import Encounter

        if self.encounter is None:
            self.encounter = Encounter(self.preparation_reader())
        return self.encounter

    def encounter_action(self, action="read", option=None, image=None, expected=None):
        from screens.encounter import EncounterOperation

        operation = EncounterOperation(self, self.encounter_reader())
        result = operation.execute(action, option, image, expected)
        if action == "choose" and result["result"] == "success" and result["screen"] == "备战":
            if self.preparation_flow is None:
                result = self.enter_preparation(operation.image)
            else:
                result = self.preparation_flow.resume(operation.image)
        else:
            result = operation.save(result)
        if action != "read":
            result = {**result, "action": "encounter" if action == "choose" else "encounter-refresh"}
            if option is not None:
                result["option"] = option
        if self.battle is not None and result["result"] == "success":
            self.battle.begin(result)
        return result

    def protagonist_action(self, action="read", slot=None, option=None, image=None, expected=None):
        from screens.protagonist import ProtagonistOperation

        operation = ProtagonistOperation(self, self.protagonist_reader())
        result = operation.execute(action, slot, option, image, expected=expected)
        if action == "confirm" and result["result"] == "success" and result["screen"] == "备战":
            if self.preparation_flow is None:
                result = self.enter_preparation(operation.image)
            else:
                result = self.preparation_flow.resume(operation.image)
        else:
            result = operation.save(result)
        if action != "read":
            result = {**result, "action": f"protagonist-{action}"}
            if slot is not None:
                result["slot"] = slot
            if option is not None:
                result["option"] = option
        if self.battle is not None and result["result"] == "success":
            self.battle.begin(result)
        return result

    def tea_break_action(self, action, option, expected=None, stop_at_entry=False):
        from screens.tea_break import TeaBreak

        operation = TeaBreak(self, self.preparation_frame())
        result = operation.execute(action, option, expected=expected)
        if result["stage"] == "complete":
            preparation = self.enter_preparation(operation.image, stop_at_entry=stop_at_entry)
            result = {**preparation, "tea_break": result["tea_break"]}
        else:
            try:
                result = {**self.save_image(operation.image), **result}
            except game_input.ERRORS as error:
                # 防：茶歇输入后截图保存失败，操作结果待核对。
                if not operation.clicked:
                    raise
                raise game_input.InputUncertain(
                    f"茶歇输入后保存截图出错：{type(error).__name__}: {error}") from error
        return {**result, "action": f"tea-break-{action}", "option": option}

    def enter_preparation(self, image=None, delay=0, stop_at_entry=False):
        from flow.prepare import PreparationFlow

        if self.collector is not None:
            self.collector.cancel()
        if self.preparation_flow is None:
            self.preparation_flow = PreparationFlow(self)
        result = self.preparation_flow.enter(image, delay, stop_at_entry)
        if self.battle is not None:
            self.battle.update_receipt(result)
            self.battle.begin(result)
        return result

    def settle(self):
        from flow.settlement import settle

        result = settle(self)
        if self.battle is not None and result["result"] == "success":
            self.battle.begin(result)
        return result

    def collect_rewards(self):
        from flow.rewards import collect

        image = self.preparation_frame()
        page = self.preparation_scene(image)
        if page["screen"] != "备战" or page["shop"] != "closed":
            return {**self.save_image(image), **page, "result": "uncertain", "needs_ai": True}
        return collect(self.controller, self.capture)

    def battle_reader(self):
        from screens.battle import Battle

        if self.battle is None:
            self.battle = Battle()
        return self.battle

    def watch_battle(self):
        from screens.battle import Monitor

        if self.battle_monitor is None:
            self.battle_monitor = Monitor(self, self.battle)

    def start_battle(self):
        from screens.battle import start

        result = start(self, self.battle_reader())
        if result["result"] == "success" and result["screen"] in {"战斗", "本场结算"}:
            if self.collector is not None:
                self.collector.cancel()
            self.watch_battle()
        return result


    def finish_battle(self, image, stop_at_entry=False):
        from screens.battle import finish

        return finish(self, self.battle_reader(), image, stop_at_entry)

    def continue_battle(self):
        from screens.battle import continue_battle

        return continue_battle(self, self.battle_reader())

    def save_image(self, image):
        from PIL import Image

        path = RUNTIME / "screenshots" / f"{self.screenshot_count + 1}.png"
        Image.fromarray(image[:, :, ::-1]).save(path, format="PNG")
        self.screenshot_count += 1
        if self.operation == "opening-run":
            self.opening_screenshot = str(path)
        self.image_size = (image.shape[1], image.shape[0])
        return {"hwnd": self.hwnd, "title": self.title, "method": self.method,
                "screenshot": str(path.resolve()), "width": image.shape[1], "height": image.shape[0]}

    def stop(self):
        with self.metadata_lock:
            self.stopping = True
        if self.battle_monitor is not None:
            self.battle_monitor.stop()
        if self.collector is not None:
            self.collector.stop()


def reroll(session, data):
    from flow.native_reroll import run
    return session.run("reroll", lambda: run(session, data))


def native_reroll(session, data):
    from flow.native_reroll import run

    return session.run("native-reroll", lambda: run(session, data))


def opening_run(session, data):
    from flow.opening_run import run

    def publish(batches):
        with session.metadata_lock:
            session.opening_progress = batches

    return session.run("opening-run", lambda: run(session, data["plan"], publish))


def navigate(session, data):
    from flow.navigation import Navigator

    return session.run("navigate", lambda: Navigator(session).run(stop_at_boss=data["stop_at_boss"]))


def environment(session, data):
    from flow.navigation import Navigator

    return session.run("environment", lambda: Navigator(session).run(data["option"]))


def opening_judge(session, data):
    from flow.opening_live import judge

    return session.run("opening-judge", lambda: judge(session.observe(), data["kind"], data["branches"]))


def opening_partner(session, data):
    from flow.navigation import Navigator

    return session.run("opening-partner", lambda: Navigator(session).read_partner(data["branches"]))


def opening_affix(session, data):
    from flow.navigation import Navigator

    return session.run("opening-affix", lambda: Navigator(session).read_affixes(data["branches"]))


def environment_priority(session, data):
    from flow.navigation import Navigator

    return session.run("environment-priority", lambda: Navigator(session).run(targets=data["targets"]))


def withdraw(session, data):
    from flow.withdraw import withdraw as run

    return session.run("withdraw", lambda: run(session))


def auto_lineup(session, data):
    from flow.auto_lineup import fill

    return session.run("auto-lineup", lambda: fill(session))


def auto_shop(session, data):
    from flow.auto_shop import run

    return session.run("auto-shop", lambda: run(session))


def auto_round(session, data):
    from flow.auto_round import run

    return session.run("auto-round", lambda: run(session))


def auto_advance(session, data):
    from flow.auto_advance import run

    return session.run("auto-advance", lambda: run(session))


def double_dragons(session, data):
    from screens.double_dragons import run

    return run(session, data["trait"])


def trail_shop(action):
    def handle(session, data):
        from screens.trail_shop import TrailShop

        return session.run("trail-shop-" + action, lambda: TrailShop(session).run(action, **data))

    return handle


def tea_break(action):
    def handle(session, data):
        name = f"tea-break-{action}"
        return session.run(name, lambda: session.tea_break_action(action, data["option"]))

    return handle


def buy_experience(session, data):
    from screens.experience import buy

    return session.run("buy-experience", lambda: buy(session, data["xp"]))


def strategy(action):
    return lambda session, data: session.run(f"strategy-{action}",
                                            lambda: session.investment_strategy(action, data["option"]))


def protagonist(action):
    return lambda session, data: session.run(f"protagonist-{action}",
                                            lambda: session.protagonist_action(action, **data))


# 接口路径与处理函数的唯一清单，返回路径即表示接口存在。
ROUTES = {
    "/status": lambda session, data: session.status(),
    "/battle-result": lambda session, data: {"result": "success", "battle":
        session.battle.receipt() if session.battle is not None else None},
    "/rewards": lambda session, data: session.observe_rewards(),
    "/overlay": lambda session, data: session.run("overlay", lambda: session.set_overlay(data["enabled"])),
    "/screenshot": lambda session, data: session.run("screenshot", session.capture),
    "/resync": lambda session, data: session.run("resync", session.capture),
    "/click": lambda session, data: session.run("click", lambda: game_input.click(
        session.controller, session.image_size, session.capture, data["x"], data["y"])),
    "/drag": lambda session, data: session.run("drag", lambda: game_input.drag(
        session.controller, session.image_size, session.capture,
        data["from_x"], data["from_y"], data["to_x"], data["to_y"], data["duration"])),
    "/press": lambda session, data: session.run("press", lambda: game_input.press(
        session.controller, session.capture, data["key"])),
    "/move": lambda session, data: session.run("move", lambda: session.move_character(data["from"], data["to"])),
    "/double-dragons": lambda session, data: session.run("double-dragons", lambda: double_dragons(session, data)),
    "/buy-experience": buy_experience,
    "/sell": lambda session, data: session.run("sell", lambda: session.sell_character(data["from"])),
    "/armament-open": lambda s, d: s.run("armament-open", lambda: s.armament_action("open", d["slot"])),
    "/armament-choose": lambda s, d: s.run("armament-choose", lambda: s.armament_action("choose", d["option"])),
    "/armament-priority": lambda s, d: s.run("armament-priority", lambda: s.armament_action("priority", d["equipment"])),
    "/armament-close": lambda s, d: s.run("armament-close", lambda: s.armament_action("close", None)),
    "/special-use": lambda s, d: s.run("special-use", lambda: s.special_action("use", d["item"], d["target"])),
    "/special-choose": lambda s, d: s.run("special-choose", lambda: s.special_action("choose", d["option"])),
    "/buy": lambda s, d: s.run("buy", lambda: s.buy_character(d["slot"])),
    "/shop-open": lambda session, data: session.run("shop-open", lambda: session.shop("open")),
    "/shop-close": lambda session, data: session.run("shop-close", lambda: session.shop("closed")),
    **{f"/trail-shop-{action}": trail_shop(action) for action in ("open", "buy", "close")},
    "/tea-break-choose": tea_break("choose"),
    "/tea-break-commission": tea_break("commission"),
    "/refresh": lambda session, data: session.run("refresh", session.refresh_shop),
    "/reroll": reroll,
    "/native-reroll": native_reroll,
    "/navigate": navigate,
    "/environment": environment,
    "/environment-priority": environment_priority,
    "/withdraw": withdraw,
    "/auto-lineup": auto_lineup,
    "/auto-shop": auto_shop,
    "/auto-round": auto_round,
    "/auto-advance": auto_advance,
    "/opening-partner": opening_partner,
    "/opening-affix": opening_affix,
    "/opening-run": opening_run,
    "/opening-judge": opening_judge,
    "/observe": lambda session, data: session.run("observe", session.observe),
    "/strategy-refresh": strategy("refresh"),
    "/strategy-choose": strategy("choose"),
    "/supply-refresh": lambda session, data: session.run("supply-refresh", lambda: session.supply_action("refresh")),
    "/supply-choose": lambda session, data: session.run("supply-choose",
        lambda: session.supply_action("choose", data["option"])),
    "/encounter-refresh": lambda session, data: session.run("encounter-refresh", lambda: session.encounter_action("refresh")),
    "/encounter-choose": lambda session, data: session.run("encounter-choose",
        lambda: session.encounter_action("choose", data["option"])),
    **{f"/protagonist-{name}": protagonist(name)
       for name in ("open", "character", "aura", "refresh", "confirm")},
    "/collect": lambda session, data: session.run("collect", session.collect_rewards),
    "/start-battle": lambda session, data: session.run("start-battle", session.start_battle),
    "/prepare": lambda session, data: session.run("prepare", session.enter_preparation),
    "/continue-battle": lambda session, data: session.run("continue-battle", session.continue_battle),
    "/settle": lambda session, data: session.run("settle", session.settle),
}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)  # 防：请求未发完时阻塞服务关闭。

    def log_message(self, *args):
        pass  # 常规请求不写访问日志。

    def reply(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError) as error:
            # CLI 退出不取消已接受的操作，结果仍可通过 status 查询。
            service_log.event("response_disconnected", level=logging.WARNING, error=error, route=self.path)

    def do_GET(self):
        self.reply({"result": "failed", "message": "仅接受 POST JSON 请求"}, 405)

    def do_POST(self):
        if self.path == "/stop":
            self.server.session.stop()
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            self.reply({"result": "success", "status": "stopping"})
            return
        route = ROUTES.get(self.path)
        if route is None:
            self.reply({"result": "failed", "message": "接口不存在"}, 404)
            return
        # 防：请求只发了一半或不是 JSON。
        try:
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        except (KeyError, ValueError, TimeoutError):
            self.reply({"result": "failed", "message": "请求体不完整或不是 JSON"}, 400)
            return
        try:
            result = route(self.server.session, data)
        except game_input.InputUncertain as error:
            result = {"result": "uncertain", "message": str(error)}
        except game_input.ERRORS as error:
            result = {"result": "failed", "message": str(error)}
        self.reply(result)


def request(command, info=None, data=None):
    if info is None:
        info = json.loads(INFO.read_text(encoding="utf-8"))
    req = Request(
        f"http://127.0.0.1:{info['port']}/{command}",
        data=json.dumps(data if data is not None else {}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    timeout = 60 if (
        command in {"navigate", "observe", "opening-judge", "environment-priority", "strategy-refresh",
                    "strategy-choose", "prepare", "continue-battle", "settle"}
        or command.startswith(("protagonist", "supply", "encounter", "tea-break"))
    ) else 30
    if command in {"reroll", "native-reroll", "opening-run"}:
        timeout = None  # 刷局跨多场战斗，由 stop 中止。
    if command == "withdraw":
        timeout = 240  # 等待结算及后续页面，并留出 OCR 初始化时间。
    if command in {"auto-lineup", "auto-shop", "auto-round", "auto-advance"}:
        timeout = None  # 连续游戏操作由停止服务中止后续步骤。
    # 防：批量经验购买逐次等待确认，超过默认单条命令通信时限。
    if command == "buy-experience":
        timeout += min(5 * (data["xp"] // 4), 3600)
    try:
        with build_opener(ProxyHandler({})).open(req, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"服务拒绝请求（HTTP {error.code}）") from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError("服务通信失败或超时；操作可能仍在运行，先用 status 查询状态") from error


def connect_game():
    from game_window import find_game

    init_maa()
    hwnd = find_game(windows("")["windows"])
    current = status()
    if current["result"] != "success":
        return current
    if current["status"] == "stopped":
        current = start(hwnd, "framepool", "foreground")
    if current["result"] != "success":
        return current
    if current.get("status") != "idle":
        raise RuntimeError("服务正在执行操作或停止，请稍后重试")
    if not current.get("connected") or current.get("hwnd") != hwnd:
        raise RuntimeError("现有服务未连接到当前游戏，请先从工具菜单停止服务，再重试")
    return current


def start(hwnd, method, input_mode):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    ready = DIRECTORY / f"start-{uuid4().hex}.json"
    log_path = DIRECTORY / "service.log"
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--hwnd", str(hwnd),
             "--method", method, "--input", input_mode, "--ready", ready.name],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if ready.exists():
            result = json.loads(ready.read_text(encoding="utf-8"))
            ready.unlink()
            return result
        if process.poll() is not None and not ready.exists():
            raise RuntimeError(f"服务启动失败，详见 {log_path}")
        time.sleep(0.05)
    raise RuntimeError(f"服务启动尚未确认（PID {process.pid}）；请查询 status，日志：{log_path}")


def status():
    if not INFO.exists():
        return {"result": "success", "status": "stopped", "connected": False}
    return request("status")


def stop():
    if not INFO.exists():
        return {"result": "success", "status": "stopped"}
    info = json.loads(INFO.read_text(encoding="utf-8"))
    request("stop", info=info)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with service_lock():
                return {"result": "success", "status": "stopped"}
        except ServiceBusy:
            if INFO.exists() and json.loads(INFO.read_text(encoding="utf-8"))["pid"] != info["pid"]:
                return {"result": "success", "status": "stopped"}
        time.sleep(0.05)
    raise RuntimeError("服务仍在停止，当前截图可能尚未结束；请查询 status")


def serve(args):
    ready = DIRECTORY / args.ready
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    try:
        with service_lock():
            INFO.unlink(missing_ok=True)
            session = Session(args.hwnd, args.method, args.input)
            server = None
            thread = None
            try:
                server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
                server.session = session
                session.port = server.server_port
                session.operation = "connect"
                write_json(INFO, {"port": server.server_port, "pid": os.getpid()})
                thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1})
                with session.operation_lock:
                    thread.start()
                    try:
                        session.connect()
                        clear_screenshots()
                    finally:
                        with session.metadata_lock:
                            session.operation = None
                with maintain_archives(RUNTIME / "logs"):
                    if session.stopping:
                        write_json(ready, {"result": "failed", "message": "启动期间收到停止请求"})
                    else:
                        write_json(ready, session.status())
                        service_log.event("service_ready", hwnd=args.hwnd, method=args.method, input_mode=args.input, pid=os.getpid())
                    thread.join()
            finally:
                if server is not None:
                    if thread is not None:
                        server.shutdown()
                        thread.join()
                    # 等待已接受的请求结束，再销毁连接并释放进程锁。
                    server.server_close()
                if session.battle_monitor is not None:
                    session.battle_monitor.close()
                if session.collector is not None:
                    session.collector.close()
                if session.preparation is not None:
                    session.preparation.close()
                try:
                    if session.overlay is not None:
                        session.overlay.close()
                finally:
                    session.controller = None
                    INFO.unlink(missing_ok=True)
            service_log.event("service_stopped", hwnd=args.hwnd, pid=os.getpid())
    except ServiceBusy as error:
        write_json(ready, {"result": "busy", "message": str(error)})
    except (OSError, RuntimeError, ModuleNotFoundError) as error:
        service_log.event("service_failed", level=logging.ERROR, error=error, hwnd=args.hwnd, method=args.method, input_mode=args.input)
        write_json(ready, {"result": "failed", "message": str(error)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CLI 内部后台服务入口")
    parser.add_argument("--hwnd", type=int, required=True)
    parser.add_argument("--method", choices=METHODS, required=True)
    parser.add_argument("--input", choices=("foreground", "background"), required=True)
    parser.add_argument("--ready", required=True)
    sys.stderr.reconfigure(encoding="utf-8")
    with service_log.write_to(sys.stderr):
        serve(parser.parse_args())
