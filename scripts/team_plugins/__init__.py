"""团队本地能力插件层（DSH 式：用本地工具补聊天模型的短板，省 token）。

设计原则
1. 能在本地算的，不发给模型：长文摘要、记忆检索、网页正文抽取、文档转换全是本地代码，零 token。
2. 写操作必须有门禁：改码走补丁 + 语法校验 + 失败回滚；键鼠默认只读。
3. 每个工具都留证据：返回里带路径/字数/行号，让上层能复核，不允许"看起来成功了"。

调度器用法：pickle 不参与，直接
    from team_plugins import run
    text = run("find", "预算 稽核", ctx)
ctx 约定：{"repo": 仓库 Path, "team": team 目录 Path, "member": 成员 id}
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from . import deliver, fetcher, longdoc, memindex, model_rd, patcher, screen, storefront

__all__ = ["run", "HELP", "sync_index"]

HELP = (
    "  [[find:查询词]] 本地记忆索引检索（记忆/转录/journal/docs，零成本、不联网）\n"
    "  [[digest:相对路径]] 长文本地摘要（支持 md/txt/py/log/docx/xlsx/pdf/html，不调模型）\n"
    "  [[mrd:命令 参数]] 大模型研发：corpus 语料体检 / tok 分词检查 / quant 量化对照 /\n"
    "                    ckpt 检查点 / train steps=10 小步真训练 / eval n=200 验证集 loss\n"
    "  [[shop:sku]] 虚拟货源目录 / [[shop:price SKU]] 成本+保本价+建议价 /\n"
    "               [[shop:listing SKU]] 商品文案（自带合规声明）/ [[shop:ledger sum]] 收入台账\n"
    "               [[shop:lead add 客户 渠道]] [[shop:lead move 客户 报价]] [[shop:pipeline]] 客户管道 /\n"
    "               [[shop:script 报价 who=云迟]] 话术 / [[shop:ticket add 客户 问题]] 售后工单\n"
    "               [[shop:channel]] 渠道矩阵（闲鱼/小红书/抖音小店/微信/B站工房卡点与费率）/\n"
    "               [[shop:channel pack xianyu prompt_pack]] 该平台可直接粘贴的上架包\n"
    "  [[fetch:url]] 取网页/文档正文（限 200KB，1 天缓存，拒内网）\n"
    "  [[screen:]] 截当前屏幕存 runtime/screens/（[[windows:]] 列窗口，[[ssize:]] 取分辨率）\n"
    "  ```patch:相对路径 围栏给 unified diff，按上下文改码，语法不过自动回滚\n"
    "  [[remember:一句话结论]] 写进你自己的长期记忆\n"
)


def _cache_dir(ctx: dict) -> Path:
    team = Path(ctx.get("team") or ".")
    d = team / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sync_index(ctx: dict, force: bool = False) -> dict:
    """增量索引：团队记忆、转录、journal、仓库 docs。"""
    team = Path(ctx.get("team") or ".")
    repo = Path(ctx.get("repo") or ".")
    db = _cache_dir(ctx) / "memindex.db"
    idx = memindex.MemoryIndex(db)
    before = idx.stats()
    sources = {
        "memory": [str(team / "memory" / "*.md")],
        "transcript": [str(team / "transcripts" / "*.md")],
        "journal": [str(team / "logs" / "journal.jsonl")],
        "doc": [str(repo / "docs" / "*.md"), str(repo / "README.md")],
    }
    n = 0
    for kind, pats in sources.items():
        for pat in pats:
            for f in Path().glob(pat) if False else _expand(pat):
                try:
                    n += idx.add_file(f, kind, force=force)
                except Exception:  # noqa: BLE001
                    continue
    if n:
        idx.db.commit()
    after = idx.stats()
    return {"added_chunks": n, "before": before, "after": after}


def _expand(pat: str):
    p = Path(pat)
    if p.is_absolute():
        return Path(p.anchor).glob(str(p)[len(p.anchor):])
    return Path(".").glob(pat)


def run(name: str, arg: str = "", ctx: dict | None = None) -> str:
    ctx = ctx or {}
    team = Path(ctx.get("team") or ".")
    repo = Path(ctx.get("repo") or ".")
    member = ctx.get("member") or "unknown"
    arg = (arg or "").strip()

    if name == "find":
        sync_index(ctx)
        return memindex.search_text(_cache_dir(ctx) / "memindex.db", arg, limit=6)
    if name == "digest":
        target = arg if Path(arg).is_absolute() else repo / arg
        return longdoc.digest(target)
    if name == "mrd":
        cmd, _, rest = arg.partition(" ")
        return model_rd.run(cmd, rest, repo)
    if name == "shop":
        cmd, _, rest = arg.partition(" ")
        return storefront.run(cmd, rest, repo, team)
    if name == "fetch":
        return fetcher.fetch(arg, _cache_dir(ctx) / "webcache")
    if name == "screen":
        return screen.screenshot(_cache_dir(ctx) / "screens")
    if name == "windows":
        return screen.list_windows()
    if name == "ssize":
        return screen.screen_size()
    if name == "remember":
        mem = team / "memory" / f"{member}.md"
        mem.parent.mkdir(parents=True, exist_ok=True)
        if not mem.exists():
            mem.write_text(f"# {member} 的长期记忆\n\n", encoding="utf-8")
        with mem.open("a", encoding="utf-8") as f:
            f.write(f"## {time.strftime('%Y-%m-%d %H:%M')} · 自主记录\n- {arg[:600]}\n\n")
        return f"已记入 {mem.name}：{arg[:80]}"
    if name == "docx":
        src, _, out = arg.partition("=>")
        md = (repo / src).read_text(encoding="utf-8") if src.strip() else arg
        return deliver.md_to_docx(md, repo / (out.strip() or "docs/out.docx"))
    if name == "xlsx":
        src, _, out = arg.partition("=>")
        md = (repo / src).read_text(encoding="utf-8")
        return deliver.md_tables_to_xlsx(md, repo / (out.strip() or "docs/out.xlsx"))
    return f"[未知插件] {name}"


def apply_patches(text: str, repo: str | Path, backup_dir: str | Path | None = None) -> dict:
    return patcher.apply_patch_text(text, repo, backup_dir)