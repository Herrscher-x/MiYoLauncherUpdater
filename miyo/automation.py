"""启动器窗口的 OCR 自动化：找文字、点文字。

移植自 March7thAssistant ``module/automation/launcher_automation.py``，
只保留启动器更新流程真正用到的部分（原文的 492 行里大部分是给游戏本体用的
图像模板匹配、min_distance_text、image_count 等，这里不需要）。

**匹配语义与三月七助手完全一致**：``include=False``（默认）时
OCR 出来的整行文字必须与目标**完全相等**，不是子串包含；
只有显式传 ``include=True`` 才做包含匹配。
"""

from __future__ import annotations

import time
from typing import Optional, Sequence, Union

from . import winenv
from .capture import Screenshot, take_screenshot as _take_screenshot
from .logger import Logger
from .ocr_engine import OcrEngine

Target = Union[str, Sequence[str]]


class LauncherAutomation:
    """针对米哈游启动器窗口的 OCR 操作封装。

    参数:
        window_title: 启动器窗口标题（须完全匹配），默认 ``米哈游启动器``。
        ocr_engine:   共享的 :class:`OcrEngine` 实例。
        background_screenshot: 是否优先用 PrintWindow 截取被遮挡的窗口。
    """

    def __init__(
        self,
        window_title: str,
        ocr_engine: OcrEngine,
        logger: Logger,
        background_screenshot: bool = True,
    ) -> None:
        self.window_title = window_title
        self.ocr = ocr_engine
        self.logger = logger
        self.background_screenshot = background_screenshot

        self.hwnd: Optional[int] = None
        self.screenshot: Optional[Screenshot] = None
        self.ocr_result: list = []
        self.matched_text: Optional[str] = None

    # ------------------------------------------------------------ 窗口管理
    def attach(self, hwnd: Optional[int] = None, activate: bool = True) -> bool:
        """绑定启动器窗口，并（可选）切到前台。"""
        if hwnd is None:
            hwnd = winenv.find_window_by_title(self.window_title)
        if not winenv.is_window_valid(hwnd):
            self.logger.error(f"未找到启动器窗口：{self.window_title}")
            return False

        self.hwnd = hwnd
        if activate and not winenv.set_foreground_window(hwnd):
            self.logger.warning("启动器窗口切到前台失败，OCR 截图可能受影响")
        return True

    def wait_window(self, timeout: float = 60.0, activate: bool = True) -> bool:
        """等待启动器窗口出现。"""
        hwnd = winenv.wait_for_window(self.window_title, timeout=timeout)
        if not hwnd:
            self.logger.error(f"等待启动器窗口超时（{timeout:.0f}s）：{self.window_title}")
            return False
        return self.attach(hwnd, activate=activate)

    # ---------------------------------------------------------------- 截图
    def take_screenshot(
        self,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        max_wait: float = 60.0,
    ) -> bool:
        """截取启动器窗口，失败时在 ``max_wait`` 秒内重试。

        对应原实现的 ``LauncherAutomation.take_screenshot``（原文同样是
        循环重试 60 秒后抛异常，这里改为返回 False，由调用方决定）。
        """
        deadline = time.monotonic() + max_wait
        while True:
            if not winenv.is_window_valid(self.hwnd):
                self.hwnd = winenv.find_window_by_title(self.window_title)

            shot = _take_screenshot(
                self.hwnd,
                crop=crop,
                background=self.background_screenshot,
                logger=self.logger,
            )
            if shot is not None:
                self.screenshot = shot
                return True

            if time.monotonic() >= deadline:
                self.logger.error("截图超时：未找到启动器窗口或窗口无法捕获")
                return False
            time.sleep(1)

    def capture_png(self) -> Optional[bytes]:
        """返回最近一次截图的 PNG 字节流（用于推送通知）。"""
        if self.screenshot is None:
            if not self.take_screenshot():
                return None
        return self.screenshot.to_png_bytes() if self.screenshot else None

    def capture_fresh_png(self) -> Optional[bytes]:
        """重新截图并返回 PNG 字节流。"""
        if not self.take_screenshot():
            return None
        return self.screenshot.to_png_bytes() if self.screenshot else None

    # ---------------------------------------------------------------- OCR
    def perform_ocr(self) -> None:
        """对当前截图做 OCR，结果存入 ``self.ocr_result``。"""
        if self.screenshot is None:
            self.ocr_result = []
            return
        self.ocr_result = self.ocr.recognize_multi_lines(self.screenshot.image) or []

    # ------------------------------------------------------------ 文本匹配
    @staticmethod
    def is_text_match(text: str, targets: Sequence[str], include: bool) -> tuple[bool, Optional[str]]:
        """判断 OCR 文本是否命中目标（移植自同名方法）。

        ``include=True`` 做子串匹配，否则要求完全相等。
        """
        if include:
            for target in targets:
                if target in text:
                    return True, target
            return False, None
        return (text in targets, text if text in targets else None)

    def calculate_text_position(self, box, relative: bool = False) -> tuple[tuple[int, int], tuple[int, int]]:
        """把 OCR 的四个角点换算成 (左上, 右下) 屏幕坐标。"""
        shot = self.screenshot
        assert shot is not None

        top_left_relative = (
            int(box[0][0] / shot.scale),
            int(box[0][1] / shot.scale),
        )
        bottom_right_relative = (
            int(box[2][0] / shot.scale),
            int(box[2][1] / shot.scale),
        )
        if relative:
            return top_left_relative, bottom_right_relative
        return (
            (top_left_relative[0] + shot.pos[0], top_left_relative[1] + shot.pos[1]),
            (bottom_right_relative[0] + shot.pos[0], bottom_right_relative[1] + shot.pos[1]),
        )

    def search_text_in_ocr_results(
        self,
        targets: Sequence[str],
        include: bool = False,
        relative: bool = False,
    ):
        """在 OCR 结果里查找目标文字，返回位置坐标或 ``(None, None)``。"""
        for box, (text, confidence) in self.ocr_result:
            match, matched_text = self.is_text_match(text, targets, include)
            if match:
                self.matched_text = matched_text
                self.logger.debug(f"目标文字：{matched_text} 相似度：{confidence:.2f}")
                return self.calculate_text_position(box, relative)
        self.logger.debug(f"目标文字：{', '.join(targets)} 未找到匹配文字")
        return None, None

    def find_text_element(
        self,
        target: Target,
        include: bool = False,
        need_ocr: bool = True,
        relative: bool = False,
    ):
        """查找文字元素，返回 ``((left, top), (right, bottom))`` 或 ``(None, None)``。"""
        targets = [target] if isinstance(target, str) else list(target)
        if need_ocr:
            self.perform_ocr()
        return self.search_text_in_ocr_results(targets, include, relative)

    # ------------------------------------------------------------ 查找/点击
    def find_element(
        self,
        target: Target,
        find_type: str = "text",
        max_retries: int = 1,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        take_screenshot: bool = True,
        relative: bool = False,
        include: bool = False,
        need_ocr: bool = True,
    ):
        """查找元素（当前仅支持 ``find_type='text'``）。

        参数语义与三月七助手一致：``take_screenshot=True`` 时先截图再 OCR，
        ``max_retries`` 默认 1（单次尝试，不重复）。
        """
        if find_type != "text":
            raise ValueError(f"暂不支持的查找类型：{find_type}")

        take_screenshot = take_screenshot and need_ocr
        retries = 1 if not take_screenshot else max(1, max_retries)

        for attempt in range(retries):
            if take_screenshot and not self.take_screenshot(crop):
                continue
            top_left, bottom_right = self.find_text_element(
                target, include=include, need_ocr=need_ocr, relative=relative
            )
            if top_left and bottom_right:
                return top_left, bottom_right
            if attempt < retries - 1:
                time.sleep(1.0)

        return None

    @staticmethod
    def calculate_click_position(coordinates, offset: tuple[int, int] = (0, 0)) -> tuple[int, int]:
        """取元素中心点作为点击位置。"""
        (left, top), (right, bottom) = coordinates
        return (left + right) // 2 + offset[0], (top + bottom) // 2 + offset[1]

    def click_element_with_pos(
        self,
        coordinates,
        offset: tuple[int, int] = (0, 0),
    ) -> bool:
        """点击给定坐标（先确保窗口在前台）。"""
        x, y = self.calculate_click_position(coordinates, offset)
        if not winenv.is_window_valid(self.hwnd):
            self.hwnd = winenv.find_window_by_title(self.window_title)
        winenv.set_foreground_window(self.hwnd)
        time.sleep(0.2)
        return winenv.click(x, y, logger=self.logger)

    def click_element(
        self,
        target: Target,
        find_type: str = "text",
        max_retries: int = 1,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        take_screenshot: bool = True,
        relative: bool = False,
        include: bool = False,
        need_ocr: bool = True,
        offset: tuple[int, int] = (0, 0),
    ) -> bool:
        """查找并点击文字元素，找不到返回 False。"""
        coordinates = self.find_element(
            target,
            find_type=find_type,
            max_retries=max_retries,
            crop=crop,
            take_screenshot=take_screenshot,
            relative=relative,
            include=include,
            need_ocr=need_ocr,
        )
        if not coordinates:
            return False
        return self.click_element_with_pos(coordinates, offset)

    # -------------------------------------------------------------- 便捷读取
    def contains_text(self, target: Target, include: bool = False) -> bool:
        """当前截图里是否存在目标文字（不点击）。"""
        if not self.take_screenshot():
            return False
        top_left, bottom_right = self.find_text_element(target, include=include)
        return bool(top_left and bottom_right)

    def get_all_texts(self) -> list[str]:
        """返回当前截图里识别到的所有文字，便于排查匹配失败原因。"""
        if not self.take_screenshot():
            return []
        self.perform_ocr()
        return [text for _, (text, _) in self.ocr_result]

    # -------------------------------------------------- 单次截图多目标轮询
    def find_text_in_last_result(self, target: Target, include: bool = False):
        """在**已有**的 OCR 结果中查找文字位置，不重新截图。

        用于「一次截图判定多个按钮」的场景，避免重复截图 + 重复 OCR
        （三月七助手在等待循环里是每个按钮各截一次图，这里做了合并）。
        """
        targets = [target] if isinstance(target, str) else list(target)
        return self.search_text_in_ocr_results(targets, include, False)

    def poll_texts(
        self,
        targets: Target,
        include: bool = False,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    ) -> dict[str, tuple]:
        """截一次图、跑一次 OCR，返回命中的 ``{目标文字: 坐标}``。

        未命中任何目标时返回空字典（截图失败亦返回空字典）。
        """
        target_list = [targets] if isinstance(targets, str) else list(targets)
        if not self.take_screenshot(crop):
            return {}

        self.perform_ocr()
        hits: dict[str, tuple] = {}
        for target in target_list:
            top_left, bottom_right = self.find_text_in_last_result(target, include)
            if top_left and bottom_right:
                hits[target] = (top_left, bottom_right)
        return hits
