"""文献数据源清单 + 申请制接口客户端（SciAIEngine / Springer Nature）。

立场：
1. **能免密跑的先跑起来**：Semantic Scholar、Crossref、arXiv 见 `academic_portal.py`；
   OpenAlex 现在要 key（2026-12-27 实测无 key 直接 429），key 从 `AMIKA_OPENALEX_KEY` 读。
2. **要商务账号 / 机构登录的，不做自动化抓取**：万方 API、SinoMed 数据服务属于这一类，
   只登记接入条件，不写爬虫——它们的服务条款本身就不允许绕接口批量取。
3. **申请制但可自助免费拿 token 的，写成客户端**：SciAIEngine（中科院文献情报中心）、
   Springer Nature Metadata API。没有 token 时函数如实抛错，不静默降级、不伪造结果。
4. 第三方仓库（SlimeScholar-Go、PaperMCP）**只登记思路，不复制源码**：
   PaperMCP 的"国家/年份/开放获取过滤 + 倒排索引还原摘要"已经在 `openalex_search` 里自研实现。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

# 2026-12-27 实测状态（scripts/probe_literature_sources.py 生成，见 eval/reports/literature_sources_probe.json）
SOURCE_REGISTRY = (
    {"id": "semantic_scholar", "name": "Semantic Scholar Graph API", "auth": "免密可用但很快限流/强烈建议 key",
     "endpoint": "https://api.semanticscholar.org/graph/v1/paper/search",
     "probe": "首次 200（命中 325,218 条、含 abstract）；连续第二次调用即 429 限流", "usable": True,
     "env": "AMIKA_S2_API_KEY", "note": "免密共享池极紧，稳定性靠 key；限流时链式兜底自动落 Crossref"},
    {"id": "openalex", "name": "OpenAlex", "auth": "需要 key（免费申请）",
     "endpoint": "https://api.openalex.org/works",
     "probe": "2026-12-28 配 key 后实测 200：命中 21,307 条，年份/OA/引用排序过滤生效，摘要可还原",
     "usable": False,
     "env": "AMIKA_OPENALEX_KEY", "note": "key 可写环境变量或本机 ~/.amika/literature_creds.json 的 openalex.api_key；"
     "无 key 时上层自动落到 Europe PMC/Crossref"},
    {"id": "europepmc", "name": "Europe PMC REST", "auth": "免密",
     "endpoint": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
     "probe": "2026-12-28 实测 200、直连、无共享额度限制", "usable": True, "env": "",
     "note": "生物医学题录 + 摘要 + PMC 开放获取全文链接，医学语料的稳定入口"},
    {"id": "pubmed", "name": "PubMed E-utilities（esearch + efetch）", "auth": "免密",
     "endpoint": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/",
     "probe": "2026-12-28 实测 200、直连", "usable": True, "env": "",
     "note": "NCBI 官方检索；建议设 AMIKA_PUBMED_EMAIL/AMIKA_PUBMED_TOOL 表明身份，避免被限速"},
    {"id": "pmc_oa", "name": "PMC Open Access 全文（JATS XML，NCBI efetch）", "auth": "免密",
     "endpoint": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc",
     "probe": "2026-12-28 实测 200：PMC13885103 取到 60,000 字符 CC BY 正文", "usable": True, "env": "",
     "note": "只对 CC 许可文章取正文；非 OA 只留元数据，不绕订阅墙。单篇截断 6 万字符"},
    {"id": "tcia", "name": "TCIA REST API（癌症影像档案，影像病例元数据）", "auth": "公开",
     "endpoint": "https://services.cancerimagingarchive.net/services/v4/TCIA/query/",
     "probe": "2026-12-28 实测：直连与代理均 40 秒以上超时（本机网络到该域不通）", "usable": False, "env": "",
     "note": "影像 DICOM 元数据源，不是文献源；等网络可达再接，别假装能取"},
    {"id": "crossref", "name": "Crossref REST", "auth": "免密", "endpoint": "https://api.crossref.org/works",
     "probe": "200 OK", "usable": True, "env": "", "note": "DOI 元数据，稳定兜底"},
    {"id": "arxiv", "name": "arXiv Atom API", "auth": "免密", "endpoint": "http://export.arxiv.org/api/query",
     "probe": "既有实现（968 篇摘要已入库，全英文）", "usable": True, "env": "",
     "note": "英文，不进 860 中文词表语料"},
    {"id": "sciverse", "name": "Sciverse 科研证据数据层（MinerU 团队）",
     "auth": "Bearer token（控制台创建 sv-，有基础试用额度）",
     "endpoint": "https://api.sciverse.space/search",
     "probe": "2026-12-31 实测：无 token POST /search 返回 401 UNAUTHORIZED（端点可达）；待填 token 后实测",
     "usable": False, "env": "SCIVERSE_API_TOKEN",
     "note": "论文/图书/专利统一检索 + 按 doc_id 读全文切片 + 引用关系；仅作为外部证据工具，不生成答案、不替代自研模型本体"},
    {"id": "sciengine", "name": "SciAIEngine（科技文献知识 AI 引擎，中科院文献情报中心）",
     "auth": "免费注册拿 token", "endpoint": "https://sciengine.las.ac.cn/move_recognition_cn 等",
     "probe": "站点可达；无 token 请求返回 400/Token incorrect", "usable": False,
     "env": "AMIKA_SCIAIENGINE_TOKEN", "note": "摘要语步识别/科研实体识别/分类/关键词，返回 JSON；一次≤50 条"},
    {"id": "springer_nature", "name": "Springer Nature Metadata API", "auth": "免费 key（dev.springernature.com）",
     "endpoint": "https://api.springernature.com/meta/v2/json",
     "probe": "502（无 key 被网关挡下）", "usable": False, "env": "AMIKA_SPRINGER_KEY",
     "note": "有 key 后可拿元数据；全文仍需订阅"},
    {"id": "aminer", "name": "AMiner 开放平台", "auth": "需申请 API key",
     "endpoint": "https://open.aminer.cn/", "probe": "200 但返回落地页 HTML，非 API 响应", "usable": False,
     "env": "AMIKA_AMINER_KEY", "note": "学者画像/知识图谱场景；无 key 不可用"},
    {"id": "wanfang", "name": "万方数据开放 API（X-Ca-AppKey/X-Ca-Signature 签名）", "auth": "商务账号",
     "endpoint": "https://apps.wanfangdata.com.cn/api_in_topic",
     "probe": "200 但返回营销页 HTML", "usable": False, "env": "",
     "note": "需企业资质与签名密钥；**不做绕过式抓取**，按商务流程接入"},
    {"id": "sinomed", "name": "SinoMed 数据服务", "auth": "机构登录", "endpoint": "https://www.sinomed.ac.cn/dataService/",
     "probe": "200 但返回登录页", "usable": False, "env": "",
     "note": "中国生物医学文献库；机构授权后再谈，不自动化"},
    {"id": "slimescholar_go", "name": "SlimeScholar-Go（GitHub 学术共享平台后端）", "auth": "开源仓库",
     "endpoint": "https://github.com/BFlameSwift/SlimeScholar-Go", "probe": "200 仓库可访问", "usable": False,
     "env": "", "note": "只做思想研读登记，不引入其代码、不复制其数据"},
    {"id": "paper_mcp", "name": "PaperMCP（OpenAlex 封装 MCP server）", "auth": "需 Node ≥18 + OpenAlex 邮箱",
     "endpoint": "https://mcpservers.org/zh-CN/servers/guangxiangdebizi/Paper-MCP", "probe": "文档可读；其底层仍是 OpenAlex（现在要 key）",
     "usable": False, "env": "",
     "note": "思路已自研落地：国家/年份/OA 过滤 + abstract_inverted_index 还原摘要，见 openalex_search"},
    {"id": "scopus", "name": "Scopus / Elsevier Search API", "auth": "机构订阅 + Elsevier API key（dev.elsevier.com）",
     "endpoint": "https://api.elsevier.com/content/search/scopus", "probe": "401 AUTHENTICATION_ERROR（无 key）",
     "usable": False, "env": "AMIKA_ELSEVIER_KEY",
     "note": "有 CiteScore/引文网络/作者画像；无订阅不要碰全文，只谈元数据"},
    {"id": "cmpdc", "name": "中科院凝聚态物质科学数据中心（CMPDC）", "auth": "公开浏览 + 部分数据集申请",
     "endpoint": "https://cmpdc.iphy.ac.cn/",
     "probe": "站点 200；前端为 Vue SPA（/news/detail/413 为资讯页），无题录型 REST 文档",
     "usable": False, "env": "",
     "note": "不是题录 API，而是材料/物性数据集仓库：适合做科研数据（结构/物性/谱图）来源，需按站点数据集页取数，不抓 SPA 接口"},
)


def registry_json() -> str:
    return json.dumps({"sources": list(SOURCE_REGISTRY)}, ensure_ascii=False, indent=2)


def usable_sources() -> list[str]:
    return [s["id"] for s in SOURCE_REGISTRY if s["usable"]]


def _post(url: str, payload: dict, timeout: float = 60.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


SCIAIENGINE_BASE = "https://sciengine.las.ac.cn"
SCIAIENGINE_APIS = {
    "move_cn": "move_recognition_cn",              # 中文摘要语步识别
    "move_en": "move_recognition_en_v2",           # 英文摘要语步识别
    "ner_cn": "api_ner_sci_cn_v2",                 # 中文科研实体识别
    "ner_en": "api_ner_sci_en_v2",                 # 英文科研实体识别
    "ner_med_cn": "api_ner_med_cn",                # 医学文献命名实体
    "classify": "api_classification",              # 文献分类（中图法）
}


def sciengine_token() -> str:
    return (os.environ.get("AMIKA_SCIAIENGINE_TOKEN") or "").strip()


def sciengine_call(texts: list[str], api: str = "move_cn", *, token: str = "") -> dict:
    """调用 SciAIEngine。没 token 直接抛错，绝不返回编造结果。

    一次最多 50 条（站点建议），超过自动分批。
    """
    tok = (token or sciengine_token()).strip()
    if not tok:
        raise RuntimeError("缺 SciAIEngine token：去 https://sciengine.las.ac.cn/login 注册领取，"
                           "再写进环境变量 AMIKA_SCIAIENGINE_TOKEN")
    path = SCIAIENGINE_APIS.get(api, api)
    url = f"{SCIAIENGINE_BASE}/{path}"
    out: list = []
    items = [str(t) for t in (texts or []) if str(t).strip()]
    for i in range(0, len(items), 50):
        batch = items[i:i + 50]
        try:
            js = _post(url, {"data": batch, "token": int(tok) if tok.isdigit() else tok})
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"SciAIEngine {path} 返回 HTTP {exc.code}（参数或 token 校验未通过）") from None
        if isinstance(js, dict) and js.get("info"):
            raise RuntimeError(f"SciAIEngine {path} 报错：{js.get('info')}")
        out.extend(js.get("results") or js.get("data") or [])
    return {"api": path, "count": len(items), "results": out}


SPRINGER_API = "https://api.springernature.com/meta/v2/json"


def springer_meta(query: str, *, page: int = 1, size: int = 20, key: str = "") -> dict:
    """Springer Nature Metadata API（免费 key）。没 key 抛错。"""
    k = (key or os.environ.get("AMIKA_SPRINGER_KEY") or "").strip()
    if not k:
        raise RuntimeError("缺 Springer Nature key：去 dev.springernature.com 免费申请，写进 AMIKA_SPRINGER_KEY")
    params = {"q": query, "p": str(max(1, min(50, int(size)))), "s": str(max(1, int(page)) - 1), "api_key": k}
    url = SPRINGER_API + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        js = json.loads(r.read().decode("utf-8", "replace"))
    rows = []
    for rec in js.get("records") or []:
        rows.append({
            "title": rec.get("title") or "",
            "authors": [c.get("creator") or c.get("name") or "" for c in (rec.get("creators") or [])],
            "source": rec.get("publicationName") or "",
            "date": rec.get("publicationDate") or rec.get("onlineDate") or "",
            "link": (rec.get("url") or [{}])[0].get("value") if isinstance(rec.get("url"), list) else rec.get("url", ""),
            "abstract": rec.get("abstract") or "",
            "doi": rec.get("doi") or "",
        })
    return {"query": query, "total": int((js.get("result") or [{}])[0].get("total") or len(rows)) if js.get("result") else len(rows),
            "results": rows, "source": "springer_nature"}