"""Amika 主动做生意引擎（0.21.0）：主动经营扫描 + 机会发现 + 草稿生成 + 自动运营日志。

不是等用户问才回答，而是主动读取经营台账（SQLite），像店长/运营助理一样每天巡检：
  * 库存机会：缺货/低库存商品 → 按近 30 天销量估算补货量，给出补货清单
  * 回款机会：未收款订单 → 生成催款话术草稿
  * 定价机会：毛利过低/价格倒挂 → 用 business.pricing 给出调价建议
  * 营销机会：热销商品/滞销商品 → 生成朋友圈/小红书/抖音风格文案草稿
  * 客户机会：很久没下单的客户 → 生成回访/复购话术草稿
  * 现金流风险：费用高于收入/净利为负 → 给出降本与增收行动项
  * 冷启动：没有商品/订单时 → 给出选品验证、首批客户、首单路径

安全边界：默认只生成计划与草稿、写运营日志，不联网发帖、不自动花钱；只有显式 execute=True + confirm=True
且配置 business.proactive.auto_restock=true 时才会执行低库存补货（记库存并记一笔进货支出）。
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from . import business as biz

DEFAULT_PROACTIVE = {
    "enabled": True,
    "low_stock_threshold": 5.0,
    "stale_customer_days": 21,
    "restock_cover_days": 14,
    "auto_restock": False,
    "plan_dir": "data/business/proactive",
}


def proactive_cfg(config: Optional[dict] = None) -> dict:
    base = biz.business_cfg(config)
    out = dict(DEFAULT_PROACTIVE)
    out.update(base.get("proactive") or {})
    return out


def _root_dir(config: Optional[dict] = None) -> Path:
    raw = proactive_cfg(config).get("plan_dir") or "data/business/proactive"
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        try:
            if isinstance(config, dict):
                from .config import resolve_config_path
                p = resolve_config_path(config, str(raw))
            else:
                p = (Path.cwd() / p).resolve()
        except Exception:
            p = (Path.cwd() / p).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _velocity(ledger: biz.Ledger, days: int = 30) -> dict:
    """近 N 天各 SKU 销量与最近下单日期。"""
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    try:
        rows = ledger.conn.execute(
            "SELECT oi.sku, SUM(oi.qty) qty, MAX(o.order_date) last_date "
            "FROM order_items oi JOIN orders o ON o.id=oi.order_id "
            "WHERE o.order_date >= ? GROUP BY oi.sku", (cutoff,)).fetchall()
        return {str(r["sku"]): {"qty_30d": float(r["qty"] or 0), "last_date": r["last_date"] or ""} for r in rows}
    except Exception:
        return {}


def _customer_last_orders(ledger: biz.Ledger) -> dict:
    try:
        rows = ledger.conn.execute(
            "SELECT customer_name, MAX(order_date) last_date, COUNT(*) orders, SUM(total) total "
            "FROM orders GROUP BY customer_name").fetchall()
        return {str(r["customer_name"]): {"last_date": r["last_date"] or "", "orders": int(r["orders"] or 0),
                                          "total": float(r["total"] or 0)} for r in rows}
    except Exception:
        return {}


def scan(config: Optional[dict] = None, *, ledger: Optional[biz.Ledger] = None) -> dict:
    """主动扫描经营台账，返回机会/风险清单（不写任何账，不联网）。"""
    cfg = proactive_cfg(config)
    cur = biz.business_cfg(config).get("currency") or "¥"
    own = ledger is None
    led = ledger or biz.ledger_from_config(config)
    try:
        report = led.report()
        products = led.list_products()
        customers = led.list_customers()
        vel = _velocity(led)
        cust_last = _customer_last_orders(led)
        opportunities: list[dict] = []
        threshold = float(cfg.get("low_stock_threshold") or 5)
        cover_days = int(cfg.get("restock_cover_days") or 14)
        drafts: list[dict] = []

        def add(kind: str, priority: str, title: str, detail: str, action: str, **extra):
            item = {"kind": kind, "priority": priority, "title": title, "detail": detail,
                    "suggested_action": action, "status": "open"}
            item.update(extra)
            opportunities.append(item)

        # 1) 库存 / 补货
        restock_items = []
        for p in products:
            stock = float(p.get("stock") or 0)
            if stock <= threshold:
                sku = str(p.get("sku") or "")
                v = vel.get(sku, {})
                daily = float(v.get("qty_30d") or 0) / 30.0
                qty = max(5, int(math.ceil(max(daily * cover_days, threshold - stock))))
                pri = "critical" if stock <= 0 else "high"
                restock_items.append({"sku": sku, "name": p.get("name"), "stock": stock, "suggested_qty": qty,
                                      "price": float(p.get("price") or 0), "unit_cost": float(p.get("unit_cost") or 0)})
                add("inventory", pri, f"补货：{p.get('name')}（{sku}）库存仅 {stock:g}",
                    f"近 30 天销量 {v.get('qty_30d', 0):g}，建议补货 {qty} 件（覆盖约 {cover_days} 天）。",
                    f"确认后执行补货：{sku} × {qty}", sku=sku, suggested_qty=qty)
        if restock_items:
            lines = ["补货清单（按优先级）："]
            for it in sorted(restock_items, key=lambda x: x["stock"]):
                lines.append(f"- {it['name']}（{it['sku']}）现有 {it['stock']:g}，建议补 {it['suggested_qty']} 件，"
                             f"参考进货成本 {cur}{it['unit_cost'] * it['suggested_qty']:,.2f}")
            drafts.append({"kind": "restock", "title": "补货清单", "content": "\n".join(lines)})

        # 2) 应收 / 催款
        receivables = report.get("receivables") or []
        if receivables:
            for r in receivables[:5]:
                add("receivable", "high", f"催收：订单#{r['order_id']} {r['customer']} 未收款 {cur}{r['total']:,.2f}",
                    f"下单日期 {r['date']}，金额 {cur}{r['total']:,.2f}。", "发送催款提醒并确认到账后标记已收款",
                    order_id=r["order_id"], customer=r["customer"], amount=r["total"])
            lines = ["催款话术草稿（可直接复制修改后发送）："]
            for r in receivables[:5]:
                lines.append(f"\n【致 {r['customer']}】您好，订单#{r['order_id']}（{r['date']}）金额 {cur}{r['total']:,.2f} "
                             f"还未收到款项，方便今天安排一下吗？收到后我马上为您确认，谢谢！")
            drafts.append({"kind": "receivable_reminder", "title": "催款话术", "content": "\n".join(lines)})

        # 3) 定价 / 毛利
        for p in products:
            price = float(p.get("price") or 0); cost = float(p.get("unit_cost") or 0)
            if price <= 0 and cost > 0:
                sug = biz.pricing(cost, target_margin_pct=40.0)
                add("pricing", "high", f"未定价：{p.get('name')}（{p.get('sku')}）",
                    f"单位成本 {cur}{cost:,.2f}，建议售价 {cur}{sug['suggested_price']:,.2f}（毛利率 {sug['gross_margin_pct']}%）。",
                    f"设置售价 {cur}{sug['suggested_price']:,.2f}", sku=p.get("sku"), suggested_price=sug["suggested_price"])
            elif price > 0 and cost > 0:
                margin = (price - cost) / price * 100.0
                if price <= cost or margin < 12.0:
                    sug = biz.pricing(cost, target_margin_pct=35.0)
                    add("pricing", "high" if price <= cost else "medium",
                        f"毛利过低：{p.get('name')}（{p.get('sku')}）毛利率 {margin:.1f}%",
                        f"售价 {cur}{price:,.2f}，成本 {cur}{cost:,.2f}；按 35% 目标毛利建议售价 {cur}{sug['suggested_price']:,.2f}。",
                        f"评估提价至 {cur}{sug['suggested_price']:,.2f} 或更换更低成本供应商",
                        sku=p.get("sku"), suggested_price=sug["suggested_price"], margin_pct=round(margin, 1))

        # 4) 营销 / 热销与滞销
        top = report.get("top_products") or []
        if top:
            hero = top[0]
            add("marketing", "medium", f"热销放大：{hero['name']} 已带来 {cur}{hero['revenue']:,.2f} 营收",
                f"销量 {hero['qty']:g}，毛利 {cur}{hero['gross_profit']:,.2f}。适合做复购/捆绑/晒单内容。",
                "围绕热销品生成 3 条营销文案并做老客复购触达", product=hero["name"])
            for p in products:
                sku = str(p.get("sku") or "")
                if sku and float(vel.get(sku, {}).get("qty_30d") or 0) == 0 and float(p.get("stock") or 0) > 0:
                    add("marketing", "medium", f"滞销提醒：{p.get('name')} 近 30 天无销量",
                        f"当前库存 {float(p.get('stock') or 0):g}，占用资金约 {cur}{float(p.get('stock') or 0) * float(p.get('unit_cost') or 0):,.2f}。",
                        "做限时折扣/组合销售/内容种草测试", sku=sku)
        if products:
            hero_name = top[0]["name"] if top else products[0].get("name")
            hero = next((p for p in products if p.get("name") == hero_name), products[0])
            price = float(hero.get("price") or 0)
            post = (f"【今日主推】{hero.get('name')}\n\n"
                    f"✅ 核心卖点：品质稳定、现货可发、售后有保障\n"
                    f"💰 到手价：{cur}{price:,.2f}\n"
                    f"🎯 适合人群：想要省心、性价比高的朋友\n"
                    f"🛒 下单方式：私信/评论「想要」，今天下单优先安排\n"
                    f"#好物推荐 #{hero.get('name')} #现货")
            drafts.append({"kind": "marketing_copy", "title": f"营销文案：{hero.get('name')}", "content": post})
            add("marketing", "low", f"内容机会：为 {hero.get('name')} 发布营销内容",
                "已生成社交媒体文案草稿，可人工审核后发布。", "复制草稿发布并记录咨询/转化")

        # 5) 客户回访
        stale_days = int(cfg.get("stale_customer_days") or 21)
        followups = []
        for c in customers:
            name = str(c.get("name") or "")
            info = cust_last.get(name)
            if info and info.get("last_date"):
                try:
                    last = datetime.strptime(info["last_date"][:10], "%Y-%m-%d").date()
                    gap = (date.today() - last).days
                except Exception:
                    gap = 0
                if gap >= stale_days:
                    followups.append((name, gap, info.get("total", 0.0)))
        if followups:
            lines = ["老客户回访话术："]
            for name, gap, total in followups[:5]:
                lines.append(f"\n【{name}】您好，好久没联系啦（上次下单已是 {gap} 天前），最近有需要可以找我，老客户有专属优惠～")
                add("customer", "medium", f"客户回访：{name} 已 {gap} 天未下单",
                    f"历史累计消费 {cur}{total:,.2f}。", "发送回访话术并记录反馈", customer=name)
            drafts.append({"kind": "customer_followup", "title": "客户回访话术", "content": "\n".join(lines)})

        # 6) 现金流 / 盈亏
        if report.get("orders_count", 0) > 0:
            if float(report.get("net_profit") or 0) < 0:
                add("cashflow", "high", f"现金流预警：净利润为负 {cur}{float(report.get('net_profit') or 0):,.2f}",
                    f"销售额 {cur}{float(report.get('sales_revenue') or 0):,.2f}，费用 {cur}{float(report.get('expenses') or 0):,.2f}。",
                    "压缩最大费用项、提高高毛利商品占比、加快回款")
            if float(report.get("gross_margin_pct") or 0) < 20 and float(report.get("sales_revenue") or 0) > 0:
                add("cashflow", "medium", f"毛利率偏低：{report.get('gross_margin_pct')}%",
                    "低于 20% 的健康线，建议复核成本与定价。", "重新核算单位成本并调整定价")
        elif not products:
            add("startup", "high", "生意冷启动：还没有商品和订单",
                "先确定 1 个最小可行商品，登记成本/售价/库存，再用首批客户验证需求。",
                "用 /记账 商品 <sku> <名称> <售价> <成本> <库存> 登记第一个商品")
        elif report.get("orders_count", 0) == 0:
            add("startup", "high", "已有商品但还没有订单",
                "做第一单：列出 10 个潜在客户，用已生成文案触达，并记录每一条反馈。",
                "生成营销文案并触达首批客户")

        # 排序：critical > high > medium > low
        rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
        opportunities.sort(key=lambda x: rank.get(x.get("priority"), 9))
        summary = (f"主动经营扫描：机会/风险 {len(opportunities)} 项，草稿 {len(drafts)} 份"
                   f"（销售 {report.get('orders_count', 0)} 单，净利 {cur}{report.get('net_profit', 0):,.2f}）")
        return {"ok": True, "summary": summary, "currency": cur, "opportunities": opportunities,
                "drafts": drafts, "report": report, "stats": {"products": len(products), "customers": len(customers),
                                                              "orders": report.get("orders_count", 0)},
                "generated_at": datetime.now().isoformat(timespec="seconds")}
    finally:
        if own:
            led.close()


def _plan_markdown(plan: dict) -> str:
    cur = plan.get("currency") or "¥"
    lines = [f"# Amika 主动经营日报（{plan.get('generated_at', '')}）", "", f"> {plan.get('summary', '')}", ""]
    lines.append("## 今日行动清单")
    ops = plan.get("opportunities") or []
    if ops:
        for i, op in enumerate(ops, 1):
            tag = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "⚪"}.get(op.get("priority"), "•")
            lines.append(f"{i}. {tag} [{op.get('kind')}] **{op.get('title')}** — {op.get('detail')}")
            lines.append(f"   - 建议动作：{op.get('suggested_action')}")
    else:
        lines.append("暂无待处理事项；可以继续拓展新品、记录订单或回访客户。")
    lines.append("")
    for d in plan.get("drafts") or []:
        lines += [f"## {d.get('title')}", "", str(d.get("content") or ""), ""]
    lines.append("---")
    lines.append("由 Amika 主动经营引擎生成：默认只生成计划与草稿，不联网发布、不自动扣款；执行需显式确认。")
    return "\n".join(lines)


def build_daily_plan(config: Optional[dict] = None, *, write: bool = True) -> dict:
    """生成主动经营日报（含计划 + 草稿），并写入 proactive 目录与日志。"""
    scan_res = scan(config)
    plan = dict(scan_res)
    plan["markdown"] = _plan_markdown(plan)
    written = None
    if write:
        root = _root_dir(config)
        ts = time.strftime("%Y%m%d_%H%M%S")
        p = root / f"plan_{ts}.md"
        p.write_text(plan["markdown"], encoding="utf-8")
        written = str(p)
        plan["plan_path"] = written
        # 草稿单独存放，方便复制
        drafts_dir = root / "drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        saved = []
        for d in plan.get("drafts") or []:
            fp = drafts_dir / f"{ts}_{d.get('kind', 'draft')}.md"
            fp.write_text(f"# {d.get('title')}\n\n{d.get('content')}\n", encoding="utf-8")
            saved.append(str(fp))
        plan["draft_files"] = saved
        _append_journal(config, {"type": "plan", "at": plan.get("generated_at"), "plan_path": written,
                                 "opportunities": len(plan.get("opportunities") or []), "drafts": len(saved)})
    return plan


def _append_journal(config: Optional[dict], entry: dict) -> Path:
    root = _root_dir(config)
    jp = root / "journal.jsonl"
    with jp.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return jp


def autopilot(config: Optional[dict] = None, *, execute: bool = False, confirm: bool = False,
              write: bool = True) -> dict:
    """主动经营自动驾驶：扫描 → 生成日报/草稿 → 可选执行安全补货（需 auto_restock + confirm）。"""
    cfg = proactive_cfg(config)
    plan = build_daily_plan(config, write=write)
    actions: list[dict] = []
    # 默认安全动作：草稿与计划已落盘
    actions.append({"action": "drafts_generated", "ok": True, "files": len(plan.get("draft_files") or [])})
    executed_restock = []
    if execute:
        if not confirm:
            actions.append({"action": "restock", "ok": False, "error": "执行补货需要 confirm=true（防止误扣款）"})
        elif not cfg.get("auto_restock"):
            actions.append({"action": "restock", "ok": False,
                            "error": "配置 business.proactive.auto_restock=false，未执行自动补货"})
        else:
            led = biz.ledger_from_config(config)
            try:
                cur = biz.business_cfg(config).get("currency") or "¥"
                for op in plan.get("opportunities") or []:
                    if op.get("kind") == "inventory" and op.get("sku") and op.get("suggested_qty"):
                        res = led.restock(op["sku"], op["suggested_qty"])
                        cost = 0.0
                        prod = led.get_product(op["sku"])
                        if prod:
                            cost = float(prod.get("unit_cost") or 0) * float(op["suggested_qty"])
                        if cost > 0:
                            led.record_expense(cost, category="进货", note=f"主动补货 {op['sku']} × {op['suggested_qty']}")
                        executed_restock.append(res)
                actions.append({"action": "restock", "ok": True, "items": executed_restock})
            except Exception as exc:
                actions.append({"action": "restock", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            finally:
                led.close()
        if write:
            _append_journal(config, {"type": "autopilot", "at": datetime.now().isoformat(timespec="seconds"),
                                     "execute": True, "confirm": confirm, "actions": actions})
    plan["actions"] = actions
    plan["executed"] = executed_restock
    return plan


def format_plan(plan: dict) -> str:
    if not plan.get("ok", True):
        return f"主动经营失败：{plan.get('error')}"
    if plan.get("markdown"):
        text = plan["markdown"]
        if plan.get("plan_path"):
            text += f"\n\n[日报已保存] {plan['plan_path']}"
        return text
    lines = [plan.get("summary", "主动经营扫描")]
    for i, op in enumerate(plan.get("opportunities") or [], 1):
        lines.append(f"{i}. [{op.get('priority')}/{op.get('kind')}] {op.get('title')} — {op.get('suggested_action')}")
    for d in plan.get("drafts") or []:
        lines += ["", f"【{d.get('title')}】", str(d.get("content") or "")]
    return "\n".join(lines)