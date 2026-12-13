"""仅在桌面操作开始前识别游戏主窗口。"""
import ctypes
from ctypes import wintypes
from pathlib import Path


def is_game_process(hwnd):
    # 防：同名网页、启动器或其他 Unity 游戏不能作为输入目标。
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    pid = wintypes.DWORD()
    if not user.IsWindowVisible(hwnd) or not user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
        return False
    process = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(path.value).name.casefold() == "starrail.exe"
    finally:
        kernel.CloseHandle(process)


def find_game(entries):
    matches = set()
    for entry in entries:
        if entry["class_name"] != "UnityWndClass":
            continue
        try:
            if is_game_process(entry["hwnd"]):
                matches.add(entry["hwnd"])
        except PermissionError as error:
            raise RuntimeError("没有权限识别游戏窗口，请检查程序和游戏的运行权限是否一致") from error
        except OSError as error:
            raise RuntimeError(f"无法读取窗口所属进程，请重试（{error}）") from error
    if not matches:
        raise RuntimeError("未找到星穹铁道，请启动游戏并等待主窗口出现，再重试")
    if len(matches) > 1:
        raise RuntimeError("检测到多个星穹铁道窗口，请只保留要连接的游戏窗口，再重试")
    return matches.pop()
