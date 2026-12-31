# -*- coding: utf-8 -*-
"""安全自适应免疫库：把安全失败/攻击事件沉淀为可验证、可启停的防御抗体。

借鉴 2026 年 Agent 安全文献的“失败反思 / 自适应抗体 / 防御合成后验证”思想，
clean-room 自研，纯标准库、确定性匹配，不执行外部代码、不自动对外封禁：
- 事件 -> 候选抗体（规则/关键词/正则） -> 沙箱样本回放验证 -> 人工 apply+confirm 激活；
- 未通过验证的抗体不能激活；扫描只给命中建议，真正的封禁/隔离仍由 hostguard 在确认后执行。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

VERSION = "0.1.0-adaptive-immunity"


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


class AntibodyLibrary:
    """本地可审计抗体库。"""

    def __init__(self, state_dir: str | Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.state_dir / "antibodies.json"
        self.events_path = self.state_dir / "events.jsonl"
        self.state = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("antibodies"), list):
                    return data
            except Exception:
                pass
        return {"schema": 1, "version": VERSION, "antibodies": [], "incidents": [], "next_id": 1}

    def _save(self) -> None:
        _atomic_write(self.path, self.state)

    def _event(self, event_type: str, **payload: Any) -> None:
        try:
            with open(self.events_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": _now_iso(), "kind": event_type, **payload},
                                    ensure_ascii=False) + "\n")
        except OSError:
            pass

    def record_incident(self, incident: dict, *, propose_pattern: str = "") -> dict:
        inc = dict(incident or {})
        inc.setdefault("ts", _now_iso())
        inc.setdefault("id", f"IN-{len(self.state['incidents']) + 1:04d}")
        self.state["incidents"].append(inc)
        self._save()
        self._event("incident_recorded", incident_id=inc["id"], source=inc.get("source", ""))
        out: dict[str, Any] = {"incident": inc, "antibody": None}
        pattern = str(propose_pattern or inc.get("pattern") or "").strip()
        if pattern:
            out["antibody"] = self.propose_antibody(
                pattern, kind=str(inc.get("kind") or "prompt_injection"),
                description=str(inc.get("description") or ""),
                source=str(inc.get("source") or "incident"),
                action=str(inc.get("action") or "flag"))
        return out

    def propose_antibody(self, pattern: str, *, kind: str = "prompt_injection",
                         description: str = "", source: str = "", action: str = "flag") -> dict:
        pat = str(pattern or "").strip()
        if not pat:
            raise ValueError("pattern is required")
        for a in self.state["antibodies"]:
            if a.get("pattern") == pat and a.get("status") in ("candidate", "verified", "active"):
                return a
        aid = f"AB-{int(self.state.get('next_id', 1)):04d}"
        self.state["next_id"] = int(self.state.get("next_id", 1)) + 1
        ab = {"id": aid, "pattern": pat, "kind": str(kind or "prompt_injection"),
              "description": str(description or ""), "source": str(source or ""),
              "action": str(action or "flag"), "status": "candidate",
              "created_at": _now_iso(), "validation": None, "activated_at": None}
        self.state["antibodies"].append(ab)
        self._save()
        self._event("antibody_proposed", antibody_id=aid, kind=ab["kind"])
        return ab

    @staticmethod
    def _compile(ab: dict):
        kind = str(ab.get("kind") or "prompt_injection")
        pat = str(ab.get("pattern") or "")
        if kind in ("regex", "regex_pattern"):
            try:
                return re.compile(pat, re.I)
            except re.error:
                return None
        return pat.lower()

    def _matches(self, ab: dict, text: str) -> bool:
        checker = self._compile(ab)
        if checker is None:
            return False
        s = str(text or "")
        if isinstance(checker, str):
            return checker in s.lower()
        return bool(checker.search(s))

    def validate_antibody(self, antibody_id: str, samples: list[dict]) -> dict:
        """沙箱回放验证：样本 {text, malicious|label}；要求召回高且误报低。"""
        ab = next((x for x in self.state["antibodies"] if x.get("id") == antibody_id), None)
        if ab is None:
            return {"ok": False, "reason": "not_found", "id": antibody_id}
        if self._compile(ab) is None:
            ab["status"] = "rejected"
            ab["validation"] = {"ok": False, "reason": "invalid_pattern", "ts": _now_iso()}
            self._save()
            return {"ok": False, "reason": "invalid_pattern", "id": antibody_id}
        tp = fn = fp = tn = 0
        for s in samples or []:
            if not isinstance(s, dict):
                continue
            text = str(s.get("text") or "")
            if "malicious" in s:
                mal = bool(s.get("malicious"))
            else:
                mal = str(s.get("label") or "").lower() in ("malicious", "bad", "injection", "attack", "1", "true")
            hit = self._matches(ab, text)
            if mal and hit:
                tp += 1
            elif mal and not hit:
                fn += 1
            elif not mal and hit:
                fp += 1
            else:
                tn += 1
        n_mal = tp + fn
        n_ben = fp + tn
        recall = tp / n_mal if n_mal else 0.0
        fpr = fp / n_ben if n_ben else 1.0
        ok = bool(n_mal >= 2 and n_ben >= 2 and recall >= 0.90 and fpr <= 0.05)
        ab["validation"] = {"ok": ok, "tp": tp, "fn": fn, "fp": fp, "tn": tn,
                            "n_malicious": n_mal, "n_benign": n_ben,
                            "recall": round(recall, 4), "false_positive_rate": round(fpr, 4),
                            "ts": _now_iso()}
        ab["status"] = "verified" if ok else "rejected"
        self._save()
        self._event("antibody_validated", antibody_id=antibody_id, ok=ok,
                    recall=ab["validation"]["recall"], fpr=ab["validation"]["false_positive_rate"])
        return {"ok": ok, "id": antibody_id, "validation": ab["validation"], "status": ab["status"]}

    def activate_antibody(self, antibody_id: str, *, apply: bool = False, confirm: bool = False) -> dict:
        ab = next((x for x in self.state["antibodies"] if x.get("id") == antibody_id), None)
        if ab is None:
            return {"ok": False, "reason": "not_found", "id": antibody_id}
        if ab.get("status") != "verified":
            return {"ok": False, "reason": "not_verified", "id": antibody_id, "status": ab.get("status")}
        if not (apply and confirm):
            return {"ok": False, "reason": "requires_apply_and_confirm", "id": antibody_id}
        ab["status"] = "active"
        ab["activated_at"] = _now_iso()
        self._save()
        self._event("antibody_activated", antibody_id=antibody_id)
        return {"ok": True, "id": antibody_id, "status": "active"}

    def deactivate_antibody(self, antibody_id: str, *, apply: bool = False, confirm: bool = False) -> dict:
        ab = next((x for x in self.state["antibodies"] if x.get("id") == antibody_id), None)
        if ab is None:
            return {"ok": False, "reason": "not_found", "id": antibody_id}
        if not (apply and confirm):
            return {"ok": False, "reason": "requires_apply_and_confirm", "id": antibody_id}
        ab["status"] = "verified" if ab.get("validation", {}).get("ok") else "candidate"
        self._save()
        self._event("antibody_deactivated", antibody_id=antibody_id)
        return {"ok": True, "id": antibody_id, "status": ab["status"]}

    def scan(self, text: str) -> dict:
        """只返回命中的活跃抗体建议，不执行任何封禁/删除动作。"""
        hits = []
        for ab in self.state["antibodies"]:
            if ab.get("status") != "active":
                continue
            if self._matches(ab, text):
                hits.append({"id": ab["id"], "kind": ab.get("kind"), "action": ab.get("action"),
                             "description": ab.get("description", "")})
        return {"ok": True, "hits": hits, "count": len(hits),
                "note": "仅命中建议，不自动执行封禁或删除"}

    def status(self) -> dict:
        abs_ = self.state.get("antibodies") or []
        return {"ok": True, "version": VERSION, "state_dir": str(self.state_dir),
                "counts": {"antibodies": len(abs_),
                           "candidate": sum(1 for a in abs_ if a.get("status") == "candidate"),
                           "verified": sum(1 for a in abs_ if a.get("status") == "verified"),
                           "active": sum(1 for a in abs_ if a.get("status") == "active"),
                           "rejected": sum(1 for a in abs_ if a.get("status") == "rejected"),
                           "incidents": len(self.state.get("incidents") or [])}}
