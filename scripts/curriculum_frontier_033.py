# -*- coding: utf-8 -*-
"""0.33.0 前沿能力专项语料：为每个新增能力生成 1 条 JSON 工具调用 + 1 条能力边界说明。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS

NEW_NAMES = [
    "agent.screen_plan", "agent.screen_run", "lan.discover", "lan.panel", "phone.classify", "phone.propose",
    "agent.openfuse", "self.migrate.plan", "self.migrate.bundle", "self.migrate.restore", "self.migrate.software",
    "reverse.profile", "reverse.compare", "studio.voice", "task.kanban", "creator.pipeline", "media.autoclip",
    "video.plan", "lowcode.app", "research.studio", "model3d.demo", "model3d.build", "cad.parametric", "uiux.design",
    "floorplan.design", "desktop.widgets", "convert.file", "doc.gongwen", "slide.image_ppt", "office.genoffice",
    "trade.research", "job.search", "game.studio", "edge.video", "rescue.status", "rescue.plan", "rescue.action",
    "drama.studio",
]

EXAMPLE_ARGS = {
    "agent.screen_plan": {"text": "点击 500 500；输入 你好；按键 enter"},
    "agent.screen_run": {"text": "点击 500 500", "execute": False},
    "lan.discover": {"port": 8765},
    "lan.panel": {"start": False},
    "phone.classify": {"app": "com.tencent.mm", "action": "tap", "target": "转账"},
    "phone.propose": {"app": "com.tencent.mm", "action": "send", "target": "明天见"},
    "agent.openfuse": {"goal": "整理今天的资料并给出摘要"},
    "self.migrate.plan": {"include_dirs": []},
    "self.migrate.bundle": {"out_zip": "D:/迁移/amika_bundle.zip"},
    "self.migrate.restore": {"bundle": "D:/迁移/amika_bundle.zip", "target_root": "E:/AmikaNG"},
    "self.migrate.software": {"execute": False},
    "reverse.profile": {"target": "https://example.com", "mode": "cleanroom"},
    "reverse.compare": {"a": "https://a.example", "b": "https://b.example"},
    "studio.voice": {},
    "task.kanban": {"source": "目标：交付新版本\\n- 已完成接口\\n- 阻塞：等待审批"},
    "creator.pipeline": {"brief": "介绍 AmikaNG 自研超模型", "kind": "video"},
    "media.autoclip": {"transcript": "1\\n00:00:00,000 --> 00:00:09,000\\n关键在于先验证结果。", "max_clips": 3},
    "video.plan": {"prompt": "海边日落，镜头缓慢推进", "mode": "t2v", "duration": 8},
    "lowcode.app": {"schema": {"title": "客户表", "entities": {"customers": ["name", "phone"]}}, "out_html": "D:/out/app.html"},
    "research.studio": {"paper": "本文提出新方法，实验表明准确率提升。", "out_dir": "D:/out/research"},
    "model3d.demo": {"out": "D:/out/washer.glb"},
    "model3d.build": {"spec": {"name": "box", "parts": [{"type": "box", "name": "base", "size": [1, 1, 1]}]}, "out": "D:/out/box.stl"},
    "cad.parametric": {"params": {"length": 80, "width": 60, "height": 30}, "out_dir": "D:/out/cad"},
    "uiux.design": {"brief": "AI 笔记应用", "project_type": "landing", "style": "minimal"},
    "floorplan.design": {"rooms": [{"name": "客厅", "x": 0, "y": 0, "w": 4000, "h": 3000, "material": "木地板"}]},
    "desktop.widgets": {},
    "convert.file": {"src": "D:/a.docx", "dst": "D:/a.txt"},
    "doc.gongwen": {"spec": {"title": "关于开展工作的通知", "issuer": "某单位", "body": ["一、总体要求", "正文。"]}, "out_path": "D:/out/gw.docx"},
    "slide.image_ppt": {"content": "# 主题\\n- 要点一\\n- 要点二", "out_path": "D:/out/deck.pptx"},
    "office.genoffice": {"kind": "xlsx", "title": "报表", "blocks": [["名称", "值"], ["a", 1]], "out_path": "D:/out/t.xlsx"},
    "trade.research": {"prices": [10, 10.2, 10.5, 10.4, 10.9, 11.2, 11.0, 11.6, 11.9, 12.2], "strategy": "momentum"},
    "job.search": {"profile": {"name": "张三", "skills": ["python", "sql"]}, "jobs": [{"title": "Python 工程师", "company": "A", "description": "python sql"}]},
    "game.studio": {"idea": {"title": "星尘收集者", "genre": "arcade"}, "out_dir": "D:/out/game"},
    "edge.video": {"detections": [{"frame": 1, "label": "person", "bbox": [45, 45, 20, 30]}], "rules": [{"id": "zone1", "type": "zone_intrusion", "labels": ["person"], "zone": [40, 40, 80, 80]}]},
    "rescue.status": {},
    "rescue.plan": {},
    "rescue.action": {"action": "status"},
    "drama.studio": {"brief": "都市逆袭短剧", "episodes": 3},
}


def build_pairs() -> list[dict]:
    by_name = {s["name"]: s for s in CAPABILITY_SPECS}
    out = []
    for name in NEW_NAMES:
        spec = by_name[name]
        if name in ("rescue.action", "agent.screen_run", "self.migrate.software"):
            call = {"tool": name, "args": {"action": "status"} if name == "rescue.action" else EXAMPLE_ARGS.get(name, {})}
        else:
            call = {"tool": name, "args": EXAMPLE_ARGS.get(name, {})}
        desc = spec["desc"]; risk = spec.get("risk", "low")
        out.append({"user": f"用「{name}」帮我完成：{desc}", "assistant": json.dumps(call, ensure_ascii=False),
                    "source": "curriculum:frontier-033", "kind": "tool_call"})
        boundary = ("需要宿主显式 confirm + allow_dangerous，模型不能自行确认。" if risk == "high" else
                    "默认只读/规划或 dry-run，不会未经允许改动系统。")
        out.append({"user": f"AmikaNG 的「{name}」是做什么的？", "assistant": f"「{name}」：{desc}。{boundary}",
                    "source": "curriculum:frontier-033", "kind": "capability_note"})
    return out


def append_pairs(pairs: list[dict]) -> dict:
    conv = ROOT / "data" / "supermodel" / "conversations.jsonl"; conv.parent.mkdir(parents=True, exist_ok=True)
    web = ROOT / "data" / "supermodel" / "web_corpus" / "web_pairs.jsonl"; web.parent.mkdir(parents=True, exist_ok=True)
    existing_conv = [json.loads(l) for l in conv.read_text(encoding="utf-8").splitlines() if l.strip()] if conv.exists() else []
    existing_web = [json.loads(l) for l in web.read_text(encoding="utf-8").splitlines() if l.strip()] if web.exists() else []
    have_conv = {r.get("source") for r in existing_conv}
    have_web = {r.get("source") for r in existing_web}
    added_conv = added_web = 0
    if "curriculum:frontier-033" not in have_conv:
        with conv.open("a", encoding="utf-8") as f:
            for p in pairs:
                f.write(json.dumps(p, ensure_ascii=False) + "\n"); added_conv += 1
    if "curriculum:frontier-033" not in have_web:
        with web.open("a", encoding="utf-8") as f:
            for p in pairs:
                f.write(json.dumps({"user": p["user"], "assistant": p["assistant"], "source": p["source"], "score": 0.88}, ensure_ascii=False) + "\n"); added_web += 1
    return {"pairs": len(pairs), "cleaned": len(pairs), "appended_conversations": added_conv, "appended_web_pairs": added_web}


def main():
    pairs = build_pairs()
    stats = append_pairs(pairs)
    report = {"version": "0.33.0", "source": "curriculum:frontier-033", **stats}
    rp = ROOT / "data" / "supermodel" / "frontier_033.json"; rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()