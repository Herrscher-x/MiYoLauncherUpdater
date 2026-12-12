"""MiYoLauncherUpdater —— 米哈游启动器 OCR 自动更新助手。

通过 OCR 识别并点击米哈游启动器界面，实现：
  1. 启动器自身更新
  2. 绝区零 / 星穹铁道 / 原神 的预下载与更新游戏
  3. 企业微信群机器人 Webhook 推送带截图的进度通知

核心自动化思路移植自 March7thAssistant-2026.9.7。
"""

__version__ = "1.0.0"
APP_NAME = "米游启动器更新助手"
APP_ID = "MiYoLauncherUpdater"

# 支持的米哈游启动器游戏参数（对应 launcher.exe --game=xxx）
#
# 字典顺序即「全部更新」的执行顺序与界面勾选顺序：
# 绝区零 → 原神 → 星穹铁道
GAMES = {
    "nap_cn": {
        "name": "绝区零",
        "full_name": "绝区零（国服）",
        "process_name": "ZenlessZoneZero",
    },
    "hk4e_cn": {
        "name": "原神",
        "full_name": "原神（国服）",
        "process_name": "YuanShen",
    },
    "hkrpg_cn": {
        "name": "星穹铁道",
        "full_name": "崩坏：星穹铁道（国服）",
        "process_name": "StarRail",
    },
}

DEFAULT_GAME = "hkrpg_cn"
