"""生成 README 主视觉预览图（real_data.png）。

用途：把真实的取数结果（若本地配置了有效 Key）或演示数据，
渲染到浅色/深色壁纸上，直观确认「无面板 + 透明热区」的新形态。

与其他预览脚本的区别：
- preview.py      —— 四种状态对照（正常/警告/严重/错误）
- preview_real.py —— 单一真实形态，用于 README 顶部配图

用法:
    python tools/preview_real.py
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig, ConfigStore  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402

OUT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "preview"))
OUT_FILE = os.path.join(OUT_DIR, "real_data.png")

#: 真实取数失败时的演示数据（5h 已用 19% / 7d 已用 29%）
DEMO = (19.0, 29.0)


def build_snapshot():
    """优先用真实 API 数据；取不到则回落到演示数据。"""
    try:
        from mmwatch.api import MiniMaxUsageClient

        store = ConfigStore()
        cfg = store.cfg
        if cfg.api_key:
            client = MiniMaxUsageClient(
                cfg.api_key, region=cfg.region,
                timeout=cfg.timeout, group_id=cfg.group_id,
            )
            snap = client.fetch()
            if snap and not snap.error:
                print("  使用真实 API 数据")
                return snap
        print("  无有效 API 数据，使用演示数据")
    except Exception as exc:  # 网络/鉴权失败均回落到演示数据
        print(f"  真实取数失败（{exc}），使用演示数据")

    used_5h, used_7d = DEMO
    return UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", used_5h, 100 - used_5h,
                             False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", used_7d, 100 - used_7d,
                           False, 1794388698054),
    )


def main():
    app = QApplication(sys.argv)
    os.makedirs(OUT_DIR, exist_ok=True)

    cfg = AppConfig.from_dict({"api_key": "sk-preview", "bar_height": 10,
                               "hit_pad": 16})
    snap = build_snapshot()

    win = BannerWindow(cfg)
    win.update_usage(snap)

    # 画布：壁纸 + 一小块热区示意（虚线框），直观说明"看不见但可点"
    pad = 40
    w = win.width() + pad * 2
    h = win.height() + pad * 2
    canvas = QImage(w, h, QImage.Format.Format_ARGB32)
    canvas.fill(QColor("#F0F0F0"))

    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # 热区示意：虚线矩形标出透明命中范围
    p.setPen(QColor(120, 120, 130, 120))
    hot = p.font()
    p.drawRect(pad - 1, pad - 1, win.width() + 1, win.height() + 1)
    p.setFont(hot)

    p.drawImage(QPoint(pad, pad), win.grab().toImage())
    p.end()

    canvas.save(OUT_FILE)
    print(f"已生成: {OUT_FILE}  ({w}x{h})")
    print(f"  窗口尺寸 {win.width()}x{win.height()}"
          f"（视觉内容 {win._visual_h}px + 热区 {win._hit_pad}px×2）")


if __name__ == "__main__":
    main()
