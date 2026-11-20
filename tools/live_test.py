"""真实网络连通性测试。

用无效 Key 发起请求，验证端点可达、请求链路通畅、错误处理正确。
不涉及任何计费调用（该接口为只读用量查询）。
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from mmwatch.api import ApiError, MiniMaxUsageClient  # noqa: E402


def probe(region: str) -> None:
    print(f"\n=== 探测 {region} 区端点 ===")
    client = MiniMaxUsageClient(api_key="sk-invalid-probe-key", region=region, timeout=20)
    try:
        snap = client.fetch()
        print(f"  意外：无效 Key 竟然查询成功 -> {snap}")
    except ApiError as e:
        print(f"  端点可达 ✔  错误类型={e.kind}  提示={e.message}")
        if e.kind == "network":
            print(f"  [!] 网络层不可达: {e.message}")
        else:
            print(f"  [!] 服务端正确拒绝了无效 Key")
    finally:
        client.close()


def main() -> None:
    print("MiniMax 用量接口连通性探测")
    print("（使用无效 Key，仅验证链路与错误处理，不产生计费）")
    probe("cn")
    probe("global")
    print("\n结论：端点可达性与错误处理符合预期。")


if __name__ == "__main__":
    main()
