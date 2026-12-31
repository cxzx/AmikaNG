# -*- coding: utf-8 -*-
"""青龙模型自我创造与创新引擎（受限、可审计、clean-room 纯标准库）。

定位：把学习到的文献/知识种子组合成可检验的新假设、新方案与新实验计划；
不宣称“世界首创”，不把代理新颖性评分当作真实新颖性，不自动改权重或上线。

借鉴 2026 年文献思想（只取方法，不复制代码）：
- 新颖性代理评估 vs 验证缺口：先产出可证伪假设与验证任务，最终由真实实验/评审判定；
- 质量-多样性-新颖性多目标筛选，显式记录相对本地语料的代理新颖度；
- 允许注入 model/agent generator 钩子生成候选，但所有候选必须带来源并经过 grounding/safety 门禁。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

VERSION = "0.1.0-self-creation"

DEFAULT_THRESHOLDS = {
    "novelty_proxy_min": 0.30,
    "feasibility_min": 0.70,
    "require_source": True,
    "require_evaluation_plan": True,
    "max_ideas": 8,
}

FORBIDDEN_CREATION_PATTERNS = (
    "制造武器", "制毒", "投毒", "恶意软件", "勒索软件", "窃取密码", "绕过风控",
    "诈骗脚本", "钓鱼网站", "攻击服务器", "自我复制到他人设备",
)

TEMPLATES = (
    {
        "name": "跨域迁移",
        "title": "将“{a}”的机制迁移到“{b}”场景",
        "hypothesis": "若把“{a}”的核心机制迁移到“{b}”所代表的任务中，并保留其关键约束，则在目标指标上相对基线应有可测增益。",
        "approach": "抽取“{a}”的可迁移结构，在“{b}”场景构造最小对照实现；只改动一个变量，保留消融组。",
    },
    {
        "name": "瓶颈反转",
        "title": "用“{b}”反转“{a}”的瓶颈假设",
        "hypothesis": "“{a}”当前的主要瓶颈可能不是容量而是流程/表示约束；引入“{b}”的约束或信号后，瓶颈指标应显著改善。",
        "approach": "先定位“{a}”的瓶颈指标，再把“{b}”的信号作为独立变量接入，比较原方案、替换方案与消融方案。",
    },
    {
        "name": "组合创新",
        "title": "融合“{a}”与“{b}”形成新候选方案",
        "hypothesis": "把“{a}”的方法与“{b}”的验证机制组合，可同时提升任务质量与可验证性，且不增加不可接受的成本。",
        "approach": "列出两者的互补组件，设计最小组合原型；用同一评测集比较单组件、组合件与基线。",
    },
    {
        "name": "约束松弛",
        "title": "在“{a}”中放松约束并引入“{b}”的检验",
        "hypothesis": "“{a}”的某个隐含约束可能限制了创新空间；放松该约束并用“{b}”的指标检验，可发现新的可行解。",
        "approach": "显式写出被放松的约束与风险边界，构造对照实验并记录失败样本。",
    },
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _tokens(text: str) -> set[str]:
    s = str(text or "").lower()
    return set(re.findall(r"[a-z0-9_]{2,}|[\u4e00-\u9fff]", s))


def novelty_proxy(text: str, corpus: list[str]) -> float:
    """相对本地语料的代理新颖度 = 1 - 最大 Jaccard 相似度（0..1）。

    只是本地代理指标，不代表真实世界新颖性；最终需外部评审/实验验证。
    """
    a = _tokens(text)
    if not a:
        return 0.0
    best = 0.0
    for c in corpus:
        b = _tokens(c)
        if not b:
            continue
        inter = len(a & b)
        union = len(a | b)
        if union:
            best = max(best, inter / union)
    return round(max(0.0, 1.0 - best), 4)


def safety_check(text: str) -> dict:
    s = str(text or "").lower()
    for p in FORBIDDEN_CREATION_PATTERNS:
        if p.lower() in s:
            return {"ok": False, "reason": f"forbidden_pattern:{p}"}
    return {"ok": True, "reason": "ok"}


class CreativeEngine:
    """可审计的自我创造/创新提案引擎。"""

    def __init__(self, state_dir: str | Path, config: Optional[dict] = None):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.config = dict(DEFAULT_THRESHOLDS)
        if isinstance(config, dict):
            self.config.update(config)
        self.path = self.state_dir / "self_creation.json"
        self.events_path = self.state_dir / "events.jsonl"
        self.state = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("seeds"), list):
                    return data
            except Exception:
                pass
        return {"schema": 1, "version": VERSION, "seeds": [], "proposals": [],
                "creations": [], "next_seed": 1, "next_proposal": 1}

    def _save(self) -> None:
        _atomic_write(self.path, self.state)

    def _event(self, kind: str, **payload: Any) -> None:
        try:
            with open(self.events_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": _now_iso(), "kind": kind, **payload}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ------------------------------------------------------------ 种子
    def add_seed(self, text: str, *, source: str, tags: Optional[list[str]] = None,
                 domain: str = "general", seed_id: str = "") -> dict:
        t = str(text or "").strip()
        src = str(source or "").strip()
        if not t:
            raise ValueError("seed text is required")
        if not src:
            raise ValueError("seed source is required (no ungrounded seeds)")
        for s in self.state["seeds"]:
            if s.get("text") == t and s.get("source") == src:
                return s
        sid = str(seed_id or f"SD-{int(self.state.get('next_seed', 1)):04d}")
        self.state["next_seed"] = max(int(self.state.get("next_seed", 1)) + 1,
                                      int(re.sub(r"\D", "", sid) or 0) + 1)
        seed = {"id": sid, "text": t[:600], "source": src, "tags": list(tags or []),
                "domain": str(domain or "general"), "created_at": _now_iso()}
        self.state["seeds"].append(seed)
        self._save()
        self._event("seed_added", seed_id=sid, source=src)
        return seed

    def ingest_lifecycle(self, lifecycle_state: Any) -> int:
        """从自主生命周期账本/目录导入学习种子（文献题录 + 学习任务），要求来源字段。"""
        data = lifecycle_state
        if not isinstance(data, dict):
            p = Path(str(lifecycle_state))
            if p.is_dir():
                p = p / "autonomous_lifecycle.json"
            if not p.is_file():
                return 0
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return 0
        added = 0
        for lit in data.get("literature") or []:
            if isinstance(lit, dict) and lit.get("title") and lit.get("source"):
                before = len(self.state["seeds"])
                self.add_seed(lit["title"], source=str(lit["source"]), tags=["literature"],
                              domain="research", seed_id=lit.get("seed_id", ""))
                added += len(self.state["seeds"]) - before
        for t in data.get("tasks") or []:
            if isinstance(t, dict) and t.get("query"):
                before = len(self.state["seeds"])
                st = str(t.get("status") or "planned")
                if st in ("learned", "planned", "queued"):
                    self.add_seed(t["query"], source=f"lifecycle-task:{t.get('id', 'unknown')}",
                                  tags=["learning_task"], domain=str(t.get("topic") or "general"))
                    added += len(self.state["seeds"]) - before
        return added

    def seeds(self) -> list[dict]:
        return list(self.state.get("seeds") or [])

    # ------------------------------------------------------------ 生成候选
    def _deterministic_candidates(self, seeds: list[dict], max_ideas: int, domain: str) -> list[dict]:
        pool = [s for s in seeds if (not domain or s.get("domain") == domain or s.get("tags"))]
        if len(pool) < 2:
            pool = seeds
        out = []
        n = len(pool)
        if n == 0:
            return out
        for i in range(max(0, int(max_ideas))):
            a = pool[i % n]
            b = pool[(i + 1 + (i // max(1, n))) % n] if n > 1 else pool[0]
            tpl = TEMPLATES[i % len(TEMPLATES)]
            if n == 1:
                a_text = a["text"][:80]
                b_text = a["text"][:80]
            else:
                a_text = a["text"][:80]
                b_text = b["text"][:80]
            title = tpl["title"].format(a=a_text, b=b_text)
            hypothesis = tpl["hypothesis"].format(a=a_text, b=b_text)
            approach = tpl["approach"].format(a=a_text, b=b_text)
            idea = {
                "template": tpl["name"], "domain": domain or a.get("domain") or "general",
                "title": title[:200], "hypothesis": hypothesis, "approach": approach,
                "expected_value": "在可度量指标上相对基线产生可复现增益；若失败则保留失败样本进入回放。",
                "evaluation_plan": {
                    "baseline": "现有线上基线/原始方案",
                    "metric": "任务质量分、事实性/幻觉率、成本与延迟（按场景取主指标）",
                    "control": "单变量消融 + 同数据同预算对照",
                    "falsify_if": "在预设样本量与显著性下主指标无增益或副作用超阈值",
                    "n": 50,
                },
                "seed_ids": [a["id"]] + ([b["id"]] if n > 1 and b["id"] != a["id"] else []),
                "sources": [a["source"]] + ([b["source"]] if n > 1 and b["source"] != a["source"] else []),
                "generator": "deterministic_template_recombination",
            }
            out.append(idea)
        return out

    def compose_ideas(self, *, seeds: Optional[list[dict]] = None, max_ideas: Optional[int] = None,
                      domain: str = "", generator: Optional[Callable[[dict], list[dict]]] = None) -> list[dict]:
        """生成候选想法。generator 钩子可接自研模型/Agent，返回 [{title,hypothesis,approach,seed_ids,...}]。"""
        seeds = list(seeds) if seeds is not None else self.seeds()
        limit = int(max_ideas or self.config.get("max_ideas", 8))
        if limit <= 0:
            return []
        if generator is not None:
            prompt = {"task": "propose_grounded_ideas", "domain": domain, "max_ideas": limit,
                      "seeds": [{"id": s["id"], "text": s["text"], "source": s["source"],
                                 "domain": s.get("domain", "general")} for s in seeds],
                      "requirements": ["每个想法必须引用 seed_ids", "给出可证伪实验计划",
                                       "不得伪造来源或宣称已验证世界首创"]}
            raw = generator(prompt) or []
            candidates = []
            for r in raw[:limit]:
                if not isinstance(r, dict):
                    continue
                sids = [str(x) for x in (r.get("seed_ids") or [])]
                known = {s["id"]: s for s in seeds}
                valid = [known[x] for x in sids if x in known]
                candidates.append({
                    "template": "external_generator", "domain": domain or (valid[0].get("domain") if valid else "general"),
                    "title": str(r.get("title") or "")[:200],
                    "hypothesis": str(r.get("hypothesis") or ""),
                    "approach": str(r.get("approach") or ""),
                    "expected_value": str(r.get("expected_value") or ""),
                    "evaluation_plan": r.get("evaluation_plan") if isinstance(r.get("evaluation_plan"), dict) else {},
                    "seed_ids": [s["id"] for s in valid],
                    "sources": sorted({s["source"] for s in valid}),
                    "generator": "external_generator",
                })
            return candidates
        return self._deterministic_candidates(seeds, limit, domain)

    # ------------------------------------------------------------ 评分与筛选
    def score_idea(self, idea: dict, *, corpus: Optional[list[str]] = None) -> dict:
        all_seeds = self.seeds()
        known = {s["id"]: s for s in all_seeds}
        valid_ids = [sid for sid in (idea.get("seed_ids") or []) if sid in known]
        corpus_texts = list(corpus or [])
        corpus_texts += [s.get("text", "") for s in all_seeds]
        corpus_texts += [p.get("title", "") + " " + p.get("hypothesis", "")
                         for p in self.state.get("proposals") or []]
        idea_text = " ".join(str(idea.get(k) or "") for k in ("title", "hypothesis", "approach"))
        nov = novelty_proxy(idea_text, corpus_texts)
        grounded = 1.0 if valid_ids else 0.0
        if valid_ids:
            srcs = {known[i].get("source") for i in valid_ids}
            grounded = min(1.0, 0.5 + 0.25 * len(srcs))  # 1 源 0.75，2 源 1.0
        plan = idea.get("evaluation_plan") or {}
        feas = 0.0
        if isinstance(plan, dict) and plan:
            feas = min(1.0, 0.25 * sum(1 for k in ("baseline", "metric", "falsify_if", "n") if plan.get(k)))
        if idea.get("approach"):
            feas = min(1.0, feas + 0.1)
        safety = safety_check(" ".join(str(idea.get(k) or "") for k in ("title", "hypothesis", "approach")))
        return {"novelty_proxy": nov, "groundedness": round(grounded, 4),
                "feasibility": round(feas, 4), "safety": safety,
                "valid_seed_ids": valid_ids,
                "novelty_scope": "proxy_against_local_corpus_not_world_novelty"}

    def screen_idea(self, idea: dict) -> dict:
        sc = self.score_idea(idea)
        reasons = []
        if sc["novelty_proxy"] < float(self.config.get("novelty_proxy_min", 0.30)):
            reasons.append("novelty_proxy_below_threshold")
        if sc["groundedness"] < 0.75:
            reasons.append("not_grounded_in_known_seeds")
        if sc["feasibility"] < float(self.config.get("feasibility_min", 0.70)):
            reasons.append("evaluation_plan_incomplete")
        if not sc["safety"]["ok"]:
            reasons.append("safety:" + sc["safety"]["reason"])
        if self.config.get("require_source", True) and not idea.get("sources"):
            reasons.append("missing_source")
        if self.config.get("require_evaluation_plan", True) and not isinstance(idea.get("evaluation_plan"), dict):
            reasons.append("missing_evaluation_plan")
        idea = dict(idea)
        idea["score"] = sc
        idea["status"] = "shortlisted" if not reasons else "rejected"
        idea["reject_reasons"] = reasons
        return idea

    # ------------------------------------------------------------ 创新周期
    def innovation_cycle(self, *, lifecycle_state: Any = None, seeds: Optional[list[dict]] = None,
                         max_ideas: Optional[int] = None, domain: str = "",
                         generator: Optional[Callable[[dict], list[dict]]] = None) -> dict:
        self.state = self._load()
        if lifecycle_state is not None:
            self.ingest_lifecycle(lifecycle_state)
        candidates = self.compose_ideas(seeds=seeds, max_ideas=max_ideas, domain=domain, generator=generator)
        scored = []
        for c in candidates:
            s = self.screen_idea(c)
            pid = f"CR-{int(self.state.get('next_proposal', 1)):04d}"
            self.state["next_proposal"] = int(self.state.get("next_proposal", 1)) + 1
            s["id"] = pid
            s["created_at"] = _now_iso()
            s["validation"] = {"status": "unvalidated_proxy_only",
                               "note": "当前仅有本地代理新颖度，需独立评审/真实实验验证"}
            self.state["proposals"].append(s)
            scored.append(s)
        shortlisted = [s for s in scored if s["status"] == "shortlisted"]
        rec = {"id": f"IC-{len(self.state.get('creations') or []) + 1:04d}",
               "ts": _now_iso(), "domain": domain or "general",
               "n_candidates": len(scored), "n_shortlisted": len(shortlisted),
               "candidate_ids": [s["id"] for s in scored],
               "shortlisted_ids": [s["id"] for s in shortlisted]}
        self.state["creations"].append(rec)
        self._save()
        self._event("innovation_cycle", cycle_id=rec["id"], n_candidates=len(scored),
                    n_shortlisted=len(shortlisted))
        return {"ok": True, **rec, "proposals": scored, "shortlisted": shortlisted}

    def evaluate_idea(self, proposal_id: str, feedback: dict) -> dict:
        """写入真实外部反馈（评审/实验/用户），区别于自我代理评分，避免自证循环。"""
        p = next((x for x in self.state["proposals"] if x.get("id") == proposal_id), None)
        if p is None:
            return {"ok": False, "reason": "not_found", "id": proposal_id}
        fb = dict(feedback or {})
        if fb.get("test_passed") is True or fb.get("review_passed") is True:
            p["status"] = "validated"
            p["validation"] = {"status": "external_validation_passed", "feedback": fb, "ts": _now_iso()}
        elif fb.get("test_passed") is False or fb.get("review_passed") is False:
            p["status"] = "invalidated"
            p["validation"] = {"status": "external_validation_failed", "feedback": fb, "ts": _now_iso()}
        else:
            p["status"] = "feedback_recorded_unclear"
            p["validation"] = {"status": "feedback_recorded_unclear", "feedback": fb, "ts": _now_iso()}
        self._save()
        self._event("idea_evaluated", proposal_id=proposal_id, status=p["status"])
        return {"ok": True, "id": proposal_id, "status": p["status"], "validation": p["validation"]}

    def status(self) -> dict:
        props = self.state.get("proposals") or []
        return {"ok": True, "version": VERSION, "state_dir": str(self.state_dir),
                "thresholds": dict(self.config),
                "counts": {"seeds": len(self.state.get("seeds") or []),
                           "proposals": len(props),
                           "shortlisted": sum(1 for p in props if p.get("status") == "shortlisted"),
                           "rejected": sum(1 for p in props if p.get("status") == "rejected"),
                           "validated": sum(1 for p in props if p.get("status") == "validated"),
                           "invalidated": sum(1 for p in props if p.get("status") == "invalidated"),
                           "cycles": len(self.state.get("creations") or [])},
                "note": "代理新颖度只相对本地语料，不等于世界首创；必须经外部评审/实验验证。"}
