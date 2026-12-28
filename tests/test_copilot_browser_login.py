"""Copilot 浏览器授权码 + PKCE 登录（broker 客户端）单元测试。

覆盖：PKCE 生成、authorize URL 结构、暂存文件、回调解析、换令牌请求体（不许带 scope）、
state 校验、失败分支、令牌落盘后 client_id 为 broker。
"""
import base64
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from amika_ng.backends import copilot_direct as cd


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def make_jwt(claims: dict) -> str:
    header = b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    payload = b64url(json.dumps(claims).encode())
    return f"{header}.{payload}.sig"


class BrowserLoginTests(unittest.TestCase):
    def test_pkce_pair_is_s256(self):
        verifier, challenge = cd._pkce_pair()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertNotIn("=", verifier)
        self.assertEqual(challenge, cd._pkce_challenge(verifier))
        self.assertNotEqual(verifier, cd._pkce_pair()[0])

    def test_start_browser_login_writes_pending_and_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = cd.start_browser_login(tmp, None)
            self.assertTrue(res["ok"])
            self.assertEqual(res["redirect_uri"], cd.BROKER_REDIRECT_URI)
            url = urlparse(res["authorize_url"])
            q = parse_qs(url.query)
            self.assertTrue(url.path.endswith("/oauth2/v2.0/authorize"))
            self.assertEqual(q["client_id"], [cd.BROKER_CLIENT_ID])
            self.assertEqual(q["response_type"], ["code"])
            self.assertEqual(q["redirect_uri"], [cd.BROKER_REDIRECT_URI])
            self.assertEqual(q["code_challenge_method"], ["S256"])
            self.assertEqual(q["state"], [res["state"]])
            self.assertEqual(q["prompt"], ["select_account"])
            pending = json.loads((cd._browser_path(cd.Path(tmp))).read_text(encoding="utf-8"))
            self.assertEqual(q["code_challenge"], [cd._pkce_challenge(pending["verifier"])])
            self.assertGreater(pending["expires_at"], time.time())
            res2 = cd.start_browser_login(tmp, None, prompt="none")
            self.assertIn("prompt=none", res2["authorize_url"])

    def test_complete_success_posts_without_scope_and_saves_broker_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = cd.start_browser_login(tmp, None, prompt="none")
            state = res["state"]
            callback = f"https://copilot.com/spalanding?code=M.CODE123&state={state}"
            body = {
                "access_token": "at-broker",
                "refresh_token": "rt-broker",
                "expires_in": 28800,
                "scope": "https://substrate.office.com/sydney/v2/sydney.readwrite",
                "id_token": make_jwt({"oid": "oid-broker", "preferred_username": "me@outlook.com"}),
            }
            with mock.patch.object(cd, "_http_post_form", return_value=(200, body)) as http:
                out = cd.complete_browser_login(callback, tmp, None)
            self.assertTrue(out["ok"])
            self.assertEqual(out["account"], "me@outlook.com")
            http.assert_called_once()
            url, data = http.call_args[0]
            self.assertEqual(url, cd.BROKER_AUTHORITY + "/oauth2/v2.0/token")
            self.assertEqual(data["client_id"], cd.BROKER_CLIENT_ID)
            self.assertEqual(data["grant_type"], "authorization_code")
            self.assertEqual(data["code"], "M.CODE123")
            self.assertEqual(data["redirect_uri"], cd.BROKER_REDIRECT_URI)
            self.assertIn("code_verifier", data)
            self.assertNotIn("scope", data)  # 带 scope 会被 AADSTS70000 拒绝
            tok = cd.load_token(tmp)
            self.assertEqual(tok["access_token"], "at-broker")
            self.assertEqual(tok["client_id"], cd.BROKER_CLIENT_ID)
            self.assertEqual(tok["oid"], "oid-broker")
            self.assertFalse(cd._browser_path(cd.Path(tmp)).exists())

    def test_complete_accepts_bare_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = cd.start_browser_login(tmp, None)
            body = {"access_token": "at", "refresh_token": "rt", "expires_in": 3600,
                    "id_token": make_jwt({"oid": "oid-1", "preferred_username": "a@outlook.com"})}
            with mock.patch.object(cd, "_http_post_form", return_value=(200, body)) as http:
                out = cd.complete_browser_login("M.BARE", tmp, None)
            self.assertTrue(out["ok"])
            self.assertEqual(http.call_args[0][1]["code"], "M.BARE")
            self.assertEqual(res["state"] != "", True)

    def test_complete_rejects_state_mismatch_and_missing_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = cd.complete_browser_login("https://copilot.com/spalanding?code=x&state=y", tmp, None)
            self.assertFalse(out["ok"])
            self.assertIn("start_browser_login", out["error"])
            res = cd.start_browser_login(tmp, None)
            with mock.patch.object(cd, "_http_post_form") as http:
                out = cd.complete_browser_login("https://copilot.com/spalanding?code=x&state=WRONG", tmp, None)
                http.assert_not_called()
            self.assertFalse(out["ok"])
            self.assertIn("state", out["error"])
            self.assertTrue(res["state"])

    def test_complete_handles_token_error_and_no_oid(self):
        with tempfile.TemporaryDirectory() as tmp:
            cd.start_browser_login(tmp, None)
            with mock.patch.object(cd, "_http_post_form",
                                   return_value=(400, {"error": "invalid_grant", "error_description": "AADSTS70000"})):
                out = cd.complete_browser_login("M.X", tmp, None)
            self.assertFalse(out["ok"])
            self.assertIn("AADSTS70000", out["error"])
            cd.start_browser_login(tmp, None)
            with mock.patch.object(cd, "_http_post_form",
                                   return_value=(200, {"access_token": "opaque", "refresh_token": "rt"})):
                out = cd.complete_browser_login("M.X", tmp, None)
            self.assertFalse(out["ok"])
            self.assertIn("oid", out["error"])
            self.assertFalse(cd.load_token(tmp))


if __name__ == "__main__":
    unittest.main()