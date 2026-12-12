"""启动器自动更新核心流程。

移植自 March7thAssistant ``tasks/game/__init__.py``：

===============================================  ==========================================
三月七助手                                       本模块
===============================================  ==========================================
``_start_launcher_and_get_automation(game)``     :meth:`LauncherUpdater._open_launcher`
``_handle_launcher_self_update()``               :meth:`LauncherUpdater._handle_launcher_self_update`
``_click_update_game_and_wait()``                :meth:`LauncherUpdater._click_update_game_and_wait`
``_click_pre_download()``                        :meth:`LauncherUpdater._click_pre_download`
``update_via_launcher(game)``                    :meth:`LauncherUpdater.update_game`
``pre_download_via_launcher(game)``              :meth:`LauncherUpdater.pre_download`
===============================================  ==========================================

新增能力：
* :meth:`LauncherUpdater.update_launcher_only` —— 只更新启动器自身
* :meth:`LauncherUpdater.run` —— 多游戏批量执行
* 取消支持（GUI 上的「停止」按钮）与更细粒度的通知
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

from . import GAMES
from .automation import LauncherAutomation
from .config import (
    ALL_TARGETS,
    TARGET_LABELS,
    TARGET_LAUNCHER,
    AppConfig,
    WeChatTarget,
)
from .launcher import LauncherController
from .logger import Logger
from .ocr_engine import OcrEngine
from .wechat import WeChatWorkBot

# 界面按钮文字（可用配置里的 buttons 覆盖）
DEFAULT_BUTTONS = {
    "launcher_later": "稍后",
    "launcher_update_now": "立即更新",
    "update_game": "更新游戏",
    "start_game": "开始游戏",
    "retry": "重试",
    "pre_download": "预下载",
    "confirm_download": "确认下载",
}

# 界面就绪判定：出现其中任意一个即认为启动器已渲染完成
UI_READY_TEXTS = (
    "更新游戏",
    "开始游戏",
    "预下载",
    "立即更新",
    "稍后",
    "确认下载",
    "已完成",
)


class Action(str, Enum):
    """可执行的操作。"""

    UPDATE_ALL = "update_all"
    UPDATE_LAUNCHER = "update_launcher"
    UPDATE_GAME = "update_game"
    PRE_DOWNLOAD = "pre_download"
    DIAGNOSE = "diagnose"

    @property
    def label(self) -> str:
        return {
            Action.UPDATE_ALL: "全部更新",
            Action.UPDATE_LAUNCHER: "更新启动器",
            Action.UPDATE_GAME: "更新游戏",
            Action.PRE_DOWNLOAD: "预下载",
            Action.DIAGNOSE: "识别测试",
        }[self]


class UpdateOutcome(str, Enum):
    """单次「点按钮并等待」的结果。

    把「没有可更新的内容」与「真正的失败」区分开，是无更新时静默推送的前提。
    """

    COMPLETED = "completed"
    """已点击并确认完成。"""

    NO_UPDATE = "no_update"
    """界面上没有对应按钮 —— 说明已是最新版本，属于正常情况。"""

    TIMEOUT = "timeout"
    """点了按钮，但等待超时。"""

    FAILED = "failed"
    """其它失败（例如确认弹窗没出现）。"""

    CANCELLED = "cancelled"
    """被用户取消。"""

    @property
    def ok(self) -> bool:
        return self is UpdateOutcome.COMPLETED

    @property
    def needs_notify(self) -> bool:
        """是否需要推送。无更新与用户主动取消都不推送。"""
        return self not in (UpdateOutcome.NO_UPDATE, UpdateOutcome.CANCELLED)


class LauncherUpdateOutcome(Enum):
    """启动器自身更新的处理结果。"""

    ALREADY_LATEST = "already_latest"
    POSTPONED = "postponed"
    UPDATED = "updated"
    FAILED = "failed"

    @property
    def label(self) -> str:
        return {
            LauncherUpdateOutcome.ALREADY_LATEST: "启动器已是最新版本",
            LauncherUpdateOutcome.POSTPONED: "已选择稍后更新启动器",
            LauncherUpdateOutcome.UPDATED: "启动器已更新完成",
            LauncherUpdateOutcome.FAILED: "启动器更新失败或超时",
        }[self]

    @property
    def detail(self) -> str:
        """给用户看的一句话说明，用于结果文案与推送正文。"""
        return {
            LauncherUpdateOutcome.ALREADY_LATEST: "米哈游启动器已是最新版本",
            LauncherUpdateOutcome.POSTPONED: (
                "启动器有更新，已按「稍后」跳过（下次打开启动器时会自动更新）"
            ),
            LauncherUpdateOutcome.UPDATED: "米哈游启动器已更新完成",
            LauncherUpdateOutcome.FAILED: "启动器更新失败或超时",
        }[self]


@dataclass
class ActionResult:
    """一次操作的执行结果。"""

    action: Action
    game: Optional[str] = None
    success: bool = False
    skipped: bool = False
    message: str = ""
    elapsed: float = 0.0
    outcome: Optional[UpdateOutcome] = None

    @property
    def target(self) -> str:
        """该结果对应的推送目标：启动器 或 游戏 ID。"""
        if self.action is Action.UPDATE_LAUNCHER or self.game is None:
            return TARGET_LAUNCHER
        return self.game

    @property
    def title(self) -> str:
        game_name = GAMES.get(self.game, {}).get("name", "") if self.game else ""
        prefix = f"{game_name} " if game_name else ""
        return f"{prefix}{self.action.label}"

    @property
    def no_update(self) -> bool:
        """是否属于「检查过了，没有可更新的内容」。"""
        return self.outcome is UpdateOutcome.NO_UPDATE

    @property
    def cancelled(self) -> bool:
        return self.skipped or self.outcome is UpdateOutcome.CANCELLED

    @property
    def silent(self) -> bool:
        """是否为静默结果——不推送任何消息。"""
        return self.no_update or self.cancelled

    @property
    def status_text(self) -> str:
        if self.cancelled:
            return "已跳过"
        if self.no_update:
            return "无需更新"
        return "成功" if self.success else "失败"


def wait_until(
    condition: Callable[[], bool],
    timeout: float,
    period: float = 1.0,
    cancel: Optional[Callable[[], bool]] = None,
) -> bool:
    """等待直到条件成立或超时（移植自三月七助手同名函数）。

    比原实现多了 ``cancel`` 回调，并把 sleep 切片以便及时响应取消。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cancel is not None and cancel():
            return False
        if condition():
            return True
        if period <= 0:
            continue
        slept = 0.0
        while slept < period:
            if cancel is not None and cancel():
                return False
            step = min(0.5, period - slept)
            time.sleep(step)
            slept += step
    return False


def _outcome_message(
    outcome: UpdateOutcome,
    action: Action,
    timeout_hours: float = 0.0,
) -> str:
    """把结果枚举翻译成给用户看的文案。"""
    if outcome is UpdateOutcome.COMPLETED:
        return "预下载已开始" if action is Action.PRE_DOWNLOAD else "已更新到最新版本"
    if outcome is UpdateOutcome.NO_UPDATE:
        return (
            "当前没有可预下载的版本"
            if action is Action.PRE_DOWNLOAD
            else "已是最新版本，无需更新"
        )
    if outcome is UpdateOutcome.CANCELLED:
        return "已取消"
    if outcome is UpdateOutcome.TIMEOUT:
        return f"等待更新超时（{timeout_hours:.1f} 小时）"
    return (
        "预下载未能开始（未找到确认按钮）"
        if action is Action.PRE_DOWNLOAD
        else "更新失败"
    )


def _apply_outcome(
    result: ActionResult,
    outcome: UpdateOutcome,
    timeout_hours: float = 0.0,
) -> ActionResult:
    """把一次点击的结果写回 :class:`ActionResult`。"""
    result.outcome = outcome
    result.success = outcome is UpdateOutcome.COMPLETED
    result.message = _outcome_message(outcome, result.action, timeout_hours)
    return result


class LauncherUpdater:
    """米哈游启动器更新器。

    参数:
        config:           :class:`~miyo.config.AppConfig`
        logger:           :class:`~miyo.logger.Logger`
        ocr:              共享的 OCR 引擎（不传则内部创建）
        notifier:         企业微信机器人（不传则按配置创建）
        cancel_event:     ``threading.Event``，置位后各等待循环会尽快退出
        screenshot_callback: ``callable(png_bytes)``，每次通知截图时回调（GUI 预览用）
    """

    def __init__(
        self,
        config: AppConfig,
        logger: Logger,
        ocr: Optional[OcrEngine] = None,
        notifier: Optional[WeChatWorkBot] = None,
        cancel_event=None,
        screenshot_callback: Optional[Callable[[bytes], None]] = None,
    ) -> None:
        self.config = config
        self.logger = logger
        self.ocr = ocr or OcrEngine(
            mode=config.ocr_mode, log_level=config.ocr_log_level, logger=logger
        )

        # 推送：notifier 参数会覆盖全部目标；否则按目标分别解析各自的机器人
        self._notifier_override = notifier
        self._bot_cache: dict[str, Optional[WeChatWorkBot]] = {}

        self.cancel_event = cancel_event
        self.screenshot_callback = screenshot_callback
        self._buttons = {**DEFAULT_BUTTONS, **(config.buttons or {})}

    # ---------------------------------------------------------------- 机器人
    def bot_for(self, target: str) -> Optional[WeChatWorkBot]:
        """返回某个推送目标对应的企业微信机器人（结果带缓存）。

        目标可以是 ``launcher`` 或游戏 ID；未单独配置时回退到全局默认机器人。
        """
        if self._notifier_override is not None:
            return self._notifier_override if self._notifier_override.configured else None

        if target in self._bot_cache:
            return self._bot_cache[target]

        bot: Optional[WeChatWorkBot] = None
        if self.config.wechat.enabled:
            resolved: WeChatTarget = self.config.wechat.resolve(target)
            if resolved.configured:
                bot = WeChatWorkBot(
                    key=resolved.key,
                    webhook_url=resolved.webhook_url,
                    logger=self.logger,
                )
                self.logger.debug(
                    f"推送目标 {TARGET_LABELS.get(target, target)} 使用独立机器人"
                    if self.config.wechat.targets.get(target, WeChatTarget()).configured
                    else f"推送目标 {TARGET_LABELS.get(target, target)} 使用全局默认机器人"
                )

        self._bot_cache[target] = bot
        return bot

    # ---------------------------------------------------------------- 基础
    def btn(self, key: str) -> str:
        """取按钮文字（允许配置覆盖）。"""
        return self._buttons.get(key, DEFAULT_BUTTONS.get(key, key))

    def is_cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def _cancel(self) -> Callable[[], bool]:
        return self.is_cancelled

    def _sleep(self, seconds: float) -> bool:
        """可被打断的等待，返回 False 表示被取消。"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.is_cancelled():
                return False
            time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
        return not self.is_cancelled()

    def _wait(self, condition: Callable[[], bool], timeout: float, period: float = 1.0) -> bool:
        return wait_until(condition, timeout, period, cancel=self._cancel())

    # ---------------------------------------------------------------- 通知
    def _notify(
        self,
        title: str,
        content: str = "",
        target: str = TARGET_LAUNCHER,
        auto: Optional[LauncherAutomation] = None,
        with_screenshot: bool = False,
        kind: str = "info",
        image: Optional[bytes] = None,
    ) -> bool:
        """按配置把通知推送到**指定目标**对应的机器人（可选带截图）。

        参数:
            target: ``launcher`` 或游戏 ID，决定用哪个群机器人。
            kind:   ``start``（检测到可更新/开始下载）、``finish``（完成）、
                    ``error``（出错）、``info``（始终推送）。
            image:  预先抓好的 PNG 字节流，优先于 ``auto`` 的当前截图。

        返回是否真的发出去了。
        """
        bot = self.bot_for(target)
        if bot is None:
            return False

        wechat = self.config.wechat
        allowed = {
            "start": wechat.notify_on_start,
            "finish": wechat.notify_on_finish,
            "error": wechat.notify_on_error,
            "info": True,
        }.get(kind, True)
        if not allowed:
            return False

        if image is None and with_screenshot and wechat.attach_screenshot and auto is not None:
            image = auto.capture_png()

        if image and self.screenshot_callback:
            try:
                self.screenshot_callback(image)
            except Exception:
                pass

        label = TARGET_LABELS.get(target, target)
        self.logger.debug(f"向「{label}」推送：{title}")
        return bot.send(title, content, image)

    def _finish_result(
        self,
        result: ActionResult,
        label: str,
        error_notified: bool = False,
        finish_shot: Optional[bytes] = None,
    ) -> None:
        """统一的结果收尾：写日志 + 按「无更新不打扰」策略推送。"""
        if result.success:
            self.logger.info(f"{label} 完成：{result.message}（用时 {result.elapsed:.1f}s）")
            self._notify(
                f"{label} 完成",
                f"{result.message}（用时 {result.elapsed:.0f} 秒）",
                target=result.target,
                kind="finish",
                with_screenshot=True,
                image=finish_shot,
            )
        elif result.no_update:
            # 无更新：只记日志，不推送
            self.logger.info(f"{label} 无需更新：{result.message}")
        elif result.cancelled:
            self.logger.warning(f"{label} 已取消")
        elif not error_notified:
            self.logger.warning(f"{label} 结束：{result.message}（用时 {result.elapsed:.1f}s）")
            self._notify(
                f"{label} 未成功",
                f"{result.message}（用时 {result.elapsed:.0f} 秒）",
                target=result.target,
                kind="finish",
            )

    # ------------------------------------------------------------ 启动启动器
    def _open_launcher(
        self,
        game: Optional[str] = None,
        activate: bool = True,
    ) -> tuple[Optional[LauncherController], Optional[LauncherAutomation]]:
        """启动启动器并返回 ``(launcher, automation)``。

        对应 ``_start_launcher_and_get_automation``。差异：原实现是
        「启动 → 固定 sleep 10 秒 → 尝试切前台 → 再 sleep 5 秒」，
        这里改为「轮询等窗口出现 → 切前台」，并在返回前额外确认界面已就绪。
        """
        path, auto_detected = self.config.resolve_launcher_path()

        if not path or not os.path.exists(path):
            self.logger.error(
                f"未找到米哈游启动器路径：{path or '(空)'}；请在设置里手动指定 launcher.exe"
            )
            if auto_detected:
                self.logger.info(f"（本次自动探测结果：{path}）")
            return None, None

        if auto_detected:
            self.logger.info(f"已自动探测到启动器路径：{path}")

        launcher = LauncherController(
            path=path,
            process_name=self.config.launcher_process_name,
            window_name=self.config.launcher_title_name,
            logger=self.logger,
        )

        game_name = GAMES.get(game, {}).get("name", "") if game else ""
        self.logger.info(
            f"正在启动米哈游启动器{('（' + game_name + '）') if game_name else ''}…"
        )

        # 启动器是单实例程序：已在运行时，带 --game= 再次调用会切换到对应游戏页
        was_running = launcher.is_running()

        args = f"--game={game}" if game else None
        if not launcher.start_game_process(args):
            return None, None

        hwnd = launcher.wait_for_window(timeout=90)
        if not hwnd:
            self.logger.error("等待启动器窗口出现超时（90 秒）")
            return launcher, None

        if activate:
            if not launcher.switch_to_game():
                self.logger.warning("启动器切到前台失败，OCR 可能受遮挡影响")

        # 缓冲时间：等界面完全加载后再做 OCR，避免识别到过渡态画面
        ready_delay = max(0.0, float(self.config.launcher_ready_delay))
        # 复用已有实例时界面还要切换游戏页，需要额外缓冲，
        # 否则 _wait_ui_ready 可能读到上一个游戏的按钮而误判为已就绪
        switch_delay = (
            max(0.0, float(self.config.launcher_switch_delay)) if was_running else 0.0
        )

        total_delay = ready_delay + switch_delay
        if total_delay > 0:
            if switch_delay > 0:
                self.logger.debug(
                    f"启动器原本已在运行，等待界面加载 {ready_delay:.1f} 秒"
                    f" + 游戏页切换 {switch_delay:.1f} 秒…"
                )
            else:
                self.logger.debug(f"等待界面加载缓冲 {ready_delay:.1f} 秒…")
            self._sleep(total_delay)

        automation = LauncherAutomation(
            self.config.launcher_title_name,
            self.ocr,
            self.logger,
            background_screenshot=self.config.background_screenshot,
        )
        automation.attach(hwnd, activate=activate)
        return launcher, automation

    def _wait_ui_ready(
        self,
        auto: LauncherAutomation,
        timeout: float = 90.0,
    ) -> dict:
        """轮询等待启动器界面渲染完成，返回命中的按钮文字与坐标。"""
        self.logger.info("等待启动器界面就绪…")
        deadline = time.monotonic() + timeout
        last_log = 0.0

        while time.monotonic() < deadline:
            if self.is_cancelled():
                return {}

            hits = auto.poll_texts(UI_READY_TEXTS)
            if hits:
                self.logger.info(f"启动器界面已就绪（识别到：{', '.join(hits)}）")
                return hits

            elapsed = time.monotonic() - (deadline - timeout)
            if elapsed - last_log >= 15:
                last_log = elapsed
                self.logger.debug(f"界面尚未就绪，已等待 {elapsed:.0f}s…")

            if not self._sleep(2.0):
                return {}

        self.logger.warning(f"等待界面就绪超时（{timeout:.0f}s），继续尝试后续步骤")
        return {}

    # -------------------------------------------------- 启动器自身更新处理
    def _handle_launcher_self_update(
        self,
        launcher: LauncherController,
        auto: LauncherAutomation,
        prefer_update: bool = False,
    ) -> LauncherUpdateOutcome:
        """处理启动器自身更新提示。

        对应上游 ``_handle_launcher_self_update``。上游无条件优先点「稍后」，
        因为它的场景是「启动游戏」，更新启动器会阻塞后续流程。

        本工具则按场景区分：

        * ``prefer_update=False``（更新/预下载游戏时）—— 沿用上游行为，
          优先「稍后」，避免启动器自更新拖住游戏更新。
        * ``prefer_update=True``（只更新启动器 / 全部更新时）—— 用户本就
          要求更新启动器，优先点「立即更新」。
        """
        later = self.btn("launcher_later")
        update_now = self.btn("launcher_update_now")

        # 一次截图同时判定两个按钮，避免重复 OCR
        hits = auto.poll_texts((later, update_now))
        has_later = later in hits
        has_update_now = update_now in hits

        if not has_later and not has_update_now:
            self.logger.info("未检测到启动器自身更新提示，启动器应为最新版本")
            return LauncherUpdateOutcome.ALREADY_LATEST

        # 游戏流程里优先「稍后」；用户明确要求更新时则跳过这一步
        if has_later and not (prefer_update and has_update_now):
            if auto.click_element_with_pos(hits[later]):
                self.logger.info(f"已点击「{later}」，跳过启动器自身更新")
            else:
                self.logger.warning(f"点击「{later}」失败")
            self._sleep(3)
            return LauncherUpdateOutcome.POSTPONED

        if not has_update_now:
            self.logger.warning(f"只找到「{later}」且无法点击，启动器自身更新被跳过")
            return LauncherUpdateOutcome.POSTPONED

        auto.click_element_with_pos(hits[update_now])
        self.logger.info(f"已点击「{update_now}」，等待启动器更新完成…")
        self._notify(
            "检测到米哈游启动器可更新，已开始下载",
            target=TARGET_LAUNCHER,
            auto=auto,
            with_screenshot=True,
            kind="start",
        )
        self._sleep(10)

        timeout = max(1.0, self.config.launcher_update_timeout) * 60
        done_texts = (self.btn("update_game"), self.btn("start_game"))

        # 启动器自我更新后会重启，句柄会变；poll_texts 内部会自动重新查找窗口
        if not self._wait(lambda: bool(auto.poll_texts(done_texts)), timeout, period=15):
            if self.is_cancelled():
                self.logger.warning("已取消等待启动器更新")
            else:
                self.logger.error(
                    f"等待启动器自身更新超时（{self.config.launcher_update_timeout:.0f} 分钟）"
                )
                launcher.stop_game()
            return LauncherUpdateOutcome.FAILED

        self.logger.info("启动器自身更新完成")
        return LauncherUpdateOutcome.UPDATED

    # ----------------------------------------------------- 点击「更新游戏」
    def _click_update_game_and_wait(
        self,
        launcher: LauncherController,
        auto: LauncherAutomation,
        game: Optional[str],
    ) -> UpdateOutcome:
        """点击「更新游戏」并等待完成（对应 ``_click_update_game_and_wait``）。"""
        update_text = self.btn("update_game")
        start_text = self.btn("start_game")
        retry_text = self.btn("retry")

        game_name = GAMES.get(game, {}).get("name", "游戏") if game else "游戏"
        target = game or TARGET_LAUNCHER

        if not auto.click_element(update_text, "text"):
            self.logger.info(f"未找到「{update_text}」按钮，{game_name}可能已是最新版本")
            return UpdateOutcome.NO_UPDATE

        self.logger.info(f"已点击「{update_text}」，开始下载 {game_name} 更新…")
        self._notify(
            f"检测到{game_name}可更新，已开始下载",
            target=target,
            auto=auto,
            with_screenshot=True,
            kind="start",
        )

        def check_update_complete() -> bool:
            # 一次截图同时判定「重试」与「开始游戏」
            hits = auto.poll_texts((retry_text, start_text))
            if retry_text in hits:
                self.logger.info(f"检测到「{retry_text}」按钮，尝试点击重试…")
                if auto.click_element_with_pos(hits[retry_text]):
                    self._sleep(5)
                return False
            return start_text in hits

        timeout = max(0.1, self.config.update_game_timeout) * 3600
        period = max(5.0, self.config.poll_interval)

        if not self._wait(check_update_complete, timeout, period=period):
            if self.is_cancelled():
                self.logger.warning("已取消等待游戏更新")
                return UpdateOutcome.CANCELLED
            self.logger.error(
                f"等待 {game_name} 更新超时（{self.config.update_game_timeout:.1f} 小时）"
            )
            launcher.stop_game()
            return UpdateOutcome.TIMEOUT

        self.logger.info(f"{game_name} 更新完成")
        return UpdateOutcome.COMPLETED

    # ---------------------------------------------------------- 点击「预下载」
    def _click_pre_download(
        self,
        auto: LauncherAutomation,
        game: Optional[str],
    ) -> UpdateOutcome:
        """点击「预下载」并确认（对应 ``_click_pre_download``）。"""
        pre_text = self.btn("pre_download")
        confirm_text = self.btn("confirm_download")

        game_name = GAMES.get(game, {}).get("name", "游戏") if game else "游戏"
        target = game or TARGET_LAUNCHER

        if not auto.click_element(pre_text, "text"):
            self.logger.info(f"未找到「{pre_text}」按钮，{game_name}当前没有可预下载的版本")
            return UpdateOutcome.NO_UPDATE

        self._sleep(5)

        if not auto.click_element(confirm_text, "text"):
            self.logger.warning(f"未找到「{confirm_text}」按钮，预下载可能未真正开始")
            return UpdateOutcome.FAILED

        self.logger.info(f"{game_name} 预下载已开始（不等待下载完成，启动器保持运行）")
        self._notify(
            f"检测到{game_name}可预下载，已开始下载",
            target=target,
            auto=auto,
            with_screenshot=True,
            kind="start",
        )
        return UpdateOutcome.COMPLETED

    # ------------------------------------------------------------ 对外流程
    def update_game(self, game: str = "hkrpg_cn") -> ActionResult:
        """更新指定游戏到最新客户端（对应 ``update_via_launcher``）。"""
        return self._run_single(Action.UPDATE_GAME, game)

    def pre_download(self, game: str = "hkrpg_cn") -> ActionResult:
        """预下载指定游戏最新客户端（对应 ``pre_download_via_launcher``）。"""
        return self._run_single(Action.PRE_DOWNLOAD, game)

    def update_launcher_only(self) -> ActionResult:
        """只更新启动器自身，不依赖任何游戏参数。"""
        return self._run_single(Action.UPDATE_LAUNCHER, None)

    # ---------------------------------------------------------------- 诊断
    def diagnose(self, game: Optional[str] = None, close_launcher: bool = False) -> ActionResult:
        """识别测试：截图 + OCR 并列出结果，**不点击任何按钮**。

        用于在真机排查「按钮识别不到」的问题：会打印 OCR 识别到的全部文字、
        内置按钮文字的命中情况，并把截图存到 ``screenshots/`` 目录。

        若启动器窗口已存在则直接复用，不会重复拉起新实例。
        """
        from .winenv import find_window_by_title

        started = time.monotonic()
        result = ActionResult(action=Action.DIAGNOSE, game=game)
        self.logger.hr("识别测试开始（不会点击任何按钮）")

        path, _ = self.config.resolve_launcher_path()
        self.logger.info(f"启动器路径：{path or '(未配置)'}")
        if not path or not os.path.exists(path):
            result.message = "未找到米哈游启动器路径"
            self.logger.error(result.message)
            result.elapsed = time.monotonic() - started
            return result

        launcher = LauncherController(
            path=path,
            process_name=self.config.launcher_process_name,
            window_name=self.config.launcher_title_name,
            logger=self.logger,
        )

        hwnd = find_window_by_title(self.config.launcher_title_name)
        started_here = False
        if hwnd:
            self.logger.info("检测到启动器窗口已存在，直接复用")
        else:
            self.logger.info("启动器未运行，正在启动…")
            args = f"--game={game}" if game else None
            if not launcher.start_game_process(args):
                result.message = "启动启动器失败"
                result.elapsed = time.monotonic() - started
                return result
            started_here = True
            hwnd = launcher.wait_for_window(timeout=90)
            if not hwnd:
                result.message = "等待启动器窗口超时"
                self.logger.error(result.message)
                result.elapsed = time.monotonic() - started
                return result

        launcher.switch_to_game()

        automation = LauncherAutomation(
            self.config.launcher_title_name,
            self.ocr,
            self.logger,
            background_screenshot=self.config.background_screenshot,
        )
        automation.attach(hwnd)

        self._wait_ui_ready(automation, timeout=60)

        if not automation.take_screenshot():
            result.message = "截图失败"
            self.logger.error(result.message)
            result.elapsed = time.monotonic() - started
            return result

        automation.perform_ocr()
        texts = [text for _, (text, _) in automation.ocr_result]
        screenshot_mode = "PrintWindow 后台截图" if automation.screenshot.background else "前台抓屏"

        self.logger.info(f"截图模式：{screenshot_mode}")
        self.logger.info(
            f"截图尺寸：{automation.screenshot.image.width}x{automation.screenshot.image.height}"
            f"（缩放系数 {automation.screenshot.scale}）"
        )
        self.logger.info(f"OCR 共识别到 {len(texts)} 行文字：")
        for text in texts:
            self.logger.info(f"    · {text}")

        self.logger.info("内置按钮文字命中情况：")
        hits = 0
        for key, text in self._buttons.items():
            matched = text in texts
            hits += 1 if matched else 0
            self.logger.info(f"    {'✔' if matched else '✘'} {key:<18} = {text}")

        if self.screenshot_callback:
            png = automation.capture_png()
            if png:
                self.screenshot_callback(png)

        saved = self._save_screenshot(automation)
        if saved:
            self.logger.info(f"截图已保存：{saved}")

        result.success = True
        result.message = f"识别到 {len(texts)} 行文字，命中 {hits} 个按钮文字"
        self.logger.info(result.message)

        self._notify(
            "启动器识别测试结果",
            result.message + "\n识别内容：" + " / ".join(texts[:20]),
            target=TARGET_LAUNCHER,
            auto=automation,
            with_screenshot=True,
            kind="info",
        )

        # 诊断模式下默认保留启动器窗口，方便用户自己核对
        if started_here and close_launcher:
            launcher.stop_game()

        result.elapsed = time.monotonic() - started
        self.logger.hr()
        return result

    def _save_screenshot(self, automation: LauncherAutomation) -> Optional[str]:
        """把当前截图保存到 screenshots 目录，返回路径。"""
        from .config import screenshot_dir

        try:
            directory = screenshot_dir()
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / f"launcher_{time.strftime('%Y%m%d_%H%M%S')}.png"
            if automation.screenshot and automation.screenshot.save(target):
                return str(target)
        except Exception as exc:
            self.logger.debug(f"截图保存失败：{exc}")
        return None

    # ------------------------------------------------------------ 内部实现
    def _run_single(self, action: Action, game: Optional[str]) -> ActionResult:
        """执行一次「启动器 + 单个游戏」的完整流程。

        通知策略（对应「无更新时不推送」）：
        * **不再**在开头发「开始执行」——那会在没更新时也打扰用户
        * 「检测到可更新/可预下载，已开始下载」由具体点击动作在**确实找到按钮**后发出
        * 结束时仅在 ``result.success`` 为真时推送完成通知
        * 无更新（``UpdateOutcome.NO_UPDATE``）与用户取消一律静默
        """
        started = time.monotonic()
        result = ActionResult(action=action, game=game)

        game_name = GAMES.get(game, {}).get("name", "") if game else ""
        label = f"{game_name} {action.label}".strip() if game_name else action.label
        target = game or TARGET_LAUNCHER

        self.logger.hr(f"{label} 开始")

        if game is not None and game not in GAMES:
            result.message = f"未知游戏参数：{game}"
            self.logger.error(result.message)
            result.outcome = UpdateOutcome.FAILED
            result.elapsed = time.monotonic() - started
            return result

        if self.is_cancelled():
            result.skipped = True
            result.outcome = UpdateOutcome.CANCELLED
            result.message = "已取消"
            result.elapsed = time.monotonic() - started
            return result

        launcher: Optional[LauncherController] = None
        auto: Optional[LauncherAutomation] = None
        keep_launcher_open = False
        # 已单独发过「失败/出错」通知时，结束时不再重复发，避免刷屏
        error_notified = False

        try:
            launcher, auto = self._open_launcher(game)

            if launcher is None:
                result.outcome = UpdateOutcome.FAILED
                result.message = "未找到或无法启动米哈游启动器"
                error_notified = True
                self._notify(f"{label} 失败", result.message, target=target, kind="error")
                return result

            if auto is None:
                # 对应上游：无法切到启动器窗口则直接关闭并返回
                result.outcome = UpdateOutcome.FAILED
                result.message = "无法切换到启动器窗口"
                self.logger.error(result.message)
                launcher.stop_game()
                error_notified = True
                self._notify(f"{label} 失败", result.message, target=target, kind="error")
                return result

            # 1) 先等界面就绪（新增步骤，比固定 sleep 更稳）
            self._wait_ui_ready(auto)

            # 2) 处理启动器自身更新
            #    「只更新启动器」是用户明确要求更新，优先点「立即更新」；
            #    其余场景沿用上游行为，优先「稍后」以免拖住游戏更新。
            launcher_outcome = self._handle_launcher_self_update(
                launcher, auto, prefer_update=(action is Action.UPDATE_LAUNCHER)
            )
            self.logger.info(f"启动器自身更新：{launcher_outcome.label}")

            if launcher_outcome is LauncherUpdateOutcome.FAILED:
                result.outcome = UpdateOutcome.FAILED
                result.message = launcher_outcome.label
                error_notified = True
                self._notify(
                    f"{label} 失败",
                    result.message,
                    target=target,
                    auto=auto,
                    with_screenshot=True,
                    kind="error",
                )
                return result

            # 仅更新启动器时到此为止
            if action is Action.UPDATE_LAUNCHER:
                if launcher_outcome is LauncherUpdateOutcome.ALREADY_LATEST:
                    result.outcome = UpdateOutcome.NO_UPDATE
                else:
                    result.outcome = UpdateOutcome.COMPLETED
                    result.success = True
                result.message = launcher_outcome.detail
                return result

            if self.is_cancelled():
                result.skipped = True
                result.outcome = UpdateOutcome.CANCELLED
                result.message = "已取消"
                return result

            # 3) 执行游戏侧操作
            if action is Action.UPDATE_GAME:
                _apply_outcome(
                    result,
                    self._click_update_game_and_wait(launcher, auto, game),
                    timeout_hours=self.config.update_game_timeout,
                )
            elif action is Action.PRE_DOWNLOAD:
                _apply_outcome(result, self._click_pre_download(auto, game))
                if result.success:
                    # 上游行为：预下载开始后不关闭启动器，让下载继续
                    keep_launcher_open = True

            return result

        except Exception as exc:
            result.outcome = UpdateOutcome.FAILED
            result.message = f"执行出错：{exc}"
            self.logger.error(result.message)
            error_notified = True
            self._notify(f"{label} 出错", result.message, target=target, kind="error")
            return result
        finally:
            # 成功时在关闭启动器**之前**抓一张完成态截图，作为推送凭证
            finish_shot: Optional[bytes] = None
            if result.success and auto is not None:
                try:
                    finish_shot = auto.capture_png()
                except Exception:
                    finish_shot = None

            try:
                if launcher is not None and not keep_launcher_open:
                    launcher.stop_game()
            except Exception:
                pass

            result.elapsed = time.monotonic() - started
            self._finish_result(result, label, error_notified, finish_shot)
            self.logger.hr()

    # ------------------------------------------------------------ 全部更新
    def update_all(self, games: Optional[list[str]] = None) -> list[ActionResult]:
        """全部更新：① 启动器自身 → ② 每个游戏（同一次会话内完成预下载 + 更新游戏）。

        一共只启动 **1 + N 次** 米哈游启动器（N = 选定游戏数），
        而不是每个动作各启动一次：

        * **阶段 1**：启动器自身更新。有更新就先更新完再往下走；没有更新
          直接进入阶段 2。
        * **阶段 2**：逐个游戏。每次都启动启动器（原本开着则切到该游戏页），
          在**同一次会话**里先检测预下载、再检测更新游戏，然后进入下一个游戏。

        游戏会话之间**不关闭**启动器，否则会中断已经开始的预下载。
        全部跑完后，只有在没有任何预下载在进行时才关闭启动器。
        """
        targets = games if games is not None else self.config.enabled_games()
        if not targets:
            self.logger.warning("没有启用任何游戏，请先在设置中勾选")
            return []

        started = time.monotonic()

        self.logger.hr("全部更新开始")
        self.logger.info("执行顺序：")
        self.logger.info("  ① 米哈游启动器自身更新")
        for index, game in enumerate(targets, start=1):
            self.logger.info(
                f"  {index + 1}  {GAMES[game]['name']}：预下载 → 更新游戏（同一次会话）"
            )
        self.logger.info(f"共需启动米哈游启动器 {len(targets) + 1} 次")

        results: list[ActionResult] = []

        # ---------------- 阶段 1：启动器自身更新 ----------------
        self.logger.info("【阶段 1】更新米哈游启动器自身")
        launcher_result = self.update_launcher_only()
        results.append(launcher_result)

        if launcher_result.success:
            self.logger.info("启动器已更新，继续后续游戏流程")
        elif launcher_result.no_update:
            self.logger.info("启动器无需更新，直接进入游戏流程")
        else:
            self.logger.warning(f"启动器更新未成功：{launcher_result.message}")

        if self.is_cancelled():
            self.logger.warning("已取消，跳过后续游戏")
            self._summarize(results)
            return results

        # ---------------- 阶段 2：逐个游戏 ----------------
        for index, game in enumerate(targets, start=1):
            if self.is_cancelled():
                self.logger.warning("已取消，停止后续游戏")
                break
            self.logger.info(
                f"【游戏 {index}/{len(targets)}】{GAMES[game]['full_name']}：预下载 → 更新游戏"
            )
            results.extend(self._run_game_session(game))

        self.logger.info(f"全部更新流程结束，总用时 {time.monotonic() - started:.0f} 秒")

        # 统一收尾：有预下载在进行就保持启动器运行，否则关掉
        if any(r.action is Action.PRE_DOWNLOAD and r.success for r in results):
            self.logger.info("已有预下载在后台进行，保持启动器运行以免中断下载")
        else:
            self._stop_launcher()

        self._summarize(results)
        return results

    def _run_game_session(self, game: str) -> list[ActionResult]:
        """在**同一次启动器会话**里完成单个游戏的「预下载 + 更新游戏」检测。

        返回固定两条结果：``[预下载, 更新游戏]``。

        会话结束时**不关闭**启动器——交给 :meth:`update_all` 统一收尾，
        这样即使已经点开了预下载，切到下一个游戏也不会中断下载。
        """
        game_name = GAMES[game]["name"]
        started = time.monotonic()

        pre_result = ActionResult(action=Action.PRE_DOWNLOAD, game=game)
        upd_result = ActionResult(action=Action.UPDATE_GAME, game=game)
        both = (pre_result, upd_result)

        auto: Optional[LauncherAutomation] = None
        launcher: Optional[LauncherController] = None
        error_notified = False

        try:
            launcher, auto = self._open_launcher(game)

            if launcher is None:
                error_notified = True
                self._notify(
                    f"{game_name} 失败",
                    "未找到或无法启动米哈游启动器",
                    target=game,
                    kind="error",
                )
                for item in both:
                    item.outcome = UpdateOutcome.FAILED
                    item.message = "未找到或无法启动米哈游启动器"
                return list(both)

            if auto is None:
                error_notified = True
                self.logger.error(f"{game_name}：无法切换到启动器窗口")
                self._notify(
                    f"{game_name} 失败",
                    "无法切换到启动器窗口",
                    target=game,
                    kind="error",
                )
                for item in both:
                    item.outcome = UpdateOutcome.FAILED
                    item.message = "无法切换到启动器窗口"
                return list(both)

            # 界面就绪（启动缓冲已在 _open_launcher 内等待）
            self._wait_ui_ready(auto)

            # 期间若冒出启动器自身更新提示，沿用上游策略点「稍后」，不打断游戏流程
            self._handle_launcher_self_update(launcher, auto, prefer_update=False)

            # ---- 1) 预下载检测 ----
            if self.is_cancelled():
                _apply_outcome(pre_result, UpdateOutcome.CANCELLED)
            else:
                self.logger.info(f"[{game_name}] 检测预下载…")
                _apply_outcome(pre_result, self._click_pre_download(auto, game))

            # ---- 2) 更新游戏检测（同一会话内继续） ----
            if self.is_cancelled():
                _apply_outcome(upd_result, UpdateOutcome.CANCELLED)
            else:
                self.logger.info(f"[{game_name}] 检测更新游戏…")
                _apply_outcome(
                    upd_result,
                    self._click_update_game_and_wait(launcher, auto, game),
                    timeout_hours=self.config.update_game_timeout,
                )

            return list(both)

        except Exception as exc:
            error_notified = True
            self.logger.error(f"{game_name} 执行出错：{exc}")
            self._notify(f"{game_name} 出错", str(exc), target=game, kind="error")
            for item in both:
                if item.outcome is None:
                    item.outcome = UpdateOutcome.FAILED
                    item.message = f"执行出错：{exc}"
            return list(both)
        finally:
            elapsed = time.monotonic() - started

            finish_shot: Optional[bytes] = None
            if auto is not None and any(item.success for item in both):
                try:
                    finish_shot = auto.capture_png()
                except Exception:
                    finish_shot = None

            # 注意：这里不关闭启动器，由 update_all 统一收尾
            for item in both:
                item.elapsed = elapsed
                self._finish_result(item, f"{game_name} {item.action.label}", error_notified,
                                    finish_shot)

            self.logger.hr()

    def _stop_launcher(self) -> None:
        """结束米哈游启动器进程。"""
        try:
            path, _ = self.config.resolve_launcher_path()
            LauncherController(
                path=path,
                process_name=self.config.launcher_process_name,
                window_name=self.config.launcher_title_name,
                logger=self.logger,
            ).stop_game()
        except Exception as exc:
            self.logger.debug(f"关闭启动器时出错：{exc}")

    # ---------------------------------------------------------------- 批量
    def run(
        self,
        action: Action,
        games: Optional[list[str]] = None,
    ) -> list[ActionResult]:
        """执行指定操作。

        ``UPDATE_ALL`` / ``UPDATE_LAUNCHER`` 自身即包含完整编排，
        ``DIAGNOSE`` 只做识别，其余操作会对每个游戏各执行一次。
        """
        if action is Action.UPDATE_ALL:
            return self.update_all(games)

        if action is Action.UPDATE_LAUNCHER:
            return [self.update_launcher_only()]

        if action is Action.DIAGNOSE:
            return [self.diagnose(games[0] if games else None)]

        targets = games if games is not None else self.config.enabled_games()
        if not targets:
            self.logger.warning("没有启用任何游戏，请先在设置中勾选")
            return []

        results: list[ActionResult] = []
        for index, game in enumerate(targets, start=1):
            if self.is_cancelled():
                self.logger.warning("已取消，停止后续游戏")
                break
            self.logger.info(f"[{index}/{len(targets)}] 目标游戏：{GAMES[game]['full_name']}")
            if action is Action.UPDATE_GAME:
                results.append(self.update_game(game))
            else:
                results.append(self.pre_download(game))

        self._summarize(results)
        return results

    def _summarize(self, results: list[ActionResult]) -> None:
        """按推送目标分组，把整轮结果写进日志。

        这里**只记日志、不推送**。原因：每个目标在自己的动作发生/完成时
        已经单独收到过通知（且发往各自配置的群），再补一条汇总属于重复打扰，
        正是本工具想避免的。要看整轮结果请看日志界面或 ``logs/`` 目录。
        """
        if len(results) <= 1:
            return

        self.logger.hr("执行汇总")
        for item in results:
            self.logger.info(f"  {item.title}：{item.status_text} —— {item.message}")

        grouped: dict[str, list[ActionResult]] = {}
        for item in results:
            grouped.setdefault(item.target, []).append(item)

        for target, items in grouped.items():
            label = TARGET_LABELS.get(target, target)
            actionable = [item for item in items if not item.silent]

            if not actionable:
                self.logger.info(f"  {label}：本轮无更新，未推送")
                continue

            ok = sum(1 for item in actionable if item.success)
            self.logger.info(
                f"  {label}：{ok}/{len(actionable)} 项动作成功"
                f"（已单独推送 {len(actionable)} 条通知）"
            )
