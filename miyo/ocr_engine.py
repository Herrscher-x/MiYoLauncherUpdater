"""RapidOCR 封装。

移植自 March7thAssistant ``module/ocr/ocr.py``，保留其经过调优的识别参数：

===========================  ==========================================
``Global.use_cls``           ``False``（不做方向分类，启动器界面都是正向文字）
``Global.min_height``        ``155``（矮图直接走识别，跳过检测）
``Det/Rec.model_type``       ``MOBILE``
``Det.ocr_version``          ``PPOCRV4``
``Det.lang_type``            ``CH``
===========================  ==========================================

去掉了原实现里与启动器场景无关的部分：OpenVINO 引擎、文本替换表、
周期性 full GC 调优、DML 超时自动降级等。
"""

from __future__ import annotations

import gc
import time
from typing import Any, Optional, Sequence

import numpy as np
from PIL import Image

from .logger import Logger

OCR_MODE_AUTO = "auto"
OCR_MODE_CPU = "cpu"
OCR_MODE_DML = "dml"

OCR_MODES = (OCR_MODE_AUTO, OCR_MODE_CPU, OCR_MODE_DML)


def dml_available() -> bool:
    """当前 onnxruntime 是否带 DirectML 执行提供程序。"""
    try:
        import onnxruntime as ort

        return "DmlExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


def _build_params(use_dml: bool, log_level: str) -> dict:
    from rapidocr import EngineType, LangDet, ModelType, OCRVersion

    engine = EngineType.ONNXRUNTIME
    return {
        "Global.use_cls": False,
        "Global.min_height": 155,
        "Global.log_level": log_level,
        "EngineConfig.onnxruntime.use_dml": use_dml,
        "Det.lang_type": LangDet.CH,
        "Det.ocr_version": OCRVersion.PPOCRV4,
        "Cls.ocr_version": OCRVersion.PPOCRV4,
        "Rec.ocr_version": OCRVersion.PPOCRV4,
        "Det.model_type": ModelType.MOBILE,
        "Rec.model_type": ModelType.MOBILE,
        "Det.engine_type": engine,
        "Cls.engine_type": engine,
        "Rec.engine_type": engine,
    }


class OcrEngine:
    """对 RapidOCR 的轻量封装，按需懒加载。

    参数:
        mode:      ``auto`` / ``cpu`` / ``dml``。``auto`` 在 DML 可用时用 GPU。
        log_level: 传给 RapidOCR 的日志级别。
    """

    def __init__(
        self,
        mode: str = OCR_MODE_AUTO,
        log_level: str = "error",
        logger: Optional[Logger] = None,
    ) -> None:
        self.mode = mode if mode in OCR_MODES else OCR_MODE_AUTO
        self.log_level = log_level
        self.logger = logger
        self._engine: Any = None
        self._use_dml = False
        self._init_error: Optional[str] = None
        self.total_time = 0.0
        self.count = 0

    # ------------------------------------------------------------ 生命周期
    @property
    def initialized(self) -> bool:
        return self._engine is not None

    @property
    def using_dml(self) -> bool:
        return self._use_dml

    @property
    def init_error(self) -> Optional[str]:
        return self._init_error

    def ensure(self, force_cpu: bool = False) -> None:
        """创建 RapidOCR 实例（幂等）。"""
        if self._engine is not None:
            return
        if self._init_error is not None and not force_cpu:
            raise RuntimeError(f"OCR 初始化此前已失败：{self._init_error}")

        if self.mode == OCR_MODE_DML and not force_cpu:
            use_dml = dml_available()
        elif self.mode == OCR_MODE_CPU or force_cpu:
            use_dml = False
        else:  # auto
            use_dml = dml_available()

        try:
            from rapidocr import RapidOCR

            start = time.monotonic()
            params = _build_params(use_dml, self.log_level)
            self._engine = RapidOCR(params=params)
            self._use_dml = use_dml
            self._init_error = None
            if self.logger:
                self.logger.info(
                    f"OCR 初始化完成（引擎=ONNXRuntime，"
                    f"{'DirectML GPU' if use_dml else 'CPU'}，"
                    f"耗时 {time.monotonic() - start:.2f}s）"
                )
        except Exception as exc:
            # DML 初始化失败时回退到 CPU 再试一次
            if use_dml:
                if self.logger:
                    self.logger.warning(f"DirectML 初始化失败（{exc}），回退 CPU 重试")
                try:
                    from rapidocr import RapidOCR

                    self._engine = RapidOCR(params=_build_params(False, self.log_level))
                    self._use_dml = False
                    self._init_error = None
                    if self.logger:
                        self.logger.info("OCR 已回退到 CPU 模式")
                    return
                except Exception as exc2:
                    self._init_error = str(exc2)
            else:
                self._init_error = str(exc)

            if self.logger:
                self.logger.error(f"OCR 初始化失败：{self._init_error}")
            raise RuntimeError(f"OCR 初始化失败：{self._init_error}")

    def release(self) -> None:
        """释放 OCR 实例，回收内存。"""
        if self._engine is not None:
            self._engine = None
            gc.collect()
            if self.logger:
                self.logger.debug("OCR 资源已释放")

    # ---------------------------------------------------------------- 识别
    def _infer(self, image) -> list:
        self.ensure()
        result = self._engine(image)
        if result is None:
            return []
        try:
            rows = result.to_json()
        except Exception:
            rows = None

        if rows is None:
            # 兼容不支持 to_json 的版本，退回原生属性
            boxes = getattr(result, "boxes", None)
            txts = getattr(result, "txts", None)
            scores = getattr(result, "scores", None)
            if boxes is None or txts is None:
                return []
            scores = scores if scores is not None else [0.0] * len(txts)
            return [
                [list(box), (txt, float(score))]
                for box, txt, score in zip(boxes, txts, scores)
            ]

        if not rows:
            return []
        return [
            [item["box"], (item["txt"], float(item.get("score", 0.0)))]
            for item in rows
            if "box" in item and "txt" in item
        ]

    def recognize_multi_lines(self, image) -> list:
        """多行识别。

        返回 ``[[box, (text, score)], ...]``，``box`` 为四个角点坐标
        ``[[x0,y0],[x1,y1],[x2,y2],[x3,y3]]``；无文字时返回空列表。
        """
        if isinstance(image, Image.Image):
            image = np.array(image)

        start = time.monotonic()
        try:
            rows = self._infer(image)
        except Exception as exc:
            if self.logger:
                self.logger.error(f"OCR 识别失败：{exc}")
            return []
        finally:
            elapsed = time.monotonic() - start
            self.total_time += elapsed
            self.count += 1

        if self.logger:
            self.logger.debug(
                f"OCR 识别 {len(rows)} 行，耗时 {elapsed:.2f}s"
                + (f"，内容：{[r[1][0] for r in rows]}" if rows else "")
            )
        return rows

    def recognize_single_line(
        self,
        image,
        blacklist: Optional[Sequence[str]] = None,
    ) -> Optional[tuple[str, float]]:
        """识别单行文本，返回 ``(text, score)``。"""
        rows = self.recognize_multi_lines(image)
        for _, (text, score) in rows:
            if not blacklist or all(char != text for char in blacklist):
                return text, score
        return None
