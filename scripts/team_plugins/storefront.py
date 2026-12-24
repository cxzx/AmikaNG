"""虚拟货源（数字商品）插件：目录 → 定价 → 商品文案 → 收入台账，全部本地、零 token。

为什么要有这一层
1. 团队要自己养活研发：卖的不是实物，是我们真能产出的数字商品（提示词包、模板包、
   分镜脚本、自研立绘绑定、AI 生成成片）。所以货必须与"团队真能做出来的东西"一一对应。
2. 定价不能拍脑袋：每个 SKU 都带单位成本（算力/素材）与工时，先算保本价，再套目标毛利，
   平台抽成计入，避免"卖得越多亏得越多"。
3. 收入必须有账：每条成交写一行 JSONL，月末能对账，能算距目标还差多少。

合规红线（写死在代码里，不靠自觉）
- 不使用第三方角色/立绘/音色/源码；只用自研或已授权素材。
- 所有 AI 生成内容必须在文案里标注"AI 生成"，不冒充真人拍摄。
- 不刷单、不虚假宣传、不承诺效果；文案里禁止出现"保证/稳赚/包过"等词。

用法（CLI 与调度器同一套）
    python scripts/team_plugins/storefront.py sku
    python scripts/team_plugins/storefront.py price prompt_pack
    python scripts/team_plugins/storefront.py listing prompt_pack
    python scripts/team_plugins/storefront.py ledger add prompt_pack 2 58 抖音
    python scripts/team_plugins/storefront.py ledger sum
"""

from __future__ import annotations

import json
import time
from pathlib import Path

DEFAULT_CATALOG = {
    "goal_month_yuan": 1000,
    "labor_rate_yuan_per_hour": 60,
    "platform_fee_pct": 5.0,
    "skus": [
        {
            "id": "prompt_pack",
            "name": "分镜/口播提示词包（60 条）",
            "category": "知识型数字商品",
            "target_price_yuan": 29,
            "unit_cost_yuan": 2,
            "hours": 0.15,
            "deliverable": "60 条可复制提示词 + 3 个案例成片对照",
            "buyer": "做短视频的小商家、剪辑师、运营",
            "risk": "低",
        },
        {
            "id": "short_video_template",
            "name": "短视频模板包（10 套分镜+字幕样式）",
            "category": "模板",
            "target_price_yuan": 59,
            "unit_cost_yuan": 4,
            "hours": 0.4,
            "deliverable": "10 套分镜脚本 + 字幕/转场参数 + 素材规范",
            "buyer": "本地生活门店、口播博主",
            "risk": "低",
        },
        {
            "id": "ecom_detail",
            "name": "电商详情页模板（图文排版+文案）",
            "category": "模板",
            "target_price_yuan": 39,
            "unit_cost_yuan": 3,
            "hours": 0.3,
            "deliverable": "3 套详情页结构 + 卖点文案库 + 排版说明",
            "buyer": "白牌小家电、食品商家",
            "risk": "低",
        },
        {
            "id": "live2d_rig",
            "name": "2.5D 立绘+表情口型绑定（自研龙女风）",
            "category": "定制服务",
            "target_price_yuan": 299,
            "unit_cost_yuan": 30,
            "hours": 3.0,
            "deliverable": "1 套立绘分层 + 表情/口型参数 + 使用说明",
            "buyer": "虚拟主播、企业数字人试点",
            "risk": "中（须签授权，禁转售）",
        },
        {
            "id": "ai_course_short",
            "name": "AI 生成教学短视频成片（60 秒/条）",
            "category": "内容成品",
            "target_price_yuan": 199,
            "unit_cost_yuan": 45,   # 即梦/云 GPU 摊到单条
            "hours": 1.5,
            "deliverable": "1 条 1080p 成片 + 字幕 + 生成说明",
            "buyer": "知识付费号、培训机构",
            "risk": "中（须标注 AI 生成）",
        },
        {
            "id": "deploy_gateway",
            "name": "私有化 AI 网关部署（内网/本机，接 Ollama·vLLM·OpenAI 兼容）",
            "category": "技术服务",
            "type": "service",
            "target_price_yuan": 1500,
            "unit_cost_yuan": 20,
            "hours": 6.0,
            "prepay_pct": 50,
            "milestones": "1) 现场/远程环境勘察 2) 网关与模型接入跑通 3) 交付部署文档+一键启动脚本 4) 一周内答疑",
            "deliverable": "可运行网关 + 部署脚本 + 接入文档 + 一周内答疑",
            "buyer": "要把 AI 放进内网、不想数据出境的中小企业",
            "risk": "中（须签服务协议，不承诺模型效果）",
        },
        {
            "id": "digital_human_setup",
            "name": "数字人落地包（自研立绘 + TTS + 表情口型绑定）",
            "category": "技术服务",
            "type": "service",
            "target_price_yuan": 2600,
            "unit_cost_yuan": 60,
            "hours": 12.0,
            "prepay_pct": 50,
            "milestones": "1) 需求与形象确认 2) 立绘分层+绑定 3) TTS 音色与口型对齐 4) 交付工程与使用说明",
            "deliverable": "1 套可用数字人工程 + 立绘源文件 + 使用说明（禁转售）",
            "buyer": "虚拟主播、企业展厅、课程录播",
            "risk": "中（形象自研，不用第三方角色/音色）",
        },
        {
            "id": "model_finetune",
            "name": "小模型微调与评测交付（客户自有语料）",
            "category": "技术服务",
            "type": "service",
            "target_price_yuan": 3000,
            "unit_cost_yuan": 120,
            "hours": 14.0,
            "prepay_pct": 50,
            "milestones": "1) 语料体检与清洗 2) 训练与断点续训配置 3) 评测报告（loss/ppl/样例对比）4) 交付权重与复现脚本",
            "deliverable": "可复现训练脚本 + 权重 + 评测报告 + 一次线上调优",
            "buyer": "有行业语料、想要专属小模型的团队",
            "risk": "中（客户语料须有权使用，签数据处理约定）",
        },
        {
            "id": "video_ops",
            "name": "短视频代运营（每月 12 条，含脚本·生成·剪辑）",
            "category": "技术服务",
            "type": "service",
            "target_price_yuan": 1200,
            "unit_cost_yuan": 260,
            "hours": 10.0,
            "prepay_pct": 100,
            "milestones": "1) 账号定位与选题 2) 每月 12 条成片 3) 数据复盘一份",
            "deliverable": "12 条成片 + 字幕 + 选题表 + 月度复盘",
            "buyer": "本地生活门店、知识付费号",
            "risk": "中（不承诺播放/转化，AI 生成须标注）",
        },
    ],
}

BANNED_WORDS = ("保证", "稳赚", "包过", "百分百", "pian", "最有效", "永久有效")

# 俄语渠道（Avito）文案模板：中文 SKU 名不能直接上架，这里给一版可改的俄文底稿
RU_TEXTS = {
    "prompt_pack": {
        "title": "Промпты для Reels и Shorts: 60 готовых",
        "desc": "60 готовых промптов для видео + 3 примера готовых роликов. Подходит магазинам, "
                "монтажёрам и SMM. После оплаты пришлю ссылку на архив и пароль; пример даю до оплаты.",
    },
    "short_video_template": {
        "title": "Раскадровки для коротких видео: 10 штук",
        "desc": "10 готовых раскадровок + структура видео под товары и услуги. После оплаты — "
                "ссылка на архив; пример показываю до оплаты.",
    },
    "deploy_gateway": {
        "title": "Настрою локальный AI-шлюз, запуск под ключ",
        "desc": "Разверну локальный шлюз (OpenAI-совместимый) на вашей машине: конфиг, проверка, "
                "инструкция. Работаю удалённо, срок 1–2 дня, оплата по этапам.",
    },
    "_default": {
        "title": "AI-контент для бизнеса, пример до оплаты",
        "desc": "Опишите задачу — сделаю пробный фрагмент бесплатно, дальше по договорённости. "
                "Материалы создаются с помощью ИИ, помечено «AI-сгенерировано».",
    },
}

# 渠道矩阵：每个平台的标题长度、图片数、费率、发货方式、验证卡点都不一样，
# 上架前先按这张表裁剪文案；真正点"发布"必须账号已登录且实名通过（见 verification）。
CHANNELS = {
    "xianyu": {
        "name": "闲鱼",
        "title_max": 30,
        "image_count": 5,
        "fee_pct": 1.0,
        "category": "虚拟物品/技能服务（禁止售账号、代练、破解类）",
        "delivery": "拍下后自动发货：网盘链接 + 提取码，聊天里再发一次核对",
        "verification": "需支付宝实名 + 手机号；首次发布要人脸/短信，必须老板本人过一次",
        "notes": "同一商品别重复铺货；虚拟商品要在描述里写明「不退款/先看样例」，避免纠纷判罚",
    },
    "xiaohongshu": {
        "name": "小红书",
        "title_max": 20,
        "image_count": 6,
        "fee_pct": 5.0,
        "category": "知识/模板类内容，走「薯店」或私信成交",
        "delivery": "私信发网盘链接，或薯店下单自动发货",
        "verification": "手机号注册 + 实名；开店另需资质",
        "notes": "别在正文放联系方式（会限流）；用「评论区置顶」承接",
    },
    "douyin_shop": {
        "name": "抖音小店",
        "title_max": 30,
        "image_count": 5,
        "fee_pct": 5.0,
        "category": "虚拟商品需报白，未报白只能卖实物/服务",
        "delivery": "精选联盟或小店自动发货",
        "verification": "营业执照 + 对公账户（个人号做不了虚拟类目）",
        "notes": "虚拟类目门槛最高；个人起步先别押这里，用闲鱼跑通再迁",
    },
    "wechat": {
        "name": "微信私域",
        "title_max": 60,
        "image_count": 9,
        "fee_pct": 0.6,
        "category": "朋友圈/社群成交，走收款码或小程序",
        "delivery": "人工发网盘链接 + 交付清单",
        "verification": "企业微信或个人号；收款码需实名",
        "notes": "群发要克制，一天不超过 1 条；老客户复购主要靠这里",
    },
    "bilibili": {
        "name": "B 站工房",
        "title_max": 40,
        "image_count": 4,
        "fee_pct": 6.0,
        "category": "技能服务（剪辑/绘画/程序），虚拟商品需申请",
        "delivery": "工房订单内交付文件",
        "verification": "实名认证 + 工房入驻审核（1-3 天）",
        "notes": "适合接定制单（立绘绑定、微调），单价高、纠纷少",
    },
    "avito": {
        "name": "Avito（俄罗斯）",
        "title_max": 50,
        "image_count": 10,
        "fee_pct": 0.0,
        "currency": "RUB",
        "fx_cny_to_local": 12.27,
        "lang": "ru",
        "category": "Услуги → Компьютерная помощь / Дизайн / Обучение（虚拟货源只能挂服务形式）",
        "delivery": "在 Avito 订单内或私信发网盘/Telegram 交付链接，交付后回一条确认",
        "verification": "需俄罗斯手机号（+7）注册并过短信；收款需绑俄罗斯银行卡/СБП，提现要实名",
        "notes": "俄语市场：文案必须俄文，别用机翻直接上；Avito 对「纯信息类商品」审核严，"
                 "统一写成服务（Сделаю …）；AI 生成须标注，禁止搬运他人作品与第三方素材",
    },
}


def catalog_path(repo: str | Path) -> Path:
    return Path(repo) / "docs" / "commerce" / "catalog.json"


def load_catalog(repo: str | Path) -> dict:
    p = catalog_path(repo)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(DEFAULT_CATALOG, ensure_ascii=False, indent=2), encoding="utf-8")
        return json.loads(json.dumps(DEFAULT_CATALOG))
    data = json.loads(p.read_text(encoding="utf-8"))
    for k, v in DEFAULT_CATALOG.items():
        data.setdefault(k, v)
    # 目录升级：老 catalog.json 里没有的新 SKU 自动补进来，不覆盖人工改过的价格
    have = {s.get("id") for s in data.get("skus", [])}
    added = [s for s in DEFAULT_CATALOG["skus"] if s["id"] not in have]
    if added:
        data["skus"].extend(added)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def get_sku(repo: str | Path, sku_id: str) -> dict:
    cat = load_catalog(repo)
    for s in cat["skus"]:
        if s["id"] == sku_id or s["name"] == sku_id:
            return s
    raise KeyError(f"没有这个 SKU：{sku_id}（可用：{', '.join(x['id'] for x in cat['skus'])}）")


def _money(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _quote(repo: str | Path, sku_id: str, fee_pct: float | None = None) -> dict:
    """统一报价计算：成本、保本价、建议价、到手。渠道不同费率不同，所以抽出来复用。"""
    cat = load_catalog(repo)
    s = get_sku(repo, sku_id)
    rate = float(cat["labor_rate_yuan_per_hour"])
    fee = float(cat["platform_fee_pct"] if fee_pct is None else fee_pct) / 100.0
    labor = float(s["hours"]) * rate
    full_cost = float(s["unit_cost_yuan"]) + labor
    bep = full_cost / (1 - fee) if fee < 1 else full_cost
    suggested = max(bep, float(s["target_price_yuan"]))
    if s.get("type") == "service":
        suggested = float(int((suggested + 99) // 100) * 100)
    elif suggested > 1:
        suggested = float(int(suggested)) + 0.9
    return {"sku": s, "cat": cat, "fee": fee, "labor": labor, "cost": full_cost,
            "bep": bep, "suggested": suggested, "net": suggested * (1 - fee)}


def price(repo: str | Path, sku_id: str, margin_pct: float | None = None) -> str:
    """保本价 = 全成本 / (1 - 平台抽成)；建议价 = max(保本价, 目标价)，取 x.9 结尾。"""
    cat = load_catalog(repo)
    s = get_sku(repo, sku_id)
    rate = float(cat["labor_rate_yuan_per_hour"])
    fee = float(cat["platform_fee_pct"]) / 100.0
    margin = float(margin_pct if margin_pct is not None else 0) / 100.0
    labor = float(s["hours"]) * rate
    full_cost = float(s["unit_cost_yuan"]) + labor
    bep = full_cost / (1 - fee) if fee < 1 else full_cost
    floor = bep * (1 + margin)
    suggested = max(floor, float(s["target_price_yuan"]))
    if s.get("type") == "service":
        # 服务报价取整到百位，不做 .9 尾数（客户按里程碑付款，尾数没有意义）
        suggested = float(int((suggested + 99) // 100) * 100)
    elif suggested > 1:
        suggested = float(int(suggested)) + 0.9
    net = suggested * (1 - fee)
    profit = net - full_cost
    extra = ""
    if s.get("type") == "service":
        prepay = suggested * float(s.get("prepay_pct", 50)) / 100.0
        extra = (f"\n- 服务制：预付 {s.get('prepay_pct', 50)}% = **¥{_money(prepay)}**，里程碑交付后收尾款"
                 f"\n- 里程碑：{s.get('milestones', '')}")
    return (
        f"### 定价 {s['name']}（{s['id']}）\n"
        f"- 成本拆解：算力/素材 ¥{_money(float(s['unit_cost_yuan']))} + 工时 {s['hours']}h×¥{_money(rate)} = ¥{_money(labor)}，全成本 **¥{_money(full_cost)}**\n"
        f"- 平台抽成 {cat['platform_fee_pct']}% → 保本价 **¥{_money(bep)}**\n"
        f"- 目标价 ¥{_money(float(s['target_price_yuan']))}；建议成交价 **¥{_money(suggested)}**，到手 ¥{_money(net)}，单件利润 ¥{_money(profit)}（{profit / net * 100:.0f}%）\n"
        f"- 月目标 ¥{_money(float(cat['goal_month_yuan']))}：按此价需卖 {int(-(-float(cat['goal_month_yuan']) // max(profit, 1)))} 件"
        + extra
    )


def listing(repo: str | Path, sku_id: str) -> str:
    s = get_sku(repo, sku_id)
    title = s["name"]
    bad = [w for w in BANNED_WORDS if w in title]
    if bad:
        raise ValueError(f"标题含禁词 {bad}，先改商品名")
    return (
        f"### 商品文案 · {s['id']}\n\n"
        f"**标题**：{title}\n\n"
        f"**一句话卖点**：{s['deliverable']}，面向{s['buyer']}，拿到即用。\n\n"
        f"**你会拿到**\n"
        f"1. {s['deliverable']}\n"
        f"2. 使用说明（怎么改、怎么套自己行业）\n"
        f"3. 一份交付清单，按清单验收\n\n"
        f"**适合谁**：{s['buyer']}\n\n"
        f"**说明与边界**\n"
        + (
            f"- 服务制：预付 {s.get('prepay_pct', 50)}% 定金后排期；里程碑：{s.get('milestones', '')}。"
            f"每阶段验收确认后再进下一阶段，尾款在终验后结清。\n"
            if s.get("type") == "service"
            else "- 数字商品，交付后不支持无理由退款；交付前可先看样例。\n"
        )
        + f"- 内容含 AI 生成/辅助生成的成品，已按要求标注「AI 生成」，不冒充真人拍摄。\n"
        f"- 素材与角色均为自研或已获授权，不含第三方立绘、音色、源码；不得转售、不得二次分发。\n"
        f"- 不承诺播放量、转化率等效果数据。\n"
    )


def ledger_path(team: str | Path) -> Path:
    d = Path(team) / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d / "revenue.jsonl"


def ledger_add(team: str | Path, sku_id: str, units: int, revenue_yuan: float,
               channel: str = "", repo: str | Path | None = None) -> str:
    row = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sku": sku_id,
        "units": int(units),
        "revenue_yuan": round(float(revenue_yuan), 2),
        "unit_price": round(float(revenue_yuan) / max(int(units), 1), 2),
        "channel": channel or "未填",
    }
    p = ledger_path(team)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    msg = f"已记一笔：{sku_id} ×{units} = ¥{row['revenue_yuan']}（{row['channel']}）→ {p}"
    if repo:
        cat = load_catalog(repo)
        total = sum(r["revenue_yuan"] for r in _rows(team))
        msg += f"\n本月累计 ¥{_money(total)} / 目标 ¥{_money(float(cat['goal_month_yuan']))}"
    return msg


def _rows(team: str | Path) -> list[dict]:
    p = ledger_path(team)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def ledger_sum(team: str | Path, repo: str | Path | None = None) -> str:
    rows = _rows(team)
    if not rows:
        goal = float(load_catalog(repo)["goal_month_yuan"]) if repo else 0.0
        return f"台账为空（{ledger_path(team)}）。月目标 ¥{_money(goal)}，还没开张。"
    total = sum(r["revenue_yuan"] for r in rows)
    by_sku: dict[str, float] = {}
    for r in rows:
        by_sku[r["sku"]] = by_sku.get(r["sku"], 0.0) + r["revenue_yuan"]
    lines = [f"### 收入台账 · 共 {len(rows)} 笔，合计 **¥{_money(total)}**"]
    for k, v in sorted(by_sku.items(), key=lambda x: -x[1]):
        lines.append(f"- {k}: ¥{_money(v)}")
    if repo:
        goal = float(load_catalog(repo)["goal_month_yuan"])
        pct = total / goal * 100 if goal else 0
        lines.append(f"- 月目标 ¥{_money(goal)}，完成 {pct:.0f}%，还差 ¥{_money(max(goal - total, 0))}")
    return "\n".join(lines)


def sku_table(repo: str | Path) -> str:
    cat = load_catalog(repo)
    lines = [f"### 虚拟货源目录（{len(cat['skus'])} 个 SKU，月目标 ¥{_money(float(cat['goal_month_yuan']))}）",
             "| id | 商品 | 目标价 | 成本 | 工时 | 风险 |", "|---|---|---|---|---|---|"]
    for s in cat["skus"]:
        lines.append(f"| {s['id']} | {s['name']} | ¥{s['target_price_yuan']} | ¥{s['unit_cost_yuan']} | {s['hours']}h | {s['risk']} |")
    return "\n".join(lines)


STAGES = ("线索", "已触达", "试用", "报价", "成交", "流失")

SCRIPTS = {
    "开场": (
        "你好，我是青龙工作室的{who}。我们做短视频/电商素材的模板和提示词包，"
        "看你在{where}做{what}，先发你一份免费样例，觉得有用再谈，不打扰。"
    ),
    "试用": (
        "样例就是这一份（{sample}）。你直接套到自己行业试一条，"
        "哪里不合适告诉我，我按你的行业改一版给你看。"
    ),
    "报价": (
        "这套{sku}标准价 {price} 元，含{deliverable}，交付后 7 天内可按清单提修改。"
        "数字商品交付后不支持无理由退款，交付前你先验样例。"
    ),
    "催单": "上次发的样例你试了吗？如果卡在{blocker}，我可以先帮你把这一段改好。",
    "售后": (
        "收到，你的问题是{issue}。按清单第{n}项我来补：{fix}。"
        "今天内给你更新包；如果补完还不满足验收清单，按约定退款。"
    ),
    "复购": "上次那套{sku}用得怎么样？这周新出了一版{next_sku}，老客户 {discount} 折。",
}


def crm_path(team: str | Path) -> Path:
    d = Path(team) / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d / "crm.jsonl"


def ticket_path(team: str | Path) -> Path:
    d = Path(team) / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d / "aftersales.jsonl"


def _append(p: Path, row: dict) -> None:
    row = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), **row}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _load(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def lead_add(team: str | Path, name: str, channel: str, stage: str = "线索",
             note: str = "") -> str:
    if stage not in STAGES:
        return f"[拒绝] 阶段只能是 {'/'.join(STAGES)}"
    p = crm_path(team)
    if any(r.get("name") == name and r.get("stage") not in ("流失", "成交") for r in _load(p)):
        return f"[跳过] {name} 已在跟进中，别重复记"
    _append(p, {"kind": "lead", "name": name, "channel": channel, "stage": stage, "note": note})
    return f"已记线索：{name}（{channel}，{stage}）"


def lead_move(team: str | Path, name: str, stage: str, note: str = "") -> str:
    if stage not in STAGES:
        return f"[拒绝] 阶段只能是 {'/'.join(STAGES)}"
    p = crm_path(team)
    rows = _load(p)
    if not any(r.get("name") == name for r in rows):
        return f"[没有] 先 lead add {name}"
    _append(p, {"kind": "move", "name": name, "stage": stage, "note": note})
    return f"{name} → {stage}"


def pipeline(team: str | Path) -> str:
    rows = _load(crm_path(team))
    state: dict[str, dict] = {}
    for r in rows:
        n = r.get("name")
        if not n:
            continue
        cur = state.setdefault(n, {"stage": "线索", "channel": r.get("channel", "")})
        if r.get("kind") == "lead":
            cur["stage"] = r.get("stage", "线索")
            cur["channel"] = r.get("channel", cur["channel"])
        elif r.get("kind") == "move":
            cur["stage"] = r.get("stage", cur["stage"])
    if not state:
        return "客户管道为空：还没有线索。先把公开渠道能联系到的目标客户记进来（禁止群发骚扰）。"
    cnt: dict[str, int] = {s: 0 for s in STAGES}
    for v in state.values():
        cnt[v["stage"]] = cnt.get(v["stage"], 0) + 1
    lines = ["### 客户管道（%d 个客户）" % len(state)]
    lines.append(" · ".join(f"{k} {cnt.get(k, 0)}" for k in STAGES))
    for n, v in list(state.items())[:12]:
        lines.append(f"- {n}｜{v['channel'] or '未填渠道'}｜{v['stage']}")
    won = cnt.get("成交", 0)
    if won:
        lines.append(f"- 转化率 {won / len(state) * 100:.0f}%（成交/全部线索）")
    return "\n".join(lines)


def ticket_add(team: str | Path, customer: str, issue: str, sku: str = "") -> str:
    _append(ticket_path(team), {"kind": "ticket", "customer": customer, "issue": issue, "sku": sku, "status": "待处理"})
    return f"已开工单：{customer}｜{issue}（{sku or '未标 SKU'}）"


def ticket_close(team: str | Path, customer: str, fix: str) -> str:
    _append(ticket_path(team), {"kind": "close", "customer": customer, "fix": fix, "status": "已闭环"})
    return f"工单闭环：{customer}｜{fix}"


def ticket_sum(team: str | Path) -> str:
    rows = _load(ticket_path(team))
    opened = {}
    closed = set()
    for r in rows:
        c = r.get("customer")
        if r.get("kind") == "ticket":
            opened[c] = r.get("issue", "")
        elif r.get("kind") == "close":
            closed.add(c)
    pend = {c: v for c, v in opened.items() if c not in closed}
    if not rows:
        return "售后工单为空。"
    lines = [f"### 售后 · 累计 {len(opened)} 单，未闭环 {len(pend)} 单"]
    for c, issue in list(pend.items())[:10]:
        lines.append(f"- 待处理｜{c}｜{issue}")
    if not pend:
        lines.append("- 全部闭环")
    return "\n".join(lines)


def script(stage: str, ctx: dict | None = None) -> str:
    tpl = SCRIPTS.get(stage)
    if not tpl:
        return f"[未知话术] {stage}（可用：{'/'.join(SCRIPTS)}）"
    ctx = ctx or {}
    return tpl.format(
        who=ctx.get("who", "运营"), where=ctx.get("where", "抖音/小红书"), what=ctx.get("what", "账号"),
        sample=ctx.get("sample", "样例包"), sku=ctx.get("sku", "模板包"), price=ctx.get("price", "见定价"),
        deliverable=ctx.get("deliverable", "交付清单里的全部文件"), blocker=ctx.get("blocker", "素材"),
        issue=ctx.get("issue", "验收项不符"), n=ctx.get("n", "3"), fix=ctx.get("fix", "补发替换文件"),
        next_sku=ctx.get("next_sku", "进阶版"), discount=ctx.get("discount", "8"),
    )


def channel_list() -> str:
    lines = ["### 渠道矩阵（先跑闲鱼，再迁小红书/B站工房；抖音小店个人做不了虚拟类目；俄罗斯走 Avito）",
             "| 渠道 | 标题字数 | 图片 | 费率 | 币种 | 验证卡点 |", "|---|---|---|---|---|---|"]
    for k, c in CHANNELS.items():
        lines.append(f"| {c['name']}（{k}） | ≤{c['title_max']} | {c['image_count']} 张 | {c['fee_pct']}% | "
                     f"{c.get('currency', 'CNY')} | {c['verification']} |")
    extra = [f"- {c['name']}：{c['notes']}" for c in CHANNELS.values()]
    return "\n".join(lines + ["", "**平台注意**"] + extra)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def channel_pack(repo: str | Path, sku_id: str, ch_key: str) -> str:
    """把一个 SKU 变成某个平台能直接粘贴上架的材料包。"""
    if ch_key not in CHANNELS:
        return f"[没有渠道] {ch_key}（可用：{', '.join(CHANNELS)}）"
    ch = CHANNELS[ch_key]
    s = get_sku(repo, sku_id)
    q = _quote(repo, sku_id, float(ch["fee_pct"]))
    fee = q["fee"]
    floor = q["bep"]
    suggested = q["suggested"]
    cur = ch.get("currency", "CNY")
    fx = float(ch.get("fx_cny_to_local", 1.0))

    def _amt(v: float) -> str:
        return f"{_money(v * fx)} ₽" if cur == "RUB" else f"¥{_money(v)}"
    title_full = f"{s['name']}｜{s['deliverable'].split('，')[0]}"
    tags = " ".join(["#" + w for w in ("AI工具", "短视频", "模板", "效率", "小商家")])
    if ch.get("lang") == "ru":
        tags = " ".join(["#" + w for w in ("AI", "видео", "Reels", "Shorts", "SMM", "контент")])
    imgs = [
        "图1 主图：成品效果/样例截屏 + 大字卖点（不许夸大）",
        "图2 交付清单：到底给几个文件、什么格式",
        "图3 样例：真实样例片段（打码客户信息）",
        "图4 使用说明：三步上手",
        "图5 售后与边界：交付后怎么补、不承诺效果",
    ]
    more = ch["image_count"] - len(imgs)
    if more > 0:
        imgs += [f"图{len(imgs) + i + 1} 场景图：谁在什么场景用" for i in range(more)]
    lines = [
        f"### 上架包 · {ch['name']} · {s['name']}（{s['id']}）",
        f"- 平台规则：标题 ≤{ch['title_max']} 字、{ch['image_count']} 张图、费率 {ch['fee_pct']}%、类目 {ch['category']}",
        f"- 账号卡点：{ch['verification']}",
        "",
        "**标题（直接粘）**",
        _clip(title_full, int(ch["title_max"])),
        "",
        "**描述（直接粘）**",
        f"{s['deliverable']}。适合{s['buyer']}。",
        "拍下后自动发货：网盘链接 + 提取码；先看样例再决定，虚拟商品交付后不支持无理由退款。",
        "内容含 AI 生成/辅助生成，已标注「AI 生成」；素材为自研或已授权，不含第三方角色/音色/源码，禁转售。",
        "不承诺播放量、转化率等效果数据。",
        "",
        f"**标签**：{tags}",
        "",
        f"**图片清单（{ch['image_count']} 张）**",
        *[f"{i + 1}. {x}" for i, x in enumerate(imgs)],
        "",
        f"**价格**：挂 {_amt(suggested)}；议价底线 **{_amt(floor)}**（低于这个不如不卖），"
        f"到手按 {ch['fee_pct']}% 扣费后 {_amt(suggested * (1 - fee))}"
        + (f"（按 1¥={fx}₽ 折算，汇率变了重算）" if cur != "CNY" else ""),
        "",
        f"**发货动作**：{ch['delivery']}",
        "",
        "**客服三句话**",
        "1) 开场：在的，这份是" + s["deliverable"].split("，")[0] + "，先发你一段样例看看？",
        "2) 议价：这个价含交付清单全部文件和 7 天内按清单补一次，再低就只能给不含样例的简版。",
        "3) 售后：哪里不符合清单，我按项补；补不了按约定退款。",
    ]
    if ch.get("lang") == "ru":
        ru = RU_TEXTS.get(s["id"], RU_TEXTS["_default"])
        lines += [
            "",
            "**俄文文案（上架前必须人工过一遍，机翻不许直接发）**",
            f"Заголовок: {_clip(ru['title'], int(ch['title_max']))}",
            "Описание:",
            ru["desc"],
            f"Цена: {_amt(suggested)} (торг до {_amt(floor)})",
            "Оплата: Avito Доставка или перевод по СБП; пример файла отправлю до оплаты.",
            "Важно: материалы созданы с помощью ИИ (помечено «AI-сгенерировано»), "
            "перепродажа запрещена, результат по объёму и срокам не гарантируется.",
            "**俄语客服三句**",
            "1) Да, всё по списку; скину пример, посмотрите?",
            "2) Цена за весь пакет + одна доработка по списку в течение 7 дней.",
            "3) Если что-то не по списку — доделаю, иначе верну по договорённости.",
        ]
    lines += [
        "",
        "**上架前检查**",
        "- [ ] 标题没超字数、没禁词（保证/稳赚/包过/百分百/最有效/永久有效）",
        "- [ ] 图里没有第三方 logo、没有客户隐私",
        "- [ ] 描述写了「不退款/先看样例」「AI 生成」「禁转售」",
        "- [ ] 价格不低于议价底线",
        f"- [ ] 账号已过验证（{ch['verification']}）——这一步需要老板本人过一次，之后可代管",
    ]
    return "\n".join(lines)


def run(cmd: str, arg: str, repo: str | Path, team: str | Path) -> str:
    cmd = (cmd or "").strip()
    arg = (arg or "").strip()
    if cmd in ("sku", "catalog", ""):
        return sku_table(repo)
    if cmd == "price":
        m = None
        if " " in arg:
            arg, _, mm = arg.partition(" ")
            try:
                m = float(mm)
            except ValueError:
                m = None
        return price(repo, arg, m)
    if cmd == "listing":
        return listing(repo, arg)
    if cmd == "ledger":
        sub, _, rest = arg.partition(" ")
        if sub == "sum":
            return ledger_sum(team, repo)
        if sub == "add":
            parts = rest.split()
            if len(parts) < 3:
                return "用法：ledger add <sku> <件数> <金额> [渠道]"
            channel = parts[3] if len(parts) > 3 else ""
            return ledger_add(team, parts[0], int(parts[1]), float(parts[2]), channel, repo)
        return ledger_sum(team, repo)
    if cmd == "lead":
        sub, _, rest = arg.partition(" ")
        parts = rest.split()
        if sub == "add" and len(parts) >= 2:
            return lead_add(team, parts[0], parts[1], parts[2] if len(parts) > 2 else "线索",
                            " ".join(parts[3:]))
        if sub == "move" and len(parts) >= 2:
            return lead_move(team, parts[0], parts[1], " ".join(parts[2:]))
        return pipeline(team)
    if cmd == "pipeline":
        return pipeline(team)
    if cmd == "script":
        stage, _, rest = arg.partition(" ")
        ctx = {}
        for kv in rest.split():
            if "=" in kv:
                k, _, v = kv.partition("=")
                ctx[k] = v
        return script(stage, ctx)
    if cmd == "channel":
        sub, _, rest = arg.partition(" ")
        if sub in ("pack", "上架"):
            parts = rest.split()
            if len(parts) < 1:
                return "用法：channel pack <渠道> [sku]，例如 channel pack xianyu prompt_pack"
            if len(parts) == 1:
                return channel_pack(repo, "prompt_pack", parts[0])
            return channel_pack(repo, parts[1], parts[0])
        return channel_list()
    if cmd == "ticket":
        sub, _, rest = arg.partition(" ")
        if sub == "add":
            parts = rest.split(" ", 1)
            if len(parts) < 2:
                return "用法：ticket add <客户> <问题> [sku]"
            return ticket_add(team, parts[0], parts[1])
        if sub == "close":
            parts = rest.split(" ", 1)
            if len(parts) < 2:
                return "用法：ticket close <客户> <怎么补的>"
            return ticket_close(team, parts[0], parts[1])
        return ticket_sum(team)
    return f"[未知命令] {cmd}（可用：sku / price / listing / ledger / lead / pipeline / script / ticket）"


def _cli(argv: list[str]) -> int:
    repo = Path(__file__).resolve().parents[2]
    team = Path.cwd()
    cmd = argv[0] if argv else "sku"
    print(run(cmd, " ".join(argv[1:]), repo, team))
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_cli(sys.argv[1:]))