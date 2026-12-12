"""「全部更新」编排与「无更新不推送」策略测试。

用桩替换掉所有会碰真实启动器的环节（开窗、截图、OCR、点击），
只验证两件事：

1. ``update_all`` 是否严格按「启动器 → 各游戏预下载 → 各游戏更新游戏」顺序执行
2. 推送策略是否正确 —— 尤其是**无更新时必须一条都不发**，
   以及每个目标的机器人是否各发各的

运行::

    .venv\\Scripts\\python.exe tests\\test_update_all.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miyo.config import (  # noqa: E402
    ALL_TARGETS,
    TARGET_LAUNCHER,
    AppConfig,
    WeChatConfig,
    WeChatTarget,
)
from miyo.logger import Logger  # noqa: E402
from miyo.updater import (  # noqa: E402
    Action,
    LauncherUpdateOutcome,
    LauncherUpdater,
    UpdateOutcome,
)

PASS = "[通过]"
FAIL = "[失败]"
_failures: list[str] = []


def check(ok: bool, message: str) -> bool:
    print(f"{PASS if ok else FAIL} {message}")
    if not ok:
        _failures.append(message)
    return ok


# --------------------------------------------------------------------- 桩


class FakeLauncher:
    def __init__(self) -> None:
        self.stopped = 0

    def stop_game(self) -> bool:
        self.stopped += 1
        return True

    def is_running(self) -> bool:
        return True

    def wait_for_window(self, timeout: float = 60):
        return 12345

    def switch_to_game(self) -> bool:
        return True


class FakeAutomation:
    def capture_png(self):
        return b"\x89PNG\r\n\x1a\nFAKE"

    def attach(self, hwnd=None, activate: bool = True) -> bool:
        return True


class FakeBot:
    """记录型机器人，替代真实的企业微信 Webhook。"""

    def __init__(self, target: str, sink: list) -> None:
        self.target = target
        self.sink = sink

    @property
    def configured(self) -> bool:
        return True

    def send(self, title: str, content: str = "", image=None) -> bool:
        self.sink.append(
            {"target": self.target, "title": title, "content": content, "image": bool(image)}
        )
        return True


class RecordingUpdater(LauncherUpdater):
    """把真实启动器交互全部替换为可控桩。"""

    def __init__(self, config: AppConfig, logger: Logger, script: dict) -> None:
        super().__init__(config=config, logger=logger)
        self.script = script
        self.sequence: list = []
        self.sent: list[dict] = []
        self.prefer_update_calls: list[bool] = []
        self.opens: list = []
        self.stops = 0
        self._launcher = FakeLauncher()
        self._auto = FakeAutomation()

    # 机器人：返回记录桩
    def bot_for(self, target: str):
        return FakeBot(target, self.sent)

    # 启动器交互：全部桩化
    def _open_launcher(self, game=None, activate: bool = True):
        self.opens.append(game)
        return self._launcher, self._auto

    def _stop_launcher(self) -> None:
        self.stops += 1

    def _wait_ui_ready(self, auto, timeout: float = 90.0):
        return {}

    def _handle_launcher_self_update(self, launcher, auto, prefer_update: bool = False):
        self.prefer_update_calls.append(prefer_update)
        return self.script.get("launcher", LauncherUpdateOutcome.ALREADY_LATEST)

    def _click_update_game_and_wait(self, launcher, auto, game):
        return self.script.get("game", {}).get(game, UpdateOutcome.NO_UPDATE)

    def _click_pre_download(self, auto, game):
        return self.script.get("pre", {}).get(game, UpdateOutcome.NO_UPDATE)

    # 记录编排顺序
    def update_launcher_only(self):
        self.sequence.append("launcher")
        return super().update_launcher_only()

    def _run_game_session(self, game: str):
        self.sequence.append(("session", game))
        return super()._run_game_session(game)

    def pre_download(self, game: str = "hkrpg_cn"):
        self.sequence.append(("pre_download", game))
        return super().pre_download(game)

    def update_game(self, game: str = "hkrpg_cn"):
        self.sequence.append(("update_game", game))
        return super().update_game(game)

    def diagnose(self, game=None, close_launcher: bool = False):
        self.sequence.append("diagnose")
        return super().diagnose(game, close_launcher)


def make_config() -> AppConfig:
    config = AppConfig()
    config.games = {key: True for key in ALL_TARGETS if key != TARGET_LAUNCHER}
    config.wechat = WeChatConfig(
        enabled=True,
        notify_on_start=True,
        notify_on_finish=True,
        notify_on_error=True,
        attach_screenshot=True,
    )
    for name in ALL_TARGETS:
        config.wechat.targets[name] = WeChatTarget(enabled=True, key=f"key-{name}")
    return config


def quiet_logger() -> Logger:
    return Logger(log_dir=None, level="ERROR", echo=False)


# ------------------------------------------------------------------- 用例


def test_update_all_order() -> None:
    print("\n" + "=" * 64)
    print("用例 1：全部更新的执行顺序与启动次数")
    print("=" * 64)

    config = make_config()
    games = ["nap_cn", "hk4e_cn", "hkrpg_cn"]
    script = {
        "launcher": LauncherUpdateOutcome.UPDATED,
        "pre": {g: UpdateOutcome.NO_UPDATE for g in games},
        "game": {g: UpdateOutcome.COMPLETED for g in games},
    }
    updater = RecordingUpdater(config, quiet_logger(), script)
    results = updater.update_all(games)

    expected = ["launcher"] + [("session", g) for g in games]
    print(f"      实际顺序：{updater.sequence}")
    print(f"      启动器启动序列：{updater.opens}")
    check(updater.sequence == expected, "顺序为 启动器 → 每个游戏一次会话")

    # 关键指标：一共只启动 4 次（1 次启动器 + 3 次游戏会话）
    check(len(updater.opens) == 4, f"共启动米哈游启动器 4 次，实际 {len(updater.opens)}")
    check(updater.opens == [None, "nap_cn", "hk4e_cn", "hkrpg_cn"],
          "依次为：无游戏参数（启动器自身）→ 绝区零 → 原神 → 星穹铁道")

    check(len(results) == 7, f"产生 7 条结果（1 + 3×2），实际 {len(results)}")
    check(
        sum(1 for r in results if r.success) == 4,
        "4 项成功（1 次启动器更新 + 3 次游戏更新）",
    )
    check(
        sum(1 for r in results if r.no_update) == 3,
        "3 项预下载判定为无需更新",
    )
    check(updater.stops == 1, f"无预下载进行时收尾关闭启动器 1 次，实际 {updater.stops}")


def test_default_game_order() -> None:
    print("\n" + "=" * 64)
    print("用例 1b：不指定游戏时的默认顺序（绝区零 → 原神 → 星穹铁道）")
    print("=" * 64)

    from miyo import GAMES

    order = list(GAMES)
    print(f"      GAMES 顺序：{order}")
    check(
        order == ["nap_cn", "hk4e_cn", "hkrpg_cn"],
        "默认顺序为 绝区零 → 原神 → 星穹铁道",
    )


def test_launcher_stays_open_when_predownloading() -> None:
    print("\n" + "=" * 64)
    print("用例 1c：有预下载在进行时不关闭启动器")
    print("=" * 64)

    config = make_config()
    games = ["nap_cn"]
    script = {
        "launcher": LauncherUpdateOutcome.ALREADY_LATEST,
        "pre": {"nap_cn": UpdateOutcome.COMPLETED},
        "game": {"nap_cn": UpdateOutcome.NO_UPDATE},
    }
    updater = RecordingUpdater(config, quiet_logger(), script)
    updater.update_all(games)
    check(updater.stops == 0, "预下载已开始时保持启动器运行（未关闭）")

    # 没有任何预下载时才关闭
    updater2 = RecordingUpdater(
        config,
        quiet_logger(),
        {
            "launcher": LauncherUpdateOutcome.ALREADY_LATEST,
            "pre": {"nap_cn": UpdateOutcome.NO_UPDATE},
            "game": {"nap_cn": UpdateOutcome.NO_UPDATE},
        },
    )
    updater2.update_all(games)
    check(updater2.stops == 1, "无预下载时收尾关闭启动器")


def test_no_update_is_silent() -> None:
    print("\n" + "=" * 64)
    print("用例 2：无更新时一条推送都不发")
    print("=" * 64)

    config = make_config()
    games = ["nap_cn", "hkrpg_cn", "hk4e_cn"]
    script = {
        "launcher": LauncherUpdateOutcome.ALREADY_LATEST,
        "pre": {g: UpdateOutcome.NO_UPDATE for g in games},
        "game": {g: UpdateOutcome.NO_UPDATE for g in games},
    }
    updater = RecordingUpdater(config, quiet_logger(), script)
    results = updater.update_all(games)

    print(f"      推送条数：{len(updater.sent)}")
    check(len(updater.sent) == 0, "无任何推送")
    check(all(r.no_update for r in results), "全部结果都被标记为 no_update")
    check(all(r.silent for r in results), "全部结果都被标记为静默")
    check(all(r.status_text == "无需更新" for r in results), "状态文案为「无需更新」")


def test_partial_update_only_notifies_affected_target() -> None:
    print("\n" + "=" * 64)
    print("用例 3：只有真有更新的目标才推送，且各发各的机器人")
    print("=" * 64)

    config = make_config()
    games = ["nap_cn", "hk4e_cn", "hkrpg_cn"]
    script = {
        "launcher": LauncherUpdateOutcome.ALREADY_LATEST,
        "pre": {g: UpdateOutcome.NO_UPDATE for g in games},
        "game": {
            "nap_cn": UpdateOutcome.NO_UPDATE,
            "hk4e_cn": UpdateOutcome.NO_UPDATE,
            "hkrpg_cn": UpdateOutcome.COMPLETED,
        },
    }
    updater = RecordingUpdater(config, quiet_logger(), script)
    updater.update_all(games)

    print("      推送明细：")
    for item in updater.sent:
        print(f"        → {item['target']:<10} {item['title']}")

    targets = {item["target"] for item in updater.sent}
    check(targets == {"hkrpg_cn"}, f"只推送给星穹铁道群，实际 {targets}")
    check(
        not any(item["target"] == TARGET_LAUNCHER for item in updater.sent),
        "启动器已是最新，未推送启动器消息",
    )
    check(
        not any(item["target"] == "nap_cn" for item in updater.sent),
        "绝区零无更新，未推送",
    )
    check(
        any(item["image"] for item in updater.sent),
        "推送带上了截图",
    )
    check(
        not any("汇总" in item["title"] for item in updater.sent),
        "该目标只有 1 项实际动作，不再重复发汇总",
    )


def test_cancelled_is_silent() -> None:
    print("\n" + "=" * 64)
    print("用例 4：用户取消不推送")
    print("=" * 64)

    config = make_config()
    games = ["nap_cn"]
    script = {
        "launcher": LauncherUpdateOutcome.ALREADY_LATEST,
        "pre": {"nap_cn": UpdateOutcome.CANCELLED},
        "game": {"nap_cn": UpdateOutcome.CANCELLED},
    }
    updater = RecordingUpdater(config, quiet_logger(), script)
    results = updater.update_all(games)

    nap_results = [r for r in results if r.game == "nap_cn"]
    check(len(updater.sent) == 0, "取消时不推送任何消息")
    check(len(nap_results) == 2, f"绝区零产生 2 条结果，实际 {len(nap_results)}")
    check(all(r.cancelled for r in nap_results), "绝区零的结果被标记为已取消")
    check(all(r.silent for r in nap_results), "已取消的结果被标记为静默")
    check(updater.sequence[1] == ("session", "nap_cn"), "取消发生在绝区零会话内")
    check(updater.opens == [None, "nap_cn"], f"只启动了 2 次，实际 {updater.opens}")


def test_target_bot_resolution() -> None:
    print("\n" + "=" * 64)
    print("用例 5：机器人解析优先级（目标单独配置 > 全局默认 > 未配置）")
    print("=" * 64)

    # 5a. 目标单独配置生效
    config = WeChatConfig(enabled=True, key="global-key")
    config.targets["nap_cn"] = WeChatTarget(enabled=True, key="nap-key")
    resolved = config.resolve("nap_cn")
    check(resolved.key == "nap-key", "绝区零使用自己的 key")

    # 5b. 未单独配置的目标回退到全局
    config.targets["hk4e_cn"] = WeChatTarget(enabled=False, key="ignored")
    resolved = config.resolve("hk4e_cn")
    check(resolved.key == "global-key", "原神回退到全局默认 key")

    # 5c. 只填了 key 但 enabled=false 也算未配置
    config2 = WeChatConfig(enabled=True, key="global-key")
    config2.targets["hkrpg_cn"] = WeChatTarget(enabled=False, key="star-key")
    check(config2.resolve("hkrpg_cn").key == "global-key", "enabled=false 的目标不生效")

    # 5d. 完全没有配置
    config3 = WeChatConfig(enabled=True)
    check(not config3.resolve("launcher").configured, "未配置任何 key 时 resolved 不可用")
    check(not config3.any_configured(), "any_configured() 为 False")

    # 5e. 四个目标各自独立
    config4 = WeChatConfig(enabled=True)
    for name in ALL_TARGETS:
        config4.targets[name] = WeChatTarget(enabled=True, key=f"k-{name}")
    keys = {name: config4.resolve(name).key for name in ALL_TARGETS}
    check(
        keys == {name: f"k-{name}" for name in ALL_TARGETS},
        f"四个目标互不干扰：{keys}",
    )


def test_config_persistence() -> None:
    print("\n" + "=" * 64)
    print("用例 6：多机器人配置的存取往返")
    print("=" * 64)

    import tempfile

    config = make_config()
    config.wechat.targets["launcher"] = WeChatTarget(
        enabled=True, webhook_url="https://example.com/hook/launcher"
    )
    config.wechat.targets["nap_cn"] = WeChatTarget(enabled=True, key="nap-key-123")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        check(config.save(path), "写入配置成功")

        loaded = AppConfig.load(path)
        check(
            loaded.wechat.targets["launcher"].webhook_url
            == "https://example.com/hook/launcher",
            "启动器的 webhook_url 往返一致",
        )
        check(
            loaded.wechat.targets["nap_cn"].key == "nap-key-123",
            "绝区零的 key 往返一致",
        )
        check(
            loaded.wechat.targets["hkrpg_cn"].key == "key-hkrpg_cn",
            "星穹铁道的 key 往返一致",
        )
        check(
            set(loaded.wechat.targets) == set(ALL_TARGETS),
            f"四个目标全部保留：{sorted(loaded.wechat.targets)}",
        )


def test_legacy_single_bot_still_works() -> None:
    print("\n" + "=" * 64)
    print("用例 7：只配一个全局机器人时四个目标都能用（向后兼容）")
    print("=" * 64)

    config = WeChatConfig(enabled=True, key="only-one-key")
    configured = {name: config.resolve(name).configured for name in ALL_TARGETS}
    check(all(configured.values()), f"四个目标都解析到同一个机器人：{configured}")

    updater = RecordingUpdater(make_config(), quiet_logger(), {})
    updater.config.wechat = WeChatConfig(enabled=True, key="only-one-key")
    bots = {name: updater.bot_for(name) for name in ALL_TARGETS}
    check(all(bot is not None for bot in bots.values()), "bot_for 对四个目标都返回机器人")


def test_launcher_update_preference() -> None:
    print("\n" + "=" * 64)
    print("用例 8：更新启动器时的按钮偏好（立即更新 vs 稍后）")
    print("=" * 64)

    # 8a. 「只更新启动器」——用户明确要求更新，应优先「立即更新」
    config = make_config()
    updater = RecordingUpdater(
        config,
        quiet_logger(),
        {"launcher": LauncherUpdateOutcome.UPDATED},
    )
    result = updater.update_launcher_only()
    check(updater.prefer_update_calls == [True], "只更新启动器时 prefer_update=True")
    check(result.success, "结果为成功")
    check("已更新完成" in result.message, f"文案正确：{result.message}")

    # 8b. 「全部更新」的阶段 1 同样应优先「立即更新」
    updater2 = RecordingUpdater(
        config,
        quiet_logger(),
        {
            "launcher": LauncherUpdateOutcome.UPDATED,
            "pre": {"nap_cn": UpdateOutcome.NO_UPDATE},
            "game": {"nap_cn": UpdateOutcome.NO_UPDATE},
        },
    )
    updater2.update_all(["nap_cn"])
    check(
        updater2.prefer_update_calls == [True, False],
        f"全部更新：阶段 1 优先「立即更新」，游戏会话恢复优先「稍后」，"
        f"实际 {updater2.prefer_update_calls}",
    )

    # 8c. 游戏流程沿用上游行为：优先「稍后」
    updater3 = RecordingUpdater(
        config,
        quiet_logger(),
        {"game": {"nap_cn": UpdateOutcome.NO_UPDATE}},
    )
    updater3.update_game("nap_cn")
    check(updater3.prefer_update_calls == [False], "更新游戏时 prefer_update=False")

    # 8d. 已是最新版本 → 静默
    updater4 = RecordingUpdater(
        config,
        quiet_logger(),
        {"launcher": LauncherUpdateOutcome.ALREADY_LATEST},
    )
    result4 = updater4.update_launcher_only()
    check(result4.no_update, "启动器已是最新时标记为 no_update")
    check(len(updater4.sent) == 0, "启动器已是最新时不推送")


class FakeLauncherClass:
    """替换 miyo.updater.LauncherController，避免真的去启动启动器。"""

    instances: list = []

    def __init__(self, path, process_name, window_name, logger=None) -> None:
        self.path = path
        self.process_name = process_name
        self.window_name = window_name
        self.args = None
        self.running = False
        FakeLauncherClass.instances.append(self)

    def is_running(self) -> bool:
        return self.running

    def start_game_process(self, args=None) -> bool:
        self.args = args
        return True

    def wait_for_window(self, timeout: float = 60):
        return 4242

    def switch_to_game(self) -> bool:
        return True

    def stop_game(self) -> bool:
        return True


class FakeAutomationClass:
    def __init__(self, window_title, ocr, logger, background_screenshot=True) -> None:
        self.window_title = window_title

    def attach(self, hwnd=None, activate: bool = True) -> bool:
        return True


def test_ready_delay_applied() -> None:
    print("\n" + "=" * 64)
    print("用例 9：启动启动器后的界面加载缓冲时间")
    print("=" * 64)

    import miyo.updater as U
    from miyo.updater import LauncherUpdater

    orig_launcher = U.LauncherController
    orig_automation = U.LauncherAutomation
    FakeLauncherClass.instances = []
    U.LauncherController = FakeLauncherClass
    U.LauncherAutomation = FakeAutomationClass

    try:
        config = make_config()
        config.launcher_path = str(Path(__file__))  # 只要是个存在的路径即可
        config.launcher_ready_delay = 1.0
        config.launcher_switch_delay = 3.0

        check(
            AppConfig().launcher_ready_delay == 1.0,
            "默认 launcher_ready_delay = 1.0 秒",
        )
        check(
            AppConfig().launcher_switch_delay == 3.0,
            "默认 launcher_switch_delay = 3.0 秒",
        )

        # 冷启动：只等界面加载缓冲
        updater = LauncherUpdater(config, quiet_logger())
        slept: list[float] = []
        updater._sleep = lambda seconds: (slept.append(seconds), True)[1]
        updater._open_launcher("nap_cn")
        print(f"      冷启动等待：{slept}")
        check(slept == [1.0], f"冷启动只等 1.0 秒缓冲，实际 {slept}")

        # 复用已开着的启动器：加载缓冲 + 切页缓冲
        FakeLauncherClass.instances = []
        updater2 = LauncherUpdater(config, quiet_logger())
        slept2: list[float] = []
        updater2._sleep = lambda seconds: (slept2.append(seconds), True)[1]
        original_is_running = FakeLauncherClass.is_running
        FakeLauncherClass.is_running = lambda self: True
        try:
            updater2._open_launcher("hk4e_cn")
        finally:
            FakeLauncherClass.is_running = original_is_running
        print(f"      复用实例等待：{slept2}")
        check(slept2 == [4.0], f"复用时等 1.0 + 3.0 = 4.0 秒，实际 {slept2}")

        # 缓冲时间可配置为 0
        config.launcher_ready_delay = 0.0
        config.launcher_switch_delay = 0.0
        updater3 = LauncherUpdater(config, quiet_logger())
        slept3: list[float] = []
        updater3._sleep = lambda seconds: (slept3.append(seconds), True)[1]
        updater3._open_launcher("nap_cn")
        check(slept3 == [], f"缓冲设为 0 时不等待，实际 {slept3}")
    finally:
        U.LauncherController = orig_launcher
        U.LauncherAutomation = orig_automation


def main() -> int:
    print("「全部更新」编排与推送策略测试")

    test_update_all_order()
    test_default_game_order()
    test_launcher_stays_open_when_predownloading()
    test_no_update_is_silent()
    test_partial_update_only_notifies_affected_target()
    test_cancelled_is_silent()
    test_target_bot_resolution()
    test_config_persistence()
    test_legacy_single_bot_still_works()
    test_launcher_update_preference()
    test_ready_delay_applied()

    print("\n" + "=" * 64)
    print("测试结果")
    print("=" * 64)
    if _failures:
        print(f"{FAIL} 共 {len(_failures)} 项未通过：")
        for item in _failures:
            print(f"  · {item}")
        return 1
    print(f"{PASS} 全部用例通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
