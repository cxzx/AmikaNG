# -*- coding: utf-8 -*-
"""叙事伏笔因果回收引擎（原型 / T406）。

把原创故事中的伏笔、触发条件、因果依赖和回收结果组织为可执行的因果网络：
- 只允许在全部前置事件已发生时回收伏笔（显式依赖，不做隐含因果推断）
- 重复回收被拒绝
- 输出结构化 JSON，供下一段剧情生成模块直接消费

用法：python scripts/narrative_payoff_demo.py
退出码：0 = 演示流程按预期完成（含一次拒绝回收与一次成功回收）；1 = 流程异常。
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Set

STATUS_OPEN = "open"
STATUS_RESOLVED = "resolved"


@dataclass
class Foreshadow:
    fid: str
    description: str
    required_events: Set[str]
    status: str = STATUS_OPEN
    payoff: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "id": self.fid,
            "description": self.description,
            "required_events": sorted(self.required_events),
            "status": self.status,
            "payoff": self.payoff,
        }


class NarrativePayoffEngine:
    """内存态叙事因果图：事件 -> 伏笔回收条件 -> 回收结果。"""

    def __init__(self) -> None:
        self.foreshadows: Dict[str, Foreshadow] = {}
        self.occurred_events: List[str] = []

    # ---- 公开接口 ----
    def register_foreshadow(self, fid: str, description: str,
                             required_events: Optional[List[str]] = None) -> dict:
        if fid in self.foreshadows:
            return {"ok": False, "id": fid, "error": "duplicate_id"}
        self.foreshadows[fid] = Foreshadow(fid, description,
                                            set(required_events or []))
        return {"ok": True, "id": fid, "status": STATUS_OPEN}

    def add_story_event(self, event_id: str) -> dict:
        already = event_id in self.occurred_events
        if not already:
            self.occurred_events.append(event_id)
        return {"ok": True, "event": event_id, "already_occurred": already}

    def _missing(self, f: Foreshadow) -> List[str]:
        return sorted(f.required_events - set(self.occurred_events))

    def resolve_foreshadow(self, fid: str, payoff: str) -> dict:
        f = self.foreshadows.get(fid)
        if f is None:
            return {"ok": False, "id": fid, "error": "unknown_id"}
        if f.status == STATUS_RESOLVED:
            return {"ok": False, "id": fid, "error": "already_resolved"}
        missing = self._missing(f)
        if missing:
            return {"ok": False, "id": fid, "error": "conditions_not_met",
                    "missing_events": missing}
        f.status = STATUS_RESOLVED
        f.payoff = payoff
        return {"ok": True, "id": fid, "status": STATUS_RESOLVED,
                "payoff": payoff}

    def list_unresolved(self) -> List[dict]:
        out = []
        for f in self.foreshadows.values():
            if f.status == STATUS_OPEN:
                out.append({
                    "id": f.fid,
                    "description": f.description,
                    "missing_events": self._missing(f),
                })
        return out

    def export_json(self) -> dict:
        return {
            "occurred_events": list(self.occurred_events),
            "foreshadows": [f.to_dict() for f in self.foreshadows.values()],
            "unresolved": self.list_unresolved(),
            "next_segment_hints": [
                {"id": u["id"], "hint": f"可围绕「{u['description']}」推进剧情；"
                 f"还差前置事件：{u['missing_events'] or '（条件已齐，可直接回收）'}"}
                for u in self.list_unresolved()
            ],
        }


def run_demo() -> int:
    eng = NarrativePayoffEngine()
    log: List[dict] = []

    # 1. 伏笔埋设（原创龙女情节）
    for item in [
        ("F001", "龙女腕上的旧鳞片在月光下隐隐发烫——暗示她体内沉睡的真龙之力",
         ["E_blood_awaken"]),
        ("F002", "渔村老妪赠予的断桨，桨柄刻着半句龙文",
         ["E_old_woman_gift", "E_translate_runes"]),
        ("F003", "海底沉城的方向总在雾夜传来钟声",
         ["E_hear_bell", "E_find_sunken_city"]),
    ]:
        r = eng.register_foreshadow(*item)
        log.append({"step": "register", **r, "desc": item[1][:18] + "…"})

    # 2. 事件推进
    for ev in ["E_blood_awaken", "E_old_woman_gift", "E_hear_bell"]:
        log.append({"step": "event", **eng.add_story_event(ev)})

    # 3. 条件不足：F002 尚缺 E_translate_runes，必须拒绝
    r = eng.resolve_foreshadow("F002", "断桨龙文补全，指引出沉城入口")
    log.append({"step": "resolve_attempt", **r})
    assert r["ok"] is False and r["error"] == "conditions_not_met"

    # 4. 补齐条件后成功回收
    log.append({"step": "event", **eng.add_story_event("E_translate_runes")})
    r = eng.resolve_foreshadow("F002", "断桨龙文补全，指引出沉城入口")
    log.append({"step": "resolve_attempt", **r})
    assert r["ok"] is True

    # 5. 重复回收被拒绝
    r = eng.resolve_foreshadow("F002", "再次回收应失败")
    log.append({"step": "resolve_attempt", **r})
    assert r["ok"] is False and r["error"] == "already_resolved"

    # 6. 条件齐备的 F001 成功回收
    r = eng.resolve_foreshadow("F001", "真龙之力苏醒，龙女在沉城钟声中显出真身")
    log.append({"step": "resolve_attempt", **r})
    assert r["ok"] is True

    # 7. 输出（含未回收伏笔 F003 与下一段剧情提示），供创作模块消费
    export = eng.export_json()
    print(json.dumps({"log": log, "export": export},
                     ensure_ascii=False, indent=2))
    assert export["unresolved"], "应仍存在未回收伏笔 F003"
    return 0


if __name__ == "__main__":
    sys.exit(run_demo())
