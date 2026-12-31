"""图纸 → 图片: 打开 PDF / 图片, 按需要的清晰度截一块, 切成有重叠的小块。

坐标一律用「整张图宽高 0~1」的比例, 换清晰度不用换算。
整张施工图缩到模型能收的尺寸, 小字就糊了 (12/31 实测准确率 0~40%), 所以必须切块。
"""
from __future__ import annotations

import base64
import io
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
#: 小块边长 = 图纸短边的这个比例。A1 上约 20 cm, 3 mm 高的字缩到 1500 像素后还有 20 像素高
TILE = {"plan": 0.33, "beam": 0.27}
OVERLAP = 0.06


class Drawing:
    def __init__(self, path: str):
        self.path = Path(path).expanduser()
        if not self.path.is_file():
            raise ValueError(f"找不到图纸文件: {self.path}")
        ext = self.path.suffix.lower()
        self._pdf = self._img = None
        if ext == ".pdf":
            import pypdfium2 as pdfium  # noqa: PLC0415
            self._pdf = pdfium.PdfDocument(str(self.path))
            self.pages = len(self._pdf)
        elif ext in IMAGE_EXTS:
            from PIL import Image  # noqa: PLC0415
            old, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, 400_000_000  # A0 扫描件会超默认上限
            try:
                self._img = Image.open(self.path).convert("RGB")
            finally:
                Image.MAX_IMAGE_PIXELS = old
            self.pages = 1
        elif ext in {".dwg", ".dxf"}:
            raise ValueError("DWG / DXF 读不了, 请先在 CAD 里打印成 PDF (一张图纸一页)")
        else:
            raise ValueError(f"不支持 {ext} 文件, 请给 PDF 或图片")

    def size(self, page: int) -> tuple[float, float]:
        if self._img is not None:
            return self._img.size
        p = self._pdf[page - 1]
        try:
            return p.get_size()
        finally:
            p.close()

    def crop(self, page: int, box, long_px: int):
        """截 box (l,t,r,b 比例) 这一块, 长边缩放到 long_px 像素。"""
        w, h = self.size(page)
        l, t, r, b = (min(1.0, max(0.0, v)) for v in box)
        bw, bh = max((r - l) * w, 1e-6), max((b - t) * h, 1e-6)
        scale = long_px / max(bw, bh)
        if self._img is not None:
            from PIL import Image  # noqa: PLC0415
            im = self._img.crop((int(l * w), int(t * h), max(int(l * w) + 1, int(r * w)), max(int(t * h) + 1, int(b * h))))
            # 图片放大不会更清楚, 最多放大 2 倍
            scale = min(scale, 2.0)
            return im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        p = self._pdf[page - 1]
        try:
            return p.render(scale=scale, crop=(l * w, (1 - b) * h, (1 - r) * w, t * h)).to_pil().convert("RGB")
        finally:
            p.close()

    def close(self) -> None:
        if self._pdf is not None:
            self._pdf.close()


def tiles(size: tuple[float, float], frac: float) -> list[tuple[float, float, float, float]]:
    """整张图切成边长 = 短边 × frac 的方块, 相邻重叠 OVERLAP。"""
    w, h = size
    side = min(w, h) * frac
    step = side - min(w, h) * OVERLAP

    def starts(total: float) -> list[float]:
        if side >= total:
            return [0.0]
        n = max(1, -(-(total - side) // step))
        return [i * (total - side) / n for i in range(int(n) + 1)]

    return [(x / w, y / h, min(1.0, (x + side) / w), min(1.0, (y + side) / h)) for y in starts(h) for x in starts(w)]


def is_blank(im) -> bool:
    """几乎没有墨迹的块不用问模型。"""
    g = im.convert("L")
    g.thumbnail((400, 400))
    hist = g.histogram()
    return sum(hist[:170]) < 0.0015 * g.width * g.height


def whiten(im, box, holes):
    """把 holes (整张图比例坐标) 里的内容涂白 —— 图签有单位和项目名, 算量用不着, 不发给模型。"""
    from PIL import ImageDraw  # noqa: PLC0415
    l, t, r, b = box
    d = ImageDraw.Draw(im)
    for hl, ht, hr, hb in holes:
        x0, x1 = (max(hl, l) - l) / (r - l) * im.width, (min(hr, r) - l) / (r - l) * im.width
        y0, y1 = (max(ht, t) - t) / (b - t) * im.height, (min(hb, b) - t) / (b - t) * im.height
        if x1 > x0 and y1 > y0:
            d.rectangle((x0, y0, x1, y1), fill="white")
    return im


def data_url(im) -> str:
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
