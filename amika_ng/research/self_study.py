"""自我科研（self_study）：把自研模型「置信度低 / 被升级给大模型」的失败样本当作研究对象，
走一遍微型研究循环：观察失败样本 → 归纳主题与原因假设 → 设计实验（教师回答蒸馏 + 问法改写）
→ 产出新训练对话（写入 conversations.jsonl）→ 交给 selfmodel.evolve.evolve_data 续训并评估是否提升。

这就是「用独立科研能力驱动自我进化」的落地：不是盲目再训练，而是先形成可检验的假设再采集数据。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Optional

from ..selfmodel import corpus as corpus_mod
from ..selfmodel import train as train_mod

_THEME_RULES = [
    ("问候寒暄", r"你好|您好|嗨|哈喽|早上好|晚上好|午安|晚安|再见|拜拜|hello|hi\b|привет"),
    ("身份人设", r"你是谁|你叫|介绍|你几岁|来自哪|你是龙|男生|女生|名字|who are you|кто ты"),
    ("形象外观", r"长发|翅膀|龙角|尾巴|样子|可爱|好看|穿什么|角"),
    ("能力范围", r"会做|能干嘛|能帮|会编程|写代码|画画|看屏幕|听我说|记住我|联网|离线|表格|翻译|陪聊|功能"),
    ("情绪陪伴", r"累|难过|不开心|开心|安慰|夸夸|无聊|笑|爱你|喜欢我|饿|睡|加油|成功|失败"),
    ("动作互动", r"跳|挥手|转圈|飞|摇|点头|摇头|懒腰|鞠躬|摸头"),
    ("自我认知", r"模型|GPT|ChatGPT|本地|训练|进化|完善|换掉|参数|人工智能|机器人|意识|升级"),
    ("知识问答", r"什么是|等于|哪里|天气|几点|函数|链表|数组|Python|编程|吃什么|首都|喀山|俄罗斯"),
]
_TEACHER_SYS = "你是艾米卡，一条银色长发、有龙角和龙尾的中国龙女，也是用户桌面上的 AI 助手。回答要简短、口语化、温暖，1-2 句话，不超过 60 字。"


def classify_theme(text: str) -> str:
    for name, pat in _THEME_RULES:
        import re as _re
        if _re.search(pat, str(text or ""), _re.I):
            return name
    return "其他"


def read_failures(store_dir, limit: int = 200) -> list[dict]:
    p = Path(store_dir) / "research_log.jsonl"
    if not p.exists():
        return []
    out, seen = [], set()
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            u = str(rec.get("user") or "").strip()
            if not u or u in seen:
                continue
            seen.add(u)
            out.append(rec)
    except Exception:
        pass
    return out[-limit:]


def _teacher_answer(router, user_text: str) -> str:
    try:
        res = router.chat([{"role": "system", "content": _TEACHER_SYS}, {"role": "user", "content": user_text}], max_tokens=160, temperature=0.6)
        txt = str(getattr(res, "content", res) or "").strip()
        txt = txt.splitlines()[0].strip().strip('"“”') if txt else ""
        if not txt or txt.startswith("错误") or len(txt) > 140:
            return txt[:140]
        return txt
    except Exception:
        return ""


def self_study(cfg: Optional[dict] = None, *, store_dir=None, router=None,
               log_fn: Optional[Callable[[str], None]] = None, max_failures: int = 8) -> dict:
    """对失败样本做一轮微型研究并合成新训练对话。返回 {failures, pairs, hypothesis, clusters, themes}。"""
    sc = dict((cfg or {}).get("selfmodel") or {})
    paths = train_mod.model_paths(cfg, store_dir)
    sd = paths["dir"]
    failures = read_failures(sd)
    result: dict = {"failures": len(failures), "pairs": 0, "clusters": [], "themes": {}, "hypothesis": "", "ts": time.time()}
    if not failures:
        result["hypothesis"] = "暂无失败样本，自研模型在本轮对话中没有出现需要升级给大模型的低置信度回答。"
        return result
    themes: dict = {}
    for f in failures:
        th = classify_theme(f.get("user", ""))
        themes.setdefault(th, []).append(f)
    result["themes"] = {k: len(v) for k, v in themes.items()}
    top_theme, top_items = max(themes.items(), key=lambda kv: len(kv[1]))
    avg_lp = sum(float(x.get("mean_logprob") or 0.0) for x in failures) / max(1, len(failures))
    clusters = [{"theme": th, "count": len(items), "examples": [str(i.get("user"))[:40] for i in items[:3]]} for th, items in sorted(themes.items(), key=lambda kv: -len(kv[1]))]
    result["clusters"] = clusters
    result["hypothesis"] = (f"失败样本集中在「{top_theme}」主题（{len(top_items)}/{len(failures)} 条，平均对数概率 {avg_lp:.2f}）。"
                            f"假设：自研模型在该主题上的训练问法覆盖不足、回答不够确定；"
                            f"通过教师回答蒸馏 + 问法改写补充语料后，续训应当使验证损失下降且该主题的置信度提高。")
    result["experiment"] = {"independent": "补充该主题的监督对话（教师蒸馏 + 问法改写）", "dependent": "验证集损失 & 失败样本平均对数概率",
                            "procedure": ["用大模型教师为失败问句生成简短回答", "写入 conversations.jsonl (source=self_research)",
                                          "selfmodel.evolve.evolve_data 续训", "验证损失下降则保留，否则自动回滚"]}
    pairs_added = 0
    if router is not None:
        for f in failures[:max_failures]:
            u = str(f.get("user") or "").strip()
            if not u:
                continue
            a = _teacher_answer(router, u)
            if not a:
                continue
            if corpus_mod.collect_dialogue(paths["conversations"], u, a, source="self_research"):
                pairs_added += 1
            if len(u) <= 14 and not u.endswith(("？", "?", "。", "！", "!")):
                if corpus_mod.collect_dialogue(paths["conversations"], "艾米卡，" + u, a, source="self_research"):
                    pairs_added += 1
            if log_fn:
                log_fn(f"[self-study] 蒸馏 {u[:24]} → {a[:40]}")
    else:
        result["note"] = "未配置教师模型(router)，只完成了失败样本分析与假设，没有合成新对话。"
    result["pairs"] = pairs_added
    # 把这次微型研究记进科研台账（best-effort）
    try:
        from . import store as store_mod
        root = store_mod.research_dir(cfg)
        pdir = store_mod.projects_dir(None, root)
        pfile = pdir / "self-study.json"
        if pfile.is_file():
            proj = store_mod.ResearchProject.load(pfile)
        else:
            data = {"id": "self-study", "title": "艾米卡自研模型自我改进研究日志", "question": "如何让 Amika 自研小模型在真实对话中少失败、更可信？",
                    "field": "自进化 / 小语言模型", "created": time.time(), "updated": time.time(), "round": 0, "status": "active"}
            proj = store_mod.ResearchProject(data, pfile)
        proj.data["round"] = int(proj.data.get("round") or 0) + 1
        proj.add_hypothesis(result["hypothesis"], null="失败仅由随机采样导致，与训练语料覆盖无关。",
                            rationale=f"主题分布 {result['themes']}", predicted="续训后验证损失下降；该主题失败率下降。",
                            test_plan="evolve_data 续训并在固定验证集上比较损失；差则回滚。")
        proj.add_note(json.dumps({"failures": len(failures), "themes": result["themes"], "pairs": pairs_added}, ensure_ascii=False), kind="self_study")
        proj.save()
    except Exception:
        pass
    return result