"""条码识别模块：从图片中识别 EAN-13 / ISBN 条码。

依赖: pyzbar, Pillow。
macOS 下需要先 `brew install zbar`，linux 下 `apt install libzbar0`。
"""

from dataclasses import dataclass
from typing import List, Optional

try:
    from pyzbar import pyzbar
    from pyzbar.pyzbar import ZBarSymbol
    _PYZBAR_AVAILABLE = True
except Exception:  # pragma: no cover
    pyzbar = None
    ZBarSymbol = None
    _PYZBAR_AVAILABLE = False

from PIL import Image, ImageEnhance, ImageFilter


@dataclass
class BarcodeResult:
    data: str
    type: str


class BarcodeReader:
    """识别图片中的条码，默认只关注 EAN13/ISBN 常见格式。

    针对模糊/反光图像：会依次尝试多种预处理策略，
    并对 pyzbar 内部的空指针/解码异常做保护。
    """

    def __init__(self, symbols: Optional[List[str]] = None):
        """symbols: 允许的条码类型，None 表示全部。例如 ['EAN13']。"""
        if not _PYZBAR_AVAILABLE:
            raise RuntimeError(
                "pyzbar 未安装或系统缺少 zbar 动态库。"
                "macOS: `brew install zbar` 后 `pip install pyzbar`；"
                "Linux: `apt install libzbar0`。"
            )
        self.allowed_symbols = symbols

    # ------------------------------------------------------------------
    # 公共 API
    # ------------------------------------------------------------------
    def read(self, image_path: str) -> Optional[BarcodeResult]:
        try:
            img = Image.open(image_path)
        except Exception as e:
            print(f"[条码识别] 无法打开图片 {image_path}: {e}")
            return None

        # 依次尝试多种预处理策略，直到识别出有效条码
        for strategy in self._preprocess_strategies():
            try:
                processed = strategy(img)
            except Exception as e:
                print(f"[条码识别] 预处理策略失败: {e}")
                continue

            results = self._safe_decode(processed)
            if results:
                chosen = results[0]
                print(f"[条码识别] 识别到 {chosen.type}: {chosen.data}")
                return chosen

        print(f"[条码识别] 未在 {image_path} 中识别到条码。")
        return None

    # ------------------------------------------------------------------
    # 预处理策略（逐步增强）
    # ------------------------------------------------------------------
    def _preprocess_strategies(self):
        return [
            lambda im: im,
            self._to_gray,
            self._enhance_contrast,
            self._sharpen,
            self._contrast_then_sharpen,
        ]

    @staticmethod
    def _to_gray(img: Image.Image) -> Image.Image:
        if img.mode != "L":
            return img.convert("L")
        return img

    @staticmethod
    def _enhance_contrast(img: Image.Image, factor: float = 2.0) -> Image.Image:
        base = img.convert("L") if img.mode != "L" else img
        return ImageEnhance.Contrast(base).enhance(factor)

    @staticmethod
    def _sharpen(img: Image.Image) -> Image.Image:
        base = img.convert("L") if img.mode != "L" else img
        return base.filter(ImageFilter.SHARPEN)

    @staticmethod
    def _contrast_then_sharpen(img: Image.Image) -> Image.Image:
        base = img.convert("L") if img.mode != "L" else img
        step1 = ImageEnhance.Contrast(base).enhance(2.0)
        step2 = ImageEnhance.Sharpness(step1).enhance(2.0)
        return step2.filter(ImageFilter.SHARPEN)

    # ------------------------------------------------------------------
    # 解码
    # ------------------------------------------------------------------
    def _safe_decode(self, img: Image.Image) -> List[BarcodeResult]:
        """对 pyzbar 解码进行完整的异常保护，避免底层空指针向上冒泡。"""
        if img is None:
            return []

        symbol_set = None
        if self.allowed_symbols:
            symbol_set = [
                getattr(ZBarSymbol, s)
                for s in self.allowed_symbols
                if ZBarSymbol is not None and hasattr(ZBarSymbol, s)
            ]
            if not symbol_set:
                symbol_set = None

        try:
            raw = pyzbar.decode(img, symbols=symbol_set)
        except Exception as e:
            print(f"[条码识别] pyzbar 解码异常: {e}")
            return []

        out: List[BarcodeResult] = []
        for r in raw or []:
            try:
                data = r.data.decode("utf-8")
            except (UnicodeDecodeError, AttributeError):
                try:
                    data = r.data.decode("latin-1", errors="ignore")
                except Exception:
                    continue
            rtype = getattr(r, "type", "UNKNOWN")
            if not data:
                continue
            out.append(BarcodeResult(data=data, type=rtype))
        return out
