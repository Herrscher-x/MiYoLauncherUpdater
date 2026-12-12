# 米游启动器更新助手 · MiYoLauncherUpdater

> 免安装的米哈游启动器自动更新工具。用 OCR 识别启动器界面上的按钮并自动点击，一口气完成
> **启动器自身更新**、**绝区零 / 原神 / 星穹铁道的预下载与游戏更新**，结果可推送到企业微信群。

Windows · 免安装绿色版 · 命令行 + 图形界面 · 不修改任何游戏文件

作者：[Herrscher](https://github.com/Herrscher-x) · 许可：[GPL-3.0](LICENSE) · 下载：[Releases](https://github.com/Herrscher-x/MiYoLauncherUpdater/releases)

---

## 目录

- [这个软件解决什么问题](#这个软件解决什么问题)
- [功能](#功能)
- [工作原理](#工作原理)
- [下载与运行](#下载与运行)
- [图形界面](#图形界面)
- [命令行用法](#命令行用法)
- [文件与目录](#文件与目录)
- [企业微信推送](#企业微信推送)
- [借鉴与致谢](#借鉴与致谢)
- [从源码运行 / 自行打包](#从源码运行--自行打包)
- [常见问题](#常见问题)
- [许可](#许可)

---

## 这个软件解决什么问题

米哈游启动器（`米哈游启动器` / `HYP`）的版本更新和游戏本体更新，都只能手工点：

```
打开启动器 → 点「更新游戏」 → 盯着进度条等几十分钟 → 关掉启动器 → 再去干别的
```

如果三个游戏都在玩，就得重复三遍；预下载窗口只在版本上线前那几天开放，很容易错过；而且
**没有任何办法把它排进自动化流程**——现有的游戏助手只覆盖游戏内的操作，管不到启动器。

本工具把这段流程自动化：跑一次，启动器更新、三个游戏的预下载与本体更新全部处理完，
结束时还知道成功还是失败，需要的话推送到企业微信群。

---

## 功能

| 功能 | 说明 |
|------|------|
| **全部更新** | 先更新启动器自身；再对每个选定游戏（绝区零 → 原神 → 星穹铁道）各用**一次会话**完成「预下载检测 + 更新游戏检测」。三个游戏全部处理完只启动 **4 次**启动器 |
| **只更新启动器** | 只处理启动器自身的更新提示 |
| **只更新游戏** | 对选定游戏点「更新游戏」并等待下载完成 |
| **只预下载** | 点「预下载 → 确认下载」后立即返回，不等待下载结束 |
| **诊断模式** | 只截图 + OCR 并列出识别结果，**不点击**，用于排查识别问题 |
| **多游戏可选** | 三个游戏可以任意勾选 / 用 `--game` 指定，顺序固定为绝区零 → 原神 → 星穹铁道 |
| **分群推送** | 启动器、绝区零、原神、星穹铁道可以分别推送到**不同的企业微信群机器人**，可附带启动器截图 |
| **无更新不打扰** | 只有确实检测到可更新 / 可预下载的内容才推送；什么都没得更新时一条消息都不发，退出码也是 0 |
| **图形界面** | Tkinter 界面，双击 exe 即可；也能纯命令行运行（适合定时任务） |

---

## 工作原理

### 一、按钮靠 OCR 文字识别，不是图像模板

程序对启动器窗口截图，用 OCR 把画面上的文字全部识别出来，再逐行比对目标按钮的名字：

```
截取米哈游启动器窗口（PrintWindow 后台截图，窗口被遮挡也能截）
        ↓
RapidOCR（PP-OCRv4 mobile）识别整张图 → [[文本框坐标, (文字, 置信度)], ...]
        ↓
逐行比对：OCR 文字 == 目标文字 ？        ← 全等匹配，不是「包含」
        ↓
命中 → 取文本框中心 → 换算成屏幕坐标 → 模拟鼠标点击
```

- **不依赖任何图片素材**：启动器换皮肤、换分辨率、改布局都不影响。
- **全等匹配而非包含**：目标是「更新游戏」时，OCR 出的「立即更新游戏」不会误命中，避免点错按钮。
- **完成判定同样是文字**：点完「更新游戏」后，界面重新出现**「开始游戏」**即认为下载结束；
  期间若出现「重试」会点掉它继续等。轮询间隔默认 60 秒，超时上限默认 12 小时。

识别的按钮文字（可在 `config.json` 的 `buttons` 里覆盖，启动器改版换文案时用）：

| 键 | 默认文字 | 用途 |
|---|---|---|
| `update_game` | 更新游戏 | 开始下载游戏本体更新 |
| `start_game` | 开始游戏 | **出现即表示更新完成** |
| `pre_download` | 预下载 | 预下载入口 |
| `confirm_download` | 确认下载 | 预下载的二次确认 |
| `launcher_update_now` | 立即更新 | 启动器自身更新的确认按钮 |
| `launcher_later` | 稍后 | 启动器自身更新的推迟按钮 |
| `retry` | 重试 | 下载出错时的重试按钮 |

### 二、更新哪个游戏靠启动器命令行参数

```
launcher.exe --game=<游戏ID>
```

程序**不识别**当前是哪个游戏，只是把 `--game=` 传给启动器，之后所有按钮都在启动器窗口上点。

| 游戏 ID | 游戏 | 进程名 |
|---|---|---|
| `nap_cn` | 绝区零（国服） | `ZenlessZoneZero` |
| `hk4e_cn` | 原神（国服） | `YuanShen` |
| `hkrpg_cn` | 崩坏：星穹铁道（国服） | `StarRail` |

### 三、一次会话做两件事

「全部更新」只启动 `1 + N` 次启动器（N = 选定游戏数），而不是每个动作各启动一次：

```
【阶段 1】启动器自身更新                        ← 启动 1 次
【游戏 1】绝区零：预下载检测 → 更新游戏检测       ← 启动 1 次
【游戏 2】原神：同上                           ← 启动 1 次
【游戏 3】星穹铁道：同上                        ← 启动 1 次
```

游戏会话之间**不关闭启动器**，否则会中断已经开始的预下载；全部跑完后，只有在没有任何
预下载在进行时才关闭启动器。

### 四、界面加载缓冲

每次启动启动器后先等 1 秒（`launcher_ready_delay`）让界面加载完再做 OCR；
复用已经开着的启动器切换游戏页时额外再等 3 秒（`launcher_switch_delay`）——
切页比冷启动慢，等不够久会读到上一个游戏页面的按钮而误判。两个值都能改。

---

## 下载与运行

从 [**Releases**](https://github.com/Herrscher-x/MiYoLauncherUpdater/releases) 下载
`MiYoLauncherUpdater-<版本>-win64.zip`，解压到任意目录，双击 `MiYoLauncherUpdater.exe`
即可打开图形界面。

压缩包里另外附了三个 `.cmd` 快捷方式：

| 文件 | 作用 |
|---|---|
| `启动图形界面.cmd` | 等同于双击 exe |
| `命令行帮助.cmd` | 打印完整命令行帮助 |
| `识别测试.cmd` | 运行诊断模式，看 OCR 到底识别到了什么 |

**免安装、不写注册表**，删除目录即卸载。配置和日志都写在程序目录下。

> 首次运行会自动探测启动器路径；探测不到就用 `--detect-launcher` 看看，或用
> `--launcher-path` 手工指定。

---

## 图形界面

### 执行页

| 控件 | 说明 |
|------|------|
| 操作 | 全部更新 / 只更新米哈游启动器本身 / 只更新游戏 / 只预下载游戏 |
| 目标游戏 | 三个游戏可多选；选「只更新启动器」时自动置灰 |
| 开始执行 | 在后台线程运行，界面不卡死 |
| 停止 | 请求取消，各等待循环会在 0.5 秒内响应 |
| 识别测试 | **只识别不点击**，用于排查按钮识别问题 |
| 保存截图 | 把最近一次截图另存为 PNG |
| 运行日志 | 彩色分级日志，实时刷新 |
| 截图预览 | 每次推送通知时的截图 |

### 设置页

启动器路径 / 窗口标题 / 进程名、各类超时、OCR 模式、后台截图开关、
企业微信 Webhook 与通知开关。设置保存在程序目录下的 `config.json`。

---

## 命令行用法

不带任何参数运行 = 打开图形界面。所有参数都可以和 `.exe` 路径一起用。

### 快速开始

```bat
:: 1) 先确认能自动找到启动器
MiYoLauncherUpdater.exe --detect-launcher

:: 2) 看看支持哪些游戏和操作
MiYoLauncherUpdater.exe --list

:: 3) 先跑一次「只更新启动器」，确认流程正常
MiYoLauncherUpdater.exe --action update-launcher

:: 4) 正式跑全部更新
MiYoLauncherUpdater.exe --action update-all
```

### 常用场景

```bat
:: 全部更新（启动器 + 三个游戏的预下载与更新）
MiYoLauncherUpdater.exe --action update-all

:: 只更新两个游戏
MiYoLauncherUpdater.exe --action update-game --game nap_cn,hkrpg_cn

:: 只做预下载（不等待下载完成，很快返回）
MiYoLauncherUpdater.exe --action pre-download

:: 识别不到按钮时：只截图识别、不点击，用于排查
MiYoLauncherUpdater.exe --action diagnose

:: 启动器装在非默认位置
MiYoLauncherUpdater.exe --action update-all --launcher-path "D:\米哈游启动器\miHoYo Launcher\launcher.exe"

:: 分群推送：启动器、星穹铁道、原神、绝区零各推一个群
MiYoLauncherUpdater.exe --action update-all ^
  --wechat-map "launcher=KEY1,starrail=KEY2,genshin=KEY3,zzz=KEY4"

:: 试一下推送是否配好
MiYoLauncherUpdater.exe --test-wechat --wechat-key 你的KEY

:: 后台运行、不要图形界面、不要推送
MiYoLauncherUpdater.exe --action update-all --no-gui --no-wechat
```

### 完整参数

| 参数 | 取值 | 说明 |
|---|---|---|
| `--action` | `update-all` / `update-launcher` / `update-game` / `pre-download` / `diagnose` | 要执行的操作。省略则打开图形界面 |
| `--game` | 逗号分隔的游戏 ID 或 `all` | 目标游戏，默认 `all` |
| `--config` | 文件路径 | 配置文件路径，默认程序目录下的 `config.json` |
| `--launcher-path` | 路径 | 米哈游启动器 `launcher.exe` 路径 |
| `--ocr-mode` | `auto` / `dml` / `cpu` | OCR 推理模式。`dml` 走 DirectML 加速，`cpu` 最稳 |
| `--update-timeout` | 小时（浮点） | 等「开始游戏」出现的最长时间，默认 12 |
| `--launcher-timeout` | 分钟（浮点） | 启动器自身更新的最长等待，默认 60 |
| `--poll-interval` | 秒（浮点） | 等待下载完成时的轮询间隔，默认 60 |
| `--ready-delay` | 秒（浮点） | 启动启动器后等界面加载，默认 1.0 |
| `--switch-delay` | 秒（浮点） | 复用已开着的启动器切换游戏页的额外等待，默认 3.0 |
| `--wechat-key` | key | 企业微信机器人全局默认 key |
| `--wechat-url` | 完整地址 | 企业微信机器人全局默认 Webhook，优先级高于 key |
| `--wechat-map` | `目标=KEY,...` | 分目标机器人。目标可用 `launcher`/`genshin`/`starrail`/`zzz` 或游戏 ID |
| `--no-wechat` | 开关 | 本次运行禁用推送 |
| `--no-gui` | 开关 | 强制不开图形界面 |
| `--no-background-screenshot` | 开关 | 禁用 PrintWindow 后台截图，改用前台抓屏 |
| `--debug` | 开关 | 输出调试日志 |
| `--list` | 开关 | 列出支持的游戏与操作后退出 |
| `--detect-launcher` | 开关 | 探测启动器路径后退出 |
| `--test-wechat` | 开关 | 发送一条测试推送后退出 |
| `--version` | 开关 | 显示版本号 |

### 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 成功，**或本轮没有任何可更新内容**（不算失败） |
| `1` | 有操作失败（初始化失败、启动器更新失败、下载超时、找不到启动器、测试推送失败等） |
| `2` | 没有给 `--action` 却加了 `--no-gui`，只打印了帮助 |
| `130` | 被 `Ctrl+C` 中断 |

> 「未发现更新」属于正常结果，退出码是 `0`。判断「这次到底做了什么」请看日志或推送内容。

### 配置文件

默认使用程序目录下的 `config.json`，首次运行会自动生成。仓库里的
[`config.example.json`](config.example.json) 是带注释说明的模板。

命令行参数**优先级高于配置文件**，且只有显式传入的项才会覆盖，适合临时调整。

### 定时任务

用 Windows 任务计划程序每天定时跑：

```
程序或脚本：  D:\Tools\MiYoLauncherUpdater\MiYoLauncherUpdater.exe
添加参数：    --action update-all --no-gui
起始于：      D:\Tools\MiYoLauncherUpdater
```

`--no-gui` 让它在无人值守时不会弹窗等待。

---

## 文件与目录

```
MiYoLauncherUpdater\
├── MiYoLauncherUpdater.exe     主程序
├── _internal\                  PyInstaller 运行时（勿删）
├── config.json                 配置（首次运行自动生成）
├── config.example.json         带注释的配置模板
├── logs\                       运行日志与截图
├── 启动图形界面.cmd
├── 命令行帮助.cmd
└── 识别测试.cmd
```

排错时先看 `logs\` 下最新的日志文件。

---

## 企业微信推送

1. 企业微信群 → 右上角 `…` → **群机器人** → **添加机器人** → 复制 Webhook 地址里的 `key=`
   后面那串。
2. 在图形界面的「企业微信」页填进去，或命令行用 `--wechat-key` / `--wechat-map`。
3. `--test-wechat` 验证是否配好。

四个目标（`launcher` / `nap_cn` / `hk4e_cn` / `hkrpg_cn`）各有一组
`enabled` / `key` / `webhook_url`。没单独启用的目标会回退到全局默认机器人，所以
**只配一个机器人也能用**。

推送时机可分别开关：**开始下载时**、**完成时**、**出错时**；可附带启动器截图
（超过 1.8 MB 会自动缩图转 JPEG）。**无更新时不会发任何消息。**

---

## 借鉴与致谢

本项目的自动化思路与部分实现**移植自
[March7thAssistant（三月七小助手）](https://github.com/moesnow/March7thAssistant)**，
感谢原作者与贡献者。

| 本项目 | 对应 March7thAssistant |
|---|---|
| `miyo/updater.py` 的启动器自身更新流 | `tasks/game/__init__.py` `_handle_launcher_self_update` |
| `miyo/updater.py` 的更新游戏等待流 | `tasks/game/__init__.py` `_click_update_game_and_wait` |
| `miyo/updater.py` 的预下载流 | `tasks/game/__init__.py` `_click_pre_download` |
| `miyo/updater.py` `update_via_launcher` / `pre_download_via_launcher` | 同名函数 |
| `miyo/automation.py` 文字查找与点击 | `module/automation/launcher_automation.py` |
| `miyo/capture.py` 截图与坐标换算 | `module/automation/screenshot.py` |
| `miyo/winenv.py` 窗口 / 进程 / 鼠标操作 | `utils/dpi.py`、`module/game/base.py`、`module/automation/local_input.py` |
| `miyo/wechat.py` 企业微信推送 | `module/notification/wechatworkbot.py` |
| `miyo/launcher.py` 启动器控制与注册表探测 | `module/game/launcher.py`、`utils/registry/star_rail_setting.py` |

在此基础上的主要改动：

- **多游戏支持**。上游 `update_via_launcher(game)` 虽然支持三个游戏，但所有调用点都写死
  `hkrpg_cn`，也没有任何入口能改；本项目做成了可多选。
- **新增「全部更新」**，把「启动器 → 预下载 → 更新游戏」串成一个入口，并把启动器启动次数
  从 7 次压到 `1 + N` 次。
- **推送策略重做**。上游在流程一开始就发「开始执行」通知，无论有没有更新；本项目改为
  **只在确实找到更新按钮后才发**，无更新时完全静默，并支持按游戏分群。
- **新增图形界面**、退出码约定、诊断模式、环境自检脚本。

### 第三方依赖

| 依赖 | 用途 | 许可（以各自仓库声明为准） |
|---|---|---|
| [rapidocr](https://github.com/RapidAI/RapidOCR) 3.8.1 | OCR 引擎（PP-OCRv4 mobile） | Apache-2.0 |
| [onnxruntime](https://github.com/microsoft/onnxruntime) | 推理后端（CPU / DirectML） | MIT |
| [opencv-python](https://github.com/opencv/opencv-python) | 图像处理 | Apache-2.0 |
| [numpy](https://numpy.org/) · [Pillow](https://python-pillow.org/) · [shapely](https://github.com/shapely/shapely) | 数值 / 图像 / 几何 | BSD-3 · HPND · BSD-3 |
| [pywin32](https://github.com/mhammond/pywin32) | 窗口与输入 | PSF-2.0 |
| [mss](https://github.com/BoboTiG/python-mss) · [psutil](https://github.com/giampaolo/psutil) | 截图 / 进程 | MIT · BSD-3 |
| [requests](https://github.com/psf/requests) · [PyYAML](https://github.com/yaml/pyyaml) · [tqdm](https://github.com/tqdm/tqdm) · [pyclipper](https://github.com/fonttools/pyclipper) | HTTP / 配置 / 进度 / 多边形 | Apache-2.0 · MIT · MIT · MIT |
| [PyInstaller](https://github.com/pyinstaller/pyinstaller) | 打包 | GPL-2.0 + bootloader 例外 |

> OCR 引擎固定为 `rapidocr==3.8.1`：本项目沿用上游调好的参数
> （`Global.min_height=155`、`use_cls=False` 等），换版本可能改变识别行为。

---

## 从源码运行 / 自行打包

需要 Python 3.11+（开发与打包使用 3.13.5）。

```bat
:: 安装依赖
pip install -r requirements.txt

:: 从源码运行
python main.py
python main.py --action update-all --no-gui

:: 环境自检（检查依赖、OCR 模型、窗口截图是否正常）
python selfcheck.py

:: 打包成免安装目录（输出到 dist\MiYoLauncherUpdater）
powershell -ExecutionPolicy Bypass -File build.ps1
```

产物在 `dist\MiYoLauncherUpdater\`，整个文件夹拷走即可用。

**测试脚本**

```bat
python selfcheck.py              :: 环境自检
python tests\acceptance.py       :: 端到端验收
python tests\test_click_loop.py  :: 截图 → OCR → 坐标 → 点击 全链路
python tests\test_update_all.py  :: 全部更新编排
```

### 自检项

`selfcheck.py` 会验证：依赖版本、**OCR 模型是否内置**、OCR 实际识别效果、
启动器探测、窗口枚举、配置读写、企业微信模块、GUI 导入、命令行入口、
控制台归属判断。

### 实测验证

本项目在 Windows 11 + 米哈游启动器 1.18.0.380 上完成了以下验证，
脚本都在仓库里，可自行复跑：

| 验证项 | 脚本 | 结果 |
|--------|------|------|
| 依赖与 OCR 模型内置 | `selfcheck.py` | 全部通过；PP-OCRv4 模型约 15 MB 随包 |
| OCR 中文按钮识别 | `selfcheck.py` | 「更新游戏」「预下载」「开始游戏」置信度 0.999~1.000 |
| **截图 → OCR → 坐标 → 点击 全链路** | `tests\test_click_loop.py` | 两种截图模式均通过，坐标偏差 ≤ 3 px，点击精准命中 |
| **全部更新编排** | `tests\test_update_all.py` | 启动序列实测为 `[启动器, 绝区零, 原神, 星穹铁道]`，共 **4 次**启动 |
| **界面加载缓冲** | `tests\test_update_all.py` | 冷启动实测等待 1.0 秒，复用实例等待 1.0+3.0=4.0 秒 |
| **无更新时静默** | `tests\test_update_all.py` | 全部目标无更新时推送条数为 0 |
| **各目标独立机器人** | `tests\test_update_all.py` | 只有星穹铁道有更新时，仅星穹铁道群收到消息 |
| 真实启动器识别 | `--action diagnose` | PrintWindow 截 1600×900，以 1.00 置信度识别出「开始游戏」 |
| 启动器探测 | `--detect-launcher` | 注册表命中 `...\miHoYo Launcher\launcher.exe` |
| 启动器关闭 | `LauncherController.stop_game()` | HYP 及全部 HYPHelper 进程被清除，窗口消失 |
| 企业微信推送 | `--test-wechat`（无效 key） | 真实 API 返回 errcode=93000，被优雅捕获并给出明确原因 |
| 新增接口 | `tests\acceptance.py` | `update-all`、`--wechat-map` 及 starrail/genshin/zzz 别名均可用，非法输入被拒绝 |
| 打包产物 | `tests\acceptance.py` | 7 组共 25 项全部通过 |

### 关于 GPU 加速

默认安装 `onnxruntime`（CPU 版）。若想用 GPU，改装 DirectML 版：

```powershell
.\.venv\Scripts\python.exe -m pip uninstall -y onnxruntime
.\.venv\Scripts\python.exe -m pip install onnxruntime-directml
```

程序启动时会自动检测 `DmlExecutionProvider`，可用就切到 GPU，初始化失败也会自动回退 CPU。

> 实测数据（CPU 版，1600×900 启动器窗口）：OCR 初始化 0.35 s，单次识别 0.4~1.8 s，
> 足以支撑 60 秒间隔的轮询。

---

## 常见问题

**Q：识别不到任何按钮，日志里 OCR 行数为 0。**
截图全黑 → 用 `--no-background-screenshot` 改用前台抓屏；或启动器改版换了文案 →
改 `config.json` 的 `buttons`。

**Q：`未找到米哈游启动器路径`。**
用 `--detect-launcher` 看看能不能自动探测；不行就用 `--launcher-path` 手工指定。

**Q：`无法启动米哈游启动器`。**
启动器起来了但没找到窗口。确认窗口标题是 `米哈游启动器`（国际服可能不同），
必要时改 `config.json` 的 `launcher_title_name`。

**Q：读不到某个游戏，日志一直停在等待。**
该游戏页面还没渲染完，适当调大 `--ready-delay` / `--switch-delay`。

**Q：运行期间能继续用电脑吗？**
不建议。程序会模拟鼠标点击，你移动鼠标可能干扰点击位置。

---

## 许可

本项目以 **GNU General Public License v3.0** 发布，见 [LICENSE](LICENSE)。

原因：本项目是 [March7thAssistant](https://github.com/moesnow/March7thAssistant)（GPL-3.0）
的衍生作品，移植了其自动化与推送代码，因此必须沿用同一许可。

这意味着你可以自由使用、修改、再分发，但如果分发修改后的版本，**必须同样以 GPL-3.0
开放源代码并保留原作者署名**。

---

## 免责声明

本项目与米哈游（miHoYo / HoYoverse）无任何隶属关系。程序只模拟人工点击官方启动器的
界面按钮，**不修改、不注入、不读写任何游戏文件或游戏内存**。请自行评估使用风险；
因使用本工具造成的任何后果由使用者自行承担。
