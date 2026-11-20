"""PyInstaller 打包脚本：生成单文件、无控制台窗口的 exe。

用法：
    python build.py                 # 正常打包
    python build.py --clean         # 清理后重新打包
    python build.py --outdir dist_new # 输出到其他目录（目标 exe 正在运行时用）

产物：dist/MiniMaxTokenWatch.exe
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
NAME = "MiniMaxTokenWatch"


def clean() -> None:
    for d in ("build", "dist"):
        p = os.path.join(ROOT, d)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
            print(f"已清理 {d}/")
    spec = os.path.join(ROOT, f"{NAME}.spec")
    if os.path.exists(spec):
        os.remove(spec)
        print(f"已清理 {NAME}.spec")


def build(outdir: str = "dist") -> int:
    icon = os.path.join(ROOT, "assets", "icon.ico")
    sep = ";" if os.name == "nt" else ":"
    out_path = os.path.join(ROOT, outdir)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onefile",           # 单文件 exe
        "--windowed",          # 无控制台窗口
        "--name", NAME,
        "--icon", icon,
        "--distpath", out_path,
        "--workpath", os.path.join(ROOT, "build"),
        "--specpath", ROOT,
        "--add-data", f"{os.path.join(ROOT, 'assets')}{sep}assets",
        # 排除用不到的大依赖，显著减小体积
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
        "--exclude-module", "numpy",
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtWebEngineWidgets",
        "--exclude-module", "PySide6.Qt3DCore",
        "--exclude-module", "PySide6.QtMultimedia",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.QtQml",
        "--exclude-module", "PySide6.QtCharts",
        "--exclude-module", "PySide6.QtDataVisualization",
        "--exclude-module", "PySide6.QtPdf",
        "--exclude-module", "PySide6.QtDesigner",
        "--exclude-module", "PySide6.QtHelp",
        "--exclude-module", "PySide6.QtSql",
        "--exclude-module", "PySide6.QtTest",
        "--exclude-module", "PySide6.QtBluetooth",
        "--exclude-module", "PySide6.QtNetworkAuth",
        "--exclude-module", "PySide6.QtRemoteObjects",
        "--exclude-module", "PySide6.QtScxml",
        "--exclude-module", "PySide6.QtSensors",
        "--exclude-module", "PySide6.QtSerialPort",
        "--exclude-module", "PySide6.QtSpatialAudio",
        "--exclude-module", "PySide6.QtTextToSpeech",
        "--exclude-module", "PySide6.QtWebChannel",
        "--exclude-module", "PySide6.QtWebSockets",
        "--exclude-module", "PySide6.QtXml",
        "--exclude-module", "PySide6.QtOpenGL",
        "--exclude-module", "PySide6.QtOpenGLWidgets",
        "--exclude-module", "PySide6.QtPositioning",
        "--exclude-module", "PySide6.QtSql",
        "--exclude-module", "PIL",
        "--exclude-module", "pytest",
        "--exclude-module", "setuptools",
        "--exclude-module", "pip",
        "--hidden-import", "mmwatch",
        "--paths", os.path.join(ROOT, "src"),
        os.path.join(ROOT, "main.py"),
    ]

    print("执行打包命令…")
    print(" ".join(cmd[:12]), "…\n")
    proc = subprocess.run(cmd, cwd=ROOT)
    if proc.returncode != 0:
        print("\n打包失败")
        return proc.returncode

    exe = os.path.join(out_path, f"{NAME}.exe")
    if os.path.exists(exe):
        size_mb = os.path.getsize(exe) / (1024 * 1024)
        print(f"\n打包完成: {exe}  ({size_mb:.1f} MB)")
        return 0
    print("\n打包结束但未找到 exe")
    return 1


def main() -> int:
    outdir = "dist"
    if "--outdir" in sys.argv:
        i = sys.argv.index("--outdir")
        if i + 1 < len(sys.argv):
            outdir = sys.argv[i + 1]
    if "--clean" in sys.argv:
        clean()
    return build(outdir)


if __name__ == "__main__":
    sys.exit(main())
