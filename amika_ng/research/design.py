"""独立科研的设计能力：问题细化（PICO）、假设生成、实验方案设计（变量/对照/随机化/盲法/样本量/统计分析计划/效度威胁/伦理）。

离线启发式版本可以独立产出完整方案骨架；配置了 router 时再用大模型按 JSON 结构补全领域细节。
"""
from __future__ import annotations

import json
import re
from typing import Optional

from ..selfmodel import stats_core as st
from .paper import extract_keywords

_TYPE_RULES = [
    ("review", r"综述|进展|现状|梳理|综述性|review|survey"),
    ("comparison", r"比较|对比|区别|差异|优劣|哪个更|vs\b|versus|compare"),
    ("causal", r"影响|效果|作用|因果|导致|促使|干预|提升|降低|effect|impact|cause"),
    ("correlation", r"相关|关系|关联|联系|correlat|relationship|association"),
    ("mechanism", r"机制|原理|为什么|如何起|mechanism|why\b|how does"),
    ("prediction", r"预测|估计|回归|分类模型|predict"),
    ("evaluation", r"评价|评估|测评|基准|benchmark|evaluate"),
]


def _extract_json(text: str) -> Optional[dict]:
    s = str(text or "")
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    a, b = s.find("{"), s.rfind("}")
    if a == -1 or b <= a:
        return None
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def classify_question(question: str) -> str:
    q = str(question or "").lower()
    for name, pat in _TYPE_RULES:
        if re.search(pat, q):
            return name
    return "exploratory"


_TYPE_TEXT = {
    "review": "文献综述型：需要系统检索、分类归纳与证据分级",
    "comparison": "比较型：在统一维度下对照多个对象/方法/群体",
    "causal": "因果/干预型：需要对照组、随机化或准实验设计来识别因果效应",
    "correlation": "相关型：检验变量之间的关联强度与方向（相关不等于因果）",
    "mechanism": "机制解释型：提出可检验的中间过程假设并设计证伪实验",
    "prediction": "预测建模型：定义标签、特征、划分训练/测试集并报告泛化指标",
    "evaluation": "评估型：确定评价指标、基准与对照，控制评测偏差",
    "exploratory": "探索型：先界定范围与关键概念，再逐步收窄为可检验问题",
}


def sharpen_question(question: str, *, field: str = "", router=None) -> dict:
    """把模糊想法锐化成可研究的问题：类型判断 + PICO 拆解 + 子问题 + 检索关键词。"""
    q = str(question or "").strip()
    qtype = classify_question(q)
    keywords = extract_keywords(q, 8) or [w for w in re.findall(r"[A-Za-z]{3,}|[\u4e00-\u9fff]{2,}", q)][:6]
    m = re.search(r"(.{2,30}?)(?:对|影响|如何影响|与|和|同)(.{2,30}?)(?:的|的影响|的关系|之间|吗|？|\?|$)", q)
    pop, iv, dv = "", "", ""
    if m:
        iv = (m.group(1) or "").strip("的 ")
        dv = (m.group(2) or "").strip("的 ")
        pop = "（需在方案中明确研究对象与样本范围）"
    subs = [
        f"核心概念如何界定与测量：{'、'.join(keywords[:4]) or q[:20]}？",
        f"已有研究对「{q[:30]}」得出了哪些一致 / 矛盾的证据？",
        f"用什么数据、对照与指标可以检验关于「{q[:30]}」的假设？",
        "结论的适用范围、边界条件与主要威胁是什么？",
    ]
    out = {
        "original": q, "field": str(field or ""), "type": qtype, "type_text": _TYPE_TEXT[qtype],
        "pico": {"population": pop, "intervention_or_exposure": iv, "comparison": "（对照组/替代方案/基线）", "outcome": dv or "（主要结局指标：定义可量化的测量）"},
        "keywords": keywords[:8], "sub_questions": subs,
    }
    if router is not None:
        try:
            msgs = [
                {"role": "system", "content": "你是科研选题顾问。请把研究问题锐化为可检验的形式，只输出 JSON：{\"type\":\"comparison|causal|correlation|mechanism|review|prediction|evaluation|exploratory\", \"pico\":{\"population\":\"\",\"intervention_or_exposure\":\"\",\"comparison\":\"\",\"outcome\":\"\"}, \"keywords\":[\"\"], \"sub_questions\":[\"3-5 个可研究的子问题\"], \"scope\":\"研究边界（不做什么）\"}"},
                {"role": "user", "content": f"领域：{field}\n研究问题：{q}"},
            ]
            res = router.chat(msgs, max_tokens=700, temperature=0.3)
            obj = _extract_json(str(getattr(res, "content", "") or ""))
            if obj:
                if isinstance(obj.get("pico"), dict):
                    out["pico"].update({k: str(v) for k, v in obj["pico"].items() if k in out["pico"] and v})
                for key in ("keywords", "sub_questions"):
                    if isinstance(obj.get(key), list) and obj[key]:
                        out[key] = [str(x)[:200] for x in obj[key]][:8]
                if obj.get("scope"):
                    out["scope"] = str(obj["scope"])[:400]
                out["source"] = "llm+local"
        except Exception:
            pass
    out.setdefault("source", "local")
    return out


def power_analysis(effect_size: float = 0.5, *, alpha: float = 0.05, power: float = 0.8) -> dict:
    return st.sample_size_two_means(effect_size, alpha=alpha, power=power)


def design_experiment(question: str, hypothesis: str = "", *, router=None, design_type: str = "auto",
                      alpha: float = 0.05, power: float = 0.8, effect_size: float = 0.5) -> dict:
    """产出一份可执行的实验方案（结构化 dict，可直接写入项目台账 / 渲染成 Markdown）。"""
    q = str(question or "").strip()
    h1 = str(hypothesis or "").strip() or f"存在与「{q[:40]}」相关的可观测效应"
    if design_type in ("auto", "", None):
        qtype = classify_question(q + " " + h1)
        design_type = {"comparison": "between_groups", "causal": "between_groups", "correlation": "correlational",
                       "review": "systematic_review", "prediction": "predictive_modeling",
                       "evaluation": "benchmark_evaluation"}.get(qtype, "between_groups")
    n = power_analysis(effect_size, alpha=alpha, power=power)
    is_two_group = design_type in ("between_groups", "pre_post_control")

    plan = {
        "title": f"关于「{q[:40]}」的实验方案",
        "question": q, "design_type": design_type, "design_type_text": {
            "between_groups": "两组（或多组）被试间对照实验：随机分组，比较处理组与对照组",
            "pre_post_control": "前后测对照设计：实验组/对照组各自做前测→干预→后测，用双重差分或组间后测比较",
            "correlational": "横断相关研究：测量多个变量，检验相关/回归，不主动操纵变量",
            "systematic_review": "系统综述：预注册检索式、纳入排除标准、双人筛选与偏倚风险评估",
            "predictive_modeling": "预测建模：固定数据划分与评估指标，报告交叉验证与基线",
            "benchmark_evaluation": "基准评测：预注册指标、对照基线与统计显著性检验",
        }.get(design_type, design_type),
        "hypothesis": {
            "h1": h1,
            "h0": "不存在效应 / 两组无显著差异（效应量 = 0）",
            "prediction": "若假设成立，处理组的结局指标应显著优于/不同于对照组（α=" + str(alpha) + "）",
            "falsifiability": "预先注册指标与停止规则；即使结果不显著也如实报告",
        },
        "variables": {
            "independent": ["自变量（处理/暴露）：写明操作化定义与水平（如实验组=干预，对照组=空白/常规）"],
            "dependent": ["因变量（结局）：写明测量工具、单位与计分方式"],
            "controlled": ["需要保持恒定的变量：时间、环境、施测者、设备等同质条件"],
            "nuisance": ["需要记录并作为协变量/随机化平衡的因素：年龄、性别、基线水平等"],
        },
        "participants": {
            "target_population": "与研究问题对应的人群/样本（明确纳入与排除标准）",
            "sampling": "概率抽样优先（随机抽样 / 分层抽样）；便利抽样需说明外部效度局限",
            "sample_size": n,
            "randomization": "区组随机或分层随机分配到各组；分配隐藏" if is_two_group else "不适用（非实验设计）",
            "blinding": "对参与者与结果评估者实施盲法（可行时双盲）；至少对分析者盲化分组标签",
        },
        "procedure": [
            "1. 预注册：登记研究问题、假设、主要结局指标、样本量与分析计划（如 OSF/AsPredicted）。",
            "2. 招募与筛选：按纳入/排除标准筛选，签署知情同意，记录基线信息。",
            "3. 随机分组 / 准备：按计划分配实验条件，确保隐藏分配。",
            "4. 实施处理：严格执行标准化操作流程（SOP），记录依从性与偏离。",
            "5. 测量：使用预先确定的量表/日志/仪器测主要与次要指标，盲法评估。",
            "6. 质控与清洗：剔除规则事先确定；做数据完整性与离群值检查。",
            "7. 预分析计划确认后锁库，再按统计分析计划分析并报告全部结果。",
        ],
        "measures": [
            {"name": "主要结局指标", "instrument": "标准量表/测试/自动采集脚本", "reliability": "报告内部一致性 Cronbach's α 或重测信度"},
            {"name": "次要结局指标", "instrument": "同上", "reliability": "报告信度、效度证据"},
            {"name": "操纵检验 / 过程指标", "instrument": "检查处理是否生效（如干预完成度）", "reliability": "—"},
        ],
        "analysis_plan": [
            "数据清洗与缺失处理（完整案例分析 / 多重插补）事先说明。",
            "描述统计：均值、标准差、中位数、四分位数、样本量；画箱线图/直方图（可调用 amika-ng research stats 自动跑）。",
            "两组连续均值比较：Welch 双样本 t 检验（不假设方差齐）+ Cohen's d 效应量与 95% CI；不满足正态时用 Bootstrap / Mann-Whitney。",
            "多组比较：单因素方差分析 + 事后两两比较（Bonferroni/Holm 校正）；重复测量用混合效应模型。",
            "类别关联：卡方检验 + Cramer's V；期望频数 <5 时改用 Fisher 精确检验。",
            "相关/连续预测：Pearson/Spearman 相关；多元 OLS 回归报告 R²、调整 R²、系数与 p。",
            f"α 水平预先设定为 {alpha}（双侧）；样本量按效应量 d={effect_size}、power={power} 估算为每组约 {n.get('n_per_group', '?')} 人。",
            "报告规范：效应量 + 置信区间 + 精确 p 值，不只报告“显著/不显著”。",
        ],
        "validity_threats": [
            {"threat": "选择偏倚", "mitigation": "随机分组 + 分配隐藏 + 报告基线平衡性"},
            {"threat": "混杂变量", "mitigation": "随机化 / 匹配 / 纳入协变量做回归调整"},
            {"threat": "测量偏倚（观察者偏倚、回忆偏倚）", "mitigation": "双盲、客观仪器指标、标准化量表"},
            {"threat": "统计结论效度（多重比较、p-hacking）", "mitigation": "预注册分析计划、多重比较校正、报告所有结局"},
            {"threat": "外部效度（样本单一、生态效度低）", "mitigation": "明确边界条件、多中心/多场景复现、报告局限"},
            {"threat": "霍桑效应 / 需求特征", "mitigation": "对照组接受同等注意力的安慰剂条件"},
        ],
        "ethics": ["知情同意与可退出权", "数据匿名化与存储安全", "伦理审查（若涉及人/动物）", "无利益冲突声明"],
        "timeline": [{"stage": "预注册与文献检索", "weeks": "第 1-2 周"}, {"stage": "材料准备与伦理审查", "weeks": "第 2-3 周"},
                     {"stage": "预实验（pilot）与流程修订", "weeks": "第 3-4 周"}, {"stage": "正式数据收集", "weeks": "第 5-8 周"},
                     {"stage": "统计分析", "weeks": "第 9 周"}, {"stage": "报告撰写与复现材料整理", "weeks": "第 10-11 周"}],
        "deliverables": ["预注册文档", "原始数据与清洗脚本（可复现）", "统计分析报告（含效应量与 CI）", "论文草稿（结构见 research write）"],
        "source": "local",
    }
    if router is not None:
        try:
            msgs = [
                {"role": "system", "content": "你是资深科研方法学专家。根据研究问题与假设补全实验方案细节，只输出 JSON：{\"title\":\"\", \"variables\":{\"independent\":[\"\"],\"dependent\":[\"\"],\"controlled\":[\"\"],\"nuisance\":[\"\"]}, \"procedure\":[\"5-8 条具体步骤\"], \"measures\":[{\"name\":\"\",\"instrument\":\"\",\"reliability\":\"\"}], \"analysis_plan\":[\"\"], \"validity_threats\":[{\"threat\":\"\",\"mitigation\":\"\"}], \"ethics\":[\"\"], \"sample_note\":\"\"}"},
                {"role": "user", "content": f"研究问题：{q}\n假设：{h1}\n设计类型：{design_type}\n样本量估算：{json.dumps(n, ensure_ascii=False)}"},
            ]
            res = router.chat(msgs, max_tokens=1400, temperature=0.3)
            obj = _extract_json(str(getattr(res, "content", "") or ""))
            if obj:
                if obj.get("title"):
                    plan["title"] = str(obj["title"])[:200]
                if isinstance(obj.get("variables"), dict):
                    for k in ("independent", "dependent", "controlled", "nuisance"):
                        if isinstance(obj["variables"].get(k), list) and obj["variables"][k]:
                            plan["variables"][k] = [str(x)[:200] for x in obj["variables"][k]][:6]
                for key in ("procedure", "analysis_plan", "ethics"):
                    if isinstance(obj.get(key), list) and obj[key]:
                        plan[key] = [str(x)[:300] for x in obj[key]][:10]
                if isinstance(obj.get("measures"), list) and obj["measures"]:
                    plan["measures"] = [m if isinstance(m, dict) else {"name": str(m), "instrument": "", "reliability": ""} for m in obj["measures"]][:8]
                if isinstance(obj.get("validity_threats"), list) and obj["validity_threats"]:
                    plan["validity_threats"] = [t if isinstance(t, dict) else {"threat": str(t), "mitigation": ""} for t in obj["validity_threats"]][:8]
                if obj.get("sample_note"):
                    plan["participants"]["sample_note"] = str(obj["sample_note"])[:300]
                plan["source"] = "llm+local"
        except Exception:
            pass
    return plan


def design_to_markdown(plan: dict) -> str:
    """把实验方案渲染成 Markdown。"""
    v = plan.get("variables") or {}
    lines = [f"## 实验方案：{plan.get('title', '')}", "",
             f"- **研究问题**：{plan.get('question', '')}",
             f"- **设计类型**：{plan.get('design_type_text', plan.get('design_type', ''))}", "",
             "### 假设", f"- H1（备择假设）：{plan.get('hypothesis', {}).get('h1', '')}",
             f"- H0（原假设）：{plan.get('hypothesis', {}).get('h0', '')}",
             f"- 可证伪性：{plan.get('hypothesis', {}).get('falsifiability', '')}", "",
             "### 变量", f"- 自变量：{'；'.join(v.get('independent', []))}", f"- 因变量：{'；'.join(v.get('dependent', []))}",
             f"- 控制变量：{'；'.join(v.get('controlled', []))}", f"- 干扰/协变量：{'；'.join(v.get('nuisance', []))}", "",
             "### 被试与抽样", f"- 目标总体：{plan.get('participants', {}).get('target_population', '')}",
             f"- 抽样方式：{plan.get('participants', {}).get('sampling', '')}",
             f"- 样本量估算：{json.dumps(plan.get('participants', {}).get('sample_size', {}), ensure_ascii=False)}",
             f"- 随机化：{plan.get('participants', {}).get('randomization', '')}",
             f"- 盲法：{plan.get('participants', {}).get('blinding', '')}", "",
             "### 实验流程"] + [f"{p}" if re.match(r"^\d+[.、]", str(p)) else f"- {p}" for p in plan.get("procedure", [])]
    lines += ["", "### 测量工具与指标"]
    for m in plan.get("measures", []):
        lines.append(f"- **{m.get('name', '')}**：{m.get('instrument', '')}；信效度：{m.get('reliability', '')}")
    lines += ["", "### 统计分析计划"] + [f"- {a}" for a in plan.get("analysis_plan", [])]
    lines += ["", "### 效度威胁与应对"] + [f"- {t.get('threat', '')} → {t.get('mitigation', '')}" for t in plan.get("validity_threats", [])]
    lines += ["", "### 伦理", *[f"- {e}" for e in plan.get("ethics", [])]]
    lines += ["", "### 时间线", *[f"- {t.get('stage', '')}：{t.get('weeks', '')}" for t in plan.get("timeline", [])]]
    lines += ["", "### 交付物", *[f"- {d}" for d in plan.get("deliverables", [])]]
    return "\n".join(lines)