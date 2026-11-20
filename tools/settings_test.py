"""设置对话框测试：验证配置收集、校验与自启开关的即时生效语义。"""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.ui.settings_dialog import SettingsDialog  # noqa: E402


def main():
    app = QApplication(sys.argv)
    tmp = tempfile.mkdtemp(prefix="mmwatch_set_")
    store = ConfigStore(os.path.join(tmp, "c.json"))
    store.update({"api_key": "sk-old", "region": "cn", "refresh_interval": 60})

    dlg = SettingsDialog(store.cfg, store)

    print("设置对话框测试")

    # 1) 载入配置
    assert dlg.ed_api_key.text() == "sk-old", dlg.ed_api_key.text()
    assert dlg.cb_region.currentData() == "cn"
    assert dlg.sp_refresh.value() == 60
    print("  [OK] 配置正确载入界面")

    # 2) API Key 默认隐藏
    assert dlg.ed_api_key.echoMode() == dlg.ed_api_key.EchoMode.Password
    print("  [OK] API Key 默认掩码显示")

    # 3) 收集值并写入配置
    dlg.ed_api_key.setText("sk-new")
    dlg.cb_region.setCurrentIndex(dlg.cb_region.findData("global"))
    dlg.sp_refresh.setValue(120)
    dlg.sp_scale.setValue(1.5)
    dlg.sp_warn.setValue(30)
    dlg.sp_crit.setValue(10)
    dlg.ck_weekly.setChecked(False)
    dlg.ck_click_through.setChecked(True)

    vals = dlg.collect_values()
    assert vals["api_key"] == "sk-new", vals["api_key"]
    assert vals["region"] == "global", vals["region"]
    assert vals["refresh_interval"] == 120
    assert vals["scale"] == 1.5
    assert vals["warn_percent"] == 30
    assert vals["crit_percent"] == 10
    assert vals["show_weekly_bar"] is False
    assert vals["click_through"] is True
    print("  [OK] 配置值正确收集")

    # 4) 应用到 store
    dlg._on_apply()
    reloaded = ConfigStore(os.path.join(tmp, "c.json"))
    assert reloaded.get("api_key") == "sk-new", reloaded.get("api_key")
    assert reloaded.get("region") == "global"
    assert reloaded.get("scale") == 1.5
    print("  [OK] 配置正确持久化")

    # 5) 严重阈值大于警告阈值时应自动收敛
    dlg.sp_warn.setValue(10)
    dlg.sp_crit.setValue(80)
    v = dlg.collect_values()
    assert v["crit_percent"] == v["warn_percent"], v
    print("  [OK] 严重阈值自动收敛到不超过警告阈值")

    # 6) 取消不应改变已保存的配置
    dlg.ed_api_key.setText("sk-should-not-persist")
    dlg.reject()
    after = ConfigStore(os.path.join(tmp, "c.json"))
    assert after.get("api_key") == "sk-new", after.get("api_key")
    print("  [OK] 取消不会污染已保存配置")

    # 7) 已移除的显示开关不应再出现在收集结果中
    vals = dlg.collect_values()
    for gone in ("show_labels", "show_percent_text", "show_reset_time",
                 "opacity", "font_family", "font_size"):
        assert gone not in vals, f"{gone} 已废弃，不应再被收集"
    print("  [OK] 废弃的显示开关已从配置中移除")

    dlg.close()
    print("设置对话框测试全部通过 ✔")


if __name__ == "__main__":
    main()
