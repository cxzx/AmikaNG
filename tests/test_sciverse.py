# -*- coding: utf-8 -*-
"""Sciverse 接入离线测试：不联网，用假 transport 校验鉴权/过滤/归一化/工具注册。"""
from __future__ import annotations

import json
import os

import pytest

from amika_ng import sciverse as sv


def _transport(status, payload):
    calls = []

    def fn(method, url, headers, data, timeout):
        calls.append({"method": method, "url": url, "headers": headers,
                      "body": json.loads(data.decode("utf-8")) if data else None})
        raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return status, {}, raw
    return fn, calls


def test_token_env_then_file(monkeypatch, tmp_path):
    monkeypatch.delenv("SCIVERSE_API_TOKEN", raising=False)
    p = tmp_path / "sciverse.json"
    sv.save_token("sv-file-token", path=p)
    if os.name != "nt":  # Windows 不暴露 POSIX 权限位
        assert (p.stat().st_mode & 0o777) == 0o600
    assert sv.load_token(path=p) == "sv-file-token"
    monkeypatch.setenv("SCIVERSE_API_TOKEN", "sv-env-token")
    assert sv.load_token(path=p) == "sv-env-token"


def test_search_request_and_item_mapping():
    tr, calls = _transport(200, {
        "biz_code": 0, "code": "SUCCESS", "total_count": 1,
        "items": [{"unique_id": "paper:10.1/x", "doc_id": "DOC1", "doi": "10.1/X",
                   "title": "A Paper", "authors": ["Zhang S", "Li W"],
                   "publication_published_year": 2024, "publication_venue_name_unified": "Nature",
                   "has_fulltext": True, "snippet": "evidence text", "score": 0.9}],
    })
    out = sv.search("solid battery", limit=3, year_from=2023, token="sv-test", transport=tr)
    assert calls[0]["method"] == "POST" and calls[0]["url"].endswith("/search")
    assert calls[0]["headers"]["Authorization"] == "Bearer sv-test"
    body = calls[0]["body"]
    assert body["response_profile"] == "compact" and body["page_size"] == 3
    assert {"field": "publication_published_year", "operator": "gte", "value": 2023} in body["filters"]
    it = out["items"][0]
    assert it["title"] == "A Paper" and it["doi"] == "10.1/x"
    assert it["doc_id"] == "DOC1" and it["has_fulltext"] is True
    assert it["url"] == "https://doi.org/10.1/x" and it["source"] == "sciverse"


def test_content_and_relations():
    tr, calls = _transport(200, {"text": "hello", "bytes_returned": 5, "next_offset": 705, "more": True})
    c = sv.read_content("DOC1", offset=0, limit=5, token="sv-test", transport=tr)
    assert calls[0]["method"] == "GET" and "doc_id=DOC1" in calls[0]["url"]
    assert c["text"] == "hello" and c["more"] is True and "doc_id=DOC1" in c["citation"]

    tr2, calls2 = _transport(200, {"items": [{"id": "paper:10.1/y", "title": "Cited"}], "total_count": 1})
    r = sv.paper_relations("paper:10.1/x", relation="CITATIONS", limit=5, token="sv-test", transport=tr2)
    assert calls2[0]["url"].endswith("/meta-paper-relations")
    assert calls2[0]["body"]["relation"] == "CITATIONS" and calls2[0]["body"]["unique_id"] == "paper:10.1/x"
    assert r["items"][0]["title"] == "Cited"


def test_missing_token_fails_loudly_and_no_secret_leak(monkeypatch, tmp_path):
    monkeypatch.delenv("SCIVERSE_API_TOKEN", raising=False)
    monkeypatch.setenv("AMIKA_SCIVERSE_CONFIG", str(tmp_path / "absent.json"))
    with pytest.raises(sv.SciverseError) as exc:
        sv.search("x", token="")
    assert "token" in str(exc.value).lower()

    tr, _ = _transport(401, {"code": "UNAUTHORIZED", "message": "bad token"})
    with pytest.raises(sv.SciverseError) as exc2:
        sv.search("x", token="sv-secret-value", transport=tr)
    assert "401" in str(exc2.value) and "sv-secret-value" not in str(exc2.value)


def test_research_literature_prefers_sciverse_when_enabled(monkeypatch):
    from amika_ng.research import literature as lit

    calls = []

    def fake_sv(q, *, max_results=5, timeout=15.0, token=None):
        calls.append(("sciverse", q))
        return [{"title": "SV Paper", "authors": ["A"], "year": 2025, "url": "https://doi.org/10.1/a",
                 "doi": "10.1/a", "abstract": "abs", "source": "sciverse"}]

    def fake_arxiv(q, *, max_results=5, timeout=15.0):
        calls.append(("arxiv", q))
        return []

    monkeypatch.setattr(lit, "search_sciverse", fake_sv)
    monkeypatch.setattr(lit, "search_arxiv", fake_arxiv)
    res = lit.search_literature("topic", limit=3, backends=("sciverse", "arxiv"))
    assert res["results"][0]["source"] == "sciverse" and calls[0][0] == "sciverse"
    monkeypatch.setenv("SCIVERSE_API_TOKEN", "sv-test")
    assert lit._auto_backends()[0] == "sciverse"
    monkeypatch.delenv("SCIVERSE_API_TOKEN", raising=False)
    monkeypatch.setenv("AMIKA_SCIVERSE_CONFIG", "/nonexistent-sciverse.json")
    assert lit._auto_backends()[0] == "arxiv"


def test_catalog_meta_search_and_resource(tmp_path):
    tr, calls = _transport(200, {"fields": [{"name": "publication_published_year"}],
                                 "operators": ["FILTER_OP_EQ"]})
    cat = sv.catalog(token="sv-test", transport=tr)
    assert calls[0]["method"] == "GET" and calls[0]["url"].endswith("/meta-catalog")
    assert cat["ok"] is True and cat["fields"][0]["name"] == "publication_published_year"

    tr2, calls2 = _transport(200, {
        "total_count": 1, "facets": {"publication_published_year": [{"value": 2024, "count": 1}]},
        "results": [{"doc_id": "D2", "title": "Meta Paper", "publication_published_year": 2024,
                     "publication_venue_name_unified": "Science", "citation_count": 42,
                     "doi": "10.1/meta"}],
    })
    ms = sv.meta_search("battery", filters=[
        {"field": "publication_published_year", "operator": "FILTER_OP_GTE", "value": 2023}],
        sort=[{"field": "citation_count", "order": "SORT_ORDER_DESC"}],
        page_size=5, token="sv-test", transport=tr2)
    assert calls2[0]["url"].endswith("/meta-search")
    body = calls2[0]["body"]
    assert body["filters"][0]["operator"] == "FILTER_OP_GTE"
    assert body["sort"][0]["order"] == "SORT_ORDER_DESC"
    assert ms["items"][0]["title"] == "Meta Paper" and ms["items"][0]["citation_count"] == 42
    assert "facets" in ms

    def tr3_wrapped(method, url, headers, data, timeout):
        assert method == "GET" and "file_name=dt%3Ddoc%2Fp_1%2Ff3.png" in url
        return 200, {"Content-Type": "image/png"}, b"\x89PNG\r\n\x1a\nfake"
    r = sv.resource("dt=doc/p_1/f3.png", save_dir=str(tmp_path), token="sv-test",
                    transport=tr3_wrapped)
    assert r["content_type"] == "image/png" and r["bytes_returned"] > 0
    assert (tmp_path / "f3.png").read_bytes().startswith(b"\x89PNG")
    with pytest.raises(sv.SciverseError):
        sv.resource("../secret.png", token="sv-test", transport=tr3_wrapped)


def test_semantic_search_and_registry_extra_tools(monkeypatch):
    tr, calls = _transport(200, {"hits": [{"doc_id": "D3", "title": "Semantic Paper",
                                            "snippet": "quote", "chunk_id": "c1"}]})
    out = sv.agentic_search("solid electrolyte", top_k=2, token="sv-test", transport=tr)
    assert calls[0]["url"].endswith("/agentic-search") and calls[0]["body"]["top_k"] == 2
    assert out["items"][0]["snippet"] == "quote" and out["items"][0]["doc_id"] == "D3"

    from amika_ng.agent import build_registry
    monkeypatch.delenv("SCIVERSE_API_TOKEN", raising=False)
    monkeypatch.setenv("AMIKA_SCIVERSE_CONFIG", "/nonexistent-sciverse.json")
    reg = build_registry({"agent": {"workspace": "data/agent_workspace"},
                          "sciverse": {"api_token": "sv-config", "timeout_s": 10}})
    assert {"sciverse_catalog", "sciverse_meta_search", "sciverse_semantic_search",
            "sciverse_resource"} <= set(reg.names())

    tr_cat, _ = _transport(200, {"fields": []})
    monkeypatch.setattr(sv, "_default_transport", tr_cat)
    assert reg.get("sciverse_catalog").handler({})["ok"] is True


def test_agent_registry_exposes_sciverse_tools_and_uses_config_token(monkeypatch):
    from amika_ng.agent import build_registry

    monkeypatch.delenv("SCIVERSE_API_TOKEN", raising=False)
    monkeypatch.setenv("AMIKA_SCIVERSE_CONFIG", "/nonexistent-sciverse.json")
    reg = build_registry({"agent": {"workspace": "data/agent_workspace"}})
    assert {"sciverse_search", "sciverse_read", "sciverse_relations"} <= set(reg.names())
    with pytest.raises(sv.SciverseError):
        reg.get("sciverse_search").handler({"query": "solid battery"})

    tr, calls = _transport(200, {"biz_code": 0, "code": "SUCCESS", "total_count": 1,
                                 "items": [{"doc_id": "D1", "doi": "10.1/z", "title": "T", "snippet": "s"}]})
    monkeypatch.setattr(sv, "_default_transport", tr)
    reg2 = build_registry({"agent": {"workspace": "data/agent_workspace"},
                           "sciverse": {"api_token": "sv-config", "timeout_s": 10}})
    out = reg2.get("sciverse_search").handler({"query": "q", "limit": 2})
    assert out["ok"] is True and out["items"][0]["doc_id"] == "D1"
    assert calls[0]["headers"]["Authorization"] == "Bearer sv-config"
