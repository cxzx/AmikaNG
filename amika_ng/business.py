"""商业能力模块（0.15.0）：让 AmikaNG 会「做生意」——算得清、管得住、写得出来。

三块能力，全部在单进程内完成、零第三方依赖（SQLite 是标准库）：

1. 生意测算（纯函数，结果四舍五入两位小数）：
   * ``breakeven`` / ``unit_economics``：单件贡献毛益、毛利率、盈亏平衡销量/营业额、安全边际、经营杠杆；
   * ``pricing``：按目标毛利率或加价率倒推定价，考虑平台佣金/税费，给出竞争价对比建议；
   * ``cashflow_forecast``：按每月流入/流出预测账面现金、最低点、资金断裂月份；
   * ``financial_projection``：按月增长/毛利率/固定成本预测 12 个月收入、毛利、营业利润、净利润与现金余额；；
   * ``market_sizing``：TAM / SAM / SOM 市场规模测算。
2. 商业方法：
   * ``business_model_canvas``：九宫格商业模式画布（含引导问题与完整度打分）；
   * ``swot``：SWOT 矩阵 + SO/WO/ST/WT 交叉策略；
   * ``guide``：经营手册（定价 / 获客 / 复购 / 合同收款 / 成本控制 / 跨境电商 / 融资路演 / 合规发票）；
   * ``business_plan_markdown`` / ``export_plan``：生成商业计划书（BP）Markdown，可选大模型润色，并可经
     ``maker`` 导出为 DOCX/PDF。
3. 经营台账 ``Ledger``（SQLite 单文件）：客户、商品/库存、订单（自动扣库存、计成本）、日常收支；
   ``report`` 汇总销售额、成本、毛利、费用（按分类）、净利润、净利润率、商品排行、月度趋势、应收账款（未收款订单）。
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import sqlite3
from pathlib import Path
from typing import Optional

DEFAULT_BUSINESS_CONFIG = {
    "enabled": True,
    "ledger_path": "data/business/ledger.sqlite3",
    "currency": "¥",
}


class BusinessError(Exception):
    """商业模块错误。"""


def business_cfg(config: Optional[dict] = None) -> dict:
    cfg = dict(DEFAULT_BUSINESS_CONFIG)
    if isinstance(config, dict):
        part = config.get("business")
        if isinstance(part, dict):
            cfg.update({k: v for k, v in part.items() if v is not None})
    return cfg


def _r2(x) -> float:
    try:
        return round(float(x) + 0.0, 2)
    except Exception:
        return 0.0


def _f(v, default=0.0) -> float:
    try:
        if isinstance(v, str):
            v = v.replace(",", "").replace("，", "").replace("¥", "").replace("￥", "").strip()
        return float(v)
    except Exception:
        return float(default)


# =========================================================================== 1. 生意测算
def breakeven(fixed_costs: float, price: float, unit_cost: float, other_variable_cost: float = 0.0) -> dict:
    """盈亏平衡：需要卖多少件、做到多少营业额才不亏。"""
    fixed, p, uc, ovc = _f(fixed_costs), _f(price), _f(unit_cost), _f(other_variable_cost)
    if p <= 0:
        raise BusinessError("售价必须大于 0")
    contribution = p - uc - ovc
    ratio = contribution / p
    out = {"price": _r2(p), "unit_cost": _r2(uc), "other_variable_cost": _r2(ovc), "fixed_costs": _r2(fixed),
           "contribution_units": _r2(contribution), "contribution_ratio_pct": _r2(ratio * 100)}
    if contribution <= 0:
        out.update({"breakeven_units": None, "breakeven_revenue": None,
                    "note": "单件售价不高于变动成本，卖得越多亏得越多——先提价或降成本"})
        return out
    units = math.ceil(fixed / contribution) if fixed > 0 else 0
    out.update({"breakeven_units": units, "breakeven_revenue": _r2(units * p)})
    return out


def unit_economics(price: float, unit_cost: float, units: float, fixed_costs: float = 0.0,
                   other_variable_cost: float = 0.0, tax_pct: float = 0.0) -> dict:
    """单店/单品经济模型：给定销量算收入、成本、利润、安全边际与经营杠杆。"""
    p, uc, n, fixed, ovc = _f(price), _f(unit_cost), _f(units), _f(fixed_costs), _f(other_variable_cost)
    tax = max(0.0, _f(tax_pct)) / 100.0
    if p <= 0:
        raise BusinessError("售价必须大于 0")
    net_price = p * (1 - tax)
    contribution = net_price - uc - ovc
    ratio = contribution / p
    revenue = p * n
    total_cost = fixed + (uc + ovc) * n
    profit = contribution * n - fixed
    be = breakeven(fixed, p, uc + ovc)
    out = {"price": _r2(p), "unit_cost": _r2(uc), "units": n, "fixed_costs": _r2(fixed),
           "contribution_units": _r2(contribution), "contribution_ratio_pct": _r2(ratio * 100),
           "total_revenue": _r2(revenue), "total_cost": _r2(total_cost), "total_profit": _r2(profit),
           "profit_margin_pct": _r2(profit / revenue * 100) if revenue else 0.0,
           "breakeven_units": be.get("breakeven_units"), "breakeven_revenue": be.get("breakeven_revenue")}
    if out["breakeven_units"] is not None and n > 0:
        margin = (n - out["breakeven_units"]) / n
        out["margin_of_safety_pct"] = _r2(margin * 100)
        base = contribution * n
        out["operating_leverage"] = _r2(base / profit) if profit > 0 else None
    else:
        out["margin_of_safety_pct"] = None
    return out


def pricing(unit_cost: float, target_margin_pct: Optional[float] = None, markup_pct: Optional[float] = None,
            fees_pct: float = 0.0, tax_pct: float = 0.0, competitor_price: Optional[float] = None) -> dict:
    """定价建议：按目标毛利率（占售价）或成本加价率倒推价格，可叠加佣金/税费并对比竞品。"""
    cost, fees, tax = _f(unit_cost), max(0.0, _f(fees_pct)) / 100.0, max(0.0, _f(tax_pct)) / 100.0
    if cost < 0:
        raise BusinessError("单位成本不能为负")
    if target_margin_pct is None and markup_pct is None:
        target_margin_pct = 50.0
    if target_margin_pct is not None:
        m = _f(target_margin_pct) / 100.0
        if m >= 1 or m + fees + tax >= 1:
            raise BusinessError("目标毛利率（加上佣金/税费）必须小于 100%")
        price = cost / (1 - m - fees - tax)
        mode = "target_margin"
    else:
        mk = _f(markup_pct) / 100.0
        if mk <= -1:
            raise BusinessError("加价率必须大于 -100%")
        price = cost * (1 + mk)
        mode = "markup"
    price = _r2(price)
    net = price * (1 - fees - tax)
    profit = net - cost
    out = {"mode": mode, "unit_cost": _r2(cost), "fees_pct": _f(fees_pct), "tax_pct": _f(tax_pct),
           "suggested_price": price, "profit_per_unit": _r2(profit),
           "gross_margin_pct": _r2(profit / price * 100) if price else 0.0,
           "markup_pct": _r2((price - cost) / cost * 100) if cost > 0 else None}
    if competitor_price is not None:
        cp = _f(competitor_price)
        out["competitor_price"] = _r2(cp)
        if cp > 0:
            diff = (price - cp) / cp * 100
            out["vs_competitor_pct"] = _r2(diff)
            if diff <= -8:
                out["advice"] = "明显低于竞品：可考虑小幅提价，或强调品质/服务做差异化"
            elif diff >= 15:
                out["advice"] = "明显高于竞品：需要有品牌/品质/服务支撑，或推出低价引流款"
            else:
                out["advice"] = "与竞品价格接近：靠卖点、评价、复购和捆绑提升竞争力"
    return out


def _series(values, months: int, default=0.0) -> list[float]:
    vals = [_f(v, default) for v in (values or [])]
    if not vals:
        return [float(default)] * months
    if len(vals) >= months:
        return vals[:months]
    out = list(vals)
    while len(out) < months:
        out.append(out[-1])
    return out


def cashflow_forecast(start_balance: float, inflows=None, outflows=None, months: int = 12) -> dict:
    """现金流预测：逐月期初 + 流入 - 流出 = 期末；找出最低点与资金断裂月份。"""
    months = max(1, min(120, int(months)))
    bal = _f(start_balance)
    ins = _series(inflows, months)
    outs = _series(outflows, months)
    rows, low, low_month, short_month = [], None, 0, None
    for i in range(months):
        begin = bal
        bal = begin + ins[i] - outs[i]
        rows.append({"month": i + 1, "begin": _r2(begin), "inflow": _r2(ins[i]), "outflow": _r2(outs[i]),
                     "net": _r2(ins[i] - outs[i]), "end": _r2(bal)})
        if low is None or bal < low:
            low, low_month = bal, i + 1
        if short_month is None and bal < 0:
            short_month = i + 1
    return {"start_balance": _r2(start_balance), "months": months, "rows": rows,
            "total_inflow": _r2(sum(ins)), "total_outflow": _r2(sum(outs)),
            "ending_balance": _r2(bal), "lowest_balance": _r2(low), "lowest_month": low_month,
            "shortfall_month": short_month,
            "ok": short_month is None}


def financial_projection(months: int = 12, start_revenue: float = 10000.0, monthly_growth_pct: float = 5.0,
                         gross_margin_pct: float = 50.0, fixed_costs: float = 3000.0, start_cash: float = 0.0,
                         initial_investment: float = 0.0, tax_pct: float = 0.0) -> dict:
    """月度经营预测：收入按增长率复利、按毛利率算毛利、扣固定成本与税，输出利润与现金余额。"""
    months = max(1, min(120, int(months)))
    rev = _f(start_revenue)
    g = _f(monthly_growth_pct) / 100.0
    gm = _f(gross_margin_pct) / 100.0
    fixed, tax = _f(fixed_costs), max(0.0, _f(tax_pct)) / 100.0
    cash = _f(start_cash) - _f(initial_investment)
    rows, first_profit_month = [], None
    for i in range(1, months + 1):
        revenue = rev if i == 1 else rev * (1 + g)
        if i > 1:
            rev = revenue
        gross = revenue * gm
        op = gross - fixed
        tax_amt = max(0.0, op) * tax
        net = op - tax_amt
        cash += net
        rows.append({"month": i, "revenue": _r2(revenue), "gross_profit": _r2(gross), "fixed_costs": _r2(fixed),
                     "operating_profit": _r2(op), "tax": _r2(tax_amt), "net_profit": _r2(net), "cash": _r2(cash)})
        if first_profit_month is None and op > 0:
            first_profit_month = i
    total_rev = sum(r["revenue"] for r in rows)
    total_net = sum(r["net_profit"] for r in rows)
    return {"months": months, "rows": rows, "total_revenue": _r2(total_rev), "total_net_profit": _r2(total_net),
            "ending_cash": _r2(cash), "first_profit_month": first_profit_month,
            "total_net_margin_pct": _r2(total_net / total_rev * 100) if total_rev else 0.0}


def market_sizing(total_market: float, sam_ratio_pct: float = 30.0, som_ratio_pct: float = 10.0) -> dict:
    """市场规模测算：TAM（总体市场）→ SAM（可服务市场）→ SOM（可获取市场）。"""
    tam = _f(total_market)
    if tam < 0:
        raise BusinessError("总体市场规模不能为负")
    sam = tam * max(0.0, min(100.0, _f(sam_ratio_pct, 30))) / 100.0
    som = sam * max(0.0, min(100.0, _f(som_ratio_pct, 10))) / 100.0
    return {"tam": _r2(tam), "sam_ratio_pct": _r2(sam_ratio_pct), "sam": _r2(sam),
            "som_ratio_pct": _r2(som_ratio_pct), "som": _r2(som),
            "formula": "SAM = TAM × 可服务比例；SOM = SAM × 可获取比例"}


# =========================================================================== 2. 商业方法
CANVAS_BLOCKS = [
    ("customer_segments", "客户细分", "你为谁创造价值？谁是你最重要的客户？"),
    ("value_propositions", "价值主张", "你为客户解决什么问题、满足什么需求？客户为什么选你？"),
    ("channels", "渠道通路", "通过哪些渠道触达和交付给客户？哪个渠道最有效？"),
    ("customer_relationships", "客户关系", "如何获取、维系、提升客户终身价值？"),
    ("revenue_streams", "收入来源", "客户愿意为什么付费？定价与付费方式是什么？"),
    ("key_resources", "核心资源", "需要哪些人、财、物、技术、品牌或资质？"),
    ("key_activities", "关键业务", "必须做好的关键动作是什么？"),
    ("key_partners", "重要伙伴", "谁帮你降本增效？供应商、渠道、合作伙伴是谁？"),
    ("cost_structure", "成本结构", "哪些成本和支出是必需且最大的？"),
]


def business_model_canvas(name: str = "", data: Optional[dict] = None) -> dict:
    """商业模式画布九宫格：填充值 + 引导问题 + 完整度。"""
    data = data or {}
    blocks = []
    filled = 0
    for key, label, question in CANVAS_BLOCKS:
        val = data.get(key)
        if isinstance(val, list):
            val = [str(x) for x in val]
        elif val is not None:
            val = [str(val)]
        else:
            val = []
        if val:
            filled += 1
        blocks.append({"key": key, "label": label, "question": question, "value": val})
    return {"name": name or data.get("name") or "未命名生意", "blocks": blocks,
            "completeness_pct": _r2(filled / len(CANVAS_BLOCKS) * 100)}


def canvas_text(canvas: dict) -> str:
    lines = [f"商业模式画布：{canvas.get('name')}（完整度 {canvas.get('completeness_pct')}%）"]
    for b in canvas["blocks"]:
        val = "；".join(b["value"]) if b["value"] else f"（待填写：{b['question']}）"
        lines.append(f"  · {b['label']}：{val}")
    return "\n".join(lines)


def swot(strengths=None, weaknesses=None, opportunities=None, threats=None) -> dict:
    """SWOT 分析 + 交叉策略（SO 进攻 / WO 补强 / ST 防守 / WT 避险）。"""
    s, w, o, t = [[str(x) for x in (v or []) if str(x).strip()] for v in (strengths, weaknesses, opportunities, threats)]

    def cross(a, b, limit=6):
        return [f"{x} × {y}" for x in a for y in b][:limit]

    return {"strengths": s, "weaknesses": w, "opportunities": o, "threats": t,
            "strategies": {"SO_进攻": cross(s, o), "WO_补强": cross(w, o),
                           "ST_防守": cross(s, t), "WT_避险": cross(w, t)}}


def swot_text(res: dict) -> str:
    lines = ["SWOT 分析"]
    for key, label in (("strengths", "优势 S"), ("weaknesses", "劣势 W"), ("opportunities", "机会 O"), ("threats", "威胁 T")):
        lines.append(f"  {label}：" + ("；".join(res[key]) if res[key] else "（待补充）"))
    lines.append("交叉策略：")
    for k, v in res["strategies"].items():
        lines.append(f"  · {k}：" + ("；".join(v) if v else "—"))
    return "\n".join(lines)


PLAYBOOKS = {
    "定价": {"title": "定价与利润", "checklist": [
        "先算清单件成本（进货/原料+包装+平台佣金+运费+税费），再定价",
        "用目标毛利率倒推售价：售价 = 成本 ÷ (1 - 目标毛利率 - 佣金率 - 税率)",
        "设计 3 档价格（引流款/利润款/形象款），让客户有对比与升级选项",
        "看竞品价格带，不拼最低价，拼「贵一点的理由」：品质、服务、速度、保障",
        "每季度复盘一次：哪些款卖得好但没利润，哪些款该涨价或下架"],
        "tips": ["毛利率低于 30% 的生意很难覆盖固定成本与获客成本", "涨价时同步升级包装/赠品/话术，降低抵触"]},
    "获客": {"title": "获客与流量", "checklist": [
        "明确最赚钱的 1 个目标客户画像（年龄/城市/预算/购买动机）",
        "选 1 个主渠道打透（小红书/抖音/微信/本地地推/平台店铺），再扩第二个",
        "每条内容只讲一个卖点：痛点场景 → 产品方案 → 证据 → 行动指令",
        "准备「首单钩子」：新人券、体验装、限时折扣，用可计算的获客成本换首单",
        "记录每个渠道的获客成本（CAC）与首单转化率，砍掉长期不赚钱的渠道"],
        "tips": ["老客户转介绍成本最低：给推荐人和被推荐人双方奖励", "获客成本应显著低于客户终身毛利（LTV）"]},
    "复购": {"title": "复购与客户留存", "checklist": [
        "建档：记录客户购买品类、频次、偏好，方便精准回访",
        "设计复购节奏：消耗品按使用周期提醒，耐用品做配件/升级/延保",
        "会员/储值/积分：让老客户有「不用就亏」的理由",
        "售后 48 小时内回访，差评先解决情绪再给方案",
        "每月看一次复购率与客单价，而不是只看总营业额"],
        "tips": ["复购率提升 5% 往往比多拉 20% 新客更赚钱"]},
    "合同与收款": {"title": "合同与收款风控", "checklist": [
        "书面合同写清：标的、数量、规格、价格、交付时间、验收标准、付款节点、违约责任",
        "预付款/定金：新客户建议 30% 定金，尾款发货前或验收后结清",
        "大额订单分期收款，并约定逾期违约金（日万分之几）",
        "保留聊天记录、订单确认、发货凭证、验收单等证据",
        "应收账款按到期日排序，超过约定账期立即书面催收并暂停新供货"],
        "tips": ["本模块只提供经营工具与常识，不构成法律意见；重大合同请咨询执业律师"]},
    "成本控制": {"title": "成本与现金流", "checklist": [
        "把费用分成固定成本（房租/工资/软件）与变动成本（原料/运费/佣金）",
        "每月做一次现金预测：期初现金 + 流入 - 流出，确保最低余额不断裂",
        "砍掉「不直接带来收入或体验」的支出，供应商比价并谈账期",
        "库存周转优先：少压货、勤补货，设安全库存与滞销清理机制",
        "留出 3-6 个月固定成本作为备用金"],
        "tips": ["利润不等于现金：赊销越多，账面越赚但现金越紧"]},
    "跨境电商": {"title": "跨境电商要点", "checklist": [
        "先做市场与合规调研：目标国禁限售、认证、标签、关税与增值税规则",
        "算全链路成本：采购+头程+平台佣金+尾程+退货+汇损+广告",
        "选平台还是独立站：平台起步快，独立站适合复购与品牌",
        "准备本地化：语言、尺码/插头/电压、客服时区与退货地址",
        "收款与结汇走合规渠道，保留报关与交易凭证"],
        "tips": ["不同国家/平台的税务与产品合规要求差异很大，请以官方与专业顾问为准"]},
    "融资路演": {"title": "融资与路演", "checklist": [
        "一句话讲清楚：为谁解决什么问题、凭什么、现在做到什么程度",
        "BP 结构：痛点→方案→市场→商业模式→数据→竞争→团队→财务预测→融资用途",
        "准备好关键数据：月收入、增速、毛利率、复购率、获客成本、LTV、现金余额",
        "融资额 = 未来 18 个月支出预算，并写清用途与里程碑",
        "估值有依据：可比公司/同类交易 + 团队与增长，不拍脑袋"],
        "tips": ["先用 amika-ng make pptx 让 AI 生成路演稿，再用 amika-ng make xlsx 备好财务预测"]},
    "合规发票": {"title": "合规与发票（一般提示）", "checklist": [
        "按当地规定办理营业执照/税务登记，了解小规模纳税人或一般纳税人的差别",
        "如实开具发票，收入、成本、库存、现金流保持账实一致",
        "公私账户分开：经营收支走对公账户，避免个人收款与经营混用",
        "按期申报与缴税，保留进项发票、合同、物流与收款凭证",
        "涉及食品、医疗、教育、金融等特许行业时，先确认资质许可"],
        "tips": ["本模块不是税务/法律意见；具体税率、申报与优惠请以当地税务机关或执业会计师为准"]},
}


def guide(topic: str = "") -> dict:
    """按关键词返回经营手册（定价/获客/复购/合同/成本/跨境/融资/合规）。"""
    t = str(topic or "").strip()
    if not t:
        return {"topics": list(PLAYBOOKS.keys())}
    for key, val in PLAYBOOKS.items():
        if key in t or t in key:
            return {"topic": key, **val}
    aliases = {"价格": "定价", "利润": "定价", "流量": "获客", "营销": "获客", "推广": "获客", "客户": "复购",
               "会员": "复购", "留存": "复购", "合同": "合同与收款", "收款": "合同与收款", "欠款": "合同与收款",
               "现金": "成本控制", "省钱": "成本控制", "成本": "成本控制", "外贸": "跨境电商", "出海": "跨境电商",
               "亚马逊": "跨境电商", "融资": "融资路演", "路演": "融资路演", "BP": "融资路演", "商业计划书": "融资路演",
               "税": "合规发票", "发票": "合规发票", "执照": "合规发票"}
    for k, target in aliases.items():
        if k.lower() in t.lower():
            return {"topic": target, **PLAYBOOKS[target]}
    return {"error": f"没有找到主题「{t}」", "topics": list(PLAYBOOKS.keys())}


def guide_text(res: dict) -> str:
    if res.get("error"):
        return res["error"] + "；可用主题：" + " / ".join(res.get("topics") or [])
    if "topic" not in res:
        return "经营手册主题：" + " / ".join(res.get("topics") or [])
    lines = [f"【{res['title']}】", "建议清单："]
    lines += [f"  {i}. {x}" for i, x in enumerate(res["checklist"], 1)]
    if res.get("tips"):
        lines.append("要点：")
        lines += [f"  · {x}" for x in res["tips"]]
    return "\n".join(lines)


# --------------------------------------------------------------------------- 商业计划书
PLAN_SECTIONS = [
    ("项目概述", "一句话说明你做什么、为谁做、此刻为什么值得做。"),
    ("痛点与解决方案", "目标客户的具体痛点，你的产品/服务如何解决。"),
    ("产品与服务", "核心产品、规格、差异化、IP/技术/供应链。"),
    ("市场分析", "市场规模（TAM/SAM/SOM）、趋势、目标市场与切入点。"),
    ("目标客户与细分", "第一批种子客户画像与获客方式。"),
    ("竞争分析", "主要竞品、你的优势与壁垒。"),
    ("商业模式与定价", "收入来源、定价、单件经济模型。"),
    ("营销与销售计划", "渠道、内容、获客成本、转化与复购。"),
    ("团队与组织", "核心成员、分工、缺口与补位计划。"),
    ("财务预测", "启动资金、成本、收入预测、盈亏平衡、现金流。"),
    ("风险与对策", "市场/供应/资金/合规风险及应对。"),
    ("里程碑与融资计划", "未来 6-18 个月关键节点、资金用途。"),
]


def _plan_facts_md(name: str, data: dict) -> str:
    """把用户给的数字整理成事实摘要（供大模型润色时引用，避免编造）。"""
    lines = []
    for k, v in data.items():
        if v in (None, "", []):
            continue
        if isinstance(v, (list, tuple)):
            v = "；".join(str(x) for x in v)
        elif isinstance(v, dict):
            v = json.dumps(v, ensure_ascii=False)
        lines.append(f"- {k}：{v}")
    fin = []
    if data.get("price") or data.get("unit_cost"):
        try:
            be = breakeven(_f(data.get("fixed_costs")), _f(data.get("price")), _f(data.get("unit_cost")),
                           _f(data.get("other_variable_cost")))
            fin.append(f"盈亏平衡：{json.dumps(be, ensure_ascii=False)}")
        except Exception:
            pass
    if data.get("start_revenue"):
        try:
            proj = financial_projection(int(data.get("months") or 12), data["start_revenue"],
                                        data.get("monthly_growth_pct", 5), data.get("gross_margin_pct", 50),
                                        data.get("fixed_costs", 0), data.get("start_cash", 0))
            fin.append("12 个月预测：总收入 {:,.0f}，总净利 {:,.0f}，期末现金 {:,.0f}，首月盈利：{}".format(
                proj["total_revenue"], proj["total_net_profit"], proj["ending_cash"], proj["first_profit_month"]))
        except Exception:
            pass
    if fin:
        lines.append("- 自动测算：\n  " + "\n  ".join(fin))
    return "\n".join(lines) or "- （用户未提供具体数字，请用【待补充】标注需要用户填写的数据，不要编造真实数字）"


def business_plan_markdown(name: str, data: Optional[dict] = None, router=None) -> str:
    """生成商业计划书 Markdown：有 router 时由大模型按固定 12 节写；否则用模板填充并保留待补充项。"""
    data = dict(data or {})
    facts = _plan_facts_md(name, data)
    if router is not None:
        sys_msg = ("你是资深商业顾问与创业者导师。根据用户提供的项目信息与真实测算，写一份结构完整、可直接交付的商业计划书（中文，"
                   "Markdown）：必须严格按以下章节顺序：\n" + "\n".join(f"{i}. {t}（{h}）" for i, (t, h) in enumerate(PLAN_SECTIONS, 1))
                   + "\n要求：引用用户提供的数字与测算，不要编造未提供的市场数据；缺失的数据用【待补充：具体要填什么】标注。语言务实、具体、可执行。")
        user = f"项目名称：{name}\n已知信息：\n{facts}\n\n原始需求：{data.get('prompt') or '写一份完整商业计划书'}"
        res = router.chat([{"role": "system", "content": sys_msg}, {"role": "user", "content": user}],
                          max_tokens=2400, temperature=0.5)
        text = getattr(res, "content", None)
        if text is None and isinstance(res, dict):
            text = res.get("content") or (((res.get("choices") or [{}])[0].get("message") or {}).get("content"))
        text = str(text or "").strip()
        if text:
            if not text.lstrip().startswith("#"):
                text = f"# {name} 商业计划书\n\n" + text
            return text + "\n"
    # 模板生成
    out = [f"# {name} 商业计划书", "", "## 一、项目概述", "",
           str(data.get("summary") or data.get("description") or f"【待补充：用一句话说明 {name} 做什么、为谁做、为什么值得做】"), ""]
    fields = [
        ("二、痛点与解决方案", ["problem", "solution"]),
        ("三、产品与服务", ["product", "products", "features"]),
        ("四、市场分析", ["market", "market_size"]),
        ("五、目标客户与细分", ["customers", "target_customers"]),
        ("六、竞争分析", ["competition", "competitors", "advantage"]),
        ("七、商业模式与定价", ["business_model", "pricing"]),
        ("八、营销与销售计划", ["marketing", "channels"]),
        ("九、团队与组织", ["team"]),
        ("十、财务预测", ["finance"]),
        ("十一、风险与对策", ["risks"]),
        ("十二、里程碑与融资计划", ["milestones", "funding", "roadmap"]),
    ]
    for title, keys in fields:
        out.append(f"## {title}")
        out.append("")
        wrote = False
        for k in keys:
            v = data.get(k)
            if v in (None, "", []):
                continue
            wrote = True
            if isinstance(v, (list, tuple)):
                out += [f"- {x}" for x in v]
            else:
                out.append(str(v))
            out.append("")
        if title.startswith("七"):
            try:
                if data.get("price") is not None and data.get("unit_cost") is not None:
                    be = breakeven(_f(data.get("fixed_costs")), _f(data["price"]), _f(data["unit_cost"]),
                                   _f(data.get("other_variable_cost")))
                    out.append(f"- 盈亏平衡测算：单件贡献毛益 {be['contribution_units']}，需要月销 {be.get('breakeven_units')} 件才不亏（固定成本 {be['fixed_costs']}）")
                    out.append("")
                    wrote = True
            except Exception:
                pass
        if title.startswith("十"):
            try:
                if data.get("start_revenue") is not None:
                    proj = financial_projection(int(data.get("months") or 12), data["start_revenue"],
                                                data.get("monthly_growth_pct", 5), data.get("gross_margin_pct", 50),
                                                data.get("fixed_costs", 0), data.get("start_cash", 0))
                    out.append(f"- {proj['months']} 个月预测：总收入 {proj['total_revenue']:,.0f}，总净利 {proj['total_net_profit']:,.0f}，期末现金 {proj['ending_cash']:,.0f}，"
                               f"首个盈利月：{proj['first_profit_month'] or '预测期内未盈利'}")
                    out.append("")
                    wrote = True
            except Exception:
                pass
        if not wrote:
            hint = dict(PLAN_SECTIONS).get(title.split("、", 1)[1], "")
            out.append(f"【待补充：{hint}】")
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def export_plan(name: str, data: Optional[dict] = None, *, out=None, fmt: str = "md", router=None,
                config: Optional[dict] = None) -> dict:
    """生成并导出商业计划书（md/docx/pdf/html）。"""
    md = business_plan_markdown(name, data, router=router)
    fmt = str(fmt or "md").lower()
    if fmt not in ("md", "docx", "pdf", "html"):
        raise BusinessError("商业计划书导出格式仅支持 md/docx/pdf/html")
    from . import maker
    blocks = maker.parse_markdown(md)
    res = maker.make_from_spec(fmt, {"title": f"{name} 商业计划书", "blocks": blocks}, out=out, config=config)
    res["markdown"] = md
    return res


# =========================================================================== 3. 经营台账
_SCHEMA = """
CREATE TABLE IF NOT EXISTS customers(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT DEFAULT '', note TEXT DEFAULT '',
  created TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY AUTOINCREMENT, sku TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  unit_cost REAL DEFAULT 0, price REAL DEFAULT 0, stock REAL DEFAULT 0, note TEXT DEFAULT '', created TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, customer_name TEXT DEFAULT '',
  order_date TEXT DEFAULT '', total REAL DEFAULT 0, cost REAL DEFAULT 0, paid INTEGER DEFAULT 1,
  note TEXT DEFAULT '', created TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS order_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, sku TEXT DEFAULT '', name TEXT DEFAULT '',
  qty REAL DEFAULT 0, price REAL DEFAULT 0, unit_cost REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS transactions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT DEFAULT '', kind TEXT NOT NULL, category TEXT DEFAULT '',
  amount REAL NOT NULL, note TEXT DEFAULT '', order_id INTEGER, created TEXT DEFAULT '');
"""


def _today(d: Optional[str] = None) -> str:
    if d:
        return str(d)[:10]
    return _dt.date.today().isoformat()


class Ledger:
    """生意经营台账（SQLite 单文件）：客户、商品库存、订单、收支、报表。"""

    def __init__(self, db_path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    # ---------------- 客户 / 商品
    def add_customer(self, name: str, phone: str = "", note: str = "") -> int:
        name = str(name or "").strip()
        if not name:
            raise BusinessError("客户名称不能为空")
        cur = self.conn.execute("INSERT INTO customers(name, phone, note, created) VALUES(?,?,?,?)",
                                (name, str(phone or ""), str(note or ""), _today()))
        self.conn.commit()
        return int(cur.lastrowid)

    def list_customers(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM customers ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def add_product(self, sku: str, name: str, price: float = 0.0, unit_cost: float = 0.0, stock: float = 0.0,
                    note: str = "") -> int:
        sku = str(sku or "").strip()
        name = str(name or "").strip()
        if not sku or not name:
            raise BusinessError("商品需要 sku 和名称")
        if _f(price) < 0 or _f(unit_cost) < 0:
            raise BusinessError("价格与成本不能为负")
        cur = self.conn.execute(
            "INSERT INTO products(sku, name, unit_cost, price, stock, note, created) VALUES(?,?,?,?,?,?,?)",
            (sku, name, _f(unit_cost), _f(price), _f(stock), str(note or ""), _today()))
        self.conn.commit()
        return int(cur.lastrowid)

    def get_product(self, key: str) -> Optional[dict]:
        k = str(key or "").strip()
        row = self.conn.execute("SELECT * FROM products WHERE sku=?", (k,)).fetchone()
        if row is None:
            row = self.conn.execute("SELECT * FROM products WHERE name=?", (k,)).fetchone()
        return dict(row) if row else None

    def list_products(self, low_stock: Optional[float] = None) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM products ORDER BY sku").fetchall()
        out = [dict(r) for r in rows]
        if low_stock is not None:
            out = [p for p in out if _f(p.get("stock")) <= _f(low_stock)]
        return out

    def restock(self, sku: str, qty: float, unit_cost: Optional[float] = None) -> dict:
        prod = self.get_product(sku)
        if prod is None:
            raise BusinessError(f"没有这个商品：{sku}")
        q = _f(qty)
        if q <= 0:
            raise BusinessError("补货数量必须大于 0")
        new_stock = _f(prod["stock"]) + q
        if unit_cost is not None:
            self.conn.execute("UPDATE products SET stock=?, unit_cost=? WHERE id=?", (new_stock, _f(unit_cost), prod["id"]))
        else:
            self.conn.execute("UPDATE products SET stock=? WHERE id=?", (new_stock, prod["id"]))
        self.conn.commit()
        return {"ok": True, "sku": prod["sku"], "name": prod["name"], "stock": new_stock}

    # ---------------- 订单
    def add_order(self, customer: str, items, order_date: Optional[str] = None, note: str = "",
                  paid: bool = True) -> dict:
        """开单：items 为 [(sku或名称, 数量), ...] 或 [{"sku","qty","price"?}, ...]。自动扣库存并记收入。"""
        if not items:
            raise BusinessError("订单至少需要一个商品")
        norm = []
        for it in items:
            if isinstance(it, dict):
                key = it.get("sku") or it.get("name")
                qty = _f(it.get("qty"), 1.0)
                price_override = it.get("price")
            elif isinstance(it, (list, tuple)) and len(it) >= 2:
                key, qty, price_override = it[0], _f(it[1], 1.0), (it[2] if len(it) > 2 else None)
            else:
                raise BusinessError(f"订单明细格式错误：{it!r}")
            if qty <= 0:
                raise BusinessError("数量必须大于 0")
            prod = self.get_product(str(key or ""))
            if prod is None:
                raise BusinessError(f"没有这个商品：{key}（先用 add_product 登记）")
            price = _f(prod["price"]) if price_override is None else _f(price_override)
            norm.append({"product": prod, "qty": qty, "price": price, "unit_cost": _f(prod["unit_cost"])})
        total = sum(x["qty"] * x["price"] for x in norm)
        cost = sum(x["qty"] * x["unit_cost"] for x in norm)
        cust_name = str(customer or "").strip() or "散客"
        cust = self.conn.execute("SELECT * FROM customers WHERE name=?", (cust_name,)).fetchone()
        cust_id = int(cust["id"]) if cust else None
        if cust is None and cust_name != "散客":
            cur = self.conn.execute("INSERT INTO customers(name, created) VALUES(?,?)", (cust_name, _today()))
            cust_id = int(cur.lastrowid)
        date = _today(order_date)
        cur = self.conn.execute(
            "INSERT INTO orders(customer_id, customer_name, order_date, total, cost, paid, note, created) VALUES(?,?,?,?,?,?,?,?)",
            (cust_id, cust_name, date, _r2(total), _r2(cost), 1 if paid else 0, str(note or ""), _today()))
        oid = int(cur.lastrowid)
        for x in norm:
            self.conn.execute(
                "INSERT INTO order_items(order_id, sku, name, qty, price, unit_cost) VALUES(?,?,?,?,?,?)",
                (oid, x["product"]["sku"], x["product"]["name"], x["qty"], x["price"], x["unit_cost"]))
            self.conn.execute("UPDATE products SET stock=? WHERE id=?",
                              (_f(x["product"]["stock"]) - x["qty"], x["product"]["id"]))
        if paid:
            self._insert_tx(date, "income", "销售", total, f"订单#{oid} {cust_name}", oid)
        self.conn.commit()
        return {"ok": True, "order_id": oid, "customer": cust_name, "date": date, "total": _r2(total),
                "cost": _r2(cost), "gross_profit": _r2(total - cost), "paid": bool(paid),
                "items": [{"sku": x["product"]["sku"], "name": x["product"]["name"], "qty": x["qty"],
                           "price": x["price"], "subtotal": _r2(x["qty"] * x["price"])} for x in norm]}

    def mark_paid(self, order_id: int) -> dict:
        row = self.conn.execute("SELECT * FROM orders WHERE id=?", (int(order_id),)).fetchone()
        if row is None:
            raise BusinessError(f"订单不存在：{order_id}")
        if row["paid"]:
            return {"ok": True, "order_id": int(order_id), "note": "该订单已是已收款"}
        self.conn.execute("UPDATE orders SET paid=1 WHERE id=?", (int(order_id),))
        self._insert_tx(row["order_date"] or _today(), "income", "销售", _f(row["total"]),
                        f"订单#{int(order_id)} 收款 {row['customer_name']}", int(order_id))
        self.conn.commit()
        return {"ok": True, "order_id": int(order_id), "received": _r2(row["total"])}

    # ---------------- 收支
    def _insert_tx(self, date: str, kind: str, category: str, amount: float, note: str, order_id=None) -> int:
        cur = self.conn.execute(
            "INSERT INTO transactions(date, kind, category, amount, note, order_id, created) VALUES(?,?,?,?,?,?,?)",
            (date, kind, str(category or ""), _r2(amount), str(note or ""), order_id, _today()))
        return int(cur.lastrowid)

    def add_transaction(self, kind: str, amount: float, category: str = "", note: str = "",
                        date: Optional[str] = None, order_id=None) -> dict:
        k = {"收入": "income", "支出": "expense", "income": "income", "expense": "expense"}.get(str(kind or "").strip().lower()) \
            or {"收入": "income", "支出": "expense"}.get(str(kind or "").strip())
        if not k:
            raise BusinessError("kind 只能是 income/收入 或 expense/支出")
        amt = _f(amount)
        if amt <= 0:
            raise BusinessError("金额必须大于 0")
        tid = self._insert_tx(_today(date), k, category or ("其他收入" if k == "income" else "其他支出"), amt, note, order_id)
        self.conn.commit()
        return {"ok": True, "id": tid, "kind": k, "amount": _r2(amt), "category": category or "", "date": _today(date)}

    def record_expense(self, amount: float, category: str = "费用", note: str = "", date: Optional[str] = None) -> dict:
        return self.add_transaction("expense", amount, category=category, note=note, date=date)

    # ---------------- 报表
    def _range(self, col="date", start=None, end=None):
        where, args = [], []
        if start:
            where.append(f"{col} >= ?")
            args.append(str(start)[:10])
        if end:
            where.append(f"{col} <= ?")
            args.append(str(end)[:10])
        return (" WHERE " + " AND ".join(where)) if where else "", args

    def report(self, start: Optional[str] = None, end: Optional[str] = None) -> dict:
        """经营报表：销售额/成本/毛利/其他收入/费用分类/净利润/商品排行/月度趋势/应收。"""
        w_tx, a_tx = self._range("date", start, end)
        w_od, a_od = self._range("order_date", start, end)
        tx = [dict(r) for r in self.conn.execute(f"SELECT * FROM transactions{w_tx} ORDER BY date, id", a_tx).fetchall()]
        orders = [dict(r) for r in self.conn.execute(f"SELECT * FROM orders{w_od} ORDER BY order_date, id", a_od).fetchall()]
        sales_revenue = sum(_f(o["total"]) for o in orders)
        cogs = sum(_f(o["cost"]) for o in orders)
        other_income = sum(_f(t["amount"]) for t in tx if t["kind"] == "income") - sales_revenue
        expenses = sum(_f(t["amount"]) for t in tx if t["kind"] == "expense")
        gross_profit = sales_revenue - cogs
        net_profit = gross_profit + other_income - expenses
        by_cat: dict = {}
        for t in tx:
            if t["kind"] == "expense":
                by_cat[t["category"] or "其他支出"] = _r2(by_cat.get(t["category"] or "其他支出", 0.0) + _f(t["amount"]))
        # 商品排行
        oids = [o["id"] for o in orders]
        top = []
        if oids:
            marks = ",".join("?" for _ in oids)
            rows = self.conn.execute(
                f"SELECT name, SUM(qty) qty, SUM(qty*price) revenue, SUM(qty*unit_cost) cost FROM order_items "
                f"WHERE order_id IN ({marks}) GROUP BY name ORDER BY revenue DESC LIMIT 10", oids).fetchall()
            for r in rows:
                top.append({"name": r["name"], "qty": _r2(r["qty"]), "revenue": _r2(r["revenue"]), "cost": _r2(r["cost"]),
                            "gross_profit": _r2(_f(r["revenue"]) - _f(r["cost"]))})
        # 月度趋势
        months: dict = {}
        for o in orders:
            m = (o.get("order_date") or "")[:7] or "未知"
            months.setdefault(m, {"month": m, "revenue": 0.0, "cost": 0.0, "expense": 0.0})
            months[m]["revenue"] += _f(o["total"])
            months[m]["cost"] += _f(o["cost"])
        for t in tx:
            if t["kind"] == "expense":
                m = (t.get("date") or "")[:7] or "未知"
                months.setdefault(m, {"month": m, "revenue": 0.0, "cost": 0.0, "expense": 0.0})
                months[m]["expense"] += _f(t["amount"])
        monthly = []
        for m in sorted(months):
            d = months[m]
            monthly.append({"month": m, "revenue": _r2(d["revenue"]), "gross_profit": _r2(d["revenue"] - d["cost"]),
                            "expense": _r2(d["expense"]), "profit": _r2(d["revenue"] - d["cost"] - d["expense"])})
        unpaid = [{"order_id": o["id"], "customer": o["customer_name"], "date": o["order_date"], "total": _r2(o["total"])}
                  for o in orders if not o.get("paid")]
        return {"start": start, "end": end, "orders_count": len(orders), "sales_revenue": _r2(sales_revenue),
                "cogs": _r2(cogs), "gross_profit": _r2(gross_profit),
                "gross_margin_pct": _r2(gross_profit / sales_revenue * 100) if sales_revenue else 0.0,
                "other_income": _r2(other_income), "expenses": _r2(expenses), "expenses_by_category": by_cat,
                "net_profit": _r2(net_profit),
                "net_margin_pct": _r2(net_profit / (sales_revenue + other_income) * 100) if (sales_revenue + other_income) else 0.0,
                "top_products": top, "monthly": monthly, "receivables": unpaid,
                "receivables_total": _r2(sum(u["total"] for u in unpaid))}

    def report_text(self, report: dict, currency: str = "¥") -> str:
        c = currency

        def m(v):
            return f"{c}{_f(v):,.2f}"
        span = f"（{report.get('start') or '-'} ~ {report.get('end') or '-'}）" if (report.get("start") or report.get("end")) else "（全部）"
        lines = [f"经营报表{span}",
                 f"订单数：{report.get('orders_count')} 笔",
                 f"销售额：{m(report.get('sales_revenue'))}    商品成本：{m(report.get('cogs'))}    毛利：{m(report.get('gross_profit'))}（毛利率 {report.get('gross_margin_pct')}%）",
                 f"其他收入：{m(report.get('other_income'))}    费用支出：{m(report.get('expenses'))}",
                 f"净利润：{m(report.get('net_profit'))}（净利率 {report.get('net_margin_pct')}%）"]
        if report.get("expenses_by_category"):
            lines.append("费用构成：" + "；".join(f"{k} {m(v)}" for k, v in report["expenses_by_category"].items()))
        if report.get("top_products"):
            lines.append("热销商品：")
            for p in report["top_products"][:5]:
                lines.append(f"  · {p['name']}  销量 {p['qty']}  营收 {m(p['revenue'])}  毛利 {m(p['gross_profit'])}")
        if report.get("receivables"):
            lines.append(f"未收款（应收 {m(report.get('receivables_total'))}）：" +
                         "；".join(f"订单#{u['order_id']} {u['customer']} {m(u['total'])}（{u['date']}）" for u in report["receivables"][:5]))
        return "\n".join(lines)


def ledger_from_config(config: Optional[dict] = None) -> Ledger:
    """按配置打开经营台账（路径经磁盘守卫，空间不足自动换盘）。"""
    cfg = business_cfg(config)
    raw = cfg.get("ledger_path") or "data/business/ledger.sqlite3"
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        if isinstance(config, dict):
            try:
                from .config import resolve_config_path
                p = resolve_config_path(config, raw)
            except Exception:
                p = (Path.cwd() / p).resolve()
        else:
            p = (Path.cwd() / p).resolve()
    if isinstance(config, dict):
        try:
            from . import storage
            res = storage.resolve_file(config, p, purpose="business")
            if res.get("path"):
                p = Path(res["path"])
        except Exception:
            pass
    return Ledger(p)


# --------------------------------------------------------------------------- 统一分发（Agent 工具 / CLI 共用）
def calc(mode: str, args: dict) -> dict:
    """按 mode 分发测算函数：breakeven/unit/pricing/cashflow/projection/market。"""
    m = str(mode or "").strip().lower()
    a = args or {}
    if m in ("breakeven", "盈亏平衡"):
        return breakeven(a.get("fixed_costs", 0), a.get("price", 0), a.get("unit_cost", 0), a.get("other_variable_cost", 0))
    if m in ("unit", "unit_economics", "单品"):
        return unit_economics(a.get("price", 0), a.get("unit_cost", 0), a.get("units", 0), a.get("fixed_costs", 0),
                              a.get("other_variable_cost", 0), a.get("tax_pct", 0))
    if m in ("pricing", "定价"):
        return pricing(a.get("unit_cost", 0), a.get("target_margin_pct"), a.get("markup_pct"), a.get("fees_pct", 0),
                       a.get("tax_pct", 0), a.get("competitor_price"))
    if m in ("cashflow", "现金流"):
        return cashflow_forecast(a.get("start_balance", 0), a.get("inflows"), a.get("outflows"), int(a.get("months") or 12))
    if m in ("projection", "financial_projection", "预测"):
        return financial_projection(int(a.get("months") or 12), a.get("start_revenue", 0), a.get("monthly_growth_pct", 0),
                                    a.get("gross_margin_pct", 50), a.get("fixed_costs", 0), a.get("start_cash", 0),
                                    a.get("initial_investment", 0), a.get("tax_pct", 0))
    if m in ("market", "market_sizing", "市场"):
        return market_sizing(a.get("total_market", 0), a.get("sam_ratio_pct", 30), a.get("som_ratio_pct", 10))
    raise BusinessError(f"未知测算类型：{mode}（支持 breakeven/unit/pricing/cashflow/projection/market）")