"""Tkinter 图形界面。

只依赖 Python 标准库的 tkinter，不引入 PySide6 之类的重型 GUI 框架，
保证打包体积和启动速度。

线程模型：耗时操作跑在后台线程，日志与截图通过 ``queue.Queue``
回传到 Tk 主线程（Tk 不是线程安全的，不能跨线程直接操作控件）。
"""

from __future__ import annotations

import io
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from PIL import Image, ImageTk

from . import APP_NAME, GAMES, __version__
from . import config as config_mod
from .config import AppConfig
from .logger import Logger
from .ocr_engine import OCR_MODE_AUTO, dml_available
from .updater import Action, LauncherUpdater
from .wechat import WeChatWorkBot

OCR_MODE_LABELS = {
    "auto": "自动（优先 DirectML GPU）",
    "dml": "DirectML GPU",
    "cpu": "CPU",
}
LABEL_TO_MODE = {v: k for k, v in OCR_MODE_LABELS.items()}

LOG_TAG_COLORS = {
    "DEBUG": "#7f8c8d",
    "INFO": "#000000",
    "WARNING": "#b9770e",
    "ERROR": "#c0392b",
}


class MainWindow:
    """主窗口。"""

    def __init__(self, config: AppConfig, logger: Logger) -> None:
        self.config = config
        self.logger = logger

        self._log_queue: queue.Queue = queue.Queue()
        self._shot_queue: queue.Queue = queue.Queue()
        self._cancel_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._last_shot_bytes: Optional[bytes] = None

        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} v{__version__}")
        self.root.geometry("980x720")
        self.root.minsize(880, 620)

        self._build_ui()

        self.logger.add_listener(self._on_log)
        self.root.after(80, self._drain_queues)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._append_log("INFO", f"{APP_NAME} v{__version__} 已启动")
        self._append_log(
            "INFO",
            "提示：执行前请确保启动器未在下载中；程序会自动切换启动器窗口到前台。",
        )

    # ------------------------------------------------------------ 界面构建
    def _build_ui(self) -> None:
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)

        run_tab = ttk.Frame(notebook)
        settings_tab = ttk.Frame(notebook)
        notebook.add(run_tab, text=" 执行 ")
        notebook.add(settings_tab, text=" 设置 ")

        self._build_run_tab(run_tab)
        self._build_settings_tab(settings_tab)

        self.status_var = tk.StringVar(value="就绪")
        status_bar = ttk.Label(self.root, textvariable=self.status_var, anchor="w", relief="sunken")
        status_bar.pack(fill="x", side="bottom")

    def _build_run_tab(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent)
        top.pack(fill="x", padx=6, pady=6)

        # ---- 操作选择 ----
        action_box = ttk.LabelFrame(top, text="操作")
        action_box.pack(side="left", fill="both", expand=True, padx=(0, 6))

        self.action_var = tk.StringVar(value=Action.UPDATE_GAME.value)
        for action, text in (
            (Action.UPDATE_ALL, "全部更新（启动器 + 每个游戏的预下载/更新）"),
            (Action.UPDATE_LAUNCHER, "只更新米哈游启动器本身"),
            (Action.UPDATE_GAME, "只更新游戏"),
            (Action.PRE_DOWNLOAD, "只预下载游戏"),
        ):
            ttk.Radiobutton(
                action_box,
                text=text,
                value=action.value,
                variable=self.action_var,
                command=self._on_action_changed,
            ).pack(anchor="w", padx=8, pady=2)

        # ---- 游戏选择 ----
        game_box = ttk.LabelFrame(top, text="目标游戏（可多选）")
        game_box.pack(side="left", fill="both", expand=True, padx=(6, 0))

        self.game_vars: dict[str, tk.BooleanVar] = {}
        self.game_checks: dict[str, ttk.Checkbutton] = {}
        for key, meta in GAMES.items():
            var = tk.BooleanVar(value=bool(self.config.games.get(key, True)))
            self.game_vars[key] = var
            check = ttk.Checkbutton(
                game_box,
                text=meta["full_name"],
                variable=var,
                command=self._on_game_toggled,
            )
            check.pack(anchor="w", padx=8, pady=2)
            self.game_checks[key] = check

        # ---- 按钮 ----
        btn_bar = ttk.Frame(parent)
        btn_bar.pack(fill="x", padx=6, pady=(0, 6))

        self.start_btn = ttk.Button(btn_bar, text="开始执行", command=self._on_start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btn_bar, text="停止", command=self._on_stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        self.diagnose_btn = ttk.Button(btn_bar, text="识别测试", command=self._on_diagnose)
        self.diagnose_btn.pack(side="left", padx=6)
        ttk.Button(btn_bar, text="保存截图", command=self._on_save_shot).pack(side="left", padx=6)
        ttk.Button(btn_bar, text="清空日志", command=self._clear_log).pack(side="left", padx=6)

        self.progress = ttk.Progressbar(btn_bar, mode="indeterminate")
        self.progress.pack(side="right", fill="x", expand=True, padx=(12, 0))

        # ---- 日志 + 截图 ----
        body = ttk.Panedwindow(parent, orient="horizontal")
        body.pack(fill="both", expand=True, padx=6, pady=(0, 6))

        log_box = ttk.LabelFrame(body, text="运行日志")
        text_frame = ttk.Frame(log_box)
        text_frame.pack(fill="both", expand=True, padx=4, pady=4)

        self.log_text = tk.Text(text_frame, wrap="word", height=18, state="disabled",
                                font=("Consolas", 9))
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        for level, color in LOG_TAG_COLORS.items():
            self.log_text.tag_configure(level, foreground=color)

        shot_box = ttk.LabelFrame(body, text="截图预览")
        self.shot_label = tk.Label(shot_box, text="（暂无截图）", background="#f0f0f0")
        self.shot_label.pack(fill="both", expand=True, padx=4, pady=4)

        body.add(log_box, weight=3)
        body.add(shot_box, weight=2)

    def _build_settings_tab(self, parent: ttk.Frame) -> None:
        canvas = tk.Canvas(parent, highlightthickness=0)
        scroll = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)

        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        pad = {"padx": 8, "pady": 3}

        # ---------------- 启动器 ----------------
        launcher_box = ttk.LabelFrame(inner, text="米哈游启动器")
        launcher_box.pack(fill="x", padx=8, pady=6)

        row = ttk.Frame(launcher_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="启动器路径", width=16).pack(side="left")
        self.launcher_path_var = tk.StringVar(value=self.config.launcher_path)
        ttk.Entry(row, textvariable=self.launcher_path_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=self._on_browse_launcher).pack(side="left", padx=4)
        ttk.Button(row, text="自动探测", command=self._on_detect_launcher).pack(side="left")

        row = ttk.Frame(launcher_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="窗口标题", width=16).pack(side="left")
        self.title_var = tk.StringVar(value=self.config.launcher_title_name)
        ttk.Entry(row, textvariable=self.title_var, width=28).pack(side="left")
        ttk.Label(row, text="进程名").pack(side="left", padx=(16, 4))
        self.process_var = tk.StringVar(value=self.config.launcher_process_name)
        ttk.Entry(row, textvariable=self.process_var, width=16).pack(side="left")

        # ---------------- 超时与识别 ----------------
        timeout_box = ttk.LabelFrame(inner, text="超时与识别")
        timeout_box.pack(fill="x", padx=8, pady=6)

        row = ttk.Frame(timeout_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="更新游戏超时", width=16).pack(side="left")
        self.game_timeout_var = tk.StringVar(value=str(self.config.update_game_timeout))
        ttk.Spinbox(row, from_=0.5, to=48, increment=0.5, width=8,
                    textvariable=self.game_timeout_var).pack(side="left")
        ttk.Label(row, text="小时").pack(side="left", padx=(4, 20))

        ttk.Label(row, text="启动器更新超时").pack(side="left")
        self.launcher_timeout_var = tk.StringVar(value=str(self.config.launcher_update_timeout))
        ttk.Spinbox(row, from_=5, to=240, increment=5, width=8,
                    textvariable=self.launcher_timeout_var).pack(side="left")
        ttk.Label(row, text="分钟").pack(side="left", padx=4)

        row = ttk.Frame(timeout_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="轮询间隔", width=16).pack(side="left")
        self.poll_var = tk.StringVar(value=str(self.config.poll_interval))
        ttk.Spinbox(row, from_=10, to=600, increment=10, width=8,
                    textvariable=self.poll_var).pack(side="left")
        ttk.Label(row, text="秒").pack(side="left", padx=(4, 20))

        ttk.Label(row, text="OCR 模式").pack(side="left")
        self.ocr_mode_var = tk.StringVar(
            value=OCR_MODE_LABELS.get(self.config.ocr_mode, OCR_MODE_LABELS["auto"])
        )
        ttk.Combobox(row, textvariable=self.ocr_mode_var, state="readonly", width=24,
                     values=list(OCR_MODE_LABELS.values())).pack(side="left", padx=4)

        # 识别前的缓冲时间
        row = ttk.Frame(timeout_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="启动缓冲时间", width=16).pack(side="left")
        self.ready_delay_var = tk.StringVar(value=str(self.config.launcher_ready_delay))
        ttk.Spinbox(row, from_=0, to=30, increment=0.5, width=8,
                    textvariable=self.ready_delay_var).pack(side="left")
        ttk.Label(row, text="秒（启动启动器后等界面加载完再识别）").pack(side="left", padx=(4, 20))

        row = ttk.Frame(timeout_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="切页缓冲时间", width=16).pack(side="left")
        self.switch_delay_var = tk.StringVar(value=str(self.config.launcher_switch_delay))
        ttk.Spinbox(row, from_=0, to=60, increment=0.5, width=8,
                    textvariable=self.switch_delay_var).pack(side="left")
        ttk.Label(
            row,
            text="秒（复用已开着的启动器、切换到另一个游戏页时额外等待）",
        ).pack(side="left", padx=4)

        row = ttk.Frame(timeout_box)
        row.pack(fill="x", **pad)
        self.bg_shot_var = tk.BooleanVar(value=self.config.background_screenshot)
        ttk.Checkbutton(
            row,
            text="使用 PrintWindow 后台截图（启动器被遮挡时仍可识别；部分显卡驱动下可能黑屏）",
            variable=self.bg_shot_var,
        ).pack(anchor="w")

        self.auto_detect_var = tk.BooleanVar(value=self.config.auto_detect_launcher_path)
        ttk.Checkbutton(
            row,
            text="启动器路径无效时自动从注册表 / 运行中的进程探测",
            variable=self.auto_detect_var,
        ).pack(anchor="w")

        dml_text = "可用" if dml_available() else "不可用（当前 onnxruntime 无 DirectML）"
        ttk.Label(timeout_box, text=f"DirectML 状态：{dml_text}", foreground="#555555").pack(
            anchor="w", padx=8, pady=(0, 4)
        )

        # ---------------- 企业微信 ----------------
        wechat_box = ttk.LabelFrame(inner, text="企业微信群机器人推送（可为每个目标配不同的群）")
        wechat_box.pack(fill="x", padx=8, pady=6)

        self.wechat_enable_var = tk.BooleanVar(value=self.config.wechat.enabled)
        ttk.Checkbutton(wechat_box, text="启用企业微信推送", variable=self.wechat_enable_var).pack(
            anchor="w", **pad
        )

        ttk.Label(
            wechat_box,
            text=(
                "每个目标可填各自的 Webhook Key（只填 key= 后面那串）或完整 Webhook 地址；"
                "留空的目标回退使用下面的全局默认。"
            ),
            foreground="#555555",
            wraplength=820,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 4))

        # 全局默认（回退用）
        row = ttk.Frame(wechat_box)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="全局默认", width=12).pack(side="left")
        self.wechat_key_var = tk.StringVar(value=self.config.wechat.key or self.config.wechat.webhook_url)
        ttk.Entry(row, textvariable=self.wechat_key_var).pack(side="left", fill="x", expand=True)

        # 每个目标一行
        self.target_vars: dict[str, tuple[tk.BooleanVar, tk.StringVar]] = {}
        from .config import ALL_TARGETS, TARGET_LABELS, WeChatTarget

        for name in ALL_TARGETS:
            target = self.config.wechat.targets.get(name) or WeChatTarget()
            row = ttk.Frame(wechat_box)
            row.pack(fill="x", **pad)

            enable_var = tk.BooleanVar(value=target.enabled)
            check = ttk.Checkbutton(row, text=TARGET_LABELS[name], variable=enable_var, width=10)
            check.pack(side="left")

            key_var = tk.StringVar(value=target.key or target.webhook_url)
            ttk.Entry(row, textvariable=key_var).pack(side="left", fill="x", expand=True)
            self.target_vars[name] = (enable_var, key_var)

        row = ttk.Frame(wechat_box)
        row.pack(fill="x", **pad)
        self.notify_start_var = tk.BooleanVar(value=self.config.wechat.notify_on_start)
        self.notify_finish_var = tk.BooleanVar(value=self.config.wechat.notify_on_finish)
        self.notify_error_var = tk.BooleanVar(value=self.config.wechat.notify_on_error)
        self.attach_shot_var = tk.BooleanVar(value=self.config.wechat.attach_screenshot)
        ttk.Checkbutton(row, text="开始下载时", variable=self.notify_start_var).pack(side="left")
        ttk.Checkbutton(row, text="完成时", variable=self.notify_finish_var).pack(side="left", padx=8)
        ttk.Checkbutton(row, text="出错时", variable=self.notify_error_var).pack(side="left", padx=8)
        ttk.Checkbutton(row, text="附带截图", variable=self.attach_shot_var).pack(side="left", padx=8)
        ttk.Button(row, text="测试全部推送", command=self._on_test_wechat).pack(side="right")

        ttk.Label(
            wechat_box,
            text=(
                "无更新时不会推送任何消息：只有确实检测到可更新 / 可预下载才会发通知。\n"
                "获取方式：企业微信群 → 右上角「…」→ 群机器人 → 添加机器人 → 复制 Webhook。"
            ),
            foreground="#555555",
            wraplength=820,
            justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 4))

        # ---------------- 保存 ----------------
        ttk.Button(inner, text="保存设置", command=self._on_save_settings).pack(
            anchor="w", padx=8, pady=10
        )

    # ------------------------------------------------------------ 事件处理
    def _on_action_changed(self) -> None:
        """选择「更新启动器」时，游戏勾选无意义，置灰处理。"""
        enabled = self.action_var.get() != Action.UPDATE_LAUNCHER.value
        state = "normal" if enabled else "disabled"
        for check in self.game_checks.values():
            check.configure(state=state)

    def _on_game_toggled(self) -> None:
        self.config.games = {key: bool(var.get()) for key, var in self.game_vars.items()}

    def _on_browse_launcher(self) -> None:
        path = filedialog.askopenfilename(
            title="选择米哈游启动器 launcher.exe",
            filetypes=[("可执行文件", "*.exe"), ("全部文件", "*.*")],
        )
        if path:
            self.launcher_path_var.set(path)

    def _on_detect_launcher(self) -> None:
        self.logger.info("正在探测米哈游启动器路径…")
        path = config_mod.detect_launcher_path(self.process_var.get() or "HYP")
        if path:
            self.launcher_path_var.set(path)
            self.logger.info(f"探测成功：{path}")
        else:
            self.logger.warning("未探测到启动器路径，请手动选择 launcher.exe")
            messagebox.showwarning(APP_NAME, "未探测到米哈游启动器路径，请手动选择。")

    def _collect_settings(self) -> bool:
        """把界面上的设置写回配置对象。返回是否合法。"""
        cfg = self.config
        cfg.launcher_path = self.launcher_path_var.get().strip()
        cfg.launcher_title_name = self.title_var.get().strip() or "米哈游启动器"
        cfg.launcher_process_name = self.process_var.get().strip() or "HYP"
        cfg.ocr_mode = LABEL_TO_MODE.get(self.ocr_mode_var.get(), OCR_MODE_AUTO)
        cfg.background_screenshot = bool(self.bg_shot_var.get())
        cfg.auto_detect_launcher_path = bool(self.auto_detect_var.get())
        cfg.games = {key: bool(var.get()) for key, var in self.game_vars.items()}

        try:
            cfg.update_game_timeout = max(0.1, float(self.game_timeout_var.get()))
            cfg.launcher_update_timeout = max(1.0, float(self.launcher_timeout_var.get()))
            cfg.poll_interval = max(5.0, float(self.poll_var.get()))
            cfg.launcher_ready_delay = max(0.0, float(self.ready_delay_var.get()))
            cfg.launcher_switch_delay = max(0.0, float(self.switch_delay_var.get()))
        except ValueError:
            messagebox.showerror(APP_NAME, "超时/缓冲/轮询间隔必须是数字。")
            return False

        cfg.wechat.enabled = bool(self.wechat_enable_var.get())
        self._apply_webhook_field(cfg.wechat, self.wechat_key_var.get())

        from .config import WeChatTarget

        for name, (enable_var, key_var) in self.target_vars.items():
            target = cfg.wechat.targets.get(name) or WeChatTarget()
            target.enabled = bool(enable_var.get())
            self._apply_webhook_field(target, key_var.get())
            cfg.wechat.targets[name] = target

        cfg.wechat.notify_on_start = bool(self.notify_start_var.get())
        cfg.wechat.notify_on_finish = bool(self.notify_finish_var.get())
        cfg.wechat.notify_on_error = bool(self.notify_error_var.get())
        cfg.wechat.attach_screenshot = bool(self.attach_shot_var.get())
        return True

    @staticmethod
    def _apply_webhook_field(obj, raw: str) -> None:
        """把界面上的单个输入框拆成 key / webhook_url 两个字段。"""
        value = (raw or "").strip()
        if value.lower().startswith("http"):
            obj.webhook_url = value
            obj.key = ""
        else:
            obj.key = value
            obj.webhook_url = ""

    def _on_save_settings(self) -> None:
        if not self._collect_settings():
            return
        if self.config.save():
            self.logger.info(f"设置已保存到 {config_mod.config_path()}")
            messagebox.showinfo(APP_NAME, "设置已保存。")
        else:
            self.logger.error("设置保存失败")
            messagebox.showerror(APP_NAME, "设置保存失败，请检查目录权限。")

    def _on_test_wechat(self) -> None:
        """给每个已配置的目标各发一条测试消息。"""
        if not self._collect_settings():
            return

        from .config import ALL_TARGETS, TARGET_LABELS

        outcomes: list[tuple[str, bool]] = []
        for name in ALL_TARGETS:
            resolved = self.config.wechat.resolve(name)
            if not resolved.configured:
                continue
            bot = WeChatWorkBot(
                key=resolved.key,
                webhook_url=resolved.webhook_url,
                logger=self.logger,
            )
            ok = bot.send(
                f"【测试】{TARGET_LABELS[name]}",
                "米游启动器更新助手推送测试 ✅",
            )
            outcomes.append((TARGET_LABELS[name], ok))

        if not outcomes:
            messagebox.showwarning(APP_NAME, "还没有配置任何机器人，请先填写 Webhook Key。")
            return

        lines = "\n".join(f"{'✅' if ok else '❌'} {label}" for label, ok in outcomes)
        if all(ok for _, ok in outcomes):
            messagebox.showinfo(APP_NAME, "测试推送已发送：\n" + lines)
        else:
            messagebox.showerror(APP_NAME, "部分推送失败，请检查 Key 与网络：\n" + lines)

    # ------------------------------------------------------------ 执行流程
    def _on_start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return

        if not self._collect_settings():
            return
        self.config.save()

        action = Action(self.action_var.get())
        games = [key for key, var in self.game_vars.items() if var.get()]

        if action is not Action.UPDATE_LAUNCHER and not games:
            messagebox.showwarning(APP_NAME, "请至少勾选一个游戏。")
            return

        self._cancel_event.clear()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress.start(12)
        self.status_var.set("执行中…")

        self._worker = threading.Thread(
            target=self._run_worker, args=(action, games), daemon=True
        )
        self._worker.start()

    def _run_worker(self, action: Action, games: list[str]) -> None:
        try:
            updater = LauncherUpdater(
                config=self.config,
                logger=self.logger,
                cancel_event=self._cancel_event,
                screenshot_callback=lambda data: self._shot_queue.put(data),
            )
            if updater.ocr.initialized:
                self.logger.info(
                    "OCR 引擎：" + ("DirectML GPU" if updater.ocr.using_dml else "CPU")
                )
            else:
                self.logger.info("OCR 引擎将在首次识别时初始化")
            updater.run(action, games)
        except Exception as exc:
            self.logger.error(f"执行过程中出现未捕获的异常：{exc}")
        finally:
            self.root.after(0, self._on_worker_done)

    def _on_worker_done(self) -> None:
        self.progress.stop()
        self.start_btn.configure(state="normal")
        self.diagnose_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.status_var.set("已取消" if self._cancel_event.is_set() else "就绪")
        self.logger.info("任务线程已结束")

    def _on_diagnose(self) -> None:
        """识别测试：只截图 OCR，不点击任何按钮。"""
        if self._worker is not None and self._worker.is_alive():
            return
        if not self._collect_settings():
            return
        self.config.save()

        game = next((key for key, var in self.game_vars.items() if var.get()), None)
        self._cancel_event.clear()
        self.start_btn.configure(state="disabled")
        self.diagnose_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress.start(12)
        self.status_var.set("识别测试中…")

        self._worker = threading.Thread(target=self._run_diagnose, args=(game,), daemon=True)
        self._worker.start()

    def _run_diagnose(self, game) -> None:
        try:
            updater = LauncherUpdater(
                config=self.config,
                logger=self.logger,
                cancel_event=self._cancel_event,
                screenshot_callback=lambda data: self._shot_queue.put(data),
            )
            updater.diagnose(game)
        except Exception as exc:
            self.logger.error(f"识别测试出错：{exc}")
        finally:
            self.root.after(0, self._on_worker_done)

    def _on_stop(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._cancel_event.set()
            self.status_var.set("正在停止…")
            self.logger.warning("已请求停止，正在等待当前步骤结束…")

    def _on_save_shot(self) -> None:
        data = self._last_shot_bytes
        if not data:
            messagebox.showinfo(APP_NAME, "当前没有可保存的截图。")
            return
        from datetime import datetime

        target = filedialog.asksaveasfilename(
            title="保存截图",
            defaultextension=".png",
            initialfile=f"launcher_{datetime.now():%Y%m%d_%H%M%S}.png",
            filetypes=[("PNG 图片", "*.png")],
        )
        if not target:
            return
        try:
            with open(target, "wb") as handle:
                handle.write(data)
            self.logger.info(f"截图已保存：{target}")
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"保存失败：{exc}")

    # ------------------------------------------------------------ 队列刷新
    def _on_log(self, level: str, message: str) -> None:
        self._log_queue.put((level, message))

    def _drain_queues(self) -> None:
        try:
            while True:
                level, message = self._log_queue.get_nowait()
                self._append_log(level, message)
        except queue.Empty:
            pass

        try:
            while True:
                data = self._shot_queue.get_nowait()
                self._update_shot(data)
        except queue.Empty:
            pass

        self.root.after(80, self._drain_queues)

    def _append_log(self, level: str, message: str) -> None:
        from datetime import datetime

        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{datetime.now():%H:%M:%S}] {message}\n", level)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _update_shot(self, data: bytes) -> None:
        self._last_shot_bytes = data
        try:
            image = Image.open(io.BytesIO(data))
            box_w = max(240, self.shot_label.winfo_width() - 12)
            box_h = max(180, self.shot_label.winfo_height() - 12)
            image.thumbnail((box_w, box_h), Image.LANCZOS)
            self._photo = ImageTk.PhotoImage(image)
            self.shot_label.configure(image=self._photo, text="")
        except Exception as exc:
            self.logger.debug(f"截图预览失败：{exc}")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ---------------------------------------------------------------- 运行
    def _on_close(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            if not messagebox.askokcancel(APP_NAME, "任务仍在运行，确定要退出吗？"):
                return
            self._cancel_event.set()
        try:
            self.config.save()
        except Exception:
            pass
        self.logger.close()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def run_gui(config: AppConfig, logger: Logger) -> None:
    """启动图形界面。"""
    MainWindow(config, logger).run()
