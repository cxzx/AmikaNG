"""出站加固自检（CLI）：看清现在出口是谁、有没有漏直连。

用法：
    python scripts/netguard_check.py            # 状态 + 出口 IP 自检（会钉基线）
    python scripts/netguard_check.py --repin    # 出口换了节点，重新钉基线
    python scripts/netguard_check.py --tunnel   # 验证 CONNECT 隧道（Copilot wss 走这条路）
    python scripts/netguard_check.py --off      # 关掉加固（临时排障用）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repin", action="store_true", help="用当前出口 IP 重设基线")
    ap.add_argument("--tunnel", action="store_true", help="验证 CONNECT 隧道")
    ap.add_argument("--off", action="store_true", help="关闭加固")
    ap.add_argument("--on", action="store_true", help="开启加固")
    a = ap.parse_args()

    cfg = netguard.load_config()
    if a.off:
        cfg["enabled"] = False
        netguard.save_config(cfg)
        print("已关闭加固（不推荐：网页通道会用真实 IP 出站）")
        return 0
    if a.on:
        cfg["enabled"] = True
        netguard.save_config(cfg)
        print("已开启加固")

    print(json.dumps(netguard.status(), ensure_ascii=False, indent=2))
    if not a.tunnel:
        netguard.install(cfg)
        res = netguard.check_egress(cfg, pin=not a.repin)
        if a.repin and res.get("exit_ip"):
            cfg["expected_exit_ip"] = res["exit_ip"]
            netguard.save_config(cfg)
            res["repinned"] = res["exit_ip"]
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 2

    # 隧道验证：CONNECT 到 443 后走 TLS，握手成功说明 wss 通道也能过代理
    import ssl

    netguard.install(cfg)
    last = ""
    for attempt in range(3):  # 隧道首包偶发 EOF（节点重握手），重试两次再判死
        s = netguard.tcp_connect("substrate.office.com", 443, timeout=10)
        try:
            ctx = ssl._create_unverified_context()
            tls = ctx.wrap_socket(s, server_hostname="substrate.office.com")
            print(json.dumps({"tunnel": "ok", "attempt": attempt + 1,
                              "cipher": tls.cipher()[0] if tls.cipher() else ""}, ensure_ascii=False))
            tls.close()
            return 0
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
            print(json.dumps({"tunnel": "retry", "attempt": attempt + 1, "error": last}, ensure_ascii=False))
        finally:
            try:
                s.close()
            except Exception:
                pass
    print(json.dumps({"tunnel": "fail", "error": last}, ensure_ascii=False))
    return 3


if __name__ == "__main__":
    raise SystemExit(main())