"""Windows 基础设施：DPI 感知、窗口查找/激活、进程终止、鼠标点击。

移植自 March7thAssistant：
  * ``utils/dpi.py::configure_dpi_awareness``
  * ``module/game/base.py::GameControllerBase.set_foreground_window_with_retry``
  * ``module/game/launcher.py::LauncherController``（窗口查找 / 进程终止）
  * ``module/automation/local_input.py::LocalInput``（鼠标点击）

与原实现的差异：用 ``SendInput`` 直接实现点击，省掉 pyautogui 依赖，
减少打包体积并避免 pyautogui 的 FAILSAFE 干扰。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from typing import Optional

import win32con
import win32gui

from .logger import Logger

# --------------------------------------------------------------------- DPI

PROCESS_PER_MONITOR_DPI_AWARE = 2
E_ACCESSDENIED = 0x80070005
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

_dpi_awareness_configured = False


def configure_dpi_awareness(force: bool = False) -> bool:
    """开启进程 DPI 感知，保证截图坐标与物理像素一一对应。

    不开启时，在 125% / 150% 缩放的显示器上截图会被系统拉伸，
    导致 OCR 得到的坐标乘以缩放比后点击位置偏移。
    """
    global _dpi_awareness_configured

    if _dpi_awareness_configured and not force:
        return True

    try:
        user32 = ctypes.windll.user32
    except (AttributeError, OSError):
        user32 = None

    if user32 is not None:
        try:
            if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
                _dpi_awareness_configured = True
                return True
        except (AttributeError, OSError, TypeError, ValueError):
            pass

    try:
        shcore = ctypes.windll.shcore
    except (AttributeError, OSError):
        shcore = None

    if shcore is not None:
        try:
            result = shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
            if result in (0, E_ACCESSDENIED, ctypes.c_long(E_ACCESSDENIED).value):
                _dpi_awareness_configured = True
                return True
        except (AttributeError, OSError, TypeError, ValueError):
            pass

    if user32 is not None:
        try:
            if user32.SetProcessDPIAware():
                _dpi_awareness_configured = True
                return True
        except (AttributeError, OSError, TypeError, ValueError):
            pass

    return False


# ---------------------------------------------------------------- 窗口查询


def find_window_by_title(title: str) -> Optional[int]:
    """按窗口标题精确匹配查找可见窗口，返回 hwnd；找不到返回 None。

    对应 March7thAssistant 的 ``Screenshot.get_window``（标题必须完全相等，
    因为启动器窗口标题就是 ``米哈游启动器``，模糊匹配容易命中子窗口）。
    """
    if not title:
        return None

    matched: list[int] = []

    def _callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        if win32gui.GetWindowText(hwnd) == title:
            matched.append(hwnd)

    try:
        win32gui.EnumWindows(_callback, None)
    except Exception:
        return None

    return matched[0] if matched else None


def wait_for_window(title: str, timeout: float = 60.0, period: float = 1.0) -> Optional[int]:
    """轮询等待窗口出现。"""
    deadline = time.monotonic() + timeout
    while True:
        hwnd = find_window_by_title(title)
        if hwnd:
            return hwnd
        if time.monotonic() >= deadline:
            return None
        time.sleep(period)


def get_client_region(hwnd: int) -> tuple[int, int, int, int]:
    """返回窗口**客户区**在屏幕上的 (left, top, width, height)。

    对应 March7thAssistant 的 ``Screenshot.get_window_region``（非全屏时它用
    pygetwindow 的窗口矩形反推客户区，这里直接用 ClientToScreen 更准确）。
    """
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    screen_x, screen_y = win32gui.ClientToScreen(hwnd, (left, top))
    return screen_x, screen_y, right - left, bottom - top


def get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """返回窗口**整体**（含边框/标题栏）在屏幕上的 (left, top, width, height)。"""
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    return left, top, right - left, bottom - top


def is_window_valid(hwnd: Optional[int]) -> bool:
    if not hwnd:
        return False
    try:
        return bool(win32gui.IsWindow(hwnd))
    except Exception:
        return False


def set_foreground_window(hwnd: int) -> bool:
    """尽力把窗口切到前台（移植自 ``set_foreground_window_with_retry``）。

    依次尝试：还原最小化 → SetForegroundWindow → BringWindowToTop
    → AttachThreadInput 挂接前台线程后重试。
    返回是否成功切到前台。
    """
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    SW_RESTORE = 9

    if not is_window_valid(hwnd):
        return False

    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.1)

        if user32.SetForegroundWindow(hwnd):
            return True

        try:
            user32.BringWindowToTop(hwnd)
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.05)
            if user32.SetForegroundWindow(hwnd):
                return True
        except Exception:
            pass

        fg = user32.GetForegroundWindow()
        if fg:
            try:
                fg_tid = user32.GetWindowThreadProcessId(fg, None)
                this_tid = kernel32.GetCurrentThreadId()
                attached = bool(user32.AttachThreadInput(this_tid, fg_tid, True))
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                    time.sleep(0.05)
                    if user32.GetForegroundWindow() == hwnd:
                        return True
                finally:
                    if attached:
                        user32.AttachThreadInput(this_tid, fg_tid, False)
            except Exception:
                pass

        # 最后再用 win32gui 试一次
        try:
            win32gui.SetForegroundWindow(hwnd)
            return win32gui.GetForegroundWindow() == hwnd
        except Exception:
            return False
    except Exception:
        return False


# ---------------------------------------------------------------- 进程管理


def terminate_process_by_name(
    target_process_name: str,
    termination_timeout: float = 10.0,
    logger: Optional[Logger] = None,
) -> bool:
    """按进程名终止**当前用户**的进程（移植自 ``terminate_named_process``）。

    只结束属于当前用户的进程，避免误杀其它用户会话下的同名进程。
    """
    if not target_process_name:
        return False

    try:
        import getpass
        import psutil
    except Exception as exc:  # pragma: no cover - 依赖缺失时降级
        if logger:
            logger.warning(f"psutil 不可用，回退 taskkill：{exc}")
        return _taskkill(target_process_name, logger)

    current_user = ""
    try:
        current_user = getpass.getuser()
    except Exception:
        pass

    success = False
    for proc in psutil.process_iter(attrs=["pid", "name", "username"]):
        try:
            name = proc.info.get("name") or ""
            username = (proc.info.get("username") or "").split("\\")[-1]
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

        if target_process_name.lower() not in name.lower():
            continue
        if current_user and username and username != current_user:
            continue

        try:
            p = psutil.Process(proc.info["pid"])
            p.terminate()
            try:
                p.wait(timeout=termination_timeout)
            except psutil.TimeoutExpired:
                p.kill()
                p.wait(timeout=3)
            success = True
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.Error):
            continue

    return success


def _taskkill(target_process_name: str, logger: Optional[Logger] = None) -> bool:
    """兜底方案：taskkill。"""
    import subprocess

    image = target_process_name if target_process_name.lower().endswith(".exe") else f"{target_process_name}.exe"
    try:
        result = subprocess.run(
            ["taskkill", "/F", "/IM", image],
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0:
            return True
        if logger:
            logger.debug(f"taskkill 返回 {result.returncode}: {(result.stderr or '').strip()}")
    except Exception as exc:
        if logger:
            logger.debug(f"taskkill 执行失败：{exc}")
    return False


def is_process_running(process_name: str) -> bool:
    """判断是否存在指定进程名的进程（子串匹配，忽略大小写）。"""
    if not process_name:
        return False
    try:
        import psutil
    except Exception:
        return False

    for proc in psutil.process_iter(attrs=["name"]):
        try:
            name = proc.info.get("name") or ""
        except Exception:
            continue
        if process_name.lower() in name.lower():
            return True
    return False


# ---------------------------------------------------------------- 鼠标输入

user32 = ctypes.windll.user32

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _virtual_desk() -> tuple[int, int, int, int]:
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def _normalize(x: int, y: int) -> tuple[int, int]:
    """把屏幕物理坐标换算成 SendInput 需要的 0~65535 归一化坐标。"""
    vs_left, vs_top, vs_width, vs_height = _virtual_desk()
    width = max(vs_width - 1, 1)
    height = max(vs_height - 1, 1)
    nx = int(round((x - vs_left) * 65535 / width))
    ny = int(round((y - vs_top) * 65535 / height))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def _send_mouse(dx: int, dy: int, flags: int) -> None:
    inp = INPUT(
        type=INPUT_MOUSE,
        u=_INPUTUNION(mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0)),
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def move_to(x: int, y: int) -> None:
    """把光标移动到屏幕坐标 (x, y)。"""
    nx, ny = _normalize(x, y)
    _send_mouse(nx, ny, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)


def click(x: int, y: int, logger: Optional[Logger] = None, settle: float = 0.05) -> bool:
    """在屏幕坐标 (x, y) 处点击鼠标左键。

    对应 ``LocalInput.mouse_click``，但使用 SendInput 而非 pyautogui。
    """
    try:
        flags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        nx, ny = _normalize(x, y)
        _send_mouse(nx, ny, MOUSEEVENTF_MOVE | flags)
        time.sleep(settle)
        _send_mouse(nx, ny, MOUSEEVENTF_LEFTDOWN | flags)
        time.sleep(settle)
        _send_mouse(nx, ny, MOUSEEVENTF_LEFTUP | flags)
        if logger:
            logger.debug(f"鼠标点击 ({x}, {y})")
        return True
    except Exception as exc:
        if logger:
            logger.error(f"鼠标点击出错：{exc}")
        return False


# ------------------------------------------------------------------ 杂项


def open_path(path: str) -> bool:
    """用系统默认方式打开文件/程序。"""
    try:
        os.startfile(path)  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


def get_window_process_name(hwnd: int) -> Optional[str]:
    """返回窗口所属进程的 exe 文件名。"""
    try:
        import psutil

        _, pid = win32gui.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name()
    except Exception:
        return None
