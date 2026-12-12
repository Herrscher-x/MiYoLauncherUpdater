"""日志器：同时输出到控制台、日志文件与 GUI 回调。

思路移植自 March7thAssistant 的 utils/logger，但去掉颜色与富文本依赖，
保证打包后零额外依赖。
"""

from __future__ import annotations

import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

_LEVEL_ORDER = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40}
_LEVEL_LABEL = {"DEBUG": "调试", "INFO": "信息", "WARNING": "警告", "ERROR": "错误"}

Listener = Callable[[str, str], None]


class Logger:
    """线程安全的简易日志器。

    参数:
        log_dir: 日志目录；为 None 时只输出到控制台与回调。
        level:   DEBUG / INFO / WARNING / ERROR。
        echo:    是否输出到控制台（GUI 模式下可关闭）。
    """

    def __init__(
        self,
        log_dir: Optional[Path] = None,
        level: str = "INFO",
        echo: bool = True,
    ) -> None:
        self.level = _LEVEL_ORDER.get(str(level).upper(), 20)
        self.echo = echo
        self._lock = threading.RLock()
        self._listeners: list[Listener] = []
        self._fp = None
        self.log_path: Optional[Path] = None

        if log_dir is not None:
            try:
                log_dir = Path(log_dir)
                log_dir.mkdir(parents=True, exist_ok=True)
                self.log_path = log_dir / f"updater_{datetime.now():%Y%m%d_%H%M%S}.log"
                self._fp = open(self.log_path, "a", encoding="utf-8", buffering=1)
            except Exception:
                self._fp = None
                self.log_path = None

    # ------------------------------------------------------------------ 监听
    def add_listener(self, callback: Listener) -> None:
        """注册一个 (level, message) 回调，供 GUI 实时展示。"""
        with self._lock:
            self._listeners.append(callback)

    def remove_listener(self, callback: Listener) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def set_echo(self, echo: bool) -> None:
        self.echo = echo

    # ------------------------------------------------------------------ 核心
    def _log(self, level: str, message: str) -> None:
        if _LEVEL_ORDER[level] < self.level:
            return

        stamp = datetime.now().strftime("%H:%M:%S")
        plain = f"[{stamp}] [{_LEVEL_LABEL[level]}] {message}"

        with self._lock:
            if self.echo:
                stream = sys.stderr if level in ("WARNING", "ERROR") else sys.stdout
                try:
                    print(plain, flush=True, file=stream)
                except Exception:
                    pass
            if self._fp is not None:
                try:
                    self._fp.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [{level}] {message}\n")
                except Exception:
                    pass
            listeners = list(self._listeners)

        for callback in listeners:
            try:
                callback(level, message)
            except Exception:
                pass

    # ------------------------------------------------------------- 便捷方法
    def debug(self, message: str) -> None:
        self._log("DEBUG", message)

    def info(self, message: str) -> None:
        self._log("INFO", message)

    def warning(self, message: str) -> None:
        self._log("WARNING", message)

    # 兼容 March7thAssistant 的命名习惯
    warn = warning

    def error(self, message: str) -> None:
        self._log("ERROR", message)

    def hr(self, title: str = "", level: int = 0) -> None:
        """输出一条分隔线，用于标记阶段开始/结束。"""
        if title:
            self.info(f"{'=' * 12} {title} {'=' * 12}")
        else:
            self.info("=" * 40)

    def close(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.close()
                except Exception:
                    pass
                self._fp = None


class NullLogger(Logger):
    """不输出任何内容的日志器，便于单元测试。"""

    def __init__(self) -> None:
        super().__init__(log_dir=None, level="ERROR", echo=False)
