"""米哈游启动器进程控制。

移植自 March7thAssistant ``module/game/launcher.py::LauncherController``：
启动/终止 ``launcher.exe``、按标题查找窗口、附加 ``--game=`` 参数。

与上游的差异：上游用 ``os.system('cmd /C start "" /D "目录" "exe" 参数')``
来「带工作目录启动」，这里改用 ``subprocess.Popen(cwd=...)``，
效果等价但不会闪出黑色控制台窗口。
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Optional

from . import winenv
from .logger import Logger


class LauncherController:
    """控制米哈游启动器进程。"""

    def __init__(
        self,
        path: str,
        process_name: str = "HYP",
        window_name: str = "米哈游启动器",
        logger: Optional[Logger] = None,
    ) -> None:
        self.game_path = os.path.normpath(path) if path else ""
        self.process_name = process_name
        self.window_name = window_name
        self.logger = logger

    # ---------------------------------------------------------------- 工具
    def _log_info(self, message: str) -> None:
        if self.logger:
            self.logger.info(message)

    def _log_error(self, message: str) -> None:
        if self.logger:
            self.logger.error(message)

    def _log_debug(self, message: str) -> None:
        if self.logger:
            self.logger.debug(message)

    @property
    def exists(self) -> bool:
        return bool(self.game_path) and os.path.exists(self.game_path)

    # ---------------------------------------------------------------- 启动
    def start_game_process(self, args: Optional[str] = None) -> bool:
        """启动启动器。

        参数:
            args: 附加到命令行的参数，例如 ``--game=hkrpg_cn``。
        """
        if not self.exists:
            self._log_error(f"启动器路径不存在：{self.game_path}")
            return False

        game_folder = os.path.dirname(self.game_path) or "."
        arg_list = shlex.split(args) if args and args.strip() else []
        args_display = (" " + " ".join(arg_list)) if arg_list else ""

        flags = 0
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

        try:
            subprocess.Popen(
                [self.game_path, *arg_list],
                cwd=game_folder,
                close_fds=True,
                creationflags=flags,
            )
            self._log_info(f"启动器已启动：{self.game_path}{args_display}")
            return True
        except Exception as exc:
            self._log_error(f"启动启动器时发生错误：{exc}")

        # 兜底：交给系统 shell 打开
        try:
            os.startfile(self.game_path)  # type: ignore[attr-defined]
            self._log_info(f"启动器已启动（shell 回退）：{self.game_path}")
            return True
        except Exception as exc:
            self._log_error(f"启动启动器失败：{exc}")
            return False

    # ---------------------------------------------------------------- 终止
    def stop_game(self) -> bool:
        """终止启动器进程。"""
        try:
            winenv.terminate_process_by_name(
                self.process_name, termination_timeout=10, logger=self.logger
            )
            self._log_info(f"启动器已终止：{self.process_name}")
            return True
        except Exception as exc:
            self._log_error(f"终止启动器时发生错误：{exc}")
            return False

    def is_running(self) -> bool:
        return winenv.is_process_running(self.process_name)

    # ---------------------------------------------------------------- 窗口
    def get_window_handle(self) -> Optional[int]:
        """按窗口标题精确匹配获取句柄。"""
        return winenv.find_window_by_title(self.window_name)

    def wait_for_window(self, timeout: float = 60.0) -> Optional[int]:
        return winenv.wait_for_window(self.window_name, timeout=timeout)

    def switch_to_game(self) -> bool:
        """把启动器窗口切到前台。"""
        hwnd = self.get_window_handle()
        if not hwnd:
            self._log_debug("窗口未找到")
            return False
        if winenv.set_foreground_window(hwnd):
            self._log_info("窗口已切换到前台")
            return True
        self._log_error("激活窗口时发生错误")
        return False
