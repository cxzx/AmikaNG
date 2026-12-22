"""语音交流链路离线诊断：TTS合成 → 自研ASR回环 → Whisper对照 → 大脑回复。

用法：python tools/diag_voice.py [--text "你好，今天天气很好"]
不依赖 GUI/麦克风；输出各环节 ok/error 与识别文本，用于定位"语音无法正确交流"。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.config import load_config  # noqa: E402
from amika_ng.superbody import SuperBody  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="你好，今天天气很好")
    args = ap.parse_args()
    cfg = load_config(str(ROOT / "config.json"))
    body = SuperBody(cfg)
    report: dict = {"text": args.text, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}

    # 1) 自研 TTS 合成（不播放）
    t0 = time.time()
    syn = body.synthesize(args.text, lang="zh-CN", out_wav=str(ROOT / "data" / "diag_voice" / "tts.wav"))
    syn["wall_s"] = round(time.time() - t0, 2)
    report["tts"] = syn

    # 2) 自研 ASR 回环识别
    if syn.get("ok") and syn.get("audio"):
        t0 = time.time()
        asr = body.transcribe(syn["audio"], language="zh")
        asr["wall_s"] = round(time.time() - t0, 2)
        report["asr_self"] = asr

        # 3) Whisper 对照（runtime 二进制，产品既有回退引擎）
        acfg = (cfg.get("interpret") or {}).get("asr") or {}
        exe = ROOT / str(acfg.get("binary") or "runtime/asr/whisper-cli.exe")
        model = ROOT / str(acfg.get("model") or "runtime/asr/models/ggml-base-q5_1.bin")
        if exe.is_file() and model.is_file():
            t0 = time.time()
            try:
                pr = subprocess.run([str(exe), "-m", str(model), "-f", str(syn["audio"]),
                                     "-l", "zh", "-nt", "-t", "4"],
                                    capture_output=True, text=True, timeout=120,
                                    encoding="utf-8", errors="replace")
                report["asr_whisper"] = {"ok": pr.returncode == 0, "text": (pr.stdout or "").strip(),
                                         "stderr_tail": (pr.stderr or "")[-300:],
                                         "wall_s": round(time.time() - t0, 2)}
            except Exception as exc:
                report["asr_whisper"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        else:
            report["asr_whisper"] = {"ok": False, "error": f"binary/model missing: {exe} {model}"}

    # 4) 大脑回复质量（自研主核）
    try:
        t0 = time.time()
        chat = body.chat(args.text) if hasattr(body, "chat") else None
        report["brain"] = {"ok": chat is not None, "result": chat,
                           "wall_s": round(time.time() - t0, 2)}
    except Exception as exc:
        report["brain"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    out = ROOT / "data" / "diag_voice" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()