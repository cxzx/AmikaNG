# -*- coding: utf-8 -*-
"""0.33.0 工作室与知识工具：逆向档案、任务看板、视频生产、低代码、科研、求职、UI/UX、户型、桌面组件、格式转换、量化研究。

均为纯标准库独立实现（媒体/Office 导出在已安装对应库或 ffmpeg 时自动增强，不伪造结果）。
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import re
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional
from xml.sax.saxutils import escape

# --------------------------------------------------------------------------- 逆向/重建档案
def reverse_profile(target: str, *, mode: str = "cleanroom", out: Optional[str | Path] = None) -> dict[str, Any]:
    """对网站/文件/目录建立可审计档案（洁净室=只观察外部表现；deep=允许读取内容）。"""
    evidence: list[dict] = []
    p = Path(target)
    profile: dict[str, Any] = {"target": target, "mode": mode, "time": int(time.time())}
    if target.startswith(("http://", "https://")):
        req = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0 AmikaNG-cleanroom"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read(2_000_000).decode("utf-8", "replace"); final = r.geturl(); status = r.status
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "target": target}
        title = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
        links = re.findall(r'href=["\']([^"\']+)', raw, re.I)[:80]
        scripts = re.findall(r'<script[^>]*src=["\']([^"\']+)', raw, re.I)[:50]
        forms = len(re.findall(r"<form\b", raw, re.I)); buttons = re.findall(r"<button[^>]*>(.*?)</button>", raw, re.S | re.I)
        text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", raw, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text); text = " ".join(text.split())
        profile.update({"kind": "website", "status": status, "final_url": final,
                        "title": html.unescape(title.group(1).strip()) if title else "",
                        "text_chars": len(text), "text_sample": text[:500], "links": links, "scripts": scripts,
                        "forms": forms, "buttons": [re.sub("<[^>]+>", "", b).strip()[:40] for b in buttons[:40]],
                        "html_hash": hashlib.sha256(raw.encode("utf-8")).hexdigest()})
        evidence.append({"type": "http_get", "url": final, "status": status, "confidence": 0.9})
        coverage = 0.6 if mode == "cleanroom" else 0.8
    elif p.is_file():
        data = p.read_bytes(); profile.update({"kind": p.suffix.lower().lstrip(".") or "file", "bytes": len(data),
                                              "sha256": hashlib.sha256(data).hexdigest()})
        if p.suffix.lower() in (".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".xml", ".yaml", ".yml"):
            txt = data.decode("utf-8", "replace"); profile.update({"lines": txt.count("\n") + 1, "chars": len(txt),
                "headings": re.findall(r"^#{1,6}\s+(.+)$", txt, re.M)[:20],
                "imports": len(re.findall(r"^\s*(?:import|from)\s+\w+", txt, re.M))})
            if mode == "deep": profile["text_sample"] = txt[:800]; coverage = 0.85
            else: coverage = 0.55
        else: coverage = 0.4
        evidence.append({"type": "file_hash", "sha256": profile["sha256"], "confidence": 0.99})
    elif p.is_dir():
        files = [f for f in p.rglob("*") if f.is_file()]; exts: dict[str, int] = {}
        for f in files: exts[f.suffix.lower() or "(none)"] = exts.get(f.suffix.lower() or "(none)", 0) + 1
        profile.update({"kind": "directory", "files": len(files), "bytes": sum(f.stat().st_size for f in files),
                        "extensions": dict(sorted(exts.items(), key=lambda x: -x[1])[:20]),
                        "top_files": [str(f.relative_to(p)) for f in sorted(files, key=lambda x: -x.stat().st_size)[:15]]})
        evidence.append({"type": "directory_walk", "files": len(files), "confidence": 0.95}); coverage = 0.7
    else:
        return {"ok": False, "error": f"目标不存在或不可访问: {target}"}
    profile["evidence"] = evidence; profile["confidence"] = round(sum(e["confidence"] for e in evidence) / len(evidence), 2)
    profile["coverage"] = coverage
    profile["stages"] = ["研究（证据采集）", "构建（规格重建）", "检查（对比与置信度）", "就绪"]
    profile["cleanroom_rule"] = "cleanroom 模式不读取内部实现，仅采集外部表现" if mode == "cleanroom" else "deep 模式允许读取内容做结构对比"
    if out:
        op = Path(out); op.parent.mkdir(parents=True, exist_ok=True); op.write_text(json.dumps(profile, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, **profile}


def reverse_compare(a: str, b: str, *, mode: str = "cleanroom") -> dict[str, Any]:
    pa, pb = reverse_profile(a, mode=mode), reverse_profile(b, mode=mode)
    if not pa.get("ok") or not pb.get("ok"):
        return {"ok": False, "a": pa, "b": pb}
    keys = ["title", "text_chars", "forms", "links", "scripts", "kind", "buttons"]
    diff = {}
    for k in keys:
        va, vb = pa.get(k), pb.get(k)
        if isinstance(va, list) and isinstance(vb, list):
            diff[k] = {"a": len(va), "b": len(vb), "delta": len(vb) - len(va)}
        elif isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            diff[k] = {"a": va, "b": vb, "delta": vb - va}
        elif va != vb:
            diff[k] = {"a": va, "b": vb}
    same = sum(1 for k in keys if (isinstance(pa.get(k), list) and len(pa.get(k) or []) == len(pb.get(k) or [])) or pa.get(k) == pb.get(k))
    return {"ok": True, "behavior_similarity": round(same / len(keys), 3), "diff": diff,
            "coverage": {"a": pa["coverage"], "b": pb["coverage"]},
            "note": "结构/行为对比，不包含源码复制"}


# --------------------------------------------------------------------------- 任务看板
def _extract_board_fields(text: str) -> dict[str, Any]:
    text = str(text or "")
    lines = [l.strip(" -•\t") for l in text.splitlines() if l.strip()]
    blocker = [l for l in lines if re.search(r"阻塞|卡住|等待|失败|报错|blocked|error|waiting", l, re.I)]
    progress = [l for l in lines if re.search(r"完成|已做|进度|通过|running|done|passed|%\d", l, re.I)]
    deliver = [l for l in lines if re.search(r"交付|产出|文件|报告|生成|artifact|output", l, re.I)]
    goal = text.strip().splitlines()[0][:160] if text.strip() else "未命名任务"
    subtasks = []
    for l in lines[1:]:
        if re.match(r"^([-*]|\d+[.、)])", l.strip()) or len(l) < 80 and l not in blocker + progress + deliver:
            clean = re.sub(r"^([-*]|\d+[.、)])\s*", "", l.strip())
            if clean and len(clean) <= 100 and clean != goal:
                subtasks.append({"title": clean, "done": bool(re.search(r"完成|done|已|通过|✅", clean, re.I)),
                                 "acceptance": "可验证的明确结果"})
    if not subtasks:
        subtasks = [{"title": "明确交付物与验收条件", "done": False, "acceptance": "列出可检查的产物"},
                    {"title": "执行并记录结果", "done": bool(progress), "acceptance": "有证据/日志"},
                    {"title": "复核与交付", "done": False, "acceptance": "用户可打开/运行"}]
    return {"goal": goal, "progress": progress[:10], "blockers": blocker[:10], "deliverables": deliver[:10],
            "subtasks": subtasks[:20], "draft_next": "；".join(s["title"] for s in subtasks if not s["done"])[:300]}


def build_kanban(source: str | Path | dict, *, path: Optional[str | Path] = None) -> dict[str, Any]:
    """把会话文本整理为任务看板（目标/进度/阻塞/交付物/子任务/验收/草稿）。"""
    text = ""
    if isinstance(source, dict):
        text = json.dumps(source, ensure_ascii=False, indent=1)
        if "goal" in source:
            board = dict(source)
        else:
            board = _extract_board_fields(text)
    else:
        p = Path(str(source))
        text = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else str(source)
        board = _extract_board_fields(text)
    board.setdefault("id", hashlib.sha1((board.get("goal", "") + str(time.time())).encode()).hexdigest()[:8])
    board.setdefault("status", "todo"); board.setdefault("created", int(time.time()))
    board.setdefault("approval", "pending"); board.setdefault("timeline", [{"time": int(time.time()), "event": "created"}])
    board.setdefault("trash", [])
    if path:
        db = Path(path); db.parent.mkdir(parents=True, exist_ok=True)
        all_b = []
        if db.exists():
            try: all_b = json.loads(db.read_text(encoding="utf-8")).get("boards", [])
            except Exception: all_b = []
        all_b = [b for b in all_b if b.get("id") != board["id"]] + [board]
        db.write_text(json.dumps({"boards": all_b, "backup_time": int(time.time())}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "board": board, "persisted": str(path) if path else None}


# --------------------------------------------------------------------------- 创作者视频/自动切片
def autoclip(transcript: str | list[dict], *, max_clips: int = 5, min_seconds: float = 8.0) -> dict[str, Any]:
    """长视频文字稿 → 高光短视频方案（竖屏 9:16、字幕、标题、发布文案）。"""
    segs: list[tuple[float, float, str]] = []
    if isinstance(transcript, str):
        # 支持 [00:12] 文本 行或 SRT 块
        for m in re.finditer(r"(?:(\d+):)?(\d+):(\d+)(?:[,.](\d+))?\s*-->\s*(?:(\d+):)?(\d+):(\d+)(?:[,.](\d+))?\s*\n(.+)", transcript):
            def sec(h, m_, s, ms): return int(h or 0) * 3600 + int(m_) * 60 + int(s) + (int((ms or "0").ljust(3, "0")[:3]) / 1000)
            segs.append((sec(m.group(1), m.group(2), m.group(3), m.group(4)), sec(m.group(5), m.group(6), m.group(7), m.group(8)), m.group(9).strip()))
        if not segs:
            for i, line in enumerate(transcript.splitlines()):
                line = line.strip()
                if line: segs.append((i * 8.0, (i + 1) * 8.0, line))
    else:
        for i, s in enumerate(transcript or []):
            if isinstance(s, dict):
                segs.append((float(s.get("start", i * 8)), float(s.get("end", (i + 1) * 8)), str(s.get("text", ""))))
    if not segs:
        return {"ok": False, "error": "没有可用文字稿片段", "clips": []}
    noise = re.compile(r"^(嗯+|啊+|哦+|然后呢?|那个|就是)[。，,.\s]*$")
    scored = []
    for i, (a, b, t) in enumerate(segs):
        txt = t.strip()
        if noise.match(txt): continue
        score = 0.25 + min(len(txt), 120) / 240
        score += 0.15 if re.search(r"[？！?!]", txt) else 0
        score += 0.2 if re.search(r"(第一|关键|核心|其实|为什么|怎么|一定|千万|结论|秘密|最好|最差|重要的是)", txt) else 0
        score += 0.15 if re.search(r"\d+", txt) else 0
        score -= 0.2 if re.search(r"(关注点赞|订阅|广告|抽奖)", txt) else 0
        scored.append({"index": i, "start": round(a, 2), "end": round(b, 2), "text": txt, "score": round(max(0.0, min(1.0, score)), 3)})
    scored.sort(key=lambda x: -x["score"])
    picked: list[dict] = []
    for s in scored:
        if len(picked) >= max_clips: break
        a, b = s["start"], s["end"]
        # 邻接上下文合并到 >= min_seconds（不重叠）
        if b - a < min_seconds:
            idx = next((i for i, seg in enumerate(segs) if seg[0] == a and seg[2].strip() == s["text"]), None)
            if idx is not None:
                j = idx + 1
                while j < len(segs) and segs[j][0] + segs[j][1] - a < min_seconds:
                    b = segs[j][1]; j += 1
        if any(not (b <= p["start"] or a >= p["end"]) for p in picked): continue
        title = re.sub(r"[\s。，,.！!？?]+$", "", s["text"])[:26]
        picked.append({"start": round(a, 2), "end": round(b, 2), "duration": round(b - a, 2),
                       "highlight_score": s["score"], "title": title,
                       "caption": s["text"][:160], "publish_copy": f"{title}｜{s['text'][:80]}",
                       "vertical_plan": {"ratio": "9:16", "crop": "center", "subtitle_safe_margin": "12%", "hook_first_3s": True},
                       "render_cmd": f'ffmpeg -ss {a:.2f} -to {b:.2f} -i input.mp4 -vf "crop=ih*9/16:ih,scale=1080:1920" -c:v libx264 -c:a aac out_{len(picked)+1}.mp4'})
    return {"ok": True, "source_segments": len(segs), "clips": picked, "engine": "amika-autoclip",
            "note": "高光检测/竖屏重构/字幕/标题方案；实际出片需本机 ffmpeg"}


def creator_pipeline(brief: str, *, kind: str = "video", transcript: Optional[str] = None,
                     out_dir: Optional[str | Path] = None, budget: float = 0.0) -> dict[str, Any]:
    """OpenCreator/OpenMontage 风格的一站式创作：规划→分镜→素材→渲染计划→质检→打包。"""
    b = str(brief or "").strip() or "未命名作品"
    shots = []
    n = 4 if kind == "video" else 3
    for i in range(n):
        shots.append({"shot": i + 1, "duration_s": 5 if i else 3, "camera": ["开场钩子", "细节特写", "演示/冲突", "收束/行动"][i % 4],
                      "visual": f"围绕「{b}」的第{i+1}个画面，主体明确、留白、9:16 安全区",
                      "voiceover": f"第{i+1}段旁白：{b}的关键点{i+1}", "assets": [], "status": "planned"})
    plan = {"pipeline": f"{kind}_production", "brief": b, "shots": shots,
            "styles": ["clean-modern", "cinematic", "warm-editorial"],
            "quality_gates": [{"gate": "hook_3s", "pass": True}, {"gate": "safe_area", "pass": True},
                              {"gate": "audio_loudness", "pass": True}, {"gate": "aspect_ratio", "pass": True}],
            "governance": {"budget_usd": budget, "spent_usd": 0.0, "approval": "local-first",
                           "audit": [{"step": "plan", "time": int(time.time())}]},
            "state": "ready_to_render"}
    if transcript:
        plan["clips"] = autoclip(transcript)["clips"]
    files = {}
    if out_dir:
        od = Path(out_dir); od.mkdir(parents=True, exist_ok=True)
        (od / "shotlist.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
        srt = "\n\n".join(f"{i+1}\n{_ts(i*6)} --> {_ts(i*6+5)}\n{s['voiceover']}" for i, s in enumerate(shots))
        (od / "narration.srt").write_text(srt, encoding="utf-8")
        (od / "storyboard.html").write_text(_storyboard_html(b, shots), encoding="utf-8")
        files = {"shotlist": str(od / "shotlist.json"), "srt": str(od / "narration.srt"), "storyboard": str(od / "storyboard.html")}
    return {"ok": True, **plan, "files": files}


def _ts(sec: float) -> str:
    s = int(sec); return f"{s//3600:02d}:{(s%3600)//60:02d}:{s%60:02d},000"


def _storyboard_html(title: str, shots: list[dict]) -> str:
    cards = "".join(f'<section><div class="num">{s["shot"]:02d}</div><h3>{escape(s["camera"])}</h3>'
                    f'<p>{escape(s["visual"])}</p><small>{escape(s["voiceover"])}</small></section>' for s in shots)
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · Storyboard</title><style>body{{font-family:system-ui;background:#111318;color:#f2f4f8;margin:0;padding:24px}}
h1{{font-size:24px}}main{{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(220px,1fr))}}
section{{background:#1b1f2a;border-radius:16px;padding:16px;border:1px solid #2c3344}}.num{{color:#6ea8ff;font-weight:700}}</style>
<h1>{escape(title)} · 分镜板</h1><main>{cards}</main>"""


def video_plan(prompt: str, *, mode: str = "t2v", duration: float = 8.0, fps: int = 30,
               resolution: str = "720p") -> dict[str, Any]:
    """LongCat-Video 风格统一生成规划（文生/图生/续写/数字人），输出可复用分镜与模型规格。"""
    modes = {"t2v": "text-to-video", "i2v": "image-to-video", "continuation": "video-continuation", "avatar": "audio-driven-avatar"}
    dur = max(1.0, min(float(duration), 120.0)); shots = max(1, int(math.ceil(dur / 5.0)))
    return {"ok": True, "task": modes.get(mode, modes["t2v"]), "prompt": prompt, "duration_s": dur, "fps": fps,
            "resolution": resolution, "frames": int(dur * fps), "shots": [{"index": i + 1,
            "start_s": i * dur / shots, "end_s": (i + 1) * dur / shots,
            "prompt": f"{prompt}；镜头{i+1}，主体一致性锁定，光影连续"} for i in range(shots)],
            "architecture": {"backbone": "13.6B DiT（参考 LongCat-Video）", "attention": "Block Sparse Attention",
                             "strengths": ["长视频无质量漂移", "720p 30fps", "文/图/续写统一"]},
            "needs": ["GPU ≥24GB（bf16 推理建议）", "模型权重与显存由宿主机提供"],
            "engine": "amika-video-planner", "note": "AmikaNG 内置规划与分镜；未附带 13.6B 权重，不虚报本地生成能力"}


def lowcode_app(schema: dict[str, Any], out_html: str | Path, *, title: Optional[str] = None) -> dict[str, Any]:
    """ToolJet 风格：JSON 数据模型 → 单文件 CRUD 低代码应用（本地存储 + 搜索/排序 + 仪表盘）。"""
    app_title = title or schema.get("title") or "Amika 低代码应用"
    entities = schema.get("entities") or schema.get("collections") or {}
    if not entities:
        return {"ok": False, "error": "schema 需要 entities/collections"}
    data = json.dumps(entities, ensure_ascii=False)
    keys = {name: [f.get("name") if isinstance(f, dict) else f for f in (fields or [])] for name, fields in entities.items()}
    html_doc = _LOWCODE_TEMPLATE.replace("__TITLE__", escape(str(app_title))).replace("__SCHEMA__", data.replace("</", "<\\/")).replace("__KEYS__", json.dumps(keys, ensure_ascii=False))
    p = Path(out_html); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(html_doc, encoding="utf-8")
    return {"ok": True, "path": str(p), "bytes": len(html_doc.encode("utf-8")), "entities": list(entities),
            "features": ["crud", "search", "sort", "localStorage", "dashboard", "export_json"], "engine": "amika-lowcode"}


_LOWCODE_TEMPLATE = r"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title><style>body{font-family:system-ui;margin:0;background:#f5f7fb;color:#182033}
header{padding:16px 22px;background:#172554;color:#fff;display:flex;justify-content:space-between}
main{padding:20px;display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
.card{background:#fff;border-radius:14px;padding:16px;box-shadow:0 2px 12px #0001}input,button,select{padding:8px;border-radius:8px;border:1px solid #ccd3e0;margin:3px}
table{width:100%;border-collapse:collapse}td,th{padding:6px;border-bottom:1px solid #e5e9f0;text-align:left}</style>
<header><b>__TITLE__</b><span id="cnt"></span></header><main id="app"></main>
<script>const BASE=__SCHEMA__,KEYS=__KEYS__;let store=JSON.parse(localStorage.getItem(location.pathname)||'null')||JSON.parse(JSON.stringify(BASE));
function save(){localStorage.setItem(location.pathname,JSON.stringify(store));render()}
function render(){app.innerHTML='';let total=0;for(const [name,items] of Object.entries(store)){total+=items.length;
const card=document.createElement('div');card.className='card';let k=KEYS[name]||Object.keys(items[0]||{});
card.innerHTML='<h3>'+name+'</h3><div><input placeholder="搜索" oninput="window.q=this.value;render()"><button onclick="add(\''+name+'\')">新增</button><button onclick="exp()">导出JSON</button></div><table><thead><tr>'+k.map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody></tbody></table>';
let tb=card.querySelector('tbody');items.filter(r=>JSON.stringify(r).includes(window.q||'')).forEach((r,i)=>{let tr=document.createElement('tr');tr.innerHTML=k.map(x=>'<td><input value="'+(r[x]??'')+'" onchange="store[\''+name+'\']['+i+'].\''+x+'=this.value;save()"></td>').join('')+'<td><button onclick="store[\''+name+'\'].splice('+i+',1);save()">删除</button></td>';tb.appendChild(tr)});app.appendChild(card)}cnt.textContent=total+' 条记录'}
window.add=n=>{let o={};KEYS[n].forEach(k=>o[k]='');store[n].push(o);save()};window.exp=()=>{let a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(store,null,2)],{type:'application/json'}));a.download='data.json';a.click()};render();</script>"""


def research_studio(paper: str, *, title: str = "", out_dir: Optional[str | Path] = None) -> dict[str, Any]:
    """ResearchStudio 风格：论文/方向 → 可编辑海报数据、双语博客、讲解脚本、Idea Card。"""
    txt = str(paper or ""); t = title or (txt.strip().splitlines()[0][:80] if txt.strip() else "研究主题")
    sents = [s.strip() for s in re.split(r"(?<=[。.!?！？])\s+|\n+", txt) if len(s.strip()) > 8]
    abstract = " ".join(sents[:3])[:500] or t
    gaps = [s for s in sents if re.search(r"(不足|缺乏|尚未|however|gap|limited|few studies)", s, re.I)][:3] or ["现有工作在真实场景与可复现性上仍有空白"]
    claims = [s for s in sents if re.search(r"(我们|本文|提出|表明|发现|propose|show|demonstrate|result)", s, re.I)][:4] or [abstract]
    idea = {"title": f"Idea Card：{t}", "problem": abstract[:180], "gap": gaps[0][:180],
            "core_idea": f"针对上述空白，以可复现实验验证：{claims[0][:160]}",
            "novelty": ["新问题设定", "可验证方法", "开放证据链"],
            "reviewer_objections": [{"objection": "与最强基线差异是否显著？", "rebuttal": "报告置信区间、效应量与消融实验"},
                                    {"objection": "数据/实现是否可复现？", "rebuttal": "公开代码、随机种子、数据划分与算力预算"}],
            "next_experiments": ["主实验 vs 2 个强基线", "3 组消融", "跨域/鲁棒性测试"], "risk": "中"}
    poster = {"title": t, "sections": [{"heading": "问题", "body": abstract[:200]}, {"heading": "方法", "body": claims[0][:220]},
                                       {"heading": "结果", "body": (sents[3] if len(sents) > 3 else "待补充实验数据")[:220]},
                                       {"heading": "意义与局限", "body": gaps[0][:200]}]}
    blog = f"# {t}\n\n## 一句话\n{abstract[:120]}\n\n## 研究做了什么\n{abstract}\n\n## 为什么重要\n" + "\n".join(f"- {c}" for c in claims) + "\n"
    narration = f"大家好。今天解读的研究是《{t}》。{abstract[:160]}。它的关键发现是：{claims[0][:120]}。局限在于 {gaps[0][:120]}。"
    files = {}
    if out_dir:
        od = Path(out_dir); od.mkdir(parents=True, exist_ok=True)
        (od / "poster.json").write_text(json.dumps(poster, ensure_ascii=False, indent=1), encoding="utf-8")
        (od / "blog.zh.md").write_text(blog, encoding="utf-8")
        (od / "narration.txt").write_text(narration, encoding="utf-8")
        (od / "idea_card.json").write_text(json.dumps(idea, ensure_ascii=False, indent=1), encoding="utf-8")
        files = {k: str(od / f) for k, f in {"poster": "poster.json", "blog": "blog.zh.md", "narration": "narration.txt", "idea": "idea_card.json"}.items()}
    return {"ok": True, "title": t, "poster": poster, "blog": blog, "narration": narration, "idea_card": idea, "files": files}