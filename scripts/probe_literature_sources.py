"""文献数据源实测探针：只记录真实 HTTP 状态，不猜、不编。

用法：python scripts/probe_literature_sources.py
输出：eval/reports/literature_sources_probe.json（每个源：可达性、状态码、耗时、返回片段、鉴权要求）
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "eval" / "reports" / "literature_sources_probe.json"
PROXY = os.environ.get("AMIKA_PROXY") or "http://127.0.0.1:7897"

FOREIGN = ("api.semanticscholar.org", "api.openalex.org", "api.crossref.org",
           "api.springernature.com", "open.aminer.cn", "api.aminer.org",
           "export.arxiv.org", "github.com", "eutils.ncbi.nlm.nih.gov", "www.ebi.ac.uk")


def _openalex_key_qs() -> str:
    """有 OpenAlex key 就带上（本地凭据或环境变量），探针才不会测出"没 key 的 429"。"""
    key = (os.environ.get("AMIKA_OPENALEX_KEY") or "").strip()
    if not key:
        try:
            cred = Path.home() / ".amika" / "literature_creds.json"
            if cred.exists():
                key = str(((json.loads(cred.read_text(encoding="utf-8")).get("openalex") or {})
                           .get("api_key") or "")).strip()
        except Exception:  # noqa: BLE001
            key = ""
    return ("&api_key=" + urllib.parse.quote(key)) if key else ""

CASES = [
    ("semantic_scholar", "GET",
     "https://api.semanticscholar.org/graph/v1/paper/search?query=multimodal%20large%20language%20model&limit=2&fields=title,abstract,year,citationCount,externalIds,openAccessPdf",
     None, {}),
    ("openalex", "GET",
     ("https://api.openalex.org/works?search=multimodal&per-page=2&mailto=amikang@example.com"
      + _openalex_key_qs()), None, {}),
    ("crossref", "GET", "https://api.crossref.org/works?query=multimodal&rows=2", None, {}),
    ("europepmc", "GET",
     "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=multimodal&format=json&pageSize=2", None, {}),
    ("pubmed_esearch", "GET",
     "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=multimodal&retmode=json&retmax=2",
     None, {}),
    ("springer_nature_meta", "GET",
     "https://api.springernature.com/meta/v2/json?q=multimodal&p=2", None, {}),
    ("aminer_open", "GET", "https://open.aminer.cn/open/api", None, {}),
    ("sciengine_move_cn", "POST", "https://sciengine.las.ac.cn/move_recognition_cn",
     {"data": ["探讨多模态大模型在医学影像中的应用。"], "token": 0}, {}),
    ("wanfang_api_portal", "GET", "https://apps.wanfangdata.com.cn/api_in_topic", None, {}),
    ("sinomed_dataservice", "GET", "https://www.sinomed.ac.cn/dataService/index.jsp?type=sjfw", None, {}),
    ("slimescholar_go", "GET", "https://github.com/BFlameSwift/SlimeScholar-Go", None, {}),
    ("paper_mcp_doc", "GET", "https://mcpservers.org/zh-CN/servers/guangxiangdebizi/Paper-MCP", None, {}),
    ("scopus_api", "GET", "https://api.elsevier.com/content/search/scopus?query=multimodal&count=2", None, {}),
    ("elsevier_data_page", "GET", "https://www.elsevier.cn/products/scopus/data/", None, {}),
    ("cmpdc_home", "GET", "https://cmpdc.iphy.ac.cn/", None, {}),
    ("cmpdc_news_413", "GET", "https://cmpdc.iphy.ac.cn/news/detail/413", None, {}),
    ("pmc_oa_efetch", "GET",
     "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&id=13885103&retmode=xml", None, {}),
    ("tcia_v4", "GET",
     "https://services.cancerimagingarchive.net/services/v4/TCIA/query/getCollectionValues", None, {}),
]


def build(url: str):
    host = urllib.parse.urlparse(url).hostname or ""
    handlers = []
    if any(host.endswith(h) for h in FOREIGN):
        handlers.append(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))  # 国内源直连，不走代理
    return urllib.request.build_opener(*handlers)


def run(name: str, method: str, url: str, payload, headers: dict) -> dict:
    """单次探针；网络类异常重试一次再记失败（Clash 出口偶发 SSL EOF，不是源挂了）。"""
    first = _run_once(name, method, url, payload, headers)
    if not first["ok"] and first.get("status") is None:
        time.sleep(1.0)
        second = _run_once(name, method, url, payload, headers)
        second["retried"] = True
        return second
    return first


def _run_once(name: str, method: str, url: str, payload, headers: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    hdrs = {"User-Agent": "AmikaNG-literature-probe/1.0", "Accept": "application/json"}
    if body is not None:
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    t0 = time.time()
    try:
        with build(url).open(req, timeout=30) as r:
            raw = r.read(1200).decode("utf-8", "replace")
            return {"source": name, "ok": True, "status": r.status,
                    "ms": round((time.time() - t0) * 1000), "snippet": raw[:400]}
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read(400).decode("utf-8", "replace")
        except Exception:
            pass
        return {"source": name, "ok": False, "status": e.code,
                "ms": round((time.time() - t0) * 1000), "snippet": raw[:400]}
    except Exception as e:  # noqa: BLE001
        return {"source": name, "ok": False, "status": None,
                "ms": round((time.time() - t0) * 1000), "error": f"{type(e).__name__}: {e}"}


def main() -> int:
    rows = [run(*c) for c in CASES]
    report = {"probe_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "proxy_for_foreign": PROXY,
              "rows": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in rows:
        flag = "OK " if r["ok"] else "NG "
        print(f"{flag}{r['source']:<22} status={r['status']} {r['ms']}ms  "
              f"{(r.get('snippet') or r.get('error') or '')[:90]}")
    print(f"[probe] 报告 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())