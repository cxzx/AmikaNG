"""按账号通道自检：只看"配了没、通不通、出不出题录"，不打印凭据明文。

用法：
  python scripts/lit_auth_check.py            # 只看配置状态（不打网络）
  python scripts/lit_auth_check.py --live     # 真打一次检索（各源一次、限速）

凭据文件：%USERPROFILE%\\.amika\\literature_creds.json（或 AMIKA_LIT_CREDS 指定）
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng import literature_auth as la  # noqa: E402

OUT = ROOT / "eval" / "reports" / "literature_auth_check.json"


def live_probe(query: str) -> list[dict]:
    rows: list[dict] = []

    def attempt(name: str, fn):
        try:
            res = fn()
            n = len(res.get("results") or [])
            rows.append({"source": name, "ok": n > 0, "records": n,
                         "detail": (res.get("results") or [{}])[0].get("title", "")[:80]})
        except Exception as e:  # noqa: BLE001
            rows.append({"source": name, "ok": False, "records": 0,
                         "detail": f"{type(e).__name__}: {e}"})

    attempt("aminer", lambda: la.aminer_search(query, size=3))
    attempt("sinomed", lambda: la.sinomed_search(query, size=3))
    attempt("wanfang", lambda: la.wanfang_get("/api/v1/search", {"q": query, "rows": "3"}))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="真打一次检索（默认只读凭据状态）")
    ap.add_argument("--query", default="多模态大模型 医学影像")
    ap.add_argument("--set", dest="set_pairs", action="append", default=[],
                    metavar="SOURCE=FIELD:VALUE",
                    help="写本地凭据，例如 --set semantic_scholar=api_key:xxxx 或 --set openalex=api_key:yyyy")
    args = ap.parse_args()

    if args.set_pairs:
        creds = la.load_creds()
        for pair in args.set_pairs:
            src, _, rest = pair.partition("=")
            field, _, value = rest.partition(":")
            if not src or not field or not value:
                raise SystemExit(f"格式应为 SOURCE=FIELD:VALUE，收到 {pair!r}")
            creds.setdefault(src.strip(), {})[field.strip()] = value.strip()
        path = la.save_creds(creds)
        print(f"[lit-auth] 已写入 {path}（只存本地，不进仓库）")

    status = la.auth_status()
    for s in status:
        print(f"[{'已配' if s['configured'] else '未配'}] {s['source']:<9} {s['cred'] or '-'} | {s['note']}")
    report = {"checked_at": None, "status": status, "live": None}
    if args.live:
        import time
        report["live"] = live_probe(args.query)
        for r in report["live"]:
            print(f"  live {r['source']:<9} ok={r['ok']} records={r['records']} {r['detail']}")
    import time as _t
    report["checked_at"] = _t.strftime("%Y-%m-%dT%H:%M:%S")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[lit-auth] 报告 {OUT}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        raise SystemExit(1)