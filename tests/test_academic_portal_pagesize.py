"""门户检索的 pageSize 白名单夹取（离线，不打网络）。"""
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import amika_ng.academic_portal as ap  # noqa: E402

GRID_OK = (
    '<div class="result-table-list"><table>'
    "<tr><td>1</td><td class=\"name\"><a href=\"https://x/a\">标题</a></td></tr>"
    "</table></div>"
)


class _FakeHttp:
    def __init__(self):
        self.forms = []

    def request(self, url, data=None, headers=None, **_kw):
        self.forms.append(urllib.parse.parse_qs((data or b"").decode()))
        return {"status": 200, "body": GRID_OK.encode("utf-8"), "url": url}


def _portal():
    p = ap.AcademicPortal()
    p.logged_in = True
    p.entered = True
    p.search_base = "http://example.invalid"
    p.http = _FakeHttp()
    return p


def test_pagesize_whitelisted():
    p = _portal()
    p._search_online("主题", 1, 5, "", "")
    assert p.http.forms[-1]["pageSize"] == ["20"], p.http.forms[-1]


def test_pagesize_kept_when_allowed():
    p = _portal()
    p._search_online("主题", 1, 50, "", "")
    assert p.http.forms[-1]["pageSize"] == ["50"]
    p._search_online("主题", 1, 10, "", "")
    assert p.http.forms[-1]["pageSize"] == ["10"]


def test_pagesize_upper_bound_not_passed_through():
    p = _portal()
    p._search_online("主题", 1, 200, "", "")
    assert p.http.forms[-1]["pageSize"] == ["20"]