"""0.28.0：自研超级压缩 AMSC1 + 低配模式测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from amika_ng import supercompress as sc
from amika_ng.superbody import SuperMultimodal
from amika_ng.backends.base import ChatResult


class _Brain:
    def chat(self, messages, **kw):
        return ChatResult(content="好的。", model="fake", raw={"source": "fake"})


class SuperCompressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = {
            "superbody": {"enabled": True, "memory_enabled": False, "body_enabled": False,
                          "low_spec": "off", "frame_dir": str(self.root / "frames"),
                          "audio_dir": str(self.root / "audio")},
            "vision": {"enabled": False},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_empty_random_and_text(self):
        rng = os.urandom(5000)
        text = ("岳阳楼记 自研超级压缩 AMSC1 LZSS 分块 SHA-256。\n" * 400).encode("utf-8")
        for raw in (b"", b"a", b"abcabcabc" * 500, rng, text, bytes(range(256)) * 50):
            blob = sc.compress_bytes(raw)
            self.assertEqual(sc.decompress_bytes(blob), raw)
            info = sc.inspect_bytes(blob)
            self.assertEqual(info["format"], "AMSC1")
            self.assertEqual(info["original_size"], len(raw))

    def test_text_compression_saves_space_and_headers(self):
        raw = ("Amika Super Compress " * 300 + "中文重复内容" * 500).encode("utf-8")
        blob = sc.compress_bytes(raw, chunk_size=4096)
        self.assertLess(len(blob), len(raw) * 0.6)
        self.assertTrue(blob.startswith(sc.MAGIC))
        info = sc.inspect_bytes(blob)
        self.assertGreater(info["chunks"], 1)
        self.assertTrue(any(v > 0 for v in info["chunk_codecs"].values()))
        self.assertEqual(sc.decompress_bytes(blob), raw)

    def test_corruption_and_truncation_rejected(self):
        blob = bytearray(sc.compress_bytes(b"hello world " * 3000))
        with self.assertRaises(sc.SuperCompressError):
            sc.decompress_bytes(bytes(blob[:50]))
        bad = bytearray(blob)
        bad[-5] ^= 0xFF
        with self.assertRaises(sc.SuperCompressError):
            sc.decompress_bytes(bytes(bad))
        with self.assertRaises(sc.SuperCompressError):
            sc.decompress_bytes(b"not-amsc")

    def test_file_compress_verify_remove_and_decompress(self):
        src = self.root / "sample.txt"
        raw = b"abcdefg " * 2000
        src.write_bytes(raw)
        rec = sc.compress_file(src, remove_original=True, verify=True)
        self.assertTrue(rec["ok"])
        self.assertFalse(src.exists())
        packed = Path(rec["dst"])
        self.assertTrue(packed.exists())
        self.assertTrue(packed.name.endswith(".amsc"))
        out = sc.decompress_file(packed, verify=True)
        self.assertTrue(out["ok"])
        self.assertEqual(Path(out["dst"]).read_bytes(), raw)

    def test_compact_directory_and_dry_run(self):
        d = self.root / "frames"
        d.mkdir()
        big = d / "a.bmp"
        big.write_bytes(b"BMPDATA" * 1000)
        small = d / "tiny.bmp"
        small.write_bytes(b"x")
        keep = d / "keep.txt"
        keep.write_bytes(b"keep" * 1000)
        dry = sc.compact_directory(d, min_bytes=1024, dry_run=True)
        self.assertEqual(dry["files"], 1)
        self.assertTrue(big.exists())
        self.assertTrue(dry["saved_bytes"] > 0)
        res = sc.compact_directory(d, min_bytes=1024, dry_run=False)
        self.assertEqual(res["files"], 1)
        self.assertFalse(big.exists())
        self.assertTrue((d / "a.bmp.amsc").exists())
        self.assertTrue(small.exists() and keep.exists())
        self.assertEqual(sc.inspect(d / "a.bmp.amsc")["format"], "AMSC1")

    def test_low_spec_profiles_and_storage_methods(self):
        fdir = self.root / "frames"
        adir = self.root / "audio"
        fdir.mkdir(); adir.mkdir()
        (fdir / "old.bmp").write_bytes(b"FRAME" * 2000)
        (adir / "old.wav").write_bytes(b"RIFF" * 2000)
        sb = SuperMultimodal(self.cfg, brain=_Brain())
        self.assertFalse(sb.low_spec_profile()["active"])
        self.assertTrue(sb.low_spec_profile()["settings"]["all_capabilities_available"])
        with mock.patch.dict(os.environ, {"AMIKA_LOW_SPEC": "1"}):
            sb2 = SuperMultimodal(self.cfg, brain=_Brain())
            prof = sb2.low_spec_profile()
            self.assertTrue(prof["active"])
            self.assertIn("env", prof["reason"])
            self.assertEqual(prof["settings"]["memory_top_k"], 2)
            self.assertTrue(sb2._should_compress_artifacts())
        dry = sb.compact_storage(dry_run=True, min_bytes=1024)
        self.assertTrue(dry["ok"]); self.assertEqual(dry["files"], 2); self.assertTrue(dry["saved_bytes"] > 0)
        done = sb.compact_storage(min_bytes=1024, remove_original=True)
        self.assertEqual(done["files"], 2)
        self.assertFalse((fdir / "old.bmp").exists())
        self.assertTrue((fdir / "old.bmp.amsc").exists())
        self.assertFalse((adir / "old.wav").exists())
        self.assertTrue((adir / "old.wav.amsc").exists())
        st = sb.storage_status()
        self.assertEqual(st["dirs"]["frames"]["amsc_files"], 1)
        self.assertFalse((fdir / "old.bmp").exists())

    def test_artifact_compress_on_generate(self):
        fdir = self.root / "frames"; fdir.mkdir()
        cfg = {"superbody": dict(self.cfg["superbody"], low_spec="on",
                                 frame_dir=str(fdir), artifact_min_bytes=1024),
               "vision": {"enabled": False}}
        sb = SuperMultimodal(cfg, brain=_Brain())
        frame = fdir / "camera_1.bmp"
        frame.write_bytes(b"BMP" * 2000)
        rec = sb._compress_artifact(frame)
        self.assertTrue(rec["compressed"])
        self.assertFalse(frame.exists())
        self.assertTrue(Path(rec["path"]).exists())
        self.assertGreater(rec["original_size"], 0)

    def test_status_includes_storage(self):
        sb = SuperMultimodal(self.cfg, brain=_Brain())
        st = sb.status()
        self.assertIn("storage", st)
        self.assertIn("low_spec", st["storage"])
        self.assertEqual(st["version"], SuperMultimodal.VERSION)

    def test_hub_exposes_storage_capabilities(self):
        sb = SuperMultimodal(self.cfg, brain=_Brain())
        hub = sb.hub
        names = {s["name"] for s in hub.specs()}
        for n in ("storage.lowspec", "storage.status", "storage.compact",
                  "storage.compress", "storage.decompress", "storage.inspect"):
            self.assertIn(n, names)
        self.assertTrue(hub.invoke("storage.lowspec")["ok"])
        f = self.root / "h.txt"
        f.write_bytes(b"hubcompress" * 2000)
        r = hub.invoke("storage.compress", {"src": str(f)})
        self.assertTrue(r["ok"], r)
        packed = r["result"]["dst"]
        r2 = hub.invoke("storage.inspect", {"src": packed})
        self.assertTrue(r2["ok"] and r2["result"]["format"] == "AMSC1")
        r3 = hub.invoke("storage.decompress", {"src": packed})
        self.assertTrue(r3["ok"] and r3["result"]["original_size"] == len(b"hubcompress" * 2000))


if __name__ == "__main__":
    unittest.main()