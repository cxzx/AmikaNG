"""超模独立推理服务：按开源模型方式部署（模型目录 + OpenAI 兼容接口），只服务自研权重。"""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from amika_ng import serve_super as S
from amika_ng.selfmodel.backend import SelfModelBackend

MODEL_DIR = Path(__file__).resolve().parents[1] / "data" / "supermodel"


def test_build_config_points_backend_at_model_dir(tmp_path):
    cfg, sc = S.build_config(str(tmp_path), model_id="amika-super-1", ctx_size=512, max_new_tokens=64)
    assert sc["store_dir"] == str(tmp_path.resolve())
    assert sc["model_id"] == "amika-super-1"
    assert sc["max_seq"] == 512 and sc["max_new_tokens"] == 64
    assert cfg["selfmodel"]["store_dir"] == sc["store_dir"]


def test_metrics_line_is_prometheus_text():
    text = S.metrics_line({"requests": 3, "errors": 1, "tokens": 12, "last_latency_ms": 7.5})
    assert "amika_super_requests_total 3" in text
    assert "# TYPE amika_super_last_latency_ms gauge" in text


needs_model = pytest.mark.skipif(not (MODEL_DIR / "model.npz").is_file(), reason="本地没有训练好的超模权重")


@pytest.fixture()
def live_server():
    if not (MODEL_DIR / "model.npz").is_file():
        pytest.skip("本地没有训练好的超模权重")
    sc = {"store_dir": str(MODEL_DIR), "model_id": "amika-super-1", "max_seq": 160, "max_new_tokens": 32}
    backend = SelfModelBackend(config=sc, store_dir=str(MODEL_DIR), full_config={"selfmodel": sc})
    st = backend.status()
    if not st.get("loaded"):
        pytest.skip(f"权重加载失败：{st.get('last_error')}")
    old = (S._Handler.backend, S._Handler.model_id, S._Handler.ctx_size, S._Handler.model_info)
    S._Handler.backend = backend
    S._Handler.model_id = "amika-super-1"
    S._Handler.ctx_size = int(st.get("max_seq") or 160)
    S._Handler.model_info = {"params": st.get("params"), "vocab_size": st.get("vocab_size"),
                             "started_at": 0, "created": 0}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), S._Handler)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        backend.close()
        (S._Handler.backend, S._Handler.model_id, S._Handler.ctx_size, S._Handler.model_info) = old


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


@needs_model
def test_health_and_models_report_only_self_weights(live_server):
    code, health = _get(live_server + "/health")
    assert code == 200 and health["status"] == "ok" and health["model"] == "amika-super-1"
    code, models = _get(live_server + "/v1/models")
    assert code == 200
    assert [m["id"] for m in models["data"]] == ["amika-super-1"]
    assert models["data"][0]["context_length"] == health["ctx_size"]


@needs_model
def test_chat_completion_returns_self_model_output(live_server):
    code, out = _post(live_server + "/v1/chat/completions", {
        "model": "amika-super-1",
        "messages": [{"role": "user", "content": "你好"}],
        "max_tokens": 16,
    })
    assert code == 200
    assert out["model"] == "amika-super-1"
    assert out["amika"]["self_model"] is True
    assert out["amika"]["served_by"].startswith("amika-super-serve")
    assert isinstance(out["choices"][0]["message"]["content"], str)


@needs_model
@pytest.mark.parametrize("other", ["glm-5.3-flash", "copilot", "deepseek-local-1", "qwen2.5-3b"])
def test_third_party_models_are_rejected(live_server, other):
    code, out = _post(live_server + "/v1/chat/completions", {
        "model": other, "messages": [{"role": "user", "content": "你好"}],
    })
    assert code == 404
    assert out["error"]["type"] == "model_not_found"