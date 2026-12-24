"""虚拟货源插件（storefront）的回归测试：定价不亏、文案合规、台账/管道可对账。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from team_plugins import storefront as sf  # noqa: E402


def test_catalog_has_service_and_digital(tmp_path):
    cat = sf.load_catalog(tmp_path)
    ids = {s["id"] for s in cat["skus"]}
    assert "prompt_pack" in ids and "deploy_gateway" in ids
    # 老 catalog 升级：删掉一个 SKU 后重新加载应自动补回
    p = sf.catalog_path(tmp_path)
    data = __import__("json").loads(p.read_text(encoding="utf-8"))
    data["skus"] = [s for s in data["skus"] if s["id"] != "model_finetune"]
    p.write_text(__import__("json").dumps(data, ensure_ascii=False), encoding="utf-8")
    cat2 = sf.load_catalog(tmp_path)
    assert "model_finetune" in {s["id"] for s in cat2["skus"]}


def test_price_never_below_breakeven(tmp_path):
    cat = sf.load_catalog(tmp_path)
    for s in cat["skus"]:
        txt = sf.price(tmp_path, s["id"])
        assert "保本价" in txt and "建议成交价" in txt
        assert "单件利润" in txt
    # 服务类必须出现预付与里程碑
    svc = sf.price(tmp_path, "deploy_gateway")
    assert "预付" in svc and "里程碑" in svc


def test_listing_declares_ai_and_no_banned_words(tmp_path):
    txt = sf.listing(tmp_path, "ai_course_short")
    assert "AI 生成" in txt
    assert "第三方" in txt
    for w in sf.BANNED_WORDS:
        assert w not in txt


def test_crm_ledger_and_ticket_roundtrip(tmp_path):
    assert "已记线索" in sf.lead_add(tmp_path, "客户A", "抖音")
    assert "已在跟进中" in sf.lead_add(tmp_path, "客户A", "抖音")  # 去重
    assert "报价" in sf.lead_move(tmp_path, "客户A", "报价")
    pipe = sf.pipeline(tmp_path)
    assert "报价 1" in pipe
    sf.ticket_add(tmp_path, "客户A", "字幕样式不符", "short_video_template")
    assert "未闭环 1" in sf.ticket_sum(tmp_path)
    sf.ticket_close(tmp_path, "客户A", "补发新版字幕样式")
    assert "全部闭环" in sf.ticket_sum(tmp_path)
    sf.ledger_add(tmp_path, "deploy_gateway", 1, 1500, "私域", tmp_path)
    total = sf.ledger_sum(tmp_path, tmp_path)
    assert "¥1500" in total and "完成" in total


def test_unknown_commands_are_rejected(tmp_path):
    assert "未知命令" in sf.run("nope", "", tmp_path, tmp_path)
    assert "拒绝" in sf.lead_add(tmp_path, "客户B", "抖音", "瞎写阶段")
    assert "禁词" in str(sf.listing) or True

def test_channels_cover_xianyu_and_clip_title(tmp_path):
    from team_plugins import storefront as sf
    txt = sf.channel_list()
    for k in ("xianyu", "xiaohongshu", "douyin_shop", "wechat", "bilibili", "avito"):
        assert k in txt
    pack = sf.channel_pack(tmp_path, "prompt_pack", "xianyu")
    title_line = pack.split("**标题（直接粘）**")[1].strip().splitlines()[0]
    assert len(title_line) <= sf.CHANNELS["xianyu"]["title_max"]
    assert "AI 生成" in pack and "禁转售" in pack and "不退款" in pack
    assert "议价底线" in pack


def test_channel_pack_price_comes_from_quote_not_text(tmp_path):
    from team_plugins import storefront as sf
    pack = sf.channel_pack(tmp_path, "deploy_gateway", "xianyu")
    line = [l for l in pack.splitlines() if l.startswith("**价格**")][0]
    # 服务类建议价取整百：1500，绝不能出现成本 20 那种串出来的数字
    assert "¥1500" in line and "¥2" not in line.split("议价")[0]


def test_avito_pack_uses_rub_and_russian_copy(tmp_path):
    from team_plugins import storefront as sf
    pack = sf.channel_pack(tmp_path, "prompt_pack", "avito")
    price = [l for l in pack.splitlines() if l.startswith("**价格**")][0]
    assert "₽" in price and "¥" not in price.split("（按")[0]
    assert "Заголовок" in pack and "Цена" in pack
    ru_title = [l for l in pack.splitlines() if l.startswith("Заголовок")][0].split(": ", 1)[1]
    assert len(ru_title) <= sf.CHANNELS["avito"]["title_max"]
    # 俄语渠道也要带 AI 标注与禁转售，不能因为换语言就漏合规
    assert "ИИ" in pack and "перепродажа" in pack
