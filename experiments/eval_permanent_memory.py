# -*- coding: utf-8 -*-
"""永久记忆本地受控自测：不冒充公开基准成绩，只给出门禁可复核证据。"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from amika_ng.model_governance.permanent_memory import PermanentMemory  # noqa: E402


def _run_suite() -> dict:
    cases: list[dict] = []

    def check(name: str, ok: bool, detail: str = ""):
        cases.append({"name": name, "ok": bool(ok), "detail": detail})

    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "mem.sqlite3"
        facts = [
            ("user.location", "老板在俄罗斯喀山生活和工作", "喀山"),
            ("project.identity", "产品身份只有东方青龙（龙女），不是华智冰", "东方青龙"),
            ("project.target", "青龙模型最终目标是 32B，先通过 80M 阶段门禁", "32B"),
            ("project.hallucination", "AI 幻觉硬红线是样本级与 claim 级都不超过 15%", "15%"),
            ("project.multimodal", "青龙多模态目前覆盖文本图像音频视频事件深度热成像IMU触觉环境生理", "热成像"),
            ("project.industry", "行业多模态覆盖医疗工业金融零售农业施工六类任务", "医疗"),
            ("project.compute", "训练优先使用 Kaggle 与 Colab Pro，不随意租卡", "Colab"),
            ("project.quality", "禁止用空壳权重、随机初始化或后处理冒充模型本体能力", "空壳权重"),
            ("project.upgrade", "模型升级必须经过候选账本、门禁、影子评测、晋级与回滚", "回滚"),
            ("project.memory", "永久记忆要跨重启与模型版本保留，并能按时间点回溯", "永久记忆"),
        ]
        with PermanentMemory(db) as m:
            m.set_model_version("10m-v3")
            for k, c, _ in facts:
                m.remember(c, layer="semantic", key=k, source="eval", importance=0.8)
            for k, c, needle in facts:
                hits = m.recall(needle, k=1)
                ok = bool(hits) and k == hits[0].get("key") and needle in hits[0]["content"]
                check(f"recall:{k}", ok, f"top={hits[0].get('key') if hits else None}")
            m.remember("项目负责人是张三", layer="semantic", key="owner", now=1000.0)
            m.remember("项目负责人是李四", layer="semantic", key="owner", now=2000.0)
            check("conflict:current", (m.get("owner") or {}).get("content") == "项目负责人是李四")
            check("conflict:as_of_before", (m.get("owner", as_of=1500.0) or {}).get("content") == "项目负责人是张三")
            check("conflict:history_len", len(m.history("owner")) == 2)
            hits = m.recall("负责人", k=5)
            check("conflict:no_superseded_in_recall",
                  len(hits) == 1 and "李四" in hits[0]["content"])
            r1 = m.remember("重复事实被强化", layer="semantic", importance=0.3)
            r2 = m.remember("重复事实被强化", layer="semantic", importance=0.9)
            check("dedup:reinforce", r1["id"] == r2["id"] and r2["action"] == "reinforced")
            m.remember("反复使用的经验：训练前先跑泄露审计", layer="episodic",
                       importance=0.8, now=100.0)
            for _ in range(3):
                m.recall("泄露审计", k=5, now=110.0)
            m.remember("陈旧低价值闲聊", layer="episodic", importance=0.1, now=100.0)
            rep = m.consolidate(now=100.0 + 91 * 86400)
            check("consolidate:promoted", rep["promoted_count"] >= 1)
            check("consolidate:archived", rep["archived_count"] >= 1)
            sem_hits = m.recall("泄露审计", layers=["semantic"], k=3)
            check("consolidate:semantic_recallable", any("泄露审计" in h["content"] for h in sem_hits))
            ctx = m.build_context("青龙模型 幻觉 15% 记忆", max_chars=400)
            check("context:budget", 0 < len(ctx) <= 400)
            check("context:no_superseded", "张三" not in ctx)
            snap = Path(td) / "snap.json"
            m.export_snapshot(snap)
            check("integrity:ok", m.check_integrity()["ok"])

        with PermanentMemory(db) as m2:
            check("restart:recall", any("东方青龙" in h["content"] for h in m2.recall("东方青龙", k=3)))
            check("restart:model_version", m2.model_version() == "10m-v3")
        with PermanentMemory(Path(td) / "new.db") as m3:
            m3.set_model_version("80m-candidate")
            m3.import_snapshot(snap)
            check("migrate:count", len(m3.list(limit=1000)) >= len(facts))
            check("migrate:identity", any("东方青龙" in h["content"] for h in m3.recall("东方青龙", k=3)))
            check("migrate:timeline", (m3.get("owner", as_of=1500.0) or {}).get("content") == "项目负责人是张三")
            check("migrate:integrity", m3.check_integrity()["ok"])

    passed = sum(1 for c in cases if c["ok"])
    total = len(cases)
    return {
        "kind": "amika_permanent_memory_self_eval",
        "scope": "controlled_synthetic_self_eval_not_public_benchmark",
        "passed": passed == total,
        "passed_count": passed,
        "total": total,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "cases": cases,
        "boundary": "受控自测，只验证持久化/检索/冲突/固化/迁移机制；不冒充 LongMemEval 等公开基准成绩。",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-out", default="")
    args = ap.parse_args(argv)
    rep = _run_suite()
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
