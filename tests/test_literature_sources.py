"""文献源接入的离线断言：倒排索引还原、源清单口径、申请制接口在缺 token 时必须报错。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng import literature_sources as ls  # noqa: E402
from amika_ng.academic_portal import PUBLIC_SOURCES, openalex_abstract  # noqa: E402


def test_openalex_abstract_rebuilds_word_order():
    inv = {"多模态": [0], "大模型": [1], "在": [2], "医学": [3], "影像": [4], "中的": [5], "应用": [6]}
    assert openalex_abstract(inv) == "多模态 大模型 在 医学 影像 中的 应用"
    assert openalex_abstract({"a": [1], "b": [0]}) == "b a"


def test_openalex_abstract_handles_empty_and_bad():
    assert openalex_abstract(None) == ""
    assert openalex_abstract({}) == ""
    assert openalex_abstract({"x": []}) == ""
    assert openalex_abstract({"x": [0], "y": ["不是数字"]}) == "x"


def test_public_sources_registry_has_semantic_scholar_first():
    names = [n for n, _ in PUBLIC_SOURCES]
    assert names[0] == "semantic_scholar", names
    assert set(names) == {"semantic_scholar", "openalex", "europepmc", "pubmed", "crossref", "arxiv"}


def test_source_registry_covers_every_requested_source():
    ids = {s["id"] for s in ls.SOURCE_REGISTRY}
    for needed in ("semantic_scholar", "openalex", "crossref", "arxiv", "springer_nature", "sciengine",
                   "aminer", "wanfang", "sinomed", "slimescholar_go", "paper_mcp", "scopus", "cmpdc",
                   "europepmc", "pubmed", "pmc_oa", "tcia"):
        assert needed in ids, f"清单缺 {needed}"
    usable = set(ls.usable_sources())
    for free_source in ("semantic_scholar", "crossref", "arxiv", "europepmc", "pubmed", "pmc_oa"):
        assert free_source in usable, f"{free_source} 免密可跑，应标为可用"
    assert "tcia" not in usable, "TCIA 本机 2026-12-28 实测超时，不能标为可用"
    assert "openalex" not in usable, "OpenAlex 现在要 key，不能标成免密可用（2026-12-27 实测 429）"


def test_sciengine_without_token_fails_loudly(monkeypatch):
    monkeypatch.delenv("AMIKA_SCIAIENGINE_TOKEN", raising=False)
    with pytest.raises(RuntimeError) as exc:
        ls.sciengine_call(["探讨多模态大模型的医学影像应用。"])
    assert "token" in str(exc.value).lower()


def test_springer_without_key_fails_loudly(monkeypatch):
    monkeypatch.delenv("AMIKA_SPRINGER_KEY", raising=False)
    with pytest.raises(RuntimeError) as exc:
        ls.springer_meta("multimodal")
    assert "key" in str(exc.value).lower()


class _StubHttp:
    """按 URL 顺序返回预置响应，用来离线校验解析逻辑（不打网络）。"""

    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.calls = []

    def request(self, url, headers=None, **kw):
        self.calls.append(url)
        body = self.bodies.pop(0)
        return {"status": 200, "body": body.encode("utf-8"), "url": url}


def test_europepmc_search_parses_payload_offline():
    from amika_ng.academic_portal import europepmc_search

    payload = {"hitCount": 7, "resultList": {"result": [{
        "id": "12345", "pmid": "12345", "title": "A <i>multimodal</i> model.",
        "authorString": "Zhang S, Li W.", "journalTitle": "Nat Med", "pubYear": "2026",
        "citedByCount": 3, "doi": "10.1/x", "pmcid": "PMC999",
        "abstractText": "<h4>Background</h4> We test it."}]}}
    import json as _json
    out = europepmc_search("multimodal", size=5, http=_StubHttp([_json.dumps(payload)]))
    assert out["total"] == 7 and out["source"] == "europepmc"
    row = out["results"][0]
    assert row["title"] == "A multimodal model."
    assert row["authors"] == ["Zhang S", "Li W"]
    assert row["link"] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC999/"
    assert "We test it." in row["abstract"] and row["open_access"] is True


def test_pubmed_search_parses_xml_offline():
    from amika_ng.academic_portal import pubmed_search

    esearch = '{"esearchresult": {"count": "42", "idlist": ["111"]}}'
    efetch = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID>"
              "<Article><ArticleTitle>A study of <i>retina</i>.</ArticleTitle>"
              "<Abstract><AbstractText>Retina findings.</AbstractText></Abstract>"
              "<Journal><Title>Eye J</Title></Journal>"
              "<ArticleDate><Year>2025</Year></ArticleDate></Article>"
              "<AuthorList><Author><LastName>Wang</LastName></Author></AuthorList>"
              "</MedlineCitation><PubmedData><ArticleIdList>"
              '<ArticleId IdType="doi">10.9/y</ArticleId></ArticleIdList></PubmedData>'
              "</PubmedArticle></PubmedArticleSet>")
    out = pubmed_search("retina", size=5, http=_StubHttp([esearch, efetch]))
    assert out["total"] == 42 and out["source"] == "pubmed"
    row = out["results"][0]
    assert row["title"] == "A study of retina."
    assert row["authors"] == ["Wang"]
    assert row["source"] == "Eye J"
    assert row["link"] == "https://doi.org/10.9/y"
    assert row["abstract"] == "Retina findings."


def test_multi_source_search_skips_failing_sources(monkeypatch):
    from amika_ng import academic_portal as ap

    def boom(*a, **k):
        raise ap.PortalError("429")

    monkeypatch.setattr(ap, "PUBLIC_SOURCES", (("bad", boom), ("europepmc", lambda q, **k: {"source": "europepmc"})))
    assert ap.multi_source_search("x")["source"] == "europepmc"


_JATS = """<pmc-articleset><article><front><article-meta>
<article-title>Open Model for Radiology</article-title>
<abstract><p>We study it.</p></abstract>
<permissions><license><license-p>This is an open access article under CC BY 4.0.</license-p></license></permissions>
</article-meta></front><body><sec><title>Methods</title>
<p>We collected 100 cases.</p></sec></body></article></pmc-articleset>"""

_JATS_CLOSED = """<pmc-articleset><article><front><article-meta>
<article-title>Closed Access Paper</article-title>
<permissions><license><license-p>All rights reserved.</license-p></license></permissions>
</article-meta></front><body><p>Secret text.</p></body></article></pmc-articleset>"""


def test_pmc_fulltext_returns_oa_body_only():
    from amika_ng.academic_portal import pmc_fulltext

    out = pmc_fulltext("PMC123", http=_StubHttp([_JATS]))
    assert out["pmcid"] == "PMC123" and out["open_access"] is True
    assert "100 cases" in out["text"] and out["blocked"] == ""
    assert out["license"].lower().startswith("this is an open access")


def test_pmc_fulltext_refuses_non_oa_body():
    from amika_ng.academic_portal import pmc_fulltext

    out = pmc_fulltext("123", http=_StubHttp([_JATS_CLOSED]))
    assert out["open_access"] is False
    assert out["text"] == "" and "非 CC 许可" in out["blocked"]
    assert "Secret text" not in out["text"]


def test_pmc_fulltext_rejects_bad_id():
    from amika_ng.academic_portal import PortalError, pmc_fulltext

    with pytest.raises(PortalError):
        pmc_fulltext("not-an-id")


def test_openalex_key_reads_env_then_creds(monkeypatch, tmp_path):
    from amika_ng.academic_portal import openalex_key

    creds = tmp_path / "creds.json"
    creds.write_text('{"openalex": {"api_key": "from-file"}}', encoding="utf-8")
    monkeypatch.setenv("AMIKA_LIT_CREDS", str(creds))
    monkeypatch.delenv("AMIKA_OPENALEX_KEY", raising=False)
    assert openalex_key() == "from-file"
    monkeypatch.setenv("AMIKA_OPENALEX_KEY", "from-env")
    assert openalex_key() == "from-env"


def test_openalex_search_sends_key_and_filters(monkeypatch):
    from amika_ng import academic_portal as ap

    seen = {}

    class _Http:
        def request(self, url, headers=None, **kw):
            seen["url"] = url
            seen["headers"] = headers or {}
            body = {"meta": {"count": 1}, "results": [{
                "id": "https://openalex.org/W1", "title": "T", "publication_year": 2024,
                "doi": "https://doi.org/10.1/x", "cited_by_count": 5,
                "authorships": [{"author": {"display_name": "Zhang S"}}],
                "abstract_inverted_index": {"a": [0], "b": [1]},
                "primary_location": {"source": {"display_name": "Nat Med"}}, "type": "article"}]}
            import json as _j
            return {"status": 200, "body": _j.dumps(body).encode(), "url": url}

    monkeypatch.setenv("AMIKA_OPENALEX_KEY", "k-test")
    out = ap.openalex_search("x", size=3, year=2024, open_access=True, sort_by="cited_by_count",
                             http=_Http())
    import urllib.parse as _up

    url = _up.unquote(seen["url"])
    assert "api_key=k-test" in url and "is_oa:true" in url
    assert "publication_year:2024" in url and "sort=cited_by_count:desc" in url
    assert out["results"][0]["abstract"] == "a b"