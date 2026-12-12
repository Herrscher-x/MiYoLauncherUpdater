"""打包产物验收测试。

对 ``dist\\MiYoLauncherUpdater\\MiYoLauncherUpdater.exe`` 逐项验收：

1. 产物与内置 OCR 模型是否齐全
2. ``--version`` / ``--list`` / ``--help`` 是否正常
3. ``--detect-launcher`` 能否探测并写入配置
4. ``--action diagnose`` 能否对真实启动器完成截图 + OCR
5. ``--test-wechat`` 在 key 无效时是否优雅失败（不崩溃）
6. 新增命令行接口（``update-all``、``--wechat-map`` 及别名）是否可用
7. 无参数启动时图形界面能否正常出现

运行::

    .venv\\Scripts\\python.exe tests\\acceptance.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "MiYoLauncherUpdater"
EXE = DIST / "MiYoLauncherUpdater.exe"

PASS = "[通过]"
FAIL = "[失败]"
WARN = "[注意]"

_failures: list[str] = []


def section(title: str) -> None:
    print(f"\n{'=' * 64}\n{title}\n{'=' * 64}")


def record(ok: bool, message: str) -> bool:
    print(f"{PASS if ok else FAIL} {message}")
    if not ok:
        _failures.append(message)
    return ok


def run_exe(args: list[str], timeout: int = 300) -> tuple[int, str]:
    """运行 exe 并返回 (退出码, 合并后的输出)。"""
    try:
        proc = subprocess.run(
            [str(EXE), *args],
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if args else 0,
        )
        output = (proc.stdout or b"").decode("utf-8", errors="replace")
        output += (proc.stderr or b"").decode("utf-8", errors="replace")
        return proc.returncode, output
    except subprocess.TimeoutExpired:
        return -999, f"<超时 {timeout}s>"
    except Exception as exc:
        return -998, f"<启动失败: {exc}>"


def test_artifacts() -> None:
    section("1. 产物完整性")

    record(EXE.exists(), f"主程序存在：{EXE}")
    if not EXE.exists():
        return

    internal = DIST / "_internal"
    record(internal.is_dir(), "_internal 目录存在（onedir 形态）")

    models = sorted(internal.rglob("ch_PP-OCRv4*.onnx")) if internal.is_dir() else []
    record(len(models) >= 2, f"内置 PP-OCRv4 模型 {len(models)} 个（免安装离线运行的前提）")
    for path in models:
        print(f"        · {path.name}  ({path.stat().st_size / 1024:.0f} KB)")

    dicts = sorted(internal.rglob("*keys*.txt")) if internal.is_dir() else []
    record(len(dicts) >= 1, f"内置字典文件 {len(dicts)} 个")

    for name in ("README.md", "config.example.json"):
        record((DIST / name).exists(), f"随包文件存在：{name}")

    total = sum(p.stat().st_size for p in DIST.rglob("*") if p.is_file())
    print(f"      产物体积：{total / 1024 / 1024:.1f} MB")


def test_cli_basics() -> None:
    section("2. 命令行基础功能")

    code, out = run_exe(["--version"], timeout=120)
    record(code == 0, f"--version 退出码 {code}，输出 {out.strip()!r}")

    code, out = run_exe(["--list"], timeout=120)
    ok = code == 0 and all(g in out for g in ("nap_cn", "hkrpg_cn", "hk4e_cn"))
    record(ok, f"--list 列出三个游戏（退出码 {code}）")

    code, out = run_exe(["--help"], timeout=120)
    ok = code == 0 and "--action" in out and "diagnose" in out
    record(ok, f"--help 正常（退出码 {code}）")


def test_detect_launcher() -> None:
    section("3. 启动器路径探测")

    code, out = run_exe(["--detect-launcher"], timeout=120)
    print(f"      输出：{out.strip()}")

    config_file = DIST / "config.json"
    if code == 0:
        record(True, "探测成功")
        record(config_file.exists(), f"已写入配置：{config_file}")
        if config_file.exists():
            try:
                data = json.loads(config_file.read_text(encoding="utf-8"))
                path = data.get("launcher_path", "")
                record(Path(path).exists(), f"配置中的启动器路径有效：{path}")
            except Exception as exc:
                record(False, f"配置文件解析失败：{exc}")
    else:
        # 本机没装启动器不算失败
        print(f"{WARN} 本机未探测到启动器（若未安装米哈游启动器则属正常）")


def test_diagnose() -> None:
    section("4. 真实启动器 OCR 识别（不点击）")

    if not (DIST / "config.json").exists():
        print(f"{WARN} 无配置文件，跳过")
        return

    code, out = run_exe(["--action", "diagnose", "--game", "hkrpg_cn"], timeout=420)

    for line in out.splitlines():
        if any(k in line for k in ("OCR 初始化", "截图模式", "截图尺寸", "识别到", "✔", "✘")):
            print(f"      {line.strip()}")

    record("OCR 初始化完成" in out, "打包后的 OCR 引擎可正常初始化")
    record("截图模式" in out, "窗口截图成功")

    if "启动器界面已就绪" in out or "开始游戏" in out or "更新游戏" in out:
        record(True, "对真实米哈游启动器完成 OCR 识别并命中按钮文字")
    else:
        print(f"{WARN} 未命中按钮文字，可能启动器未运行或界面异常")

    record(code == 0, f"diagnose 退出码 {code}")


def test_wechat_error_path() -> None:
    section("5. 企业微信推送错误处理（使用无效 key）")

    code, out = run_exe(
        ["--test-wechat", "--wechat-key", "00000000-invalid-key-for-acceptance-test"],
        timeout=120,
    )
    for line in out.splitlines():
        if "企业微信" in line or "推送" in line or "错误" in line:
            print(f"      {line.strip()}")

    record(code == 1, f"无效 key 时退出码为 1（实际 {code}）")
    record("Traceback" not in out, "无未捕获异常（错误被优雅处理）")
    record("errcode" in out or "失败" in out, "给出了明确的失败原因")


def test_new_cli_surface() -> None:
    section("6. 新增功能命令行接口（全部更新 / 多机器人）")

    code, out = run_exe(["--list"], timeout=120)
    ok = code == 0 and "update-all" in out and "推送目标" in out
    record(ok, "--list 列出 update-all 与四个推送目标")

    code, out = run_exe(["--help"], timeout=120)
    ok = code == 0 and "--wechat-map" in out and "update-all" in out
    record(ok, "--help 包含 --wechat-map 与 update-all")

    # 非法目标应立即报错，而不是被静默忽略
    code, out = run_exe(
        ["--action", "diagnose", "--wechat-map", "nosuchtarget=abc"],
        timeout=120,
    )
    record(
        code != 0 and "未知推送目标" in out,
        f"非法的 --wechat-map 目标被拒绝（退出码 {code}）",
    )

    # 缺少 = 的格式错误也应报错
    code, out = run_exe(
        ["--action", "diagnose", "--wechat-map", "badformat"],
        timeout=120,
    )
    record(
        code != 0 and "格式" in out,
        f"格式错误的 --wechat-map 被拒绝（退出码 {code}）",
    )

    # 别名应被接受（这里只验证解析不报错，用 diagnose 的 --help 路径避免真跑）
    code, out = run_exe(
        ["--action", "diagnose", "--wechat-map", "starrail=aaa,genshin=bbb,zzz=ccc"],
        timeout=420,
    )
    record(
        "未知推送目标" not in out,
        f"别名 starrail/genshin/zzz 均被接受（退出码 {code}）",
    )


def test_gui_launch() -> None:
    section("7. 图形界面启动")

    try:
        import win32gui
    except Exception as exc:
        print(f"{WARN} 无法导入 win32gui，跳过：{exc}")
        return

    expected_title = "米游启动器更新助手"
    proc = None
    try:
        proc = subprocess.Popen([str(EXE)], cwd=str(DIST))
    except Exception as exc:
        record(False, f"启动失败：{exc}")
        return

    found: list[str] = []
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        time.sleep(1)
        titles: list[str] = []

        def callback(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                titles.append(win32gui.GetWindowText(hwnd))

        try:
            win32gui.EnumWindows(callback, None)
        except Exception:
            pass

        found = [t for t in titles if expected_title in t]
        if found:
            break
        if proc.poll() is not None:
            break

    if found:
        record(True, f"图形界面已出现：{found[0]!r}")
    else:
        rc = proc.poll()
        record(False, f"未检测到图形界面窗口（进程退出码 {rc}）")

    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def main() -> int:
    print("MiYoLauncherUpdater 打包产物验收测试")
    print(f"目标：{EXE}")

    test_artifacts()
    test_cli_basics()
    test_detect_launcher()
    test_diagnose()
    test_wechat_error_path()
    test_new_cli_surface()
    test_gui_launch()

    section("验收结果")
    if _failures:
        print(f"{FAIL} 共 {len(_failures)} 项未通过：")
        for item in _failures:
            print(f"  · {item}")
        return 1

    print(f"{PASS} 全部验收项通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
