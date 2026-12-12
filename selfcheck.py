"""自检脚本：验证依赖、OCR 模型内置情况与识别效果。

用法::

    .venv\\Scripts\\python.exe selfcheck.py

不需要米哈游启动器即可运行，用于在部署前确认环境正常。
"""

from __future__ import annotations

import io
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS = "[通过]"
FAIL = "[失败]"
WARN = "[注意]"

_failures: list[str] = []


def section(title: str) -> None:
    print(f"\n{'=' * 60}\n{title}\n{'=' * 60}")


def check(ok: bool, message: str, fatal: bool = False) -> bool:
    print(f"{PASS if ok else FAIL} {message}")
    if not ok:
        _failures.append(message)
    return ok


def check_dependencies() -> None:
    section("1. 依赖版本")
    packages = [
        ("rapidocr", "rapidocr"),
        ("onnxruntime", "onnxruntime"),
        ("cv2", "opencv-python"),
        ("numpy", "numpy"),
        ("PIL", "Pillow"),
        ("win32gui", "pywin32"),
        ("mss", "mss"),
        ("psutil", "psutil"),
        ("requests", "requests"),
    ]
    for module_name, label in packages:
        try:
            module = __import__(module_name)
            version = getattr(module, "__version__", None) or getattr(module, "version", "?")
            if callable(version):
                version = version()
            check(True, f"{label:<16} {version}")
        except Exception as exc:
            check(False, f"{label:<16} 导入失败：{exc}")

    try:
        import tkinter

        check(True, f"{'tkinter':<16} 可用（Tk {tkinter.TkVersion}）")
    except Exception as exc:
        check(False, f"tkinter 不可用，图形界面无法启动：{exc}")

    try:
        import onnxruntime as ort

        providers = ort.get_available_providers()
        dml = "DmlExecutionProvider" in providers
        print(f"      onnxruntime providers: {providers}")
        print(f"      DirectML GPU 加速：{'可用' if dml else '不可用（将使用 CPU）'}")
    except Exception as exc:
        check(False, f"读取 onnxruntime providers 失败：{exc}")


def check_ocr_models() -> None:
    """确认 OCR 模型随 wheel 一起安装，运行时无需联网下载。"""
    section("2. OCR 模型内置情况（免安装关键项）")
    try:
        import rapidocr
    except Exception as exc:
        check(False, f"rapidocr 导入失败：{exc}")
        return

    package_dir = Path(rapidocr.__file__).resolve().parent
    print(f"      rapidocr 包目录：{package_dir}")

    models = sorted(package_dir.rglob("*.onnx"))
    total = sum(p.stat().st_size for p in models)

    if not models:
        check(False, "未在 rapidocr 包内找到 .onnx 模型文件，运行时可能需要联网下载！")
        return

    check(True, f"找到 {len(models)} 个模型文件，合计 {total / 1024 / 1024:.1f} MB")
    for path in models:
        print(f"        · {path.relative_to(package_dir)}  ({path.stat().st_size / 1024:.0f} KB)")

    dicts = sorted(package_dir.rglob("*.txt"))
    if dicts:
        check(True, f"找到 {len(dicts)} 个字典文件")
    else:
        check(False, "未找到字典文件，识别中文可能失败")


def _render_test_image() -> "object":
    """用 Windows 自带字体渲染一张含中文按钮文字的测试图。"""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 260), (245, 246, 248))
    draw = ImageDraw.Draw(image)

    font = None
    for candidate in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
    ):
        if Path(candidate).exists():
            try:
                font = ImageFont.truetype(candidate, 44)
                print(f"      使用字体：{candidate}")
                break
            except Exception:
                continue
    if font is None:
        font = ImageFont.load_default()
        print(f"      {WARN} 未找到中文字体，将使用默认字体（识别结果可能不准）")

    draw.text((40, 30), "更新游戏", fill=(30, 30, 30), font=font)
    draw.text((40, 110), "预下载", fill=(30, 30, 30), font=font)
    draw.text((40, 190), "开始游戏", fill=(30, 30, 30), font=font)
    return image


def check_ocr_runtime() -> None:
    section("3. OCR 实际识别效果")
    try:
        from miyo.logger import Logger
        from miyo.ocr_engine import OcrEngine
    except Exception as exc:
        check(False, f"导入自身模块失败：{exc}")
        return

    logger = Logger(log_dir=None, level="DEBUG", echo=False)
    engine = OcrEngine(mode="cpu", logger=logger)

    start = time.monotonic()
    try:
        engine.ensure()
    except Exception as exc:
        check(False, f"OCR 初始化失败：{exc}")
        return
    init_time = time.monotonic() - start
    check(True, f"OCR 初始化成功，耗时 {init_time:.2f}s")

    image = _render_test_image()
    start = time.monotonic()
    rows = engine.recognize_multi_lines(image)
    elapsed = time.monotonic() - start

    texts = [text for _, (text, _) in rows]
    print(f"      识别到 {len(texts)} 行，耗时 {elapsed:.2f}s")
    for text, score in ((t, s) for _, (t, s) in rows):
        print(f"        · {text}   (置信度 {score:.3f})")

    expected = {"更新游戏", "预下载", "开始游戏"}
    hit = expected & set(texts)
    check(
        hit == expected,
        f"测试图文字识别：命中 {len(hit)}/{len(expected)} —— {sorted(hit)}",
    )
    if hit != expected:
        print(f"      {WARN} 未命中的文字：{sorted(expected - hit)}")
        print(f"      {WARN} OCR 原始输出：{texts}")


def check_launcher_detection() -> None:
    section("4. 米哈游启动器探测")
    try:
        from miyo.config import detect_launcher_path_from_process, detect_launcher_path_from_registry
    except Exception as exc:
        check(False, f"导入 config 失败：{exc}")
        return

    registry = detect_launcher_path_from_registry()
    if registry:
        check(True, f"注册表探测到启动器：{registry}")
    else:
        print(f"{WARN} 注册表未探测到启动器（未安装或路径非标准）")

    process = detect_launcher_path_from_process()
    if process:
        check(True, f"运行中的进程探测到启动器：{process}")
    else:
        print(f"{WARN} 当前没有运行中的启动器进程（正常，未启动时就是这样）")


def check_window_enumeration() -> None:
    section("5. 窗口枚举与截图能力")
    try:
        import win32gui

        from miyo.winenv import find_window_by_title, get_client_region
    except Exception as exc:
        check(False, f"导入窗口模块失败：{exc}")
        return

    titles: list[str] = []

    def callback(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            text = win32gui.GetWindowText(hwnd)
            if text:
                titles.append(text)

    try:
        win32gui.EnumWindows(callback, None)
        check(True, f"枚举到 {len(titles)} 个可见窗口")
        for title in titles[:5]:
            print(f"        · {title}")
    except Exception as exc:
        check(False, f"窗口枚举失败：{exc}")
        return

    target = next((t for t in titles if t == "米哈游启动器"), None)
    if target:
        hwnd = find_window_by_title(target)
        region = get_client_region(hwnd)
        check(True, f"找到启动器窗口 hwnd={hwnd}，客户区 {region}")
    else:
        print(f"{WARN} 启动器窗口未运行，跳过实际截图测试")


def check_config_roundtrip() -> None:
    section("6. 配置读写")
    try:
        from miyo.config import AppConfig
    except Exception as exc:
        check(False, f"导入配置模块失败：{exc}")
        return

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        config = AppConfig()
        config.launcher_path = r"D:\test\launcher.exe"
        config.update_game_timeout = 6.5
        config.games["nap_cn"] = False
        config.wechat.key = "test-key"
        config.buttons["update_game"] = "更新"

        if not check(config.save(path), f"写入配置 {path}"):
            return

        loaded = AppConfig.load(path)
        check(loaded.launcher_path == config.launcher_path, "launcher_path 往返一致")
        check(loaded.update_game_timeout == 6.5, "update_game_timeout 往返一致")
        check(loaded.games["nap_cn"] is False, "games.nap_cn 往返一致")
        check(loaded.wechat.key == "test-key", "wechat.key 往返一致")
        check(loaded.buttons.get("update_game") == "更新", "buttons 覆盖往返一致")


def check_wechat_payload() -> None:
    section("7. 企业微信推送模块")
    try:
        from miyo.wechat import WeChatWorkBot, _compress_image
    except Exception as exc:
        check(False, f"导入 wechat 模块失败：{exc}")
        return

    bot = WeChatWorkBot(key="abc123")
    check(bot.configured, "key 模式下 configured=True")
    check(
        bot._url() == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc123",
        "webhook URL 拼接正确",
    )
    check(not WeChatWorkBot().configured, "空配置时 configured=False")

    image = _render_test_image()
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    original = buffer.getvalue()
    compressed = _compress_image(original)
    check(compressed is not None and len(compressed) > 0,
          f"图片处理可用（原图 {len(original) / 1024:.0f} KB）")


def check_gui_import() -> None:
    section("8. 图形界面模块")
    try:
        import miyo.gui  # noqa: F401

        check(True, "GUI 模块导入成功")
    except Exception as exc:
        check(False, f"GUI 模块导入失败：{exc}")


def check_cli() -> None:
    section("9. 命令行入口")
    try:
        import main

        code = main.main(["--list"])
        check(code == 0, f"--list 返回 {code}")
    except SystemExit as exc:
        check(False, f"--list 触发了退出：{exc}")
    except Exception as exc:
        check(False, f"--list 执行失败：{exc}")


def check_console_detection() -> None:
    """验证 GUI 模式隐藏控制台时不会误伤用户自己的终端。"""
    section("10. 控制台归属判断（GUI 隐藏控制台的安全性）")
    try:
        import ctypes

        import main

        kernel32 = ctypes.windll.kernel32
        buffer = (ctypes.c_uint32 * 16)()
        count = kernel32.GetConsoleProcessList(buffer, 16)
        ours = main._console_is_ours()

        print(f"      当前控制台附加进程数：{count}")
        print(f"      _console_is_ours() = {ours}")

        if count > 1:
            check(
                not ours,
                "控制台被多个进程共享（从终端启动）时判定为非独占，不会隐藏用户终端",
            )
        elif count == 1:
            check(ours, "控制台为本进程独占（双击启动）时判定为可安全隐藏")
        else:
            print(f"{WARN} 当前无控制台，跳过判断")
    except Exception as exc:
        check(False, f"控制台归属判断失败：{exc}")


def main() -> int:
    print("MiYoLauncherUpdater 自检")
    check_dependencies()
    check_ocr_models()
    check_ocr_runtime()
    check_launcher_detection()
    check_window_enumeration()
    check_config_roundtrip()
    check_wechat_payload()
    check_gui_import()
    check_cli()
    check_console_detection()

    section("自检结果")
    if _failures:
        print(f"{FAIL} 共 {len(_failures)} 项未通过：")
        for item in _failures:
            print(f"  · {item}")
        return 1

    print(f"{PASS} 全部检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
