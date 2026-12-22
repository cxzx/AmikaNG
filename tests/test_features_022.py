"""0.22.0：自研超模型多模态（视觉条件融合）与扩展语料（15 语种 / 图文 / 领域）测试。"""
from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path

from amika_ng import supermode as sp
from amika_ng import vision_engine as ve
from amika_ng.selfmodel import backend as smb
from amika_ng.selfmodel import corpus_ext as ce
from amika_ng.selfmodel import multimodal as mm


class CorpusExtTests(unittest.TestCase):
    def test_stats_and_size(self):
        st = ce.corpus_stats()
        self.assertEqual(st["seed_pairs"], 133)
        self.assertEqual(st["multilingual_pairs"], 160)
        self.assertEqual(st["multimodal_pairs"], 98)
        self.assertEqual(st["domain_pairs"], 43)
        self.assertEqual(st["extended_total"], 301)
        self.assertEqual(len(st["languages"]), 15)
        for lang in ("zh", "en", "ru", "ja", "ko", "ar", "hi", "th", "fr", "de", "es", "pt", "uk", "tr", "vi"):
            self.assertIn(lang, st["languages"])
        self.assertEqual(set(st["multimodal_kinds"]), {"blank", "text", "drawing", "photo"})

    def test_pairs_unique_and_nonempty(self):
        pairs = ce.extended_pairs()
        self.assertEqual(len(pairs), 301)
        prompts = [p for p, _ in pairs]
        self.assertGreaterEqual(len(set(prompts)), 300)
        self.assertIn("你能看图吗", prompts)
        for q, a in pairs:
            self.assertTrue(q.strip())
            self.assertTrue(a.strip())

    def test_multilingual_pairs_cover_all_languages(self):
        pairs = ce.multilingual_pairs()
        self.assertEqual(len(pairs), 160)
        joined = "\n".join(a for _, a in pairs)
        for marker in ("Amika", "Амика", "アミカ", "아미카", "أميكا", "अमिका", "อามิก้า", "Amika"):
            self.assertIn(marker, joined)
        self.assertTrue(any("Xin chào" in q for q, _ in pairs))
        self.assertTrue(any("Привет" in q for q, _ in pairs))
        self.assertTrue(any("こんにちは" in q for q, _ in pairs))

    def test_multimodal_pairs_use_image_condition(self):
        pairs = ce.multimodal_pairs()
        self.assertEqual(len(pairs), 98)
        kinds = set()
        conditioned = 0
        for q, a in pairs:
            self.assertTrue(a.strip())
            if q.startswith(mm.IMAGE_PREFIX):
                self.assertIn("用户:", q)
                conditioned += 1
                kind = q[len(mm.IMAGE_PREFIX):].split("|", 1)[0]
                kinds.add(kind)
        self.assertEqual(conditioned, 96)
        self.assertEqual(kinds, {"blank", "text", "drawing", "photo"})

    def test_domain_pairs_cover_key_areas(self):
        pairs = ce.DOMAIN_PAIRS
        self.assertEqual(len(pairs), 43)
        text = "\n".join(q + "\n" + a for q, a in pairs)
        for kw in ("LaTeX", "系统控制", "多模态", "自研", "定价", "现金流"):
            self.assertIn(kw, text)


class MultimodalTests(unittest.TestCase):
    def test_condition_and_fuse(self):
        res = {"ok": True, "classification": "text", "width": 320, "height": 200, "text_lines": 3,
               "text_scripts": ["Latin"], "dominant_colors": ["#fff", "#000"], "confidence": 0.91,
               "ocr_text": "Hello [world]"}
        cond = mm.analysis_to_condition(res)
        self.assertTrue(cond.startswith("[图像:text|320x200|行:3|文:Latin|"))
        self.assertIn("信:0.91", cond)
        self.assertIn("OCR:Hello （world）", cond)
        fused = mm.fuse_prompt("这是什么？", [res])
        self.assertEqual(fused, cond + " 用户:这是什么？")
        self.assertEqual(mm.fuse_prompt("只文本"), "只文本")
        self.assertEqual(mm.fuse_prompt("", [res]), cond + " 用户:请识别这张图片")

    def test_error_condition(self):
        cond = mm.analysis_to_condition({"ok": False, "error": "boom"})
        self.assertTrue(cond.startswith("[图像:error|err:boom"))
        self.assertTrue(cond.endswith("]"))

    def test_describe_conditions_multilingual(self):
        self.assertIn("空白", mm.describe_condition("blank", lang="zh"))
        self.assertIn("blank image", mm.describe_condition("blank", lang="en"))
        self.assertIn("пустое", mm.describe_condition("blank", lang="ru"))
        self.assertIn("3", mm.describe_condition("text", lang="zh", lines=3, scripts=["Cyrillic"]))
        self.assertIn("Cyrillic", mm.describe_condition("text", lang="en", lines=2, scripts=["Cyrillic"]))
        self.assertIn("строк", mm.describe_condition("text", lang="ru", lines=2))
        self.assertIn("线稿", mm.describe_condition("drawing", lang="zh"))
        self.assertIn("photo", mm.describe_condition("photo", lang="en", colors=["#112233"]))
        self.assertIn("#112233", mm.describe_condition("photo", lang="zh", colors=["#112233"]))

    def test_extract_user_text_and_images(self):
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": [
                {"type": "text", "text": "看图说话"},
                {"type": "image_url", "image_url": {"url": "a.png"}},
                {"type": "input_image", "image_url": "b.png"},
                {"type": "image_path", "path": "c.png"},
            ]},
        ]
        text, imgs = mm.extract_user_text_and_images(msgs)
        self.assertEqual(text, "看图说话")
        self.assertEqual(imgs, ["a.png", "b.png", "c.png"])
        text2, imgs2 = mm.extract_user_text_and_images([{"role": "user", "content": "hi", "images": ["x.png"]}])
        self.assertEqual((text2, imgs2), ("hi", ["x.png"]))

    def test_make_test_image_cycle(self):
        for kind in ("blank", "text", "drawing", "photo"):
            data = ve.make_test_image(kind)
            res = ve.analyze_image("data:image/png;base64," + base64.b64encode(data).decode())
            self.assertTrue(res.get("ok"), kind)
            self.assertEqual(res.get("classification"), kind)
            cond = mm.analysis_to_condition(res)
            self.assertTrue(cond.startswith(f"[图像:{kind}|"), cond)


class SelfModel022Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.imgs = {}
        for kind in ("blank", "text", "drawing", "photo"):
            p = cls.dir / f"{kind}.png"
            p.write_bytes(ve.make_test_image(kind))
            cls.imgs[kind] = p

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_builtin_model_is_multimodal_v022(self):
        be = smb.SelfModelBackend("amika", {"enabled": True}, full_config={})
        st = be.status()
        self.assertTrue(st.get("available"))
        self.assertEqual(st.get("modalities"), ["text", "image_condition"])
        self.assertTrue(st.get("multimodal"))
        self.assertGreaterEqual(st.get("extended_pairs") or 0, 301)
        self.assertGreaterEqual(st.get("params") or 0, 200000)
        self.assertGreaterEqual(st.get("vocab_size") or 0, 800)
        self.assertIsNotNone(st.get("corpus_stats"))

    def test_backend_chat_consumes_image_condition(self):
        be = smb.SelfModelBackend("amika", {"enabled": True}, full_config={})
        for kind in ("blank", "text", "drawing", "photo"):
            msgs = [{"role": "user", "content": [
                {"type": "text", "text": "请描述这张图片"},
                {"type": "image_url", "image_url": {"url": str(self.imgs[kind])}},
            ]}]
            res = be.chat(msgs, max_tokens=96, temperature=0.0)
            raw = res.raw or {}
            self.assertTrue(raw.get("multimodal"), kind)
            self.assertTrue(str(raw.get("image_condition") or "").startswith(f"[图像:{kind}|"), kind)
            self.assertTrue(res.content.strip(), kind)

    def test_backend_text_only_still_works(self):
        be = smb.SelfModelBackend("amika", {"enabled": True}, full_config={})
        res = be.chat([{"role": "user", "content": "你是谁？"}], max_tokens=64, temperature=0.0)
        self.assertFalse((res.raw or {}).get("multimodal"))
        self.assertTrue(res.content.strip())

    def test_supermode_fuses_visual_condition_into_model(self):
        cfg = {"supermode": {"enabled": True, "engine": "neural", "prefer_selfmodel": True}}
        be = sp.SuperModelBackend("amika-super", dict(cfg["supermode"]), full_config=cfg)
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "这是什么图？"},
            {"type": "image_url", "image_url": {"url": str(self.imgs["drawing"])}},
        ]}]
        out = be.chat(msgs, max_tokens=64, temperature=0.0)
        self.assertTrue(out.raw.get("multimodal"))
        self.assertTrue(out.raw.get("image_condition", "").startswith("[图像:drawing|"))
        self.assertTrue(out.raw.get("model_reply"))
        self.assertIn("自研超模型（视觉条件融合）", out.content)


if __name__ == "__main__":
    unittest.main()