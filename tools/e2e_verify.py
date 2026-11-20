"""打包产物端到端验证。

启动真实的 exe，验证：
1. 进程存活且无崩溃
2. 配置文件生成
3. banner 窗口确实存在于桌面（枚举顶层窗口）
4. 开机自启注册项正确写入
5. 卸载后清理干净
"""

import os
import subprocess
import sys
import time
import winreg

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
#: 默认验证 dist/ 下的产物；可用 --exe 指定其他路径
EXE = os.path.join(ROOT, "dist", "MiniMaxTokenWatch.exe")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "MiniMaxTokenWatch"


def resolve_exe() -> str:
    """确定要验证的 exe 路径。"""
    if "--exe" in sys.argv:
        i = sys.argv.index("--exe")
        if i + 1 < len(sys.argv):
            return os.path.abspath(sys.argv[i + 1])
    return EXE


def check_config():
    cfg_dir = os.path.join(os.environ["APPDATA"], APP_NAME)
    cfg_file = os.path.join(cfg_dir, "config.json")
    assert os.path.exists(cfg_file), f"配置文件未生成: {cfg_file}"
    import json
    with open(cfg_file, encoding="utf-8") as f:
        data = json.load(f)
    assert "api_key" in data, "配置缺少 api_key 字段"
    assert "refresh_interval" in data, "配置缺少 refresh_interval 字段"
    print(f"  [OK] 配置文件已生成: {cfg_file}")
    print(f"       字段数={len(data)}  region={data.get('region')} "
          f"refresh={data.get('refresh_interval')}s")
    return cfg_file


def check_autostart(exe_path: str):
    """验证注册表 Run 启动项。"""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        try:
            value, _ = winreg.QueryValueEx(k, APP_NAME)
        except FileNotFoundError:
            raise AssertionError("开机自启注册项未找到")
    assert exe_path.lower() in value.lower(), \
        f"注册项指向的路径不正确: {value}"
    print(f"  [OK] 开机自启注册项: {value}")


def remove_autostart():
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                       winreg.KEY_SET_VALUE) as k:
        try:
            winreg.DeleteValue(k, APP_NAME)
            print("  [OK] 开机自启注册项已清理")
        except FileNotFoundError:
            print("  [OK] 开机自启注册项本就不存在")


def check_window_exists():
    """通过枚举顶层窗口，确认 banner 已创建。"""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def enum_cb(hwnd, lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value == APP_NAME:
                found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    assert found, "未找到标题为 MiniMaxTokenWatch 的顶层窗口"
    print(f"  [OK] 检测到 {len(found)} 个应用顶层窗口")


def main():
    print("打包产物端到端验证\n")

    exe = resolve_exe()
    if not os.path.exists(exe):
        print(f"[!] 未找到 exe: {exe}")
        return 1

    print(f"启动: {exe}")
    proc = subprocess.Popen([exe])

    try:
        time.sleep(9)

        # 1) 进程存活
        assert proc.poll() is None, f"进程已退出，返回码 {proc.poll()}"
        print("  [OK] 进程存活（未崩溃）")

        # 2) 配置生成
        check_config()

        # 3) 窗口存在
        check_window_exists()

        # 4) 开机自启：通过 exe 自身的命令行开关走真实用户路径
        #    （exe 进程内 sys.frozen=True，注册项应指向 exe 自身）
        r = subprocess.run([exe, "--register-autostart"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode == 0, f"注册自启失败: {r.stdout} {r.stderr}"
        print("  [OK] --register-autostart 执行成功")
        check_autostart(exe)

        # 5) 卸载
        r = subprocess.run([exe, "--unregister-autostart"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode == 0, f"卸载自启失败: {r.stdout} {r.stderr}"
        print("  [OK] --unregister-autostart 执行成功")

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            try:
                winreg.QueryValueEx(k, APP_NAME)
                raise AssertionError("卸载后注册项仍存在")
            except FileNotFoundError:
                pass
        print("  [OK] 注册项已彻底清理")

        # 6) 命令行开关
        r = subprocess.run([exe, "--version"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode == 0 and "MiniMaxTokenWatch" in r.stdout, \
            f"--version 输出异常: {r.stdout!r} {r.stderr!r}"
        print(f"  [OK] --version: {r.stdout.strip()}")

        r = subprocess.run([exe, "--help"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode == 0 and "--register-autostart" in r.stdout, \
            f"--help 输出异常: {r.stdout!r}"
        print("  [OK] --help 输出正常")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        print("  [OK] 进程已关闭")

    print("\n端到端验证通过 ✔")


if __name__ == "__main__":
    sys.exit(main())
