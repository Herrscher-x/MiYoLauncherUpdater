"""配置读写与启动器路径自动探测。

配置以 JSON 保存在程序目录下（免安装，跟着文件夹走）。
启动器路径探测逻辑移植自 March7thAssistant
``utils/registry/star_rail_setting.py::get_launcher_path``，并补充了
HKLM / WOW64 视图与「从运行中的进程反查」两条回退路径。
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import GAMES
from .ocr_engine import OCR_MODE_AUTO

DEFAULT_LAUNCHER_PATH = r"C:\Program Files\miHoYo Launcher\launcher.exe"
CONFIG_FILENAME = "config.json"

#: 推送目标标识——启动器自身，以及三个游戏
TARGET_LAUNCHER = "launcher"
ALL_TARGETS: tuple[str, ...] = (TARGET_LAUNCHER, *GAMES)

#: 目标的中文名，用于界面与通知文案
TARGET_LABELS: dict[str, str] = {
    TARGET_LAUNCHER: "米哈游启动器",
    **{key: meta["name"] for key, meta in GAMES.items()},
}

# 注册表中记录米哈游启动器安装位置的键（国服 / 国际服）
REGISTRY_CANDIDATES = (
    (r"Software\miHoYo\HYP\1_1", "HKCU"),
    (r"Software\Cognosphere\HYP\1_0", "HKCU"),
    (r"SOFTWARE\miHoYo\HYP\1_1", "HKLM"),
    (r"SOFTWARE\Cognosphere\HYP\1_0", "HKLM"),
)
REGISTRY_VALUE_NAME = "InstallPath"


# --------------------------------------------------------------------- 路径


def app_dir() -> Path:
    """程序根目录：打包后是 exe 所在目录，源码运行时是项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def config_path() -> Path:
    return app_dir() / CONFIG_FILENAME


def log_dir() -> Path:
    return app_dir() / "logs"


def screenshot_dir() -> Path:
    return app_dir() / "screenshots"


# ------------------------------------------------------------- 启动器探测


def detect_launcher_path_from_registry() -> Optional[str]:
    """从注册表读取米哈游启动器路径，并校验 launcher.exe 存在。"""
    try:
        import winreg
    except ImportError:
        return None

    hives = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}
    views = [0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY]

    for sub_key, hive_name in REGISTRY_CANDIDATES:
        hive = hives.get(hive_name)
        if hive is None:
            continue
        for view in views:
            try:
                with winreg.OpenKey(hive, sub_key, 0, winreg.KEY_READ | view) as handle:
                    install_path, _ = winreg.QueryValueEx(handle, REGISTRY_VALUE_NAME)
            except OSError:
                continue
            except Exception:
                continue

            if not install_path or not isinstance(install_path, str):
                continue
            candidate = os.path.join(install_path, "launcher.exe")
            if os.path.exists(candidate):
                return os.path.normpath(candidate)

    return None


def detect_launcher_path_from_process(process_name: str = "HYP") -> Optional[str]:
    """从正在运行的启动器进程反查 exe 路径。"""
    try:
        import psutil
    except Exception:
        return None

    for proc in psutil.process_iter(attrs=["name"]):
        try:
            name = proc.info.get("name") or ""
            if process_name.lower() not in name.lower():
                continue
            exe = proc.exe()
            if exe and os.path.exists(exe):
                return os.path.normpath(exe)
        except Exception:
            continue
    return None


def detect_launcher_path(process_name: str = "HYP") -> Optional[str]:
    """综合探测启动器路径：注册表 → 运行中的进程。"""
    return detect_launcher_path_from_registry() or detect_launcher_path_from_process(process_name)


# ------------------------------------------------------------------- 配置


@dataclass
class WeChatTarget:
    """单个推送目标的机器人配置。

    每个目标（启动器 / 原神 / 星穹铁道 / 绝区零）可以指向不同的企业微信
    群机器人，从而把消息推到不同的群。
    """

    enabled: bool = False
    key: str = ""
    webhook_url: str = ""

    @property
    def configured(self) -> bool:
        return bool((self.key or "").strip() or (self.webhook_url or "").strip())


@dataclass
class WeChatConfig:
    """企业微信推送配置。

    ``key`` / ``webhook_url`` 是**全局默认**机器人：当某个目标没有单独
    启用时会回退到它，因此单个机器人也能照常工作（向后兼容）。
    """

    enabled: bool = False
    key: str = ""
    webhook_url: str = ""

    # 检测到可更新 / 可预下载、开始下载时推送（只有真有更新时才会触发）
    notify_on_start: bool = True
    # 操作成功完成时推送
    notify_on_finish: bool = True
    # 出错时推送
    notify_on_error: bool = True
    # 是否附带启动器截图
    attach_screenshot: bool = True

    #: 各目标独立的机器人配置
    targets: dict[str, WeChatTarget] = field(
        default_factory=lambda: {name: WeChatTarget() for name in ALL_TARGETS}
    )

    # ------------------------------------------------------------------ 解析
    def resolve(self, target: str) -> WeChatTarget:
        """返回某个目标**实际生效**的机器人配置。

        优先级：目标单独配置 > 全局默认 > 未配置（返回全空对象）。
        """
        item = self.targets.get(target)
        if item is not None and item.enabled and item.configured:
            return item

        if (self.key or "").strip() or (self.webhook_url or "").strip():
            return WeChatTarget(enabled=True, key=self.key, webhook_url=self.webhook_url)

        return WeChatTarget()

    def target_configured(self, target: str) -> bool:
        return self.resolve(target).configured

    def any_configured(self) -> bool:
        return any(self.target_configured(name) for name in ALL_TARGETS)


@dataclass
class AppConfig:
    """程序配置。"""

    launcher_path: str = DEFAULT_LAUNCHER_PATH
    launcher_title_name: str = "米哈游启动器"
    launcher_process_name: str = "HYP"

    # 更新游戏最长等待时间（小时），对应三月七助手的 update_game_timeout
    update_game_timeout: float = 12.0
    # 启动器自身更新最长等待时间（分钟）
    launcher_update_timeout: float = 60.0
    # 轮询间隔（秒）
    poll_interval: float = 60.0

    # 启动米哈游启动器后，等界面完全加载再开始 OCR 的缓冲时间（秒）
    launcher_ready_delay: float = 1.0
    # 启动器原本已在运行时，切换游戏页所需的额外缓冲时间（秒）
    launcher_switch_delay: float = 3.0

    ocr_mode: str = OCR_MODE_AUTO
    ocr_log_level: str = "error"
    background_screenshot: bool = True
    log_level: str = "INFO"
    auto_detect_launcher_path: bool = True

    # 各游戏是否参与「批量执行」
    games: dict[str, bool] = field(
        default_factory=lambda: {key: True for key in GAMES}
    )
    # 按钮文字覆盖（OCR 匹配目标），留空即用内置默认值
    buttons: dict[str, str] = field(default_factory=dict)

    wechat: WeChatConfig = field(default_factory=WeChatConfig)

    # ------------------------------------------------------------ 序列化
    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        """从 JSON 加载配置；文件不存在或损坏时返回默认配置。"""
        path = Path(path) if path else config_path()
        config = cls()
        if not path.exists():
            return config

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return config

        if not isinstance(raw, dict):
            return config

        wechat_raw = raw.pop("wechat", None)
        for key, value in raw.items():
            if key == "games" and isinstance(value, dict):
                merged = dict(config.games)
                merged.update({k: bool(v) for k, v in value.items() if k in GAMES})
                config.games = merged
            elif key == "buttons" and isinstance(value, dict):
                config.buttons = {str(k): str(v) for k, v in value.items()}
            elif hasattr(config, key):
                try:
                    setattr(config, key, value)
                except Exception:
                    pass

        if isinstance(wechat_raw, dict):
            wechat = WeChatConfig()
            targets_raw = wechat_raw.get("targets")
            for key, value in wechat_raw.items():
                if key == "targets":
                    continue
                if hasattr(wechat, key):
                    setattr(wechat, key, value)

            if isinstance(targets_raw, dict):
                for name, item in targets_raw.items():
                    if name not in ALL_TARGETS or not isinstance(item, dict):
                        continue
                    target = WeChatTarget()
                    for key, value in item.items():
                        if hasattr(target, key):
                            setattr(target, key, value)
                    wechat.targets[name] = target

            config.wechat = wechat

        return config

    def save(self, path: Optional[Path] = None) -> bool:
        """把配置写入 JSON 文件。"""
        path = Path(path) if path else config_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = asdict(self)
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return True
        except Exception:
            return False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    # ------------------------------------------------------------ 启动器路径
    def resolve_launcher_path(self) -> tuple[str, bool]:
        """返回 ``(启动器路径, 是否为自动探测到的)``。

        配置里的路径有效则直接用；否则在允许的情况下自动探测并回写配置。
        """
        if self.launcher_path and os.path.exists(self.launcher_path):
            return self.launcher_path, False

        if not self.auto_detect_launcher_path:
            return self.launcher_path, False

        detected = detect_launcher_path(self.launcher_process_name)
        if detected:
            self.launcher_path = detected
            self.save()
            return detected, True

        return self.launcher_path, False

    def enabled_games(self) -> list[str]:
        """按 ``GAMES`` 的定义顺序返回已启用的游戏。"""
        return [key for key in GAMES if self.games.get(key)]
