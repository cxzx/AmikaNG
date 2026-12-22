import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import io
import json
import os
import unittest
from unittest import mock

from amika_ng.backends.base import BackendError, BackendUnavailable
from amika_ng.backends.openai_compat import OpenAICompatBackend


class FakeResponse:
    def __init__(self, payload=None, lines=None, status=200):
        self.payload = payload
        self.lines = lines
        self.status = status

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")

    def __iter__(self):
        return iter(self.lines or [])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass


class TestOpenAICompat(unittest.TestCase):
    def test_non_stream(self):
        captured = {}

        def fake_open(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            body = json.loads(req.data.decode("utf-8"))
            captured["body"] = body
            return FakeResponse({
                "model": "deepseek-chat",
                "choices": [{"message": {"role": "assistant", "content": "你好，远端"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 4, "total_tokens": 13},
            })

        with mock.patch.dict(os.environ, {"TEST_KEY_X": "sk-test"}):
            backend = OpenAICompatBackend("deepseek", {
                "base_url": "https://api.deepseek.com/v1/",
                "api_key_env": "TEST_KEY_X",
                "model": "deepseek-chat",
            }, opener=fake_open)
            result = backend.chat([{"role": "user", "content": "hi"}], max_tokens=32)
        self.assertEqual(result.content, "你好，远端")
        self.assertEqual(result.usage["total_tokens"], 13)
        self.assertEqual(captured["url"], "https://api.deepseek.com/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer sk-test")
        self.assertEqual(captured["body"]["max_tokens"], 32)

    def test_missing_key_raises_unavailable(self):
        env_name = "AMIKA_NG_TEST_MISSING_KEY"
        os.environ.pop(env_name, None)
        backend = OpenAICompatBackend("x", {
            "base_url": "https://example.invalid/v1", "api_key_env": env_name, "model": "m",
        }, opener=lambda req, timeout=None: FakeResponse({}))
        with self.assertRaises(BackendUnavailable) as ctx:
            backend.chat([{"role": "user", "content": "hi"}])
        self.assertIn(env_name, str(ctx.exception))

    def test_stream(self):
        lines = [
            b'data: {"model":"deepseek-chat","choices":[{"delta":{"content":"\xe4\xbd\xa0"}}]}\n',
            b'data: {"model":"deepseek-chat","choices":[{"delta":{"content":"\xe5\xa5\xbd"},"finish_reason":"stop"}],"usage":{"prompt_tokens":1,"completion_tokens":2,"total_tokens":3}}\n',
            b"data: [DONE]\n",
        ]

        def fake_open(req, timeout=None):
            return FakeResponse(lines=lines)

        backend = OpenAICompatBackend("ds", {
            "base_url": "https://example.invalid/v1", "api_key": "k", "model": "deepseek-chat",
        }, opener=fake_open)
        chunks = list(backend.stream_chat([{"role": "user", "content": "hi"}]))
        text = "".join(c.delta for c in chunks if not c.done)
        self.assertEqual(text, "你好")
        self.assertTrue(chunks[-1].done)
        self.assertEqual(chunks[-1].usage["total_tokens"], 3)

    def test_http_error_becomes_backend_error(self):
        import urllib.error

        def fake_open(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b"server down"))

        backend = OpenAICompatBackend("ds", {
            "base_url": "https://example.invalid/v1", "api_key": "k", "model": "m",
        }, opener=fake_open)
        with self.assertRaises(BackendError):
            backend.chat([{"role": "user", "content": "hi"}])


if __name__ == "__main__":
    unittest.main()