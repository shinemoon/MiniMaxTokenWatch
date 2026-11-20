"""MiniMax Token Plan 用量监控 —— 程序入口。

功能：两条透明置顶 banner 常驻桌面，实时显示 5 小时窗口与每周窗口的额度消耗。

用法：
    python main.py
打包：
    pyinstaller --noconfirm --onefile --windowed --name MiniMaxTokenWatch main.py
"""

from __future__ import annotations

import os
import sys

# 允许以源码方式直接运行（把 src 加入模块搜索路径）
_ROOT = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(_ROOT, "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402


def _setup_console_encoding() -> None:
    """让命令行开关的中文输出在 Windows 控制台正确显示。

    --windowed 打包的程序默认 stdout 使用 ANSI 代码页（GBK），
    在 UTF-8 控制台下会显示乱码。这里显式切到 UTF-8。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main() -> int:
    # 高 DPI 支持：Qt 6 默认已启用按屏幕缩放，此处无需再设置
    # （AA_EnableHighDpiScaling / AA_UseHighDpiPixmaps 在 Qt6 已废弃）。

    _setup_console_encoding()
    argv = sys.argv[1:]

    # ---- 命令行开关（不启动 GUI）----
    # 这些开关让用户可以静默管理开机自启，也便于自动化验证。
    if "--register-autostart" in argv:
        from mmwatch import autostart
        ok = autostart.set_autostart(True)
        print("开机自启已注册" if ok else "开机自启注册失败")
        return 0 if ok else 1
    if "--unregister-autostart" in argv:
        from mmwatch import autostart
        ok = autostart.set_autostart(False)
        print("开机自启已取消" if ok else "开机自启取消失败")
        return 0 if ok else 1
    if "--version" in argv:
        from mmwatch import __version__
        print(f"MiniMaxTokenWatch {__version__}")
        return 0
    if "--help" in argv or "-h" in argv:
        print(
            "MiniMaxTokenWatch —— MiniMax Token Plan 用量桌面监控\n\n"
            "用法：\n"
            "  MiniMaxTokenWatch.exe                 启动应用（托盘常驻）\n"
            "  MiniMaxTokenWatch.exe --register-autostart    注册开机自启\n"
            "  MiniMaxTokenWatch.exe --unregister-autostart  取消开机自启\n"
            "  MiniMaxTokenWatch.exe --version         显示版本号\n"
            "  MiniMaxTokenWatch.exe --help            显示本帮助\n"
        )
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName("MiniMaxTokenWatch")
    app.setOrganizationName("MiniMaxTokenWatch")
    # 关闭最后一个窗口时不退出（托盘常驻）
    app.setQuitOnLastWindowClosed(False)

    store = ConfigStore()
    # 首次运行即写入默认配置，便于用户查看与修改
    store.save()

    controller = Controller(app, store)
    # 保持 controller 引用，避免被垃圾回收
    app._mmwatch_controller = controller  # type: ignore[attr-defined]

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
