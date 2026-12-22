"""科研项目台账：研究问题、文献来源、证据-论断台账、假设、实验、统计分析、报告、研究日志。

存储：<research.store_dir>/projects/<id>.json（默认 data/research/projects），便于增量保存与人工查看。
"""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Optional


def research_dir(cfg: Optional[dict] = None, store_dir=None) -> Path:
    if store_dir is not None:
        return Path(store_dir).expanduser().resolve()
    raw = ((cfg or {}).get("research") or {}).get("store_dir") or "data/research"
    p = Path(str(raw)).expanduser()
    if p.is_absolute():
        return p
    base = None
    if cfg and cfg.get("_config_path"):
        base = Path(str(cfg["_config_path"])).resolve().parent
    return ((base or Path.cwd()) / p).resolve()


def projects_dir(cfg=None, store_dir=None) -> Path:
    d = research_dir(cfg, store_dir) / "projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(text: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", str(text or "").strip()).strip("-")
    return s[:24] or "project"


def new_project_id(title: str) -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{_slug(title)}-{uuid.uuid4().hex[:4]}"


def _now() -> float:
    return time.time()


def _fmt_ts(ts: Optional[float]) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""


class ResearchProject:
    def __init__(self, data: dict, path: Optional[Path] = None):
        self.data = data
        self.path = Path(path) if path else None
        for k, v in (("sources", list), ("claims", list), ("hypotheses", list), ("experiments", list),
                     ("analyses", list), ("reports", list), ("notes", list), ("log", list)):
            self.data.setdefault(k, v())
        self.data.setdefault("round", 0)
        self.data.setdefault("status", "active")
        self.data.setdefault("scope", {})

    # ------------------------------------------------------------------ 存取
    @classmethod
    def create(cls, cfg=None, *, title: str, question: str, field: str = "", store_dir=None) -> "ResearchProject":
        pid = new_project_id(title)
        data = {
            "id": pid, "title": str(title).strip()[:200], "question": str(question).strip()[:2000],
            "field": str(field or "").strip()[:80], "created": _now(), "updated": _now(),
            "round": 0, "status": "active", "scope": {}, "sources": [], "claims": [], "hypotheses": [],
            "experiments": [], "analyses": [], "reports": [], "notes": [], "log": [],
        }
        p = projects_dir(cfg, store_dir) / f"{pid}.json"
        proj = cls(data, p)
        proj.add_log("create", question[:200])
        proj.save()
        return proj

    @classmethod
    def load(cls, path) -> "ResearchProject":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls(data, p)

    def save(self) -> None:
        if self.path is None:
            raise ValueError("项目未绑定存储路径")
        self.data["updated"] = _now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ 属性
    @property
    def id(self) -> str:
        return str(self.data.get("id") or "")

    @property
    def title(self) -> str:
        return str(self.data.get("title") or "")

    @property
    def question(self) -> str:
        return str(self.data.get("question") or "")

    @property
    def sources(self) -> list:
        return self.data["sources"]

    @property
    def claims(self) -> list:
        return self.data["claims"]

    @property
    def hypotheses(self) -> list:
        return self.data["hypotheses"]

    @property
    def experiments(self) -> list:
        return self.data["experiments"]

    @property
    def analyses(self) -> list:
        return self.data["analyses"]

    @property
    def reports(self) -> list:
        return self.data["reports"]

    # ------------------------------------------------------------------ 记录
    def _next_id(self, prefix: str, items: list) -> str:
        n = 1
        used = {str(it.get("id")) for it in items}
        while f"{prefix}{n}" in used:
            n += 1
        return f"{prefix}{n}"

    def add_log(self, action: str, detail: str = "") -> None:
        self.data["log"].append({"ts": _now(), "round": self.data.get("round", 0), "action": action, "detail": str(detail)[:500]})
        self.data["log"] = self.data["log"][-200:]

    def add_source(self, title: str, *, authors=None, year=None, venue: str = "", url: str = "", doi: str = "",
                   abstract: str = "", added_by: str = "", tags=None, key_findings=None,
                   analysis: Optional[dict] = None) -> dict:
        for s in self.sources:  # 去重：同 url / doi / title
            if (url and s.get("url") == url) or (doi and s.get("doi") == doi) or (s.get("title") or "").strip().lower() == str(title or "").strip().lower():
                if key_findings:
                    s.setdefault("key_findings", [])
                    for kf in key_findings:
                        if kf not in s["key_findings"]:
                            s["key_findings"].append(kf)
                if analysis:
                    s["analysis"] = analysis
                return s
        if isinstance(authors, str):
            authors = [authors]
        src = {
            "id": self._next_id("S", self.sources), "title": str(title or "").strip()[:300],
            "authors": list(authors or []), "year": year, "venue": str(venue or ""), "url": str(url or ""),
            "doi": str(doi or ""), "abstract": str(abstract or "")[:4000], "added_by": str(added_by or ""),
            "tags": list(tags or []), "key_findings": list(key_findings or []), "analysis": analysis or {},
            "added_at": _now(),
        }
        self.sources.append(src)
        self.add_log("source", f"{src['id']} {src['title'][:80]}")
        return src

    def add_claim(self, claim: str, *, status: str = "unknown", support=None, contradict=None,
                  confidence: float = 0.5, evidence_note: str = "") -> dict:
        """证据台账：一条论断 + 支持/反对它的来源 id 列表 + 置信度（0~1）。"""
        support = [support] if isinstance(support, str) else list(support or [])
        contradict = [contradict] if isinstance(contradict, str) else list(contradict or [])
        for c in self.claims:
            if (c.get("claim") or "").strip() == str(claim).strip():
                for sid in support:
                    if sid not in c["support"]:
                        c["support"].append(sid)
                for sid in contradict:
                    if sid not in c["contradict"]:
                        c["contradict"].append(sid)
                c["status"] = _claim_status(c)
                return c
        c = {"id": self._next_id("C", self.claims), "claim": str(claim).strip()[:600], "status": status,
             "support": support, "contradict": contradict, "confidence": float(confidence),
             "evidence_note": str(evidence_note or "")[:400], "created": _now()}
        c["status"] = _claim_status(c) if (support or contradict) else status
        self.claims.append(c)
        return c

    def add_hypothesis(self, text: str, *, null: Optional[str] = None, rationale: str = "",
                       predicted: str = "", test_plan: str = "", priority: int = 1) -> dict:
        h = {"id": self._next_id("H", self.hypotheses), "text": str(text).strip()[:800],
             "null": str(null or "").strip()[:800], "rationale": str(rationale or "")[:800],
             "predicted": str(predicted or "")[:500], "test_plan": str(test_plan or "")[:800],
             "priority": int(priority), "status": "proposed", "created": _now()}
        self.hypotheses.append(h)
        self.add_log("hypothesis", f"{h['id']} {h['text'][:80]}")
        return h

    def add_experiment(self, design: dict) -> dict:
        e = {"id": self._next_id("E", self.experiments), "design": design, "status": "planned", "result": None, "created": _now()}
        self.experiments.append(e)
        self.add_log("experiment", f"{e['id']} {str(design.get('design_type') or design.get('title') or '')[:60]}")
        return e

    def record_analysis(self, analysis: dict, *, title: str = "", data_path: str = "") -> dict:
        a = {"id": self._next_id("A", self.analyses), "title": str(title or analysis.get("title") or analysis.get("test") or "分析")[:200],
             "data_path": str(data_path or ""), "result": analysis, "created": _now()}
        self.analyses.append(a)
        self.add_log("analysis", f"{a['id']} {a['title']}")
        return a

    def add_report(self, path: str, title: str = "", kind: str = "research_report") -> dict:
        reports = self.data["reports"]
        r = {"id": self._next_id("R", reports), "path": str(path), "title": str(title or "")[:200], "kind": kind, "created": _now()}
        reports.append(r)
        self.add_log("report", f"{r['id']} {r['kind']} {r['title'][:60]}")
        return r

    def add_note(self, text: str, *, kind: str = "note", source_id: str = "") -> dict:
        n = {"ts": _now(), "kind": kind, "text": str(text)[:1000], "source_id": source_id}
        self.notes.append(n)
        return n

    def cites(self) -> list[str]:
        """所有被引用到的来源 id（支持/反对论断 + 来源本身 key_findings）。"""
        ids: list[str] = []
        for key in ("claims", "sources", "notes"):
            for it in self.data.get(key, []):
                for k in ("support", "contradict"):
                    for sid in it.get(k, []) or []:
                        if sid not in ids:
                            ids.append(sid)
                sid = it.get("source_id")
                if sid and sid not in ids:
                    ids.append(sid)
        return ids

    def summary(self) -> dict:
        statuses = {}
        for h in self.hypotheses:
            statuses[h.get("status", "proposed")] = statuses.get(h.get("status", "proposed"), 0) + 1
        return {"id": self.id, "title": self.title, "question": self.question, "field": self.data.get("field", ""),
                "round": self.data.get("round", 0), "status": self.data.get("status"),
                "sources": len(self.sources), "claims": len(self.claims), "hypotheses": len(self.hypotheses),
                "experiments": len(self.experiments), "analyses": len(self.analyses), "reports": len(self.reports),
                "hypothesis_status": statuses, "created": _fmt_ts(self.data.get("created")),
                "updated": _fmt_ts(self.data.get("updated"))}


def _claim_status(c: dict) -> str:
    s, x = len(c.get("support") or []), len(c.get("contradict") or [])
    if s and x:
        return "contested"
    if s:
        return "supported"
    if x:
        return "refuted"
    return c.get("status", "unknown")


# ---------------------------------------------------------------------------- 模块级函数
def create_project(cfg=None, *, title: str, question: str, field: str = "", store_dir=None) -> ResearchProject:
    return ResearchProject.create(cfg, title=title, question=question, field=field, store_dir=store_dir)


def load_project(cfg=None, pid: str = "", *, store_dir=None) -> ResearchProject:
    d = projects_dir(cfg, store_dir)
    if pid:
        p = d / (pid if str(pid).endswith(".json") else f"{pid}.json")
        if p.is_file():
            return ResearchProject.load(p)
        raise FileNotFoundError(f"找不到科研项目: {pid}")
    files = sorted(d.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        raise FileNotFoundError("还没有任何科研项目，先运行 `amika-ng research new <标题> --question <问题>`")
    return ResearchProject.load(files[0])


def list_projects(cfg=None, *, store_dir=None, limit: int = 30) -> list[dict]:
    d = projects_dir(cfg, store_dir)
    rows = []
    for f in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        try:
            rows.append(ResearchProject.load(f).summary())
        except Exception:
            continue
    return rows