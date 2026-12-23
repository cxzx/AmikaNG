"""自研超模部署引擎 deploy.py / cli_deploy 回归测试。"""
from __future__ import annotations

import hashlib
import http.server
import io
import json
import socketserver
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from amika_ng import cli, deploy as D


def _fake_host(**over) -> dict:
    h = {
        "platform": "Windows", "machine": "AMD64", "python": "3.11.9",
        "python_executable": "python", "cpu_count": 8,
        "ram_total_mb": 8192, "ram_avail_mb": 4096,
        "disk_total_mb": 100000, "disk_free_mb": 50000,
        "gpu": None, "device": "cpu", "numpy_available": True,
    }
    h.update(over)
    return h


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.model_dir = self.root / "model"
        self.model_dir.mkdir()
        (self.model_dir / "model.npz").write_bytes(b"AMIKA-FAKE-WEIGHTS" * 64)
        (self.model_dir / "tokenizer.json").write_text('{"vocab": 32000}', encoding="utf-8")
        (self.model_dir / "notes.md").write_text("ignored", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_build_validate_and_digest(self):
        m = D.build_manifest(self.model_dir, version="0.41.15", quant="int8")
        self.assertEqual(m["schema"], D.SCHEMA)
        self.assertEqual(m["model"]["name"], "model.npz")
        self.assertEqual(m["model"]["format"], "npz")
        self.assertEqual(len(m["files"]), 2)  # notes.md 被忽略
        self.assertEqual(m["meta"]["tokenizer"], "tokenizer.json")
        self.assertEqual(m["meta"]["quant"], "int8")
        self.assertEqual(m["digest"], D.manifest_digest(m))
        self.assertEqual(D.validate_manifest(m, base_dir=self.model_dir), [])
        m["version"] = "9.9.9"
        self.assertTrue(any("digest" in e for e in D.validate_manifest(m)))

    def test_validate_manifest_detects_missing_and_corrupt(self):
        m = D.build_manifest(self.model_dir)
        (self.model_dir / "model.npz").write_bytes(b"tampered")
        errs = D.validate_manifest(m, base_dir=self.model_dir)
        self.assertTrue(any("model.npz" in e for e in errs), errs)
        (self.model_dir / "model.npz").unlink()
        errs2 = D.validate_manifest(m, base_dir=self.model_dir)
        self.assertTrue(any("缺少模型文件" in e for e in errs2), errs2)

    def test_choose_tier_and_plan(self):
        m = D.build_manifest(self.model_dir)
        self.assertEqual(D.choose_tier(_fake_host(ram_total_mb=256), m), "lite")
        self.assertEqual(D.choose_tier(_fake_host(ram_total_mb=2048), m), "standard")
        self.assertEqual(D.choose_tier(_fake_host(ram_total_mb=4096), m), "pro")
        self.assertEqual(D.choose_tier(_fake_host(ram_total_mb=16384), m), "ultra")
        gpu_host = _fake_host(ram_total_mb=4096, gpu={"name": "Tesla T4", "vram_mb": 15360})
        plan = D.plan_deployment(m, host=gpu_host, tier="standard", model_dir=self.model_dir, out_dir=self.root / "out")
        self.assertTrue(plan["ready"], plan["checks"])
        self.assertEqual(plan["device"], "cuda")
        self.assertEqual(plan["service"]["base_url"], "http://127.0.0.1:5800/v1")
        self.assertEqual(plan["service"]["api"], ["openai"])
        self.assertIn("serve", plan["serve"]["command"])
        self.assertTrue(plan["service"]["health"].endswith("/v1/models"))
        low = D.plan_deployment(m, host=_fake_host(ram_total_mb=64, disk_free_mb=8),
                                tier="ultra", model_dir=self.model_dir, out_dir=self.root / "out")
        self.assertFalse(low["ready"])
        self.assertTrue(any(c["id"] == "ram" and not c["ok"] for c in low["checks"]))

    def test_apply_verify_status_and_uninstall(self):
        m = D.build_manifest(self.model_dir)
        plan = D.plan_deployment(m, host=_fake_host(), model_dir=self.model_dir, out_dir=self.root / "dep")
        res = D.write_deployment(plan, self.root / "dep", manifest=m)
        for name in ("deployment.json", "manifest.json", "amika-serve.cmd", "amika-serve.sh",
                     "amika-ng.service", "docker-compose.yml"):
            self.assertTrue((Path(res["out_dir"]) / name).is_file(), name)
        self.assertEqual(D.verify_deployment(res["out_dir"])["errors"], [])
        cmd = D.serve_command(res["out_dir"])
        self.assertIn("serve", cmd)
        self.assertTrue(cmd[0])
        out = D.uninstall_deployment(res["out_dir"], purge_model=False)
        self.assertTrue(out["ok"], out["errors"])
        self.assertTrue((self.model_dir / "model.npz").is_file())
        # 重新生成后 purge 删除权重
        D.write_deployment(plan, self.root / "dep", manifest=m)
        out2 = D.uninstall_deployment(res["out_dir"], purge_model=True)
        self.assertTrue(out2["ok"])
        self.assertFalse((self.model_dir / "model.npz").exists())

    def test_doctor_deployment(self):
        m = D.build_manifest(self.model_dir)
        plan = D.plan_deployment(m, host=_fake_host(), model_dir=self.model_dir, out_dir=self.root / "dep")
        report = D.doctor_deployment(plan, manifest=m, model_dir=self.model_dir, port=0, host=_fake_host())
        # port=0 走 plan 里的默认端口，但 host 被替换；验证项齐全且结构正确
        ids = {c["id"] for c in report["checks"]}
        self.assertTrue({"python", "numpy", "gateway", "port", "manifest", "ram", "disk"} <= ids)
        self.assertIn("passed", report)
        self.assertIn("checks", report)
        bad = D.doctor_deployment(None, manifest={**m, "digest": "broken"}, model_dir=self.model_dir,
                                  port=5800, host=_fake_host())
        self.assertFalse(bad["ok"])

    def test_pull_artifact_with_sha_and_mismatch(self):
        served = self.root / "served"
        served.mkdir()
        payload = b"amika-model-bytes" * 4096
        (served / "blob.bin").write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()

        class _Quiet(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **kw):
                super().__init__(*a, directory=str(served), **kw)

            def log_message(self, *a):
                pass

        with socketserver.TCPServer(("127.0.0.1", 0), _Quiet) as httpd:
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                dest = self.root / "dl" / "blob.bin"
                res = D.pull_artifact(f"http://127.0.0.1:{port}/blob.bin", dest, expected_sha256=digest)
                self.assertTrue(res["verified"])
                self.assertEqual(dest.read_bytes(), payload)
                with self.assertRaises(ValueError):
                    D.pull_artifact(f"http://127.0.0.1:{port}/blob.bin", self.root / "dl" / "bad.bin",
                                    expected_sha256="0" * 64)
                self.assertFalse((self.root / "dl" / "bad.bin").exists())
                self.assertFalse(list((self.root / "dl").glob("*.part")))
            finally:
                httpd.shutdown()

    def test_cli_deploy_apply_dry_run_and_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["deploy", "manifest", str(self.model_dir), "--json"])
        self.assertEqual(rc, 0)
        manifest = json.loads(buf.getvalue())
        self.assertEqual(manifest["schema"], D.SCHEMA)
        mpath = self.root / "m.json"
        mpath.write_text(json.dumps(manifest), encoding="utf-8")
        dep = self.root / "depcli"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["deploy", "apply", "--manifest", str(mpath), "--out", str(dep),
                           "--model-dir", str(self.model_dir), "--host", "127.0.0.1", "--port", "5811", "--json"])
        self.assertIn(rc, (0, 3))
        res = json.loads(buf.getvalue())
        self.assertTrue(Path(res["deployment_file"]).is_file())
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["deploy", "serve", str(dep), "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        dry = json.loads(buf.getvalue())
        self.assertTrue(dry["dry_run"])
        self.assertIn("5811", " ".join(dry["command"]))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["deploy", "verify", str(dep)])
        self.assertEqual(rc, 0, buf.getvalue())

    def test_cli_parser_and_toolbox_classification(self):
        parser = cli.build_parser()
        args = parser.parse_args(["deploy", "doctor", "--json"])
        self.assertEqual(args.action, "doctor")
        self.assertTrue(args.json)
        from amika_ng.selfmodel import toolbox
        reg = toolbox.discover_modules()
        self.assertEqual(reg["amika_ng.deploy"]["category"], "system_platform")
        self.assertEqual(reg["amika_ng.cli_deploy"]["category"], "entry_cli")
        self.assertEqual(toolbox.verify_coverage()["coverage"], 1.0)


if __name__ == "__main__":
    unittest.main()