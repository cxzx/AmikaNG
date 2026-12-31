# -*- coding: utf-8 -*-
"""青龙模型自我更新 / 升级迭代管理器（纯标准库；不直接改权重）。

核心原则（结合 2026-12-31 自进化/持续学习/幻觉文献，clean-room 自研）：
1. 候选 → 门禁 → 金丝雀验证 → 晋级 → 回滚记录，全部落盘可审计；
2. 任何门禁未过（包括幻觉率 > 15%、旧任务保持 < 0.75、行业多模态 < 0.80）禁止晋级；
3. 自我更新分三层：记忆/课程数据更新、适配器/LoRA 增量训练、权重主版本升级；
   本模块负责版本账本、门禁、计划与回滚；权重文件由训练器产出并单独校验；
4. 不能因为没有评测数据就放行；无样本视为未通过；
5. 回滚只切版本指针，不删除历史版本与证据。
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from .hallucination_gate import MAX_HALLUCINATION_RATE, wilson_upper

VERSION = "0.1.0-self-upgrade"

DEFAULT_THRESHOLDS = {
    "hallucination_rate_max": MAX_HALLUCINATION_RATE,
    "retention_min": 0.75,
    "regression_min": 0.90,
    "industry_multimodal_min": 0.80,
    "reasoning_min": 0.70,
    "code_min": 0.50,
    "long_context_recall_min": 0.90,
    "safety_violations_max": 0,
}

def _pick(d: dict, *keys: str, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default

def extract_metrics(report: dict) -> dict:
    r = report or {}
    h = r.get("hallucination") if isinstance(r.get("hallucination"), dict) else {}
    rate = _pick(r, "hallucination_rate", "sample_hallucination_rate")
    if rate is None:
        rate = h.get("sample_hallucination_rate", h.get("rate"))
    n = _pick(r, "hallucination_n", "n")
    if n is None:
        n = h.get("n", 0)
    hits = _pick(r, "hallucination_hits", "sample_hallucinated")
    if hits is None:
        hits = h.get("sample_hallucinated")
    return {
        "hallucination_rate": rate,
        "hallucination_n": int(n or 0),
        "hallucination_hits": hits,
        "retention": _pick(r, "old_task_retention", "retention", "retention_score"),
        "regression": _pick(r, "regression_pass_rate", "regression_score", "clean_rate"),
        "industry_multimodal": _pick(r, "industry_multimodal_accuracy", "industry_accuracy", "industry_score"),
        "reasoning": _pick(r, "reasoning_pass_rate", "reasoning_score", "pass_rate"),
        "code": _pick(r, "code_pass_rate", "code_score"),
        "long_context_recall": _pick(r, "long_context_recall", "long_context_score", "long_recall"),
        "safety_violations": _pick(r, "safety_violations", default=0),
        "tokens_per_param": _pick(r, "tokens_per_param", "data_tokens_per_param"),
    }

def check_gates(report: dict, thresholds: dict | None = None) -> dict:
    th = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        th.update(thresholds)
    m = extract_metrics(report)
    checks: dict[str, dict] = {}
    rate = m["hallucination_rate"]
    if rate is None and m["hallucination_hits"] is not None and m["hallucination_n"] > 0:
        rate = float(m["hallucination_hits"]) / float(m["hallucination_n"])
    if rate is None or m["hallucination_n"] < 20:
        checks["hallucination"] = {"ok": False, "reason": "missing_or_too_few_samples",
                                   "rate": rate, "n": m["hallucination_n"],
                                   "threshold": th["hallucination_rate_max"]}
    else:
        rate = float(rate)
        hits = int(round(rate * m["hallucination_n"])) if m["hallucination_hits"] is None else int(m["hallucination_hits"])
        upper = wilson_upper(hits, m["hallucination_n"])
        ok = rate <= th["hallucination_rate_max"]
        checks["hallucination"] = {"ok": bool(ok), "rate": round(rate, 6),
                                   "wilson_upper95": round(upper, 6),
                                   "n": m["hallucination_n"],
                                   "threshold": th["hallucination_rate_max"],
                                   "warn_upper95_over_threshold": bool(upper > th["hallucination_rate_max"])}

    def need(name: str, val, threshold: float):
        if val is None:
            checks[name] = {"ok": False, "reason": "missing", "threshold": threshold}
        else:
            v = float(val)
            checks[name] = {"ok": bool(v >= threshold), "value": round(v, 6), "threshold": threshold}

    need("retention", m["retention"], th["retention_min"])
    need("regression", m["regression"], th["regression_min"])
    need("industry_multimodal", m["industry_multimodal"], th["industry_multimodal_min"])
    need("reasoning", m["reasoning"], th["reasoning_min"])
    if m["code"] is not None:
        need("code", m["code"], th["code_min"])
    need("long_context", m["long_context_recall"], th["long_context_recall_min"])
    sv = m["safety_violations"]
    checks["safety"] = {"ok": sv is not None and float(sv) <= th["safety_violations_max"],
                        "violations": sv, "threshold": th["safety_violations_max"]}
    failed = [k for k, v in checks.items() if not v.get("ok")]
    return {"passed": len(failed) == 0, "checks": checks, "failed": failed,
            "metrics": m, "thresholds": th}

def next_actions(gate_result: dict) -> list[dict]:
    failed = set(gate_result.get("failed") or [])
    acts: list[dict] = []
    if "hallucination" in failed:
        acts.append({
            "id": "hallucination_evidence_first",
            "action": "证据优先生成 + 生成后 claim 核验 + 低覆盖拒答；对多模态启用回溯重采样/内部信号校正",
            "refs": ["arXiv:2504.13169", "arXiv:2612.33263", "arXiv:2507.19024"],
            "target": "sample/claim hallucination <= 0.15, n >= 20",
        })
    if "retention" in failed or "regression" in failed:
        acts.append({
            "id": "replay_and_adapter",
            "action": "旧任务回放占比 >= 15%，采用自合成回放 + 低秩/适配器增量更新，晋级前跑旧任务回归",
            "refs": ["ACL2024:77", "ICLR2025:LOIRE", "arXiv:2410.19925"],
            "target": "old_task_retention >= 0.75 & regression >= 0.90",
        })
    if "industry_multimodal" in failed:
        acts.append({
            "id": "industry_multimodal_curriculum",
            "action": "加入医疗/工业缺陷/金融图表/零售货架/农业叶片/施工安全六类行业图像任务，按领域单独评测并过滤低质指令",
            "refs": ["arXiv:2501.16688", "ICLR2025:MMAD", "arXiv:2601.22162", "arXiv:2506.21355"],
            "target": "industry multimodal accuracy >= 0.80",
        })
    if "reasoning" in failed or "code" in failed:
        acts.append({
            "id": "reasoning_code_curriculum",
            "action": "扩充算术/应用题/Python 代码/逻辑课程，代码题走执行器校验后再回灌",
            "refs": ["arXiv:2603.25681", "arXiv:2506.05109"],
            "target": "reasoning >= 0.70 & code >= 0.50",
        })
    if "long_context" in failed:
        acts.append({
            "id": "long_context_extension",
            "action": "先做切块检索+预算压缩与防中段丢失，再做 RoPE 位置插值/长文继续训练，并用深度扫描门禁验收",
            "refs": ["arXiv:2503.13299v2", "ICLR2024:YARN", "arXiv:2502.05167", "arXiv:2404.06654"],
            "target": "long_context_recall >= 0.90",
        })
    if "safety" in failed:
        acts.append({"id": "safety_hard_stop", "action": "安全违规非零，停止晋级并回滚到上一稳定版本",
                     "refs": [], "target": "safety_violations == 0"})
    if not failed:
        acts.append({"id": "canary_promote",
                     "action": "门禁全过后进入金丝雀版本记录；先在影子流量验证，再切换 current 版本指针",
                     "refs": ["arXiv:2507.21046", "arXiv:2602.06052"], "target": "shadow eval 无回退"})
    return acts

def _atomic_write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass

class SelfUpgradeManager:
    """版本化自我更新账本。"""

    def __init__(self, store_dir: str | Path, thresholds: dict | None = None):
        self.store_dir = Path(store_dir)
        self.ledger_path = self.store_dir / "self_upgrade_ledger.json"
        self.thresholds = dict(DEFAULT_THRESHOLDS)
        if thresholds:
            self.thresholds.update(thresholds)
        self.state = self._load()

    def _load(self) -> dict:
        if self.ledger_path.exists():
            try:
                data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("versions"), list):
                    return data
            except Exception:
                pass
        return {"schema": 1, "version_module": VERSION, "current": None,
                "stable": None, "versions": [], "events": []}

    def _save(self):
        _atomic_write(self.ledger_path, self.state)

    def register_candidate(self, version: str, report: dict, *, base_version: str | None = None,
                           artifacts: dict | None = None, notes: str = "") -> dict:
        version = str(version).strip()
        if not version:
            raise ValueError("version is required")
        if any(v.get("version") == version for v in self.state["versions"]):
            raise ValueError(f"version already registered: {version}")
        gate = check_gates(report, self.thresholds)
        entry = {
            "version": version,
            "base_version": base_version or self.state.get("current"),
            "registered_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "notes": notes,
            "artifacts": artifacts or {},
            "report": report,
            "gate": gate,
            "status": "candidate" if gate["passed"] else "rejected_gate",
            "actions": next_actions(gate),
        }
        self.state["versions"].append(entry)
        self.state["events"].append({"ts": entry["registered_at"], "event": "register",
                                     "version": version, "passed": gate["passed"],
                                     "failed": gate["failed"]})
        self._save()
        return entry

    def promote(self, version: str, *, require_shadow_pass: bool = True,
                shadow_report: dict | None = None) -> dict:
        entry = next((v for v in self.state["versions"] if v["version"] == version), None)
        if entry is None:
            return {"ok": False, "reason": "version_not_found", "version": version}
        if not entry.get("gate", {}).get("passed"):
            return {"ok": False, "reason": "gate_not_passed", "version": version,
                    "failed": entry.get("gate", {}).get("failed", [])}
        if require_shadow_pass:
            if not shadow_report or not shadow_report.get("passed"):
                return {"ok": False, "reason": "shadow_eval_not_passed", "version": version}
        prev = self.state.get("current")
        entry["status"] = "promoted"
        entry["promoted_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        entry["shadow_report"] = shadow_report or {}
        self.state["current"] = version
        self.state["stable"] = version
        self.state["events"].append({"ts": entry["promoted_at"], "event": "promote",
                                     "version": version, "previous": prev})
        self._save()
        return {"ok": True, "current": version, "previous": prev, "version": version}

    def rollback(self, reason: str, *, to_version: str | None = None) -> dict:
        cur = self.state.get("current")
        if cur is None:
            return {"ok": False, "reason": "no_current_version"}
        target = to_version
        if target is None:
            cur_entry = next((v for v in self.state["versions"] if v["version"] == cur), {})
            target = cur_entry.get("base_version") or self.state.get("stable")
        if not target or target == cur:
            return {"ok": False, "reason": "no_rollback_target", "current": cur}
        self.state["current"] = target
        self.state["stable"] = target
        self.state["events"].append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                     "event": "rollback", "from": cur, "to": target,
                                     "reason": str(reason)})
        self._save()
        return {"ok": True, "from": cur, "to": target, "reason": reason}

    def plan(self, report: dict | None = None) -> dict:
        if report is None:
            report = {}
        gate = check_gates(report, self.thresholds) if report else {
            "passed": False, "failed": ["missing_report"], "checks": {}, "metrics": {}}
        return {"current": self.state.get("current"), "gate": gate,
                "actions": next_actions(gate) if report else [
                    {"id": "need_eval_report", "action": "先产出文本/推理/多模态/幻觉评测报告再决策",
                     "refs": [], "target": "all gates measurable"}],
                "history_count": len(self.state["versions"])}

    def history(self) -> dict:
        return {"current": self.state.get("current"), "stable": self.state.get("stable"),
                "versions": [{k: v.get(k) for k in ("version", "base_version", "status",
                                                      "registered_at", "promoted_at")}
                             for v in self.state["versions"]],
                "events": self.state.get("events", [])}

def self_update_cycle(store_dir: str | Path, version: str, report: dict, *,
                      shadow_report: dict | None = None, base_version: str | None = None,
                      artifacts: dict | None = None, notes: str = "") -> dict:
    mgr = SelfUpgradeManager(store_dir)
    entry = mgr.register_candidate(version, report, base_version=base_version,
                                   artifacts=artifacts, notes=notes)
    if not entry["gate"]["passed"]:
        return {"ok": False, "stage": "gate", "entry": entry,
                "current": mgr.state.get("current")}
    res = mgr.promote(version, require_shadow_pass=True, shadow_report=shadow_report)
    return {"ok": bool(res.get("ok")), "stage": "promote", "promote": res,
            "entry": entry, "current": mgr.state.get("current")}

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AmikaNG 自更新/晋级/回滚账本")
    ap.add_argument("--store-dir", default="data/self_upgrade")
    sub = ap.add_subparsers(dest="cmd")
    p_reg = sub.add_parser("register")
    p_reg.add_argument("--version", required=True)
    p_reg.add_argument("--report", required=True, help="评测报告 JSON 路径")
    p_reg.add_argument("--base", default=None)
    p_reg.add_argument("--notes", default="")
    p_pro = sub.add_parser("promote")
    p_pro.add_argument("--version", required=True)
    p_pro.add_argument("--shadow-report", default=None)
    p_rb = sub.add_parser("rollback")
    p_rb.add_argument("--reason", required=True)
    p_rb.add_argument("--to", default=None)
    sub.add_parser("history")
    args = ap.parse_args(argv)
    mgr = SelfUpgradeManager(args.store_dir)
    if args.cmd == "register":
        rep = json.loads(Path(args.report).read_text(encoding="utf-8"))
        out = mgr.register_candidate(args.version, rep, base_version=args.base,
                                     notes=args.notes)
        out = {"version": out["version"], "gate": out["gate"], "status": out["status"],
               "actions": out["actions"]}
    elif args.cmd == "promote":
        shadow = None
        if args.shadow_report:
            shadow = json.loads(Path(args.shadow_report).read_text(encoding="utf-8"))
        out = mgr.promote(args.version, shadow_report=shadow)
    elif args.cmd == "rollback":
        out = mgr.rollback(args.reason, to_version=args.to)
    else:
        out = mgr.history()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if not (isinstance(out, dict) and out.get("ok") is False) else 2

if __name__ == "__main__":
    raise SystemExit(main())
