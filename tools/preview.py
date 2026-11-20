"""生成进度条视觉预览图，用于人工核对视觉效果。

在浅色、深色两种壁纸上分别渲染，验证无底板形态下轨道与填充的可读性。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402

OUT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "preview"))


def make_snapshot(used_interval, used_weekly):
    return UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", used_interval, 100 - used_interval,
                             False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", used_weekly, 100 - used_weekly,
                           False, 1794388698054),
    )


def render_on_wallpaper(win, bg):
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    img.fill(bg)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()
    return img


def main():
    app = QApplication(sys.argv)
    os.makedirs(OUT_DIR, exist_ok=True)

    cfg = AppConfig.from_dict({"api_key": "sk-test"})

    scenarios = [
        ("正常 (5h 30% / 7d 12%)", make_snapshot(30.0, 12.0)),
        ("警告 (5h 85% / 7d 60%)", make_snapshot(85.0, 60.0)),
        ("严重 (5h 97% / 7d 88%)", make_snapshot(97.0, 88.0)),
        ("错误状态", None),
    ]

    for bg_name, bg in (("浅色", QColor("#F0F0F0")), ("深色", QColor("#1E1E22"))):
        rows = []
        for name, snap in scenarios:
            win = BannerWindow(cfg)
            if snap is None:
                win.update_error("API Key 无效或无权访问", "auth")
            else:
                win.update_usage(snap)
            rows.append((name, win))

        w = max(b.width() for _, b in rows) + 220
        h = sum(b.height() + 18 for _, b in rows) + 46
        canvas = QImage(w, h, QImage.Format.Format_ARGB32)
        canvas.fill(bg)

        p = QPainter(canvas)
        f = QFont("Microsoft YaHei UI", 10)
        p.setFont(f)
        label_color = QColor("#555555" if bg_name == "浅色" else "#BBBBBB")
        p.setPen(label_color)
        p.drawText(QPoint(16, 24), f"MiniMax Token Watch — 进度条（无面板）")
        y = 40
        for name, win in rows:
            p.setPen(label_color)
            p.drawText(QPoint(16, y + win.height() // 2 + 4), f"name")
            p.drawImage(QPoint(200, y), render_on_wallpaper(win, bg))
            y += win.height() + 18
        p.end()

        path = os.path.join(OUT_DIR, f"preview_{bg_name}.png")
        canvas.save(path)
        print(f"已生成: {path}  ({w}x{h})")


if __name__ == "__main__":
    main()
