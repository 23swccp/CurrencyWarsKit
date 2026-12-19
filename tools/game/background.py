"""后台输入共用的鼠标手势。Maa 负责拆分点击和拖动，底层窗口控制器负责发送消息。"""

import ctypes
from ctypes.wintypes import HWND, POINT
from time import monotonic, sleep

from maa.controller import CustomController

from game.input import ERRORS
from service_log import logger


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.ClientToScreen.argtypes = (HWND, ctypes.POINTER(POINT))
user32.GetAsyncKeyState.restype = ctypes.c_short


def position():
    point = POINT()
    # 防：Windows 无法读取当前桌面的鼠标位置时不能计算归还位置。
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise ctypes.WinError(ctypes.get_last_error())
    return point.x, point.y


def move(x, y):
    # 防：系统拒绝移动时不在错误的位置按下。
    if not user32.SetCursorPos(x, y):
        raise ctypes.WinError(ctypes.get_last_error())


def buttons_down():
    return any(user32.GetAsyncKeyState(key) < 0 for key in (1, 2, 4, 5, 6))


class BackgroundController(CustomController):
    def __init__(self, window, hwnd, stopping):
        self.window = window
        self.hwnd = hwnd
        self.stopping = stopping
        self.anchor = None
        self.pressed = False
        super().__init__()

    def connect(self):
        return True

    def request_uuid(self):
        return f"background-{self.hwnd}"

    def screencap(self):
        job = self.window.post_screencap().wait()
        if not job.succeeded:
            raise RuntimeError("后台窗口截图失败")
        return job.get()

    def key_down(self, keycode):
        return not self.stopping() and self.window.post_key_down(keycode).wait().succeeded

    def key_up(self, keycode):
        return self.window.post_key_up(keycode).wait().succeeded

    # CustomController 默认用 down/move/up 执行点击、滑动和按键。
    def unsupported(self, *args):
        return False

    click = swipe = click_key = start_app = stop_app = input_text = unsupported

    def wait_idle(self):
        start = quiet = monotonic()
        last = position()
        while not self.stopping():
            current = position()
            now = monotonic()
            # 防：用户正在移动、按住或拖选，不能抢走光标。
            if current != last or buttons_down():
                quiet, last = now, current
            if now - quiet >= 0.25:
                return current
            if now - start >= 2:
                raise TimeoutError("等待鼠标空闲超过 2 秒")
            sleep(0.02)
        raise RuntimeError("服务正在停止")

    def carry_motion(self):
        x, y = position()
        self.home = (self.home[0] + x - self.anchor[0], self.home[1] + y - self.anchor[1])

    def place(self, x, y):
        target = self.origin.x + x, self.origin.y + y
        move(*target)
        self.anchor = target

    def touch_down(self, contact, x, y, pressure):
        try:
            self.home = self.wait_idle()
            self.origin = POINT()
            # 防：窗口已关闭，客户区坐标无法转换为桌面坐标。
            if not user32.ClientToScreen(self.hwnd, ctypes.byref(self.origin)):
                raise ctypes.WinError(ctypes.get_last_error())
            self.place(x, y)
            self.pressed = True
            if not self.window.post_touch_down(x, y, contact, pressure).wait().succeeded:
                raise RuntimeError("窗口按下任务失败")
            return True
        except ERRORS as error:
            logger.warning("后台鼠标按下失败 %s: %s", type(error).__name__, error)
            self.touch_up(contact)
            return False

    def touch_move(self, contact, x, y, pressure):
        # 防：Maa 的滑动序列可能在按下失败后继续派发移动。
        if not self.pressed:
            return False
        try:
            if self.stopping() or buttons_down():
                raise RuntimeError("服务停止或用户按下鼠标键")
            self.carry_motion()
            self.place(x, y)
            if not self.window.post_touch_move(x, y, contact, pressure).wait().succeeded:
                raise RuntimeError("窗口移动任务失败")
            return True
        except ERRORS as error:
            logger.warning("后台鼠标拖动中断 %s: %s", type(error).__name__, error)
            self.touch_up(contact)
            return False

    def touch_up(self, contact):
        # 防：奖励收集在 finally 释放，清理完毕后重复释放不能盖掉原始失败。
        if not self.pressed:
            return True
        self.pressed = False
        ok = True
        try:
            if not self.window.post_touch_up(contact).wait().succeeded:
                raise RuntimeError("窗口松开任务失败")
        except ERRORS as error:
            logger.warning("后台鼠标释放失败 %s: %s", type(error).__name__, error)
            ok = False
        try:
            self.carry_motion()
            move(*self.home)
        except ERRORS as error:
            logger.warning("后台光标恢复失败 %s: %s", type(error).__name__, error)
            ok = False
        self.anchor = None
        return ok
