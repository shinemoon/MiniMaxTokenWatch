"""入口测试：验证 main.py 的启动路径不抛异常。

这层测试专门覆盖"只有真正执行 main() 才会暴露"的问题
（例如 QApplication.setAttribute 传枚举而非字符串）。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main as entry  # noqa: E402


def test_attribute_enum():
    """setAttribute 必须接受枚举参数（传字符串会抛 TypeError）。

    在独立子进程中运行，避免 QApplication 单例污染后续测试。
    """
    import subprocess
    code = (
        "import os,sys;"
        "os.environ['QT_QPA_PLATFORM']='offscreen';"
        "sys.path.insert(0, r'%s');"
        "from PySide6.QtCore import Qt;"
        "from PySide6.QtWidgets import QApplication;"
        "app=QApplication([]);"
        "QApplication.setAttribute(Qt.ApplicationAttribute.AA_EnableHighDpiScaling, True);"
        "QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps, True);"
        "print('ATTR_OK')"
    ) % os.path.join(os.path.dirname(__file__), "..", "src").replace("\\", "\\\\")

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert "ATTR_OK" in proc.stdout, \
        f"setAttribute 枚举调用失败: {proc.stdout} {proc.stderr}"
    print("  [OK] setAttribute 枚举参数可用")


def test_main_construction():
    """验证 main() 的初始化流程可完整跑通（拦截 app.exec 阻塞）。

    注意：main() 内部会自行创建 QApplication，因此这里不能预先创建实例。
    """
    from PySide6.QtWidgets import QApplication

    # 确保没有已存在的实例
    assert QApplication.instance() is None, "测试开始前不应存在 QApplication 实例"

    called = {"n": 0}
    real_qapp = QApplication
    created = {}

    class _PatchedQApp(real_qapp):
        """仅拦截 exec()，其余行为（含静态 setAttribute）保持不变。"""
        def exec(self):
            called["n"] += 1
            return 0

    # 只替换构造入口，保留 QApplication 类本身供 setAttribute 等静态调用
    entry.QApplication = _PatchedQApp
    try:
        rc = entry.main()
    finally:
        entry.QApplication = real_qapp

    assert rc == 0, f"main() 返回值应为 0，实际 {rc}"
    assert called["n"] == 1, "app.exec 未被调用"
    print("  [OK] main() 启动流程完整跑通")

    # 清理：停止定时器与线程池，关闭托盘与 banner
    app = QApplication.instance()
    ctrl = getattr(app, "_mmwatch_controller", None)
    assert ctrl is not None, "controller 未被保留引用"
    ctrl._timer.stop()
    ctrl._pool.clear()
    ctrl.tray.hide()
    ctrl.banners.close_all()
    print("  [OK] 资源清理完成")


def main_test():
    print("入口测试")
    test_attribute_enum()
    test_main_construction()
    print("入口测试全部通过 ✔")


if __name__ == "__main__":
    main_test()
