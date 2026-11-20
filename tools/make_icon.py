"""生成应用图标 assets/icon.ico（多尺寸）与 assets/icon.png。

图案：深色圆角底 + 绿色/橙色双色环形仪表，中心带白色刻度。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

ASSETS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "assets"))
ICO = os.path.join(ASSETS, "icon.ico")
PNG = os.path.join(ASSETS, "icon.png")

SIZES = [16, 24, 32, 48, 64, 128, 256]


def render_icon(size: int) -> QPixmap:
    """绘制单尺寸图标。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    s = size / 256.0

    # 圆角底板
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#1B1B1F"))
    p.drawRoundedRect(QRectF(8 * s, 8 * s, 240 * s, 240 * s), 54 * s, 54 * s)

    inset = 46 * s
    arc_rect = QRectF(inset, inset, size - 2 * inset, size - 2 * inset)

    # 轨道底色
    p.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(QColor(58, 58, 66), 22 * s)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawArc(arc_rect, 0, 360 * 16)

    # 已用部分（绿色 270 度）
    pen = QPen(QColor("#30A46C"), 22 * s)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawArc(arc_rect, 90 * 16, 270 * 16)

    # 剩余部分（橙色 90 度）
    pen = QPen(QColor("#F5A524"), 22 * s)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawArc(arc_rect, 0, 90 * 16)

    # 中心刻度点
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#F0F0F4"))
    p.drawEllipse(QRectF(118 * s, 118 * s, 20 * s, 20 * s))

    p.end()
    return pm


def main():
    app = QApplication(sys.argv)
    os.makedirs(ASSETS, exist_ok=True)

    # 保存 256px PNG
    render_icon(256).save(PNG, "PNG")
    print(f"已生成: {PNG}")

    # 用 Pillow 组装多尺寸 ICO
    from PIL import Image  # noqa: E402
    import tempfile  # noqa: E402

    images = []
    with tempfile.TemporaryDirectory() as td:
        for s in SIZES:
            path = os.path.join(td, f"icon_{s}.png")
            render_icon(s).save(path, "PNG")
            images.append(Image.open(path).convert("RGBA"))

        images[-1].save(ICO, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"已生成: {ICO} (尺寸: {SIZES})")


if __name__ == "__main__":
    main()
