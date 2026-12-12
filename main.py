"""MiYoLauncherUpdater 入口：图形界面 + 命令行双入口。

用法示例::

    # 打开图形界面
    MiYoLauncherUpdater.exe

    # 只更新米哈游启动器本身
    MiYoLauncherUpdater.exe --action update-launcher

    # 更新全部三个游戏
    MiYoLauncherUpdater.exe --action update-game --game all

    # 只预下载绝区零和星穹铁道
    MiYoLauncherUpdater.exe --action pre-download --game nap_cn,hkrpg_cn

    # 不开界面、带企业微信推送
    MiYoLauncherUpdater.exe --action update-game --game all --wechat-key xxxxxxxx

    # 测试企业微信推送
    MiYoLauncherUpdater.exe --test-wechat --wechat-key xxxxxxxx

    # 探测启动器路径
    MiYoLauncherUpdater.exe --detect-launcher

实现说明：为兼顾「双击即用」和「终端里能看到输出」，程序被编译为
**控制台子系统**程序，启动时按模式自行处理控制台：

* GUI 模式 —— 立刻隐藏自带控制台窗口（避免黑框残留）
* CLI 模式 —— 保留控制台；若被编译成窗口子系统则尝试附着到父控制台

因此 ``main()`` 的第一件事就是处理控制台，之后才进行重量级导入。
"""

from __future__ import annotations

import sys

#: 推送目标 / 游戏 ID 的易记别名
TARGET_ALIASES = {
    "launcher": "launcher",
    "启动器": "launcher",
    "genshin": "hk4e_cn",
    "ys": "hk4e_cn",
    "原神": "hk4e_cn",
    "starrail": "hkrpg_cn",
    "star": "hkrpg_cn",
    "sr": "hkrpg_cn",
    "星穹铁道": "hkrpg_cn",
    "zzz": "nap_cn",
    "绝区零": "nap_cn",
}

#: 出现这些参数即认为用户在命令行里使用，而不是双击打开界面
_CLI_FLAGS = {
    "--action",
    "--game",
    "--config",
    "--launcher-path",
    "--ocr-mode",
    "--update-timeout",
    "--launcher-timeout",
    "--poll-interval",
    "--ready-delay",
    "--switch-delay",
    "--wechat-key",
    "--wechat-url",
    "--no-wechat",
    "--no-gui",
    "--no-background-screenshot",
    "--debug",
    "--list",
    "--detect-launcher",
    "--test-wechat",
    "--version",
    "--help",
    "-h",
    "/?",
}


def _looks_like_cli(argv: list[str]) -> bool:
    """快速判断本次是命令行调用还是双击启动（不引入 argparse，尽量早）。"""
    for item in argv:
        if item.split("=", 1)[0] in _CLI_FLAGS:
            return True
    return False


def _console_is_ours() -> bool:
    """判断当前控制台窗口是否为本进程独占。

    双击启动时 Windows 会为本进程新建一个控制台，此时控制台进程列表里
    只有自己；而从已有的 cmd / PowerShell 终端启动时，父进程也在同一个
    控制台上。只有前者才可以安全隐藏，否则会把用户的终端一起隐藏掉。
    """
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        if not kernel32.GetConsoleWindow():
            return False

        pid = kernel32.GetCurrentProcessId()
        buffer = (ctypes.c_uint32 * 16)()
        count = kernel32.GetConsoleProcessList(buffer, 16)
        if count <= 0:
            return False
        return count == 1 and buffer[0] == pid
    except Exception:
        return False


def _hide_console() -> None:
    """隐藏本进程独占的控制台窗口（GUI 模式，避免留下黑框）。"""
    if not _console_is_ours():
        return
    try:
        import ctypes

        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def _attach_parent_console() -> None:
    """窗口子系统 exe 从终端启动时，附着到父控制台以显示输出。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        import ctypes

        ATTACH_PARENT_PROCESS = -1
        if not ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            return
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1, errors="replace")
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", buffering=1, errors="replace")
    except Exception:
        pass


def _setup_console() -> None:
    """让控制台按 UTF-8 输出中文。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def build_parser():
    """构造命令行解析器（延迟到需要时才导入 argparse）。"""
    import argparse

    from miyo import APP_NAME, GAMES, __version__
    from miyo.ocr_engine import OCR_MODES

    parser = argparse.ArgumentParser(
        prog="MiYoLauncherUpdater",
        description=(
            f"{APP_NAME} v{__version__} —— 通过 OCR 识别并点击米哈游启动器界面，"
            "自动完成启动器更新、游戏更新与预下载，并可推送企业微信通知。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "不带任何参数运行将打开图形界面。\n"
            f"可选游戏：{', '.join(GAMES)}，或使用 all 表示全部。"
        ),
    )

    parser.add_argument(
        "--action",
        choices=["update-all", "update-launcher", "update-game", "pre-download", "diagnose"],
        help=(
            "要执行的操作；update-all = 先更新启动器，再对每个选定游戏"
            "（绝区零→原神→星穹铁道）各用一次会话完成预下载与更新游戏检测；"
            "diagnose = 只截图识别不点击，用于排查"
        ),
    )
    parser.add_argument(
        "--game",
        default="all",
        help="目标游戏，逗号分隔（nap_cn,hkrpg_cn,hk4e_cn），默认 all",
    )
    parser.add_argument("--config", help="配置文件路径（默认程序目录下 config.json）")
    parser.add_argument("--launcher-path", help="米哈游启动器 launcher.exe 路径")
    parser.add_argument(
        "--ocr-mode", choices=list(OCR_MODES), help="OCR 推理模式：auto / dml / cpu"
    )
    parser.add_argument("--update-timeout", type=float, help="更新游戏超时（小时）")
    parser.add_argument("--launcher-timeout", type=float, help="启动器自身更新超时（分钟）")
    parser.add_argument("--poll-interval", type=float, help="轮询间隔（秒）")
    parser.add_argument(
        "--ready-delay",
        type=float,
        help="启动启动器后等界面加载的缓冲时间（秒），默认 1.0",
    )
    parser.add_argument(
        "--switch-delay",
        type=float,
        help="复用已开着的启动器、切换游戏页时的额外缓冲（秒），默认 3.0",
    )
    parser.add_argument("--wechat-key", help="企业微信群机器人 webhook key（全局默认）")
    parser.add_argument("--wechat-url", help="企业微信群机器人完整 webhook 地址（全局默认）")
    parser.add_argument(
        "--wechat-map",
        help=(
            "给不同目标分别指定机器人，逗号分隔。"
            "目标可用 launcher/genshin/starrail/zzz 或游戏 ID，"
            "例如：--wechat-map \"launcher=KEY1,starrail=KEY2,genshin=KEY3,zzz=KEY4\""
        ),
    )
    parser.add_argument("--no-wechat", action="store_true", help="本次运行禁用微信推送")
    parser.add_argument("--no-gui", action="store_true", help="强制不开图形界面")
    parser.add_argument(
        "--no-background-screenshot",
        action="store_true",
        help="禁用 PrintWindow 后台截图，改用前台抓屏",
    )
    parser.add_argument("--debug", action="store_true", help="输出调试日志")
    parser.add_argument("--list", action="store_true", help="列出支持的游戏与操作后退出")
    parser.add_argument("--detect-launcher", action="store_true", help="探测启动器路径后退出")
    parser.add_argument("--test-wechat", action="store_true", help="发送一条测试推送后退出")
    parser.add_argument("--version", action="version", version="%(prog)s")
    return parser


def parse_games(raw: str) -> list[str]:
    """解析 --game 参数。"""
    from miyo import GAMES

    raw = (raw or "all").strip()
    if raw.lower() == "all":
        return list(GAMES)

    games: list[str] = []
    for item in raw.replace("，", ",").split(","):
        item = item.strip()
        if not item:
            continue
        key = TARGET_ALIASES.get(item.lower(), item)
        if key not in GAMES:
            raise SystemExit(f"未知游戏参数：{item}（可选：{', '.join(GAMES)}，或 all）")
        if key not in games:
            games.append(key)
    return games


def apply_wechat_map(raw: str, config) -> None:
    """解析 ``--wechat-map``，为各目标分别配置机器人。

    支持 ``launcher`` / ``genshin`` / ``starrail`` / ``zzz`` 等别名，
    值以 ``http`` 开头视为完整 webhook 地址，否则视为 key。
    """
    from miyo.config import ALL_TARGETS, WeChatTarget

    for chunk in (raw or "").replace("，", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        name, sep, value = chunk.partition("=")
        if not sep:
            raise SystemExit(f"--wechat-map 格式应为 目标=key，收到：{chunk}")
        name = name.strip().lower()
        key = TARGET_ALIASES.get(name, name)
        if key not in ALL_TARGETS:
            raise SystemExit(
                f"未知推送目标：{name}（可选：launcher, {', '.join(ALL_TARGETS[1:])}"
                "，或别名 genshin / starrail / zzz）"
            )

        target = config.wechat.targets.get(key) or WeChatTarget()
        target.enabled = True
        value = value.strip()
        if value.lower().startswith("http"):
            target.webhook_url = value
            target.key = ""
        else:
            target.key = value
            target.webhook_url = ""
        config.wechat.targets[key] = target
        config.wechat.enabled = True


def apply_cli_overrides(config, args) -> None:
    """把命令行参数覆盖到配置对象上。"""
    if args.launcher_path:
        config.launcher_path = args.launcher_path
    if args.ocr_mode:
        config.ocr_mode = args.ocr_mode
    if args.update_timeout is not None:
        config.update_game_timeout = max(0.1, args.update_timeout)
    if args.launcher_timeout is not None:
        config.launcher_update_timeout = max(1.0, args.launcher_timeout)
    if args.poll_interval is not None:
        config.poll_interval = max(5.0, args.poll_interval)
    if args.ready_delay is not None:
        config.launcher_ready_delay = max(0.0, args.ready_delay)
    if args.switch_delay is not None:
        config.launcher_switch_delay = max(0.0, args.switch_delay)
    if args.no_background_screenshot:
        config.background_screenshot = False
    if args.wechat_key:
        config.wechat.enabled = True
        config.wechat.key = args.wechat_key
    if args.wechat_url:
        config.wechat.enabled = True
        config.wechat.webhook_url = args.wechat_url
    if args.wechat_map:
        apply_wechat_map(args.wechat_map, config)
    if args.no_wechat:
        config.wechat.enabled = False


def make_logger(args, echo: bool):
    from miyo import config as config_mod
    from miyo.logger import Logger

    return Logger(
        log_dir=config_mod.log_dir(),
        level="DEBUG" if args.debug else "INFO",
        echo=echo,
    )


def _is_no_update(result) -> bool:
    """「没有可更新的内容」是正常情况，不应算作失败。"""
    return bool(result.no_update)


def run_cli(config, args) -> int:
    """命令行执行模式，返回进程退出码。"""
    import threading

    from miyo import APP_NAME, __version__
    from miyo import config as config_mod
    from miyo.updater import Action, LauncherUpdater

    action = {
        "update-all": Action.UPDATE_ALL,
        "update-launcher": Action.UPDATE_LAUNCHER,
        "update-game": Action.UPDATE_GAME,
        "pre-download": Action.PRE_DOWNLOAD,
        "diagnose": Action.DIAGNOSE,
    }[args.action]
    games = parse_games(args.game)

    logger = make_logger(args, echo=True)
    logger.info(f"{APP_NAME} v{__version__}")
    logger.info(f"配置文件：{config_mod.config_path()}")
    logger.info(f"日志目录：{config_mod.log_dir()}")

    cancel_event = threading.Event()
    try:
        updater = LauncherUpdater(config=config, logger=logger, cancel_event=cancel_event)
    except Exception as exc:
        logger.error(f"初始化失败：{exc}")
        logger.close()
        return 1

    try:
        results = updater.run(action, games)
    except KeyboardInterrupt:
        logger.warning("收到中断信号，正在停止…")
        cancel_event.set()
        return 130
    finally:
        try:
            updater.ocr.release()
        except Exception:
            pass
        logger.close()

    if not results:
        return 1

    failed = [r for r in results if not r.success and not r.no_update and not r.cancelled]
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cli_mode = _looks_like_cli(argv)

    # 控制台处理必须最先做，避免 GUI 模式留下黑框、
    # 或 CLI 模式下看不到任何输出。
    if cli_mode:
        _attach_parent_console()
    else:
        _hide_console()
    _setup_console()

    # DPI 感知要在创建任何窗口 / 截图之前设置
    from miyo.winenv import configure_dpi_awareness

    configure_dpi_awareness()

    parser = build_parser()
    args = parser.parse_args(argv)

    from miyo import APP_NAME, GAMES, __version__
    from miyo import config as config_mod
    from miyo.config import AppConfig

    if args.list:
        print(f"{APP_NAME} v{__version__}\n")
        print("支持的游戏：")
        for key, meta in GAMES.items():
            print(f"  {key:<10} {meta['full_name']}")
        print("\n支持的操作：")
        print("  update-all        全部更新（先更新启动器，再对每个游戏各用一次会话做预下载+更新）")
        print("  update-launcher   更新米哈游启动器本身")
        print("  update-game       更新游戏")
        print("  pre-download      预下载游戏")
        print("  diagnose          只截图 + OCR 并列出识别结果（不点击，用于排查）")
        print("\n推送目标（可在 --wechat-map 中使用）：")
        print("  launcher   米哈游启动器")
        for key, meta in GAMES.items():
            print(f"  {key:<10} {meta['full_name']}")
        print("\n配置项（config.json）与命令行参数见 README.md")
        return 0

    from pathlib import Path

    config_path = Path(args.config) if args.config else config_mod.config_path()
    config = AppConfig.load(config_path)
    apply_cli_overrides(config, args)

    # ---------------------------------------------------------- 探测启动器
    if args.detect_launcher:
        path = config_mod.detect_launcher_path(config.launcher_process_name)
        if path:
            print(f"检测到米哈游启动器：{path}")
            config.launcher_path = path
            config.save(config_path)
            print(f"已写入配置：{config_path}")
            return 0
        print("未检测到米哈游启动器，请用 --launcher-path 手动指定")
        if config.launcher_path:
            print(f"（当前配置中的路径：{config.launcher_path}）")
        return 1

    # ---------------------------------------------------------- 测试推送
    if args.test_wechat:
        from miyo.wechat import WeChatWorkBot

        logger = make_logger(args, echo=True)
        bot = WeChatWorkBot(
            key=config.wechat.key,
            webhook_url=config.wechat.webhook_url,
            logger=logger,
        )
        if not bot.configured:
            logger.error("未配置企业微信 key / webhook_url，请用 --wechat-key 指定")
            logger.close()
            return 1
        ok = bot.test()
        logger.close()
        return 0 if ok else 1

    # ---------------------------------------------------------- 无 action
    if not args.action:
        if args.no_gui:
            parser.print_help()
            return 2
        from miyo.gui import run_gui

        logger = make_logger(args, echo=False)
        try:
            run_gui(config, logger)
        except Exception as exc:
            logger.error(f"图形界面启动失败：{exc}")
            logger.close()
            return 1
        return 0

    return run_cli(config, args)


if __name__ == "__main__":
    # PyInstaller 多进程支持（本程序暂未用到，保留以防将来引入）
    try:
        import multiprocessing

        multiprocessing.freeze_support()
    except Exception:
        pass

    sys.exit(main())
