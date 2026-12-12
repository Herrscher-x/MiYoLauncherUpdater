"""窗口截图：mss 前台截图 + PrintWindow 后台截图。

移植自 March7thAssistant ``module/automation/screenshot.py``：

* ``Screenshot.get_window``            -> :func:`find_window_by_title`
* ``Screenshot.get_window_region``     -> :func:`get_client_region`
* ``Screenshot.capture_screen_with_mss``
* ``Screenshot.capture_window_background``（PrintWindow，可截被遮挡的窗口）
* ``Screenshot.take_screenshot`` 的裁剪 / 缩放 / 坐标换算逻辑

坐标换算约定（与三月七助手完全一致）::

    屏幕坐标 = OCR 图上坐标 / scale + pos

其中 ``pos`` 是本次截图区域在屏幕上的左上角，``scale`` 是缩放系数
（窗口客户区宽度 > 1920 时按 1920 缩放，避免 OCR 输入图过大）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PIL import Image

from .logger import Logger

MAX_OCR_WIDTH = 1920
MAX_OCR_HEIGHT = 1080


@dataclass
class Screenshot:
    """一次截图的结果及坐标换算信息。"""

    image: Image.Image
    pos: tuple[int, int, int, int]
    """截图区域在屏幕上的 (left, top, width, height)。"""

    scale: float
    """OCR 图上坐标乘以 scale 得到物理像素。"""

    background: bool = False

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """把截图内坐标换算成屏幕绝对坐标。"""
        return int(x / self.scale + self.pos[0]), int(y / self.scale + self.pos[1])

    def save(self, path) -> bool:
        try:
            self.image.save(path)
            return True
        except Exception:
            return False

    def to_png_bytes(self) -> Optional[bytes]:
        import io

        try:
            buffer = io.BytesIO()
            self.image.save(buffer, format="PNG")
            return buffer.getvalue()
        except Exception:
            return None


def _capture_foreground(region: tuple[int, int, int, int]) -> Optional[Image.Image]:
    """用 mss 抓取屏幕上的矩形区域（要求窗口可见且未被遮挡）。"""
    import mss

    left, top, width, height = region
    if width <= 0 or height <= 0:
        return None

    monitor = {"left": left, "top": top, "width": width, "height": height}
    try:
        with mss.mss() as sct:
            shot = sct.grab(monitor)
            return Image.frombytes("RGB", shot.size, shot.rgb)
    except Exception:
        return None


def _capture_background(hwnd: int, width: int, height: int) -> Optional[Image.Image]:
    """用 PrintWindow 抓取窗口客户区，即使窗口被其它窗口遮挡也能截到。

    对应 ``Screenshot.capture_window_background``；标志位 3 =
    ``PW_CLIENTONLY(1) | PW_RENDERFULLCONTENT(2)``，只取客户区并强制完整渲染。
    """
    import win32gui
    import win32ui

    if width <= 0 or height <= 0:
        return None

    hwnd_dc = None
    mfc_dc = None
    save_dc = None
    bitmap = None
    try:
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
        save_dc.SelectObject(bitmap)

        ok = _print_window(hwnd, save_dc.GetSafeHdc(), 3)
        if not ok:
            return None

        info = bitmap.GetInfo()
        bits = bitmap.GetBitmapBits(True)
        return Image.frombuffer(
            "RGB", (info["bmWidth"], info["bmHeight"]), bits, "raw", "BGRX", 0, 1
        ).copy()
    except Exception:
        return None
    finally:
        try:
            if bitmap is not None:
                win32gui.DeleteObject(bitmap.GetHandle())
        except Exception:
            pass
        for dc in (save_dc, mfc_dc):
            try:
                if dc is not None:
                    dc.DeleteDC()
            except Exception:
                pass
        try:
            if hwnd_dc is not None:
                win32gui.ReleaseDC(hwnd, hwnd_dc)
        except Exception:
            pass


def _print_window(hwnd: int, hdc, flags: int) -> bool:
    import ctypes

    try:
        return bool(ctypes.windll.user32.PrintWindow(hwnd, hdc, flags))
    except Exception:
        return False


def take_screenshot(
    hwnd: int,
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    background: bool = True,
    logger: Optional[Logger] = None,
) -> Optional[Screenshot]:
    """截取窗口客户区。

    参数:
        hwnd:       目标窗口句柄。
        crop:       相对裁剪区域 (left, top, width, height)，取值 0~1。
        background: 是否优先使用 PrintWindow 后台截图（窗口被遮挡时仍可用）。
    """
    from .winenv import get_client_region, is_window_valid

    if not is_window_valid(hwnd):
        if logger:
            logger.error("截图失败：窗口句柄无效")
        return None

    try:
        left, top, width, height = get_client_region(hwnd)
    except Exception as exc:
        if logger:
            logger.error(f"截图失败：无法获取窗口区域 {exc}")
        return None

    if width <= 0 or height <= 0:
        if logger:
            logger.error("截图失败：窗口尺寸为 0")
        return None

    image: Optional[Image.Image] = None
    used_background = False

    if background:
        image = _capture_background(hwnd, width, height)
        used_background = image is not None

    if image is None:
        image = _capture_foreground((left, top, width, height))
        used_background = False

    if image is None:
        if logger:
            logger.error("截图失败：无法捕获窗口画面")
        return None

    # ---- 裁剪 ----
    crop_left = int(width * crop[0])
    crop_top = int(height * crop[1])
    crop_width = max(1, int(width * crop[2]))
    crop_height = max(1, int(height * crop[3]))

    try:
        box = (
            crop_left,
            crop_top,
            min(crop_left + crop_width, image.width),
            min(crop_top + crop_height, image.height),
        )
        image = image.crop(box)
    except Exception:
        return None

    # ---- 缩放（与三月七助手一致：客户区宽度 > 1920 时缩到 1920） ----
    if width > MAX_OCR_WIDTH:
        scale = MAX_OCR_WIDTH / width
        try:
            image = image.resize((int(MAX_OCR_WIDTH * crop[2]), int(MAX_OCR_HEIGHT * crop[3])))
        except Exception:
            scale = 1.0
    else:
        scale = 1.0

    pos = (
        int(left + width * crop[0]),
        int(top + height * crop[1]),
        int(width * crop[2] * scale),
        int(height * crop[3] * scale),
    )

    return Screenshot(image=image, pos=pos, scale=scale, background=used_background)
