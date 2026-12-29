"""统一测试运行器：依次执行全部测试并汇总结果。

用法：
    python tools/run_all_tests.py
"""

import os
import subprocess
import sys
import time

TOOLS = os.path.dirname(os.path.abspath(__file__))

SUITES = [
    ("API 解析层", "test_api_parse.py", False),
    ("DeepSeek 余额解析", "deepseek_parse_test.py", False),
    ("配置迁移", "config_migrate_test.py", False),
    ("进度条渲染冒烟", "smoke_test.py", True),
    ("命中区域", "hitarea_test.py", True),
    ("几何量化检查", "layout_check.py", True),
    ("设置对话框", "settings_test.py", True),
    ("对话框重复打开", "dialog_reopen_test.py", True),
    ("尺寸即时生效", "resize_react_test.py", True),
    ("显示配置死区", "display_deadzone_test.py", True),
    ("极小 banner 渲染", "tiny_banner_render_test.py", True),
    ("进度条语义与悬停", "bar_semantics_hover_test.py", True),
    ("ONAIR 灯与消耗判定", "onair_lamp_test.py", True),
    ("消耗量信号与判定", "consumption_signal_test.py", True),
    ("MiMo 年度额度条", "mimo_plan_test.py", True),
    ("集成测试", "integration_test.py", True),
    ("入口测试", "entry_test.py", True),
    ("真实平台悬停面板", "live_tip_test.py", False),
]


def main() -> int:
    print("=" * 62)
    print("MiniMax Token Watch — 全量测试")
    print("=" * 62)

    results = []
    total_assert = 0

    for name, script, needs_offscreen in SUITES:
        env = dict(os.environ)
        if needs_offscreen:
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
        print(f"\n>>> {name}  ({script})")
        print("-" * 62)
        t0 = time.time()
        proc = subprocess.run(
            [sys.executable, os.path.join(TOOLS, script)],
            cwd=TOOLS, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
        dt = time.time() - t0
        out = (proc.stdout or "").rstrip()
        err = (proc.stderr or "").rstrip()

        if out:
            print(out)
        if proc.returncode != 0:
            if err:
                print("\n[stderr]")
                print(err[-2500:])
            print(f"\n>>> {name}: 失败 (退出码 {proc.returncode})")
            results.append((name, False, dt))
        else:
            print(f"\n>>> {name}: 通过 ({dt:.1f}s)")
            results.append((name, True, dt))

        # 统计断言数
        total_assert += out.count("[OK]")

    print("\n" + "=" * 62)
    print("测试汇总")
    print("=" * 62)
    passed = sum(1 for _, ok, _ in results if ok)
    for name, ok, dt in results:
        print(f"  {'✔ 通过' if ok else '✘ 失败'}  {name:<20} {dt:>5.1f}s")
    print("-" * 62)
    print(f"  合计 {passed}/{len(results)} 个测试套件通过，"
          f"{total_assert} 项断言全部成功")
    print("=" * 62)

    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
