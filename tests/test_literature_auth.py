"""按账号通道的离线断言：签名可复算、缺凭据必报错、凭据不落明文进报告。"""
import base64
import hashlib
import hmac
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng import literature_auth as la  # noqa: E402


def test_wanfang_signature_is_reproducible():
    hdrs = la.wanfang_headers("key123", "secret456", "GET", "/api/v1/search?q=x")
    for must in ("X-Ca-Key", "X-Ca-Timestamp", "X-Ca-Nonce", "X-Ca-Signature", "X-Ca-Signature-Headers", "Date"):
        assert must in hdrs, must
    signed = sorted(k for k in hdrs if k.lower().startswith("x-ca-")
                    and k not in ("X-Ca-Signature", "X-Ca-Signature-Headers"))
    canonical = "".join(f"{k}:{hdrs[k]}\n" for k in signed)
    sts = "\n".join(["GET", hdrs["Accept"], "", hdrs["Content-Type"], hdrs["Date"],
                     canonical + "/api/v1/search?q=x"])
    expect = base64.b64encode(hmac.new(b"secret456", sts.encode(), hashlib.sha1).digest()).decode()
    assert hdrs["X-Ca-Signature"] == expect
    assert hdrs["X-Ca-Signature-Headers"] == ",".join(n.lower() for n in signed)


def test_wanfang_signature_requires_credentials():
    with pytest.raises(la.AuthMissing):
        la.wanfang_headers("", "", "GET", "/x")


def test_wanfang_get_without_creds_fails_loudly(tmp_path, monkeypatch):
    p = tmp_path / "creds.json"
    p.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("AMIKA_LIT_CREDS", str(p))
    with pytest.raises(la.AuthMissing):
        la.wanfang_get("/api/v1/search", {"q": "x"})


def test_aminer_without_token_fails_loudly(tmp_path, monkeypatch):
    p = tmp_path / "creds.json"
    p.write_text('{"aminer": {}}', encoding="utf-8")
    monkeypatch.setenv("AMIKA_LIT_CREDS", str(p))
    with pytest.raises(la.AuthMissing):
        la.aminer_search("multimodal")


def test_creds_roundtrip_and_masking(tmp_path):
    p = tmp_path / "creds.json"
    la.save_creds({"aminer": {"token": "abcdef123456"}}, p)
    assert la.load_creds(p)["aminer"]["token"] == "abcdef123456"
    assert la.masked("abcdef123456").startswith("abc") and "*" in la.masked("abcdef123456")
    assert la.masked("ab") == "**"


def test_auth_status_never_leaks_full_secret(tmp_path):
    p = tmp_path / "creds.json"
    la.save_creds({"wanfang": {"app_key": "AKID998877", "app_secret": "S3CR3T-XYZ"},
                   "aminer": {"token": "tok-1234567890"}}, p)
    status = la.auth_status(la.load_creds(p))
    blob = str(status)
    assert "S3CR3T-XYZ" not in blob and "tok-1234567890" not in blob
    assert all(s["configured"] for s in status if s["source"] in ("wanfang", "aminer"))


def test_sinomed_rejects_non_json_landing_page(monkeypatch):
    """被重定向到登录页（HTML）时必须报错，不能当成功。"""
    class _Resp:
        status = 200

        def read(self):
            return b"<html>login</html>"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(la.urllib.request, "urlopen", lambda *a, **k: _Resp())
    with pytest.raises(la.AuthRejected):
        la.sinomed_search("糖尿病")

def test_s2_key_reads_local_creds_then_env(tmp_path, monkeypatch):
    """S2 key：先看环境变量，再看本机凭据 semantic_scholar.api_key（key 由邮件下发，只能本地存）。"""
    from amika_ng import academic_portal as ap

    creds = tmp_path / "creds.json"
    creds.write_text('{"semantic_scholar": {"api_key": "s2-from-file"}}', encoding="utf-8")
    monkeypatch.setenv("AMIKA_LIT_CREDS", str(creds))
    monkeypatch.delenv("AMIKA_S2_API_KEY", raising=False)
    assert ap.s2_key() == "s2-from-file"

    monkeypatch.setenv("AMIKA_S2_API_KEY", "s2-from-env")
    assert ap.s2_key() == "s2-from-env"


def test_s2_key_absent_returns_empty(tmp_path, monkeypatch):
    from amika_ng import academic_portal as ap

    monkeypatch.setenv("AMIKA_LIT_CREDS", str(tmp_path / "none.json"))
    monkeypatch.delenv("AMIKA_S2_API_KEY", raising=False)
    assert ap.s2_key() == ""
