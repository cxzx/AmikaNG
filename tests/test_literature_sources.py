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
                   "europepmc", "pubmed"):
        assert needed in ids, f"清单缺 {needed}"
    usable = set(ls.usable_sources())
    for free_source in ("semantic_scholar", "crossref", "arxiv", "europepmc", "pubmed"):
        assert free_source in usable, f"{free_source} 免密可跑，应标为可用"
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