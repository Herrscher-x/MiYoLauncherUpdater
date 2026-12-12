"""端到端点击闭环测试。

用一个**自己创建的 Tk 窗口**充当被测目标，验证完整链路：

    窗口查找 → 切前台 → 截图(PrintWindow/mss) → OCR → 坐标换算 → SendInput 点击

之所以不用真实米哈游启动器做这个测试，是因为点「开始游戏」/「更新游戏」
会产生真实副作用（启动游戏、下载数十 GB）。用可控窗口可以放心验证。

同时还会把 automation 算出的点击坐标与 Tk 报告的按钮真实中心坐标做比对，
确认坐标换算（缩放系数 + 窗口偏移）没有偏差。

运行::

    .venv\\Scripts\\python.exe tests\\test_click_loop.py
"""

from __future__ import annotations

import sys
import threading
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miyo.automation import LauncherAutomation  # noqa: E402
from miyo.logger import Logger  # noqa: E402
from miyo.ocr_engine import OcrEngine  # noqa: E402
from miyo.winenv import (  # noqa: E402
    configure_dpi_awareness,
    find_window_by_title,
    get_client_region,
    set_foreground_window,
)

WINDOW_TITLE = "MiYoClickTest"
BUTTON_TEXTS = ("更新游戏", "预下载")

TOLERANCE_PX = 12  # 允许的坐标偏差


class TestWindow:
    """可控测试窗口，记录每个按钮被点击的次数与真实中心坐标。"""

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        self.root.geometry("760x460+160+140")
        self.root.attributes("-topmost", True)

        self.clicks: dict[str, int] = {text: 0 for text in BUTTON_TEXTS}
        self.buttons: dict[str, tk.Button] = {}

        tk.Label(self.root, text="自动化点击闭环测试", font=("Microsoft YaHei", 16)).pack(pady=10)

        for text in BUTTON_TEXTS:
            button = tk.Button(
                self.root,
                text=text,
                font=("Microsoft YaHei", 22),
                width=12,
                height=2,
                command=lambda t=text: self._on_click(t),
            )
            button.pack(pady=10)
            self.buttons[text] = button

    def _on_click(self, text: str) -> None:
        self.clicks[text] += 1
        print(f"    >>> 按钮被真实点击：{text}（第 {self.clicks[text]} 次）")

    def expected_center(self, text: str) -> tuple[int, int]:
        """按钮在屏幕上的真实中心坐标（由 Tk 报告）。"""
        button = self.buttons[text]
        return (
            button.winfo_rootx() + button.winfo_width() // 2,
            button.winfo_rooty() + button.winfo_height() // 2,
        )

    def pump(self, ticks: int = 1, delay: float = 0.02) -> None:
        """驱动 Tk 事件循环，让按钮 command 能被执行。"""
        for _ in range(ticks):
            self.root.update()
            time.sleep(delay)

    def destroy(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass


def run_automation(
    window: TestWindow,
    background: bool,
    logger: Logger,
    results: dict,
    expected_centers: dict,
) -> None:
    """在后台线程里跑自动化，避免阻塞 Tk 事件循环。

    注意：Tk 控件只能在主线程访问，因此按钮的真实坐标由调用方
    在主线程预先取好，通过 ``expected_centers`` 传进来。
    """
    try:
        engine = OcrEngine(mode="cpu", logger=logger)
        automation = LauncherAutomation(
            WINDOW_TITLE, engine, logger, background_screenshot=background
        )

        hwnd = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            hwnd = find_window_by_title(WINDOW_TITLE)
            if hwnd:
                break
            time.sleep(0.2)

        if not hwnd:
            results["error"] = f"未找到测试窗口 {WINDOW_TITLE}"
            return
        results["hwnd"] = hwnd

        set_foreground_window(hwnd)
        time.sleep(1.0)

        if not automation.attach(hwnd):
            results["error"] = "attach 失败"
            return

        if not automation.take_screenshot():
            results["error"] = "截图失败"
            return

        results["background_used"] = automation.screenshot.background
        results["image_size"] = (
            automation.screenshot.image.width,
            automation.screenshot.image.height,
        )
        results["scale"] = automation.screenshot.scale
        results["region"] = get_client_region(hwnd)

        automation.perform_ocr()
        results["texts"] = [text for _, (text, _) in automation.ocr_result]

        # ---- 坐标换算校验（不点击） ----
        results["position_delta"] = {}
        for text in BUTTON_TEXTS:
            coords = automation.find_text_in_last_result(text)
            if not coords:
                results["position_delta"][text] = None
                continue
            actual = automation.calculate_click_position(coords)
            expected = expected_centers[text]
            results["position_delta"][text] = (
                actual[0] - expected[0],
                actual[1] - expected[1],
            )

        # ---- 真实点击 ----
        for text in BUTTON_TEXTS:
            results.setdefault("clicked", {})[text] = automation.click_element(text, "text")
            time.sleep(0.4)

    except Exception as exc:
        results["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        results["done"] = True


def test_click_loop(background: bool) -> bool:
    label = "PrintWindow 后台截图" if background else "mss 前台截图"
    print(f"\n{'=' * 62}\n测试：{label}\n{'=' * 62}")

    logger = Logger(log_dir=None, level="DEBUG", echo=False)
    window = TestWindow()
    window.pump(10)  # 让窗口完成布局与显示

    # 必须在主线程取控件坐标（Tk 不支持跨线程访问控件）
    expected_centers = {text: window.expected_center(text) for text in BUTTON_TEXTS}
    print(f"  按钮真实中心坐标：{expected_centers}", flush=True)

    results: dict = {}
    worker = threading.Thread(
        target=run_automation,
        args=(window, background, logger, results, expected_centers),
        daemon=True,
    )
    worker.start()

    # 主线程持续驱动 Tk 事件循环，直到自动化跑完
    deadline = time.monotonic() + 120
    while not results.get("done") and time.monotonic() < deadline:
        window.pump(1, 0.03)

    worker.join(timeout=15)

    if not results.get("done"):
        print("  [失败] 测试超时", flush=True)
        window.destroy()
        return False

    if results.get("error"):
        print(f"  [失败] {results['error']}", flush=True)
        window.destroy()
        return False

    ok = True

    print(f"  窗口句柄     : {results['hwnd']}")
    print(f"  客户区       : {results['region']}")
    print(f"  截图尺寸     : {results['image_size']}  缩放系数 {results['scale']}")
    print(f"  实际截图方式 : {'PrintWindow 后台' if results['background_used'] else 'mss 前台'}")
    print(f"  OCR 识别     : {results['texts']}")

    for text in BUTTON_TEXTS:
        if text not in results["texts"]:
            print(f"  [失败] OCR 未识别出按钮文字「{text}」")
            ok = False

    print("  坐标换算偏差 :")
    for text in BUTTON_TEXTS:
        delta = results["position_delta"].get(text)
        if delta is None:
            print(f"    · {text}: 未定位到")
            ok = False
            continue
        good = abs(delta[0]) <= TOLERANCE_PX and abs(delta[1]) <= TOLERANCE_PX
        print(f"    · {text}: dx={delta[0]:+d} dy={delta[1]:+d}  {'OK' if good else '超出容差'}")
        if not good:
            ok = False

    print("  点击结果     :")
    for text in BUTTON_TEXTS:
        hit = window.clicks[text]
        print(f"    · {text}: click_element={results['clicked'].get(text)}  实际触发 {hit} 次")
        if hit != 1:
            ok = False

    print(f"  => {'[通过]' if ok else '[失败]'}")
    window.destroy()
    time.sleep(0.5)
    return ok


def main() -> int:
    """一次进程只测一种截图模式。

    Tkinter 在同一个进程里反复创建/销毁 Tk 实例会触发
    ``Tcl_AsyncDelete: async handler deleted by the wrong thread``，
    因此由外部脚本分别调用两次。
    """
    configure_dpi_awareness()

    mode = sys.argv[1] if len(sys.argv) > 1 else "--background"
    if mode in ("--background", "--bg"):
        background = True
    elif mode in ("--foreground", "--fg"):
        background = False
    elif mode == "--both":
        # 用子进程分别跑，规避上面提到的 Tcl 限制
        import subprocess

        outcomes = []
        for arg in ("--background", "--foreground"):
            proc = subprocess.run([sys.executable, __file__, arg])
            outcomes.append(proc.returncode == 0)
        print(f"\n{'=' * 62}\n汇总\n{'=' * 62}")
        for label, passed in zip(("PrintWindow 后台截图", "mss 前台截图"), outcomes):
            print(f"  {'[通过]' if passed else '[失败]'} {label}")
        return 0 if all(outcomes) else 1
    else:
        print(f"未知参数：{mode}（可用 --background / --foreground / --both）")
        return 2

    passed = test_click_loop(background=background)
    sys.stdout.flush()
    return 0 if passed else 1


if __name__ == "__main__":
    code = main()
    # 跳过 Tk 的异步清理，避免解释器退出时再次触发 Tcl 线程断言
    sys.stdout.flush()
    sys.stderr.flush()
    import os

    os._exit(code)
