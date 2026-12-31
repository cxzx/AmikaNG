# -*- coding: utf-8 -*-
"""青龙模型自主生命周期管理（自我求知 / 主动学习 / 自我进化 / 自愈 / 安全自保 / 服务器维护）。

设计边界（2026-12-31 文献调研后落地，clean-room 自研）：
- 只编排已有可审计模块与门禁，不直接改动权重、不绕过质量门禁；
- 默认只读/提案：维护、自愈、封禁、清理、晋升等写操作必须 apply=True 且 confirm=True；
- 永远禁止对外攻击、删除用户数据、越过质量门禁晋升、伪造能力声明；
- 所有计划、决策、证据写入本地 JSON 账本与 JSONL 事件日志，可复核、可回滚。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

VERSION = "0.1.0-autonomous-lifecycle"

DEFAULT_POLICY = {
    "mode": "guarded_autonomy",
    "learning_scope": "amika-learning",
    "max_tasks_per_cycle": 8,
    "idle_learning_enabled": True,
    "require_confirm_for_writes": True,
    "forbidden_actions": [
        "outbound_attack", "delete_user_data", "bypass_gate",
        "unconfirmed_write", "fake_capability_claim",
    ],
    "confirm_actions": [
        "promote_model", "apply_code_patch", "self_heal_restore",
        "block_ip", "active_defense", "clean_temp", "apply_update",
        "implement_creation",
    ],
    "note": "默认只读巡检+生成计划；写操作必须 apply+confirm；禁止对外攻击与绕过门禁。",
}

DEFAULT_LEARNING_TOPICS = [
    ("self_evolving_agents", "self-evolving agents survey continual learning 2026", "自我进化与持续学习"),
    ("hallucination_grounding", "LLM hallucination evidence grounding verification 2026", "证据核验与幻觉抑制"),
    ("agent_self_defense", "LLM agent prompt injection self-defense recovery 2026", "Agent 提示注入防御与恢复"),
    ("long_context", "long context LLM compression retrieval evaluation 2026", "长上下文处理与评测"),
    ("agentic_aiops", "agentic AIOps self-healing server operations survey 2026", "服务器自愈与自治运维"),
    ("industry_multimodal", "multimodal LLM industry medical industrial finance agriculture benchmark", "行业多模态能力"),
]

GAP_TOPICS = {
    "hallucination": ("hallucination_grounding", "LLM hallucination evidence grounding verification 2026",
                      "证据核验与幻觉抑制"),
    "industry_multimodal": ("industry_multimodal", "multimodal LLM industry medical industrial finance agriculture benchmark",
                            "六行业多模态能力"),
    "reasoning": ("reasoning_code", "small language model reasoning math curriculum learning 2026",
                  "小模型推理课程"),
    "code": ("reasoning_code", "small language model code generation execution feedback 2026",
             "代码生成与执行器校验"),
    "long_context": ("long_context", "long context LLM compression retrieval evaluation 2026",
                     "长上下文处理与评测"),
    "retention": ("continual_learning", "continual learning replay catastrophic forgetting small model 2026",
                  "持续学习与旧任务回放"),
    "regression": ("continual_learning", "continual learning replay catastrophic forgetting small model 2026",
                   "持续学习与旧任务回放"),
    "safety": ("agent_self_defense", "LLM agent prompt injection self-defense recovery 2026",
               "Agent 提示注入防御与恢复"),
    "learning": ("agentic_aiops", "agentic AIOps self-healing server operations survey 2026",
                 "服务器自愈与自治运维"),
}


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


def check_action(action: str, *, apply: bool = False, confirm: bool = False,
                 gate_passed: bool = True, has_evidence: bool = True,
                 policy: Optional[dict] = None) -> dict:
    """统一安全策略判定：返回 {allowed, reason, action}。不会执行任何动作。"""
    pol = dict(DEFAULT_POLICY)
    if policy:
        pol.update(policy)
    act = str(action or "").strip()
    if not act:
        return {"allowed": False, "reason": "empty_action", "action": act}
    if act in set(pol.get("forbidden_actions") or []):
        return {"allowed": False, "reason": "forbidden_action", "action": act}
    if act == "promote_model" and not gate_passed:
        return {"allowed": False, "reason": "quality_gate_not_passed", "action": act}
    if act in ("block_ip", "active_defense") and not has_evidence:
        return {"allowed": False, "reason": "no_evidence", "action": act}
    if act in set(pol.get("confirm_actions") or []):
        if pol.get("require_confirm_for_writes", True) and not (apply and confirm):
            return {"allowed": False, "reason": "requires_apply_and_confirm", "action": act}
    return {"allowed": True, "reason": "ok", "action": act}


class AutonomousLifecycle:
    """自主求知/进化/自愈/安全/维护的编排与账本。"""

    def __init__(self, state_dir: str | Path, config: Optional[dict] = None,
                 policy: Optional[dict] = None):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.config = config if isinstance(config, dict) else {}
        self.policy = dict(DEFAULT_POLICY)
        if policy:
            self.policy.update(policy)
        self.ledger_path = self.state_dir / "autonomous_lifecycle.json"
        self.events_path = self.state_dir / "events.jsonl"
        self.learning_db_path = self.state_dir / "learning_memory.sqlite3"
        self.state = self._load()

    # ------------------------------------------------------------ 账本
    def _load(self) -> dict:
        if self.ledger_path.exists():
            try:
                data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("tasks"), list):
                    return data
            except Exception:
                pass
        return {
            "schema": 1, "version": VERSION, "created_at": _now_iso(),
            "tasks": [], "sessions": [], "improvements": [],
            "healing": [], "defense": [], "maintenance": [], "creation": [], "cycles": [],
            "next_task": 1,
        }

    def _save(self) -> None:
        _atomic_write(self.ledger_path, self.state)

    def _event(self, kind: str, **payload: Any) -> dict:
        ev = {"ts": _now_iso(), "kind": kind, **payload}
        try:
            with open(self.events_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return ev

    # ------------------------------------------------------------ 自我求知 / 主动学习
    def queue_research(self, query: str, *, topic: str = "", priority: float = 0.5,
                       reason: str = "", source_gap: str = "") -> dict:
        q = str(query or "").strip()
        if not q:
            raise ValueError("query is required")
        for t in self.state["tasks"]:
            if t.get("query") == q and t.get("status") in ("queued", "planned"):
                return t
        tid = f"LT-{int(self.state.get('next_task', 1)):04d}"
        self.state["next_task"] = int(self.state.get("next_task", 1)) + 1
        task = {"id": tid, "query": q, "topic": str(topic or "general"),
                "priority": max(0.0, min(1.0, float(priority))),
                "reason": str(reason or ""), "source_gap": str(source_gap or ""),
                "status": "queued", "created_at": _now_iso(), "session_id": None}
        self.state["tasks"].append(task)
        self._save()
        self._event("task_queued", task_id=tid, query=q, topic=task["topic"])
        return task

    def discover_knowledge_gaps(self, eval_report: Optional[dict]) -> list[dict]:
        """从评测/门禁失败项生成学习任务；无报告时只返回空列表。"""
        if not isinstance(eval_report, dict) or not eval_report:
            return []
        try:
            from .self_upgrade import check_gates
            gate = check_gates(eval_report)
            failed = list(gate.get("failed") or [])
        except Exception:
            failed = []
            for k in ("hallucination_rate", "industry_multimodal_accuracy", "reasoning_pass_rate",
                      "code_pass_rate", "long_context_recall", "old_task_retention",
                      "regression_pass_rate"):
                v = eval_report.get(k)
                if v is None or (k == "hallucination_rate" and float(v) > 0.15) or \
                        (k != "hallucination_rate" and float(v) < 0.75):
                    failed.append(k.replace("_rate", "").replace("_accuracy", ""))
        out = []
        for name in failed:
            key = str(name)
            alias = {
                "industry_multimodal_accuracy": "industry_multimodal",
                "reasoning_pass_rate": "reasoning",
                "code_pass_rate": "code",
                "long_context_recall": "long_context",
                "old_task_retention": "retention",
                "regression_pass_rate": "regression",
            }.get(key, key)
            topic, query, label = GAP_TOPICS.get(
                alias, (alias, f"{alias} improvement 2026", alias))
            out.append(self.queue_research(query, topic=topic, priority=0.9,
                                           reason=f"评测门禁未通过：{label}",
                                           source_gap=key))
        return out

    def queue_default_topics(self) -> list[dict]:
        return [self.queue_research(q, topic=t, priority=0.5, reason="空闲期主动求知")
                for t, q, _label in DEFAULT_LEARNING_TOPICS]

    def _ingest_knowledge(self, items: list[dict]) -> list[dict]:
        """把已核验的学习条目写入永久记忆（scope=amika-learning），不伪造来源。"""
        if not items:
            return []
        try:
            from .memory_bridge import PermanentChatMemory
        except Exception as exc:
            return [{"ok": False, "error": f"memory_bridge unavailable: {exc}"}]
        cfg = {"enabled": True, "permanent_db_path": str(self.learning_db_path),
               "chat": {"enabled": True, "min_user_chars": 2, "top_k": 5, "max_chars": 800}}
        mem = PermanentChatMemory(cfg, self.state_dir)
        out = []
        try:
            for it in items:
                if not isinstance(it, dict):
                    continue
                content = str(it.get("content") or "").strip()
                if not content:
                    continue
                title = str(it.get("title") or content[:32])
                source = str(it.get("source") or "unverified")
                tags = list(it.get("tags") or [])
                try:
                    mid = mem.add(content, title=title, kind=str(it.get("kind") or "fact"),
                                  source=source, tags=tags, scope=str(self.policy.get("learning_scope", "amika-learning")))
                    out.append({"ok": True, "id": mid, "source": source})
                except Exception as exc:
                    out.append({"ok": False, "error": str(exc), "source": source})
        finally:
            try:
                mem.close()
            except Exception:
                pass
        return out

    def literature_search(self, query: str, *, limit: int = 3, online: bool = True,
                          search_fn=None, timeout: float = 12.0) -> dict:
        """调用项目现有学术检索（arXiv/Semantic Scholar）获取公开文献题录与摘要。

        只把真实返回的题录写入结果；网络失败时返回 errors，不编造文献。
        """
        try:
            try:
                from ..research.literature import search_literature
            except Exception:
                # 某些精简部署缺少 research 包的其它子模块；literature.py 本身仅依赖标准库，直接按文件加载。
                lit_path = Path(__file__).resolve().parents[1] / "research" / "literature.py"
                spec = importlib.util.spec_from_file_location("amika_literature_standalone", lit_path)
                if spec is None or spec.loader is None:
                    raise ImportError(f"cannot load {lit_path}")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                search_literature = mod.search_literature
            raw = search_literature(str(query or ""), limit=max(1, int(limit)), online=bool(online),
                                    search_fn=search_fn, timeout=float(timeout))
        except Exception as exc:
            return {"ok": False, "query": str(query or ""), "items": [], "errors": [f"{type(exc).__name__}: {exc}"]}
        items = []
        for r in raw.get("results") or []:
            if not isinstance(r, dict):
                continue
            title = str(r.get("title") or "").strip()
            url = str(r.get("url") or "").strip()
            doi = str(r.get("doi") or "").strip()
            source = url or (f"https://doi.org/{doi}" if doi else "")
            if not title or not source:
                continue
            abstract = str(r.get("abstract") or "").strip()
            authors = r.get("authors") or []
            if isinstance(authors, list):
                authors = ", ".join(str(a) for a in authors[:6])
            year = r.get("year")
            content = f"{title}\n作者：{authors}\n年份：{year}\n摘要：{abstract[:1800]}"
            items.append({"title": title[:200], "content": content, "source": source,
                          "tags": ["literature", "abstract_only", str(r.get("source") or "unknown")],
                          "url": source, "doi": doi, "year": year})
        self.state.setdefault("literature", [])
        self.state["literature"].extend([{"query": str(query or ""), "title": it["title"],
                                          "source": it["source"], "ts": _now_iso()} for it in items])
        self._save()
        return {"ok": bool(items), "query": str(query or ""), "items": items,
                "errors": list(raw.get("errors") or [])}

    def idle_learning_cycle(self, eval_report: Optional[dict] = None, *,
                            user_active: bool = False,
                            max_tasks: Optional[int] = None,
                            knowledge_items: Optional[list[dict]] = None,
                            online_search: bool = False,
                            search_fn=None, search_limit: int = 3,
                            search_timeout: float = 12.0) -> dict:
        """空闲主动学习：无用户使用时挑选/生成学习任务，可选接收已核验知识入库。"""
        if user_active:
            res = {"ok": True, "ran": False, "reason": "user_active",
                   "queued": 0, "session": None, "ingested": []}
            self._event("idle_learning_skipped", reason="user_active")
            return res
        if not self.policy.get("idle_learning_enabled", True):
            res = {"ok": True, "ran": False, "reason": "idle_learning_disabled",
                   "queued": 0, "session": None, "ingested": []}
            self._event("idle_learning_skipped", reason="disabled")
            return res
        if eval_report:
            self.discover_knowledge_gaps(eval_report)
        limit = int(max_tasks or self.policy.get("max_tasks_per_cycle", 8))
        queued = [t for t in self.state["tasks"] if t.get("status") == "queued"]
        if len(queued) < limit:
            self.queue_default_topics()
            queued = [t for t in self.state["tasks"] if t.get("status") == "queued"]
        queued.sort(key=lambda t: (-float(t.get("priority", 0.0)), t.get("id", "")))
        picked = queued[:max(1, limit)]
        sid = f"LS-{len(self.state['sessions']) + 1:04d}"
        items = list(knowledge_items or [])
        search_log = []
        if online_search:
            for t in picked:
                sr = self.literature_search(t.get("query", ""), limit=search_limit,
                                            online=True, search_fn=search_fn, timeout=search_timeout)
                search_log.append({"task_id": t.get("id"), "query": t.get("query"),
                                   "ok": sr.get("ok"), "n_items": len(sr.get("items") or []),
                                   "errors": sr.get("errors") or []})
                items.extend(sr.get("items") or [])
                if sr.get("ok"):
                    t["status"] = "searching_done"
        ingested = self._ingest_knowledge(items)
        for t in picked:
            if t.get("status") == "searching_done":
                t["status"] = "learned" if ingested and any(x.get("ok") for x in ingested) else "planned"
            elif ingested and all(x.get("ok") for x in ingested):
                t["status"] = "learned"
            else:
                t["status"] = "planned"
            t["session_id"] = sid
            t["planned_at"] = _now_iso()
        session = {"id": sid, "started_at": _now_iso(), "user_active": False,
                   "tasks": [t["id"] for t in picked],
                   "task_topics": [t.get("topic") for t in picked],
                   "knowledge_items": len(knowledge_items or []),
                   "online_search": bool(online_search), "search_log": search_log,
                   "ingested": ingested,
                   "status": "completed" if ingested else "planned"}
        self.state["sessions"].append(session)
        self._save()
        self._event("idle_learning_cycle", session_id=sid, tasks=[t["id"] for t in picked],
                    ingested=len(ingested), status=session["status"])
        return {"ok": True, "ran": True, "session": session,
                "tasks": [dict(t) for t in picked], "ingested": ingested,
                "queued_total": len(queued)}

    # ------------------------------------------------------------ 自我进化 / 自我完善
    def self_improve_cycle(self, eval_report: dict, *, candidate_version: str = "",
                           shadow_report: Optional[dict] = None,
                           apply: bool = False, confirm: bool = False) -> dict:
        """门禁校验 + 生成自我进化提案；仅门禁和影子验证都通过且 apply+confirm 才登记晋升。"""
        from .self_upgrade import SelfUpgradeManager, check_gates, next_actions
        gate = check_gates(eval_report or {})
        actions = next_actions(gate)
        decision = check_action("promote_model", apply=apply, confirm=confirm,
                                gate_passed=bool(gate.get("passed")), policy=self.policy)
        proposal = {
            "id": f"IP-{len(self.state['improvements']) + 1:04d}",
            "created_at": _now_iso(), "candidate_version": str(candidate_version or ""),
            "gate_passed": bool(gate.get("passed")), "failed": gate.get("failed", []),
            "actions": actions, "shadow_passed": bool(isinstance(shadow_report, dict) and shadow_report.get("passed")),
            "apply": bool(apply), "confirm": bool(confirm), "status": "proposed",
        }
        promoted = None
        if decision["allowed"]:
            if not proposal["shadow_passed"]:
                proposal["status"] = "blocked_shadow_not_passed"
            elif not candidate_version:
                proposal["status"] = "blocked_missing_version"
            else:
                mgr = SelfUpgradeManager(self.state_dir / "self_upgrade")
                try:
                    mgr.register_candidate(candidate_version, eval_report)
                except ValueError:
                    pass
                promoted = mgr.promote(candidate_version, require_shadow_pass=True, shadow_report=shadow_report)
                proposal["status"] = "promoted" if promoted.get("ok") else "blocked_promote"
                proposal["promote_result"] = promoted
        elif not gate.get("passed"):
            proposal["status"] = "blocked_quality_gate"
        else:
            proposal["status"] = "preview"
        self.state["improvements"].append(proposal)
        self._save()
        self._event("self_improve_cycle", proposal_id=proposal["id"],
                    status=proposal["status"], gate_passed=proposal["gate_passed"])
        return {"ok": proposal["status"] in ("preview", "promoted"), **proposal, "gate": gate}

    # ------------------------------------------------------------ 自愈 / 安全自保 / 服务器维护
    def self_heal_cycle(self, config: Optional[dict] = None, *, apply: bool = False,
                        confirm: bool = False) -> dict:
        cfg = config if isinstance(config, dict) else self.config
        decision = check_action("self_heal_restore", apply=apply, confirm=confirm, policy=self.policy)
        try:
            from .. import autorepair
            result = autorepair.repair_cycle(cfg, apply=bool(apply and confirm), confirm=bool(confirm))
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        rec = {"ts": _now_iso(), "allowed": decision["allowed"], "apply": bool(apply and confirm),
               "ok": bool(result.get("ok")), "actions": result.get("actions") or [],
               "next_actions": result.get("next_actions") or []}
        self.state["healing"].append(rec)
        self._save()
        self._event("self_heal_cycle", allowed=decision["allowed"], ok=rec["ok"])
        return {"ok": True, "decision": decision, "result": result, "record": rec}

    def self_defense_cycle(self, config: Optional[dict] = None, *, apply: bool = False,
                           confirm: bool = False) -> dict:
        cfg = config if isinstance(config, dict) else self.config
        allowed = bool(apply and confirm)
        decision = check_action("active_defense", apply=apply, confirm=confirm,
                                has_evidence=True, policy=self.policy)
        try:
            from .. import selfmaint, hostguard
            audit = selfmaint.security_audit(cfg, full_scan=False)
            monitor = hostguard.monitor_cycle(cfg, apply=bool(allowed and decision["allowed"]))
        except Exception as exc:
            audit = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "summary": {}}
            monitor = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "actions": []}
        imm = self.immunity().status()
        rec = {"ts": _now_iso(), "allowed": decision["allowed"], "apply": bool(allowed and decision["allowed"]),
               "security_ok": bool(audit.get("ok")), "findings": audit.get("summary") or {},
               "monitor_ok": bool(monitor.get("ok")),
               "antibodies_active": (imm.get("counts") or {}).get("active", 0),
               "actions": monitor.get("actions") or []}
        self.state["defense"].append(rec)
        self._save()
        self._event("self_defense_cycle", allowed=rec["allowed"], security_ok=rec["security_ok"],
                    monitor_ok=rec["monitor_ok"])
        return {"ok": True, "decision": decision, "security_audit": audit,
                "host_monitor": monitor, "record": rec}

    def server_maintenance_cycle(self, config: Optional[dict] = None, *, apply: bool = False,
                                 confirm: bool = False) -> dict:
        cfg = config if isinstance(config, dict) else self.config
        decision = check_action("clean_temp", apply=apply, confirm=confirm, policy=self.policy)
        try:
            from .. import selfmaint
            report = selfmaint.maintenance_report(cfg, save=False)
            cleanup = selfmaint.clean_temp(cfg, dry_run=not (bool(apply and confirm) and decision["allowed"]))
        except Exception as exc:
            report = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "issues": []}
            cleanup = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        rec = {"ts": _now_iso(), "allowed": decision["allowed"], "apply": bool(apply and confirm and decision["allowed"]),
               "maintenance_ok": bool(report.get("ok")),
               "issues": len((report.get("environment") or {}).get("issues") or []),
               "cleanup": {"dry_run": cleanup.get("dry_run", True), "removed": cleanup.get("removed", 0),
                           "freed_bytes": cleanup.get("freed_bytes", 0)}}
        self.state["maintenance"].append(rec)
        self._save()
        self._event("server_maintenance_cycle", allowed=rec["allowed"], maintenance_ok=rec["maintenance_ok"])
        return {"ok": True, "decision": decision, "report": report,
                "cleanup": cleanup, "record": rec}

    # ------------------------------------------------------------ 安全免疫（抗体库）
    def immunity(self):
        from .adaptive_immunity import AntibodyLibrary
        return AntibodyLibrary(self.state_dir / "immunity")

    def security_incident(self, incident: dict, *, propose_pattern: str = "") -> dict:
        """记录安全失败/攻击事件，生成候选抗体，并把防御学习任务入队。"""
        lib = self.immunity()
        out = lib.record_incident(incident, propose_pattern=propose_pattern)
        task = self.queue_research(
            "prompt injection defense self-reflection recovery agent 2026",
            topic="agent_self_defense", priority=0.95,
            reason="安全事件触发：沉淀防御抗体并验证",
            source_gap="security_incident")
        out["learning_task"] = task
        self._event("security_incident", antibody=(out.get("antibody") or {}).get("id"))
        return out

    def validate_antibody(self, antibody_id: str, samples: list[dict]) -> dict:
        return self.immunity().validate_antibody(antibody_id, samples)

    def activate_antibody(self, antibody_id: str, *, apply: bool = False, confirm: bool = False) -> dict:
        return self.immunity().activate_antibody(antibody_id, apply=apply, confirm=confirm)

    def scan_untrusted_text(self, text: str) -> dict:
        return self.immunity().scan(text)

    # ------------------------------------------------------------ 自我创造 / 创新
    def creation_engine(self):
        from .self_creation import CreativeEngine
        return CreativeEngine(self.state_dir / "self_creation")

    def self_creation_cycle(self, *, max_ideas: int = 5, domain: str = "",
                            generator=None, use_self_model: bool = False,
                            model_max_new_tokens: int = 160,
                            apply: bool = False, confirm: bool = False,
                            user_active: bool = False) -> dict:
        """生成可证伪的新想法并筛选；只有 apply+confirm 才把候选送入验证任务队列。

        代理新颖度只相对本地语料，不等于世界首创；不会自动实现/上线或修改权重。
        use_self_model=True 时优先调用自研模型生成，若模型候选无 shortlisted 再回退模板组合并记录原因。
        """
        if user_active:
            self._event("self_creation_skipped", reason="user_active")
            return {"ok": True, "ran": False, "reason": "user_active", "verification_tasks": []}
        engine = self.creation_engine()
        gen = generator
        model_meta = None
        attempt = None
        if use_self_model and gen is None:
            from .self_model_generator import SelfModelIdeaGenerator
            gen = SelfModelIdeaGenerator(max_new_tokens=model_max_new_tokens)
        cycle = engine.innovation_cycle(lifecycle_state=self.state, max_ideas=max_ideas,
                                        domain=domain, generator=gen)
        if use_self_model:
            if gen is not None and hasattr(gen, "status"):
                try:
                    model_meta = gen.status()
                except Exception:
                    model_meta = None
            if not cycle.get("shortlisted"):
                attempt = {"id": cycle.get("id"), "n_candidates": cycle.get("n_candidates", 0),
                           "n_shortlisted": cycle.get("n_shortlisted", 0)}
                cycle = engine.innovation_cycle(lifecycle_state=self.state, max_ideas=max_ideas,
                                                domain=domain, generator=None)
                cycle["fallback"] = "template_after_self_model_no_shortlist"
                cycle["self_model_attempt"] = attempt
        decision = check_action("implement_creation", apply=apply, confirm=confirm, policy=self.policy)
        queued = []
        if decision["allowed"]:
            for p in cycle.get("shortlisted") or []:
                task = self.queue_research(
                    f"validate creation hypothesis: {p.get('title', '')}"[:300],
                    topic="creation_validation", priority=0.85,
                    reason=f"自我创造候选 {p.get('id')} 进入独立验证",
                    source_gap=f"creation:{p.get('id')}")
                queued.append(task)
        rec = {"ts": _now_iso(), "cycle_id": cycle.get("id"), "domain": domain or "general",
               "n_candidates": cycle.get("n_candidates", 0),
               "n_shortlisted": cycle.get("n_shortlisted", 0),
               "apply": bool(apply and confirm and decision["allowed"]),
               "use_self_model": bool(use_self_model),
               "model_generator": model_meta,
               "self_model_attempt": attempt,
               "queued": [t.get("id") for t in queued]}
        self.state.setdefault("creation", []).append(rec)
        self._save()
        self._event("self_creation_cycle", cycle_id=rec["cycle_id"],
                    n_shortlisted=rec["n_shortlisted"], queued=len(queued))
        return {"ok": True, "ran": True, "decision": decision, "cycle": cycle,
                "verification_tasks": queued, "record": rec}

    # ------------------------------------------------------------ 完整周期
    def full_cycle(self, eval_report: Optional[dict] = None, *, user_active: bool = False,
                   apply: bool = False, confirm: bool = False,
                   config: Optional[dict] = None, run_system_checks: bool = True,
                   online_search: bool = False, search_limit: int = 3,
                   creation_max_ideas: int = 3, use_self_model: bool = False) -> dict:
        cfg = config if isinstance(config, dict) else self.config
        out: dict[str, Any] = {"ts": _now_iso(), "user_active": bool(user_active),
                               "apply": bool(apply), "confirm": bool(confirm)}
        out["learning"] = self.idle_learning_cycle(
            eval_report, user_active=user_active, online_search=online_search, search_limit=search_limit)
        out["improvement"] = self.self_improve_cycle(
            eval_report or {}, apply=apply, confirm=confirm)
        out["creation"] = self.self_creation_cycle(
            max_ideas=creation_max_ideas, apply=apply, confirm=confirm, user_active=user_active,
            use_self_model=use_self_model)
        if run_system_checks:
            out["defense"] = self.self_defense_cycle(cfg, apply=apply, confirm=confirm)
            out["healing"] = self.self_heal_cycle(cfg, apply=apply, confirm=confirm)
            out["maintenance"] = self.server_maintenance_cycle(cfg, apply=apply, confirm=confirm)
        else:
            out["defense"] = out["healing"] = out["maintenance"] = {"skipped": True}
        out["ok"] = True
        self.state["cycles"].append({"ts": out["ts"], "user_active": bool(user_active),
                                     "apply": bool(apply), "confirm": bool(confirm),
                                     "learning_ran": bool(out["learning"].get("ran")),
                                     "improvement_status": out["improvement"].get("status"),
                                     "creation_shortlisted": int((out.get("creation") or {}).get("record", {}).get("n_shortlisted", 0) or 0)})
        self._save()
        self._event("full_cycle", user_active=bool(user_active), apply=bool(apply), confirm=bool(confirm))
        return out

    def status(self) -> dict:
        tasks = self.state.get("tasks") or []
        return {"ok": True, "version": VERSION, "state_dir": str(self.state_dir),
                "policy": dict(self.policy),
                "counts": {"tasks": len(tasks),
                           "queued": sum(1 for t in tasks if t.get("status") == "queued"),
                           "planned": sum(1 for t in tasks if t.get("status") == "planned"),
                           "learned": sum(1 for t in tasks if t.get("status") == "learned"),
                           "sessions": len(self.state.get("sessions") or []),
                           "improvements": len(self.state.get("improvements") or []),
                           "healing": len(self.state.get("healing") or []),
                           "defense": len(self.state.get("defense") or []),
                           "maintenance": len(self.state.get("maintenance") or []),
                           "creation": len(self.state.get("creation") or []),
                           "cycles": len(self.state.get("cycles") or [])},
                "pending_tasks": [t for t in tasks if t.get("status") in ("queued", "planned")][:20]}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="青龙模型自主生命周期：求知/进化/自愈/安全/服务器维护")
    ap.add_argument("--state-dir", default="data/autonomous_lifecycle")
    ap.add_argument("--eval-report", default="", help="评测报告 JSON 路径")
    ap.add_argument("--config", default="", help="可选 config JSON 路径")
    ap.add_argument("--user-active", action="store_true", help="有用户正在使用：跳过空闲主动学习")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument("--no-system-checks", action="store_true")
    ap.add_argument("--online-search", action="store_true", help="空闲学习时调用公开学术源检索")
    ap.add_argument("--search-limit", type=int, default=3)
    ap.add_argument("--create-max", type=int, default=3)
    ap.add_argument("--use-self-model", action="store_true", help="创造周期优先调用自研模型生成想法")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args(argv)
    cfg = None
    if args.config:
        try:
            cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
        except Exception as exc:
            print(json.dumps({"ok": False, "error": f"config load failed: {exc}"}, ensure_ascii=False))
            return 2
    life = AutonomousLifecycle(args.state_dir, config=cfg)
    if args.status:
        out = life.status()
    else:
        report = None
        if args.eval_report:
            try:
                report = json.loads(Path(args.eval_report).read_text(encoding="utf-8"))
            except Exception as exc:
                print(json.dumps({"ok": False, "error": f"eval report load failed: {exc}"}, ensure_ascii=False))
                return 2
        out = life.full_cycle(report, user_active=args.user_active,
                              apply=args.apply, confirm=args.confirm,
                              config=cfg, run_system_checks=not args.no_system_checks,
                              online_search=args.online_search, search_limit=args.search_limit,
                              creation_max_ideas=args.create_max, use_self_model=args.use_self_model)
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
