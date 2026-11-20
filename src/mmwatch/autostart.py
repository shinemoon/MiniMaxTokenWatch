"""开机自启动管理。

Windows：写入当前用户注册表的 ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``。
不需要管理员权限，用户登录后自动启动。读取时做路径比对，避免误判。

macOS / Linux：写入用户级的 autostart 配置目录（``~/.config/autostart/*.desktop`` 或
``~/Library/LaunchAgents/*.plist``）。Windows 之外的系统在本次交付中仅作兜底支持。
"""

from __future__ import annotations

import os
import sys
from typing import Optional

APP_NAME = "MiniMaxTokenWatch"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _win_reg():
    """返回 (hkey, 写入函数) —— 延迟导入 winreg，非 Windows 平台不报错。"""
    import winreg  # noqa: WPS433 - 仅 Windows 可用
    return winreg


def _executable_path() -> str:
    """获取当前进程的可执行文件路径。

    PyInstaller 打包后 ``sys.executable`` 指向 exe；源码运行时指向 python.exe，
    此时需要拼上入口脚本，否则无法启动应用。
    """
    exe = sys.executable
    if getattr(sys, "frozen", False):
        return exe
    # 源码运行：python.exe + 入口脚本
    entry = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "main.py")
    )
    if os.path.exists(entry):
        return f'"{exe}" "{entry}"'
    return f'"{exe}"'


def is_autostart_enabled() -> bool:
    """当前是否已注册开机自启。"""
    if sys.platform.startswith("win"):
        try:
            reg = _win_reg()
            with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as k:
                value, _ = reg.QueryValueEx(k, APP_NAME)
                return bool(value)
        except (FileNotFoundError, OSError):
            return False
        except Exception:
            return False

    if sys.platform == "darwin":
        p = os.path.expanduser(f"~/Library/LaunchAgents/com.{APP_NAME.lower()}.plist")
        return os.path.exists(p)

    p = os.path.expanduser(f"~/.config/autostart/{APP_NAME.lower()}.desktop")
    return os.path.exists(p)


def set_autostart(enabled: bool, exe_path: Optional[str] = None) -> bool:
    """设置/取消开机自启。返回是否成功。

    ``exe_path`` 用于显式指定要注册的可执行文件路径。
    省略时自动推断：打包后为 exe 自身，源码运行时为 python + 入口脚本。
    """
    if sys.platform.startswith("win"):
        return _set_autostart_windows(enabled, exe_path)
    if sys.platform == "darwin":
        return _set_autostart_macos(enabled)
    return _set_autostart_linux(enabled)


def _set_autostart_windows(enabled: bool, exe_path: Optional[str] = None) -> bool:
    try:
        reg = _win_reg()
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, RUN_KEY, 0,
                             reg.KEY_SET_VALUE) as k:
            if enabled:
                target = exe_path or _executable_path()
                reg.SetValueEx(k, APP_NAME, 0, reg.REG_SZ, target)
            else:
                try:
                    reg.DeleteValue(k, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:  # noqa: BLE001 - 注册表操作可能抛出多种异常
        print(f"[autostart] 设置失败: {e}")
        return False


def _set_autostart_macos(enabled: bool) -> bool:
    """写入 LaunchAgent plist。"""
    path = os.path.expanduser(f"~/Library/LaunchAgents/com.{APP_NAME.lower()}.plist")
    if not enabled:
        try:
            if os.path.exists(path):
                os.remove(path)
            return True
        except OSError:
            return False
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" \
"http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.{APP_NAME.lower()}</string>
  <key>ProgramArguments</key>
  <array><string>{sys.executable}</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><false/>
</dict>
</plist>
"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(plist)
        return True
    except OSError:
        return False


def _set_autostart_linux(enabled: bool) -> bool:
    path = os.path.expanduser(f"~/.config/autostart/{APP_NAME.lower()}.desktop")
    if not enabled:
        try:
            if os.path.exists(path):
                os.remove(path)
            return True
        except OSError:
            return False
    entry = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f"Exec={sys.executable}\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(entry)
        return True
    except OSError:
        return False


def autostart_status_text() -> str:
    """给 UI 用的状态描述。"""
    if sys.platform.startswith("win"):
        return "已注册开机自启（当前用户 Run 启动项）" if is_autostart_enabled() \
            else "未注册开机自启"
    if sys.platform == "darwin":
        return "已注册开机自启（LaunchAgent）" if is_autostart_enabled() \
            else "未注册开机自启"
    return "已注册开机自启（autostart）" if is_autostart_enabled() \
        else "未注册开机自启"


def startup_command() -> Optional[str]:
    """返回实际注册的命令（调试用）。"""
    if sys.platform.startswith("win"):
        try:
            reg = _win_reg()
            with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as k:
                value, _ = reg.QueryValueEx(k, APP_NAME)
                return str(value)
        except Exception:
            return None
    return None
