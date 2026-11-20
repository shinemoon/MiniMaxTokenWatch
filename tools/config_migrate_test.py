"""配置迁移测试：验证旧版配置文件能正确升级到新版。

覆盖：
1. 废弃字段被清除
2. 旧位置 pos_interval 迁移到 pos_bars
3. 新配置不被误删
4. 损坏配置能回落到默认值而不崩溃
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from mmwatch.config import DEPRECATED_KEYS, ConfigStore  # noqa: E402


def main():
    print("配置迁移测试")

    tmp = tempfile.mkdtemp(prefix="mmwatch_cfg_")
    path = os.path.join(tmp, "config.json")

    # --- 1) 模拟旧版配置文件 ---
    old_cfg = {
        "api_key": "sk-old",
        "region": "cn",
        "refresh_interval": 90,
        "show_interval_bar": True,
        "show_weekly_bar": True,
        "show_labels": True,
        "show_reset_time": True,
        "show_percent_text": True,
        "opacity": 0.85,
        "font_family": "Microsoft YaHei UI",
        "font_size": 12,
        "bar_width": 220,
        "bar_height": 6,
        "pos_interval": [1693, 957],
        "pos_weekly": [1693, 1000],
        "window_geometry": {},
        "warn_percent": 20,
        "crit_percent": 5,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(old_cfg, f, ensure_ascii=False, indent=2)

    store = ConfigStore(path)
    cfg = store.cfg

    # 关键值必须保留
    assert cfg.api_key == "sk-old", cfg.api_key
    assert cfg.region == "cn"
    assert cfg.refresh_interval == 90
    assert cfg.bar_width == 220
    assert cfg.warn_percent == 20
    print("  [OK] 旧配置关键值正确保留")

    # 废弃字段已清除
    data = store._data
    for k in DEPRECATED_KEYS:
        assert k not in data, f"废弃字段 {k} 未被清除"
    print(f"  [OK] {len(DEPRECATED_KEYS)} 个废弃字段已清除")

    # 位置已迁移
    assert cfg.pos_bars == [1693, 957], cfg.pos_bars
    print(f"  [OK] 旧位置已迁移到 pos_bars = {cfg.pos_bars}")

    # 保存后落盘内容也不含废弃字段
    store.save()
    with open(path, encoding="utf-8") as f:
        saved = json.load(f)
    for k in DEPRECATED_KEYS:
        assert k not in saved, f"落盘后仍存在废弃字段 {k}"
    assert saved["pos_bars"] == [1693, 957]
    print("  [OK] 落盘内容已清理干净")

    # --- 2) 已有新配置不应被迁移覆盖 ---
    path2 = os.path.join(tmp, "new.json")
    with open(path2, "w", encoding="utf-8") as f:
        json.dump({"pos_bars": [100, 200], "pos_interval": [1, 2]}, f)
    store2 = ConfigStore(path2)
    assert store2.cfg.pos_bars == [100, 200], store2.cfg.pos_bars
    print("  [OK] 已有 pos_bars 时不被旧值覆盖")

    # --- 3) 损坏配置回落默认值 ---
    path3 = os.path.join(tmp, "broken.json")
    with open(path3, "w", encoding="utf-8") as f:
        f.write("{ this is not valid json ]]")
    store3 = ConfigStore(path3)
    assert store3.cfg.region == "cn"
    assert store3.cfg.refresh_interval == 60
    print("  [OK] 损坏配置回落到默认值，程序不会因此无法启动")

    # --- 4) 缺少字段的配置用默认值补齐 ---
    path4 = os.path.join(tmp, "partial.json")
    with open(path4, "w", encoding="utf-8") as f:
        json.dump({"api_key": "sk-x"}, f)
    store4 = ConfigStore(path4)
    assert store4.cfg.api_key == "sk-x"
    assert store4.cfg.bar_width == 220
    assert store4.cfg.pos_bars == [None, None]
    print("  [OK] 缺失字段用默认值补齐")

    # --- 5) 条高迁移只作用于旧版本配置 ---
    # 旧配置（无 config_version 标记）里条高 6 会被提升到 10
    assert cfg.bar_height == 10, cfg.bar_height
    print("  [OK] 旧配置的细条高被提升到 10")

    # 新版本配置里用户主动设成 6，重启后必须保持 6，不能被改回去
    path5 = os.path.join(tmp, "v2.json")
    with open(path5, "w", encoding="utf-8") as f:
        json.dump({"config_version": 2, "bar_height": 6}, f)
    store5 = ConfigStore(path5)
    assert store5.cfg.bar_height == 6, store5.cfg.bar_height
    print("  [OK] 新版本配置中用户设置的细条高不被迁移改回")

    # 用户在运行中改小条高并落盘，重启后依然保持
    store5.update({"bar_height": 5})
    store6 = ConfigStore(path5)
    assert store6.cfg.bar_height == 5, store6.cfg.bar_height
    print("  [OK] 运行中改小条高后重启依然保持")

    # --- 6) config_version 落盘，便于后续版本继续迁移 ---
    store.save()
    with open(path, encoding="utf-8") as f:
        saved = json.load(f)
    assert saved.get("config_version") == 2, saved.get("config_version")
    print("  [OK] config_version 已写入配置文件")

    print("配置迁移测试全部通过 ✔")


if __name__ == "__main__":
    main()
