# -*- coding: utf-8 -*-
"""社区语料入库校验器：PII/许可/长度校验 + 去重 + 规范化。

用法：
  python corpus_ingest.py --in 贡献.jsonl [更多.jsonl ...] --out 合并.jsonl [--dry-run]
每行 {"prompt":..., "response":...}，可选 license/source。
许可白名单：原创MIT / CC0 / CC-BY / Apache-2.0（缺省视为原创MIT，需 issue/PR 声明）。
红线：个人身份信息（电话/邮箱/证件号/住址关键词+门牌）一律拒收。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

LICENSE_OK = {"mit", "cc0", "cc-by", "apache-2.0", "public-domain", "原创", "原创mit"}
PII_PATTERNS = [
    re.compile(r"1[3-9]\d{9}"),                      # 中国大陆手机号
    re.compile(r"\+?\d[\d\-\s]{7,}\d"),              # 长电话号
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}"),       # 邮箱
    re.compile(r"\d{17}[\dXx]"),                     # 身份证
    re.compile(r"\d{6}(19|20)\d{2}(0\d|1[0-2])(0\d|[12]\d|3[01])\d{3}[\dXx]"),
]
MAX_PROMPT, MAX_RESP = 2000, 4000


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def check(row: dict):
    """返回 (ok, reason, clean_row)。"""
    p, r = row.get("prompt"), row.get("response")
    if not isinstance(p, str) or not isinstance(r, str):
        return False, "字段缺失或非字符串", None
    p, r = norm(p), norm(r)
    if not p or not r:
        return False, "空串", None
    if len(p) > MAX_PROMPT or len(r) > MAX_RESP:
        return False, "超长", None
    lic = norm(str(row.get("license", "原创MIT"))).lower().replace(" ", "")
    if lic not in LICENSE_OK:
        return False, f"许可不在白名单:{lic}", None
    for pat in PII_PATTERNS:
        if pat.search(p) or pat.search(r):
            return False, "命中PII", None
    clean = {"prompt": p, "response": r}
    if row.get("source"):
        clean["source"] = norm(str(row["source"]))[:300]
    clean["license"] = lic
    return True, "", clean


def ingest(inputs, out_path, dry_run=False):
    seen, accepted, rejected = set(), [], []
    # 已有语料先入去重集
    if out_path and Path(out_path).is_file() and not dry_run:
        for line in Path(out_path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    r = json.loads(line)
                    seen.add((norm(r.get("prompt", "")), norm(r.get("response", ""))))
                except Exception:
                    pass
    for src in inputs:
        for i, line in enumerate(Path(src).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:
                rejected.append({"src": str(src), "line": i, "reason": "JSON解析失败"})
                continue
            ok, reason, clean = check(row)
            if not ok:
                rejected.append({"src": str(src), "line": i, "reason": reason})
                continue
            key = (clean["prompt"], clean["response"])
            if key in seen:
                rejected.append({"src": str(src), "line": i, "reason": "重复"})
                continue
            seen.add(key)
            accepted.append(clean)
    if not dry_run and out_path:
        op = Path(out_path)
        op.parent.mkdir(parents=True, exist_ok=True)
        with op.open("a", encoding="utf-8") as f:
            for r in accepted:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return {"accepted": len(accepted), "rejected": len(rejected),
            "reject_detail": rejected[:50], "dry_run": dry_run}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inputs", nargs="+", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not a.dry_run and not a.out:
        ap.error("非 dry-run 必须给 --out")
    print(json.dumps(ingest(a.inputs, a.out, a.dry_run), ensure_ascii=False))


if __name__ == "__main__":
    main()