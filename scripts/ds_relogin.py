"""DeepSeek 网页版一次性人工重登：开有头窗口 → 等人登录 → 校验令牌 → 写回配置。

    python scripts/ds_relogin.py [--timeout 900] [--config <config.json>]

登录成功后令牌会写进 config.json 的 providers[name=deepseek-web].token（以及 token_file），
之后重启网关即可。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from amika_ng.backends import deepseek_login as dl  # noqa: E402

DEFAULT_CFG = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")


def find_provider(data: dict, name: str) -> dict:
    providers = data.get("providers")
    if isinstance(providers, list):
        for item in providers:
            if isinstance(item, dict) and str(item.get("name") or "") == name:
                return item
    elif isinstance(providers, dict):
        entry = providers.get(name)
        if isinstance(entry, dict):
            return entry
    raise SystemExit(f"配置里找不到 provider: {name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=float, default=900.0)
    ap.add_argument("--config", default=str(DEFAULT_CFG))
    ap.add_argument("--provider", default="deepseek-web")
    a = ap.parse_args()

    cfg_path = Path(a.config)
    data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    prov = find_provider(data, a.provider)
    prov["_config_path"] = str(cfg_path)

    print(f"[{time.strftime('%H:%M:%S')}] 打开登录窗口（最长等 {int(a.timeout)}s）…", flush=True)
    try:
        token = dl.login_interactive(prov, base_dir=ROOT, timeout_s=a.timeout)
    except Exception as exc:  # noqa: BLE001
        print(f"[{time.strftime('%H:%M:%S')}] 登录失败: {type(exc).__name__}: {exc}", flush=True)
        return 3
    print(f"[{time.strftime('%H:%M:%S')}] 拿到有效令牌 len={len(token)} 尾号={token[-6:]}", flush=True)
    written = dl.persist_token(prov, token, base_dir=ROOT, config_path=str(cfg_path),
                               provider=a.provider)
    print("已写回: " + ", ".join(written), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())