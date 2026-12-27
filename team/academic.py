"""学术识别：让同事听得懂、读得准、说得清学术内容。

三层：
 ① 识别层——判定一段话/一份屏是不是学术场景（论文、文献、实验、审稿、引用、公式）
 ② 校正层——把语音转写/OCR 里常见的学术词错认改回来（术语中英对照 + 符号规范）
 ③ 纪律层——学术模式下的硬约束：引用必须真实可核、区分"原文说过"与"我推断"、
    公式用 LaTeX、拿不到数据就说拿不到，禁止编造 DOI/页码/影响因子

朗读层：read_aloud() 把公式和符号变成能念的中文，交给 TTS 才会读对。

用法：
  python academic.py detect "这段文字"
  python academic.py fix "转写原文"
  python academic.py read "O(n log n) 与 α = 0.05"
  python academic.py cite "见 arXiv:2410.01234 与 doi:10.1000/xyz"
"""
from __future__ import annotations

import re
import sys

# 学术场景判定词：命中两个以上就按学术模式处理
SIGNALS = [
    "论文", "文献", "综述", "摘要", "引言", "方法", "实验", "对照组", "消融", "基准",
    "数据集", "指标", "显著", "置信区间", "假设", "审稿", "投稿", "期刊", "会议",
    "引用", "参考文献", "DOI", "arXiv", "预印本", "影响因子", "查重", "学术",
    "样本量", "p值", "p<", "p =", "回归", "相关", "因果", "机制", "复现",
    "论文初稿", "LaTeX", "公式", "定理", "证明", "假设检验", "元分析", "系统性综述",
    "paper", "abstract", "method", "baseline", "ablation", "dataset", "p-value",
    "peer review", "citation", "reference", "hypothesis", "replication",
]

# 常见错认/错写 → 规范写法（只收确定性的，不做联想补全）
TERM_FIX = {
    "变换器": "Transformer",
    "变压器模型": "Transformer 模型",
    "拜特": "BERT",
    "贝特": "BERT",
    "阿达姆": "Adam",
    "阿达姆优化器": "Adam 优化器",
    "软最大": "softmax",
    "soft max": "softmax",
    "随基森林": "随机森林",
    "随机深林": "随机森林",
    "卷积网": "卷积网络",
    "残差网": "残差网络",
    "注意力机构": "注意力机制",
    "元分析": "元分析（meta-analysis）",
    "显著度": "显著性",
    "置信去间": "置信区间",
    "消溶实验": "消融实验",
    "对照组织": "对照组",
    "样本亮": "样本量",
    "影响银子": "影响因子",
    "预印版本": "预印本",
    "查重率": "文字复制比",
}

# 符号 → 中文读法（TTS 前替换；按长串优先，避免把 ^2 拆坏）
SYMBOLS = [
    ("<=", "小于等于"), (">=", "大于等于"), ("≠", "不等于"), ("≤", "小于等于"),
    ("≥", "大于等于"), ("≈", "约等于"), ("±", "正负"), ("×", "乘"), ("÷", "除以"),
    ("→", "推出"), ("⇒", "推出"), ("∑", "求和"), ("∫", "积分"), ("√", "根号"),
    ("α", "阿尔法"), ("β", "贝塔"), ("γ", "伽马"), ("δ", "德尔塔"), ("ε", "伊普西龙"),
    ("θ", "西塔"), ("λ", "兰姆达"), ("μ", "缪"), ("σ", "西格玛"), ("τ", "陶"),
    ("φ", "斐"), ("ω", "欧米伽"), ("Δ", "德尔塔"), ("Σ", "西格玛"), ("Ω", "欧米伽"),
    ("%", "百分之"), ("°", "度"), ("∞", "无穷"), ("∈", "属于"), ("∀", "对所有"),
    ("∃", "存在"), ("∂", "偏导"), ("∇", "梯度"),
]

GREEK_UPPER = {"Α": "阿尔法", "Β": "贝塔", "Γ": "伽马", "Θ": "西塔", "Λ": "兰姆达",
               "Π": "派", "Φ": "斐", "Ψ": "普西", "Ω": "欧米伽"}

ACADEMIC_RULES = """【学术模式·硬约束】
1. 引用必须真实可核：作者/年份/标题/期刊或会议/DOI 或 arXiv 编号，缺哪项就说缺哪项；
   记不清的写"未核实"，绝不编造 DOI、页码、影响因子、样本量。
2. 分清三种话：「文献原文说了什么」「我据此推断什么」「我凭经验猜什么」，逐句标明。
3. 数字要带出处与口径（n=多少、什么数据集、什么指标、几次重复）；没有就给"没有"。
4. 公式用 LaTeX，符号首次出现给中文名；结论要写适用边界与失效条件。
5. 我无法做真实查重、无法访问付费文献库：被问"重复率多少/能不能过查重"，
   直说做不到，改给"引用完整性检查 + 段落改写建议 + 来源标注清单"。
6. 审稿/评审类任务先列"可验证证据"，再给判断；不要用"业界普遍认为"代替证据。"""

CITE_DOI = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
CITE_ARXIV = re.compile(r"\barXiv[:\s]*(\d{4}\.\d{4,5})(v\d+)?\b", re.I)
CITE_YEAR = re.compile(r"\((?:19|20)\d{2}[a-z]?\)")


def detect(text: str) -> dict:
    """判学术场景：返回命中词、是否为学术、置信档。"""
    t = text or ""
    low = t.lower()
    hits = []
    for s in SIGNALS:
        if (s.lower() in low) if s.isascii() else (s in t):
            hits.append(s)
    # 公式/引用特征也算
    if CITE_DOI.search(t) or CITE_ARXIV.search(t):
        hits.append("引用编号")
    if re.search(r"[=≈≤≥]\s*[\d.]+", t) and re.search(r"[α-ωΑ-Ω]", t):
        hits.append("公式符号")
    n = len(set(hits))
    return {"academic": n >= 2, "hits": sorted(set(hits))[:8], "score": n}


def instruction(text: str) -> str:
    """学术场景才注入纪律，避免普通活被套上学术腔。"""
    d = detect(text)
    if not d["academic"]:
        return ""
    return ACADEMIC_RULES + f"\n（判定依据：{'、'.join(d['hits'])}）"


def fix_transcript(text: str) -> str:
    """转写/OCR 纠错：只改确定性错认，术语后并列一次英文。"""
    out = text or ""
    for bad, good in TERM_FIX.items():
        if bad in out and good.split("（")[0] not in out.replace(bad, ""):
            out = out.replace(bad, good)
    out = re.sub(r"\bsoft\s*max\b", "softmax", out, flags=re.I)
    out = re.sub(r"\btrans\s*former\b", "Transformer", out, flags=re.I)
    out = re.sub(r"\bber\s*t\b", "BERT", out, flags=re.I)
    return out


def read_aloud(text: str) -> str:
    """把公式/符号改成人能念的中文，供 TTS 使用。"""
    t = text or ""
    # 常见函数式写法
    t = re.sub(r"O\(([^)]{1,20})\)", lambda m: "大O的 " + m.group(1).replace("log", "log ").strip(), t)
    t = re.sub(r"\blog\s*2\b", "以2为底的对数", t)
    t = re.sub(r"\blog\b", "对数", t)
    t = re.sub(r"\bexp\(([^)]{1,20})\)", r"e 的 \1 次方", t)
    t = re.sub(r"\bsqrt\(([^)]{1,20})\)", r"根号 \1", t)
    t = re.sub(r"\bmax\(([^)]{1,20})\)", r"\1 中的最大值", t)
    t = re.sub(r"\bmin\(([^)]{1,20})\)", r"\1 中的最小值", t)
    t = re.sub(r"([A-Za-z0-9\)])_([A-Za-z0-9]{1,4})", r"\1 下标 \2", t)
    t = re.sub(r"([A-Za-z0-9\)])\^(\d+)", r"\1 的 \2 次方", t)
    t = re.sub(r"(\d)\s*/\s*(\d)", r"\1 比 \2", t)
    t = re.sub(r"\bp\s*<\s*([\d.]+)", r"p 小于 \1", t)
    t = re.sub(r"\bp\s*=\s*([\d.]+)", r"p 等于 \1", t)
    t = re.sub(r"\barXiv[:\s]*(\d{4})\.(\d{4,5})", r"arXiv \1点\2", t, flags=re.I)
    t = re.sub(r"\bdoi[:\s]*", "DOI ", t, flags=re.I)
    for k, v in GREEK_UPPER.items():
        t = t.replace(k, v)
    for k, v in SYMBOLS:
        t = t.replace(k, v)
    return re.sub(r"\s{2,}", " ", t).strip()


def citations(text: str) -> dict:
    t = text or ""
    dois = sorted(set(CITE_DOI.findall(t)))
    arx = sorted({f"{m[0]}{m[1] or ''}" for m in CITE_ARXIV.findall(t)})
    years = sorted(set(re.findall(r"\((?:19|20)\d{2}[a-z]?\)", t)))
    return {"doi": dois, "arxiv": arx, "years": years[:12]}


def audit(text: str) -> list[str]:
    """引用完整性粗检：只报可疑，不下"学术不端"结论。"""
    issues = []
    c = citations(text)
    if re.search(r"\[[\d,\s]{1,12}\]", text or "") and not (c["doi"] or c["arxiv"]):
        issues.append("有 [n] 式角标但全文找不到 DOI/arXiv，参考文献表需逐条核")
    if re.search(r"et al\.?", text or "") and not c["years"]:
        issues.append("用了 et al. 但没给年份，读者无法定位")
    if re.search(r"(影响因子|impact factor)", text or "", re.I) and not re.search(r"\b\d\.\d{1,3}\b", text or ""):
        issues.append("提到影响因子但没给具体数值与年份")
    if re.search(r"(显著|significant)", text or "") and not re.search(r"p\s*[<>=]\s*0?\.\d+", text or ""):
        issues.append("说显著但没给 p 值或效应量")
    return issues


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "detect"
    arg = sys.argv[2] if len(sys.argv) > 2 else ""
    if cmd == "detect":
        d = detect(arg)
        print(("学术" if d["academic"] else "非学术"), d["hits"])
        print(instruction(arg) or "(不注入学术纪律)")
    elif cmd == "fix":
        print(fix_transcript(arg))
    elif cmd == "read":
        print(read_aloud(arg))
    elif cmd == "cite":
        print(citations(arg))
        for i in audit(arg):
            print("·", i)
    else:
        print(__doc__)