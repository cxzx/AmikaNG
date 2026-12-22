"""AmikaNG 多模态附属模块训练：自研 ASR 重训 + 自研语音合成 speech6 重训。

后台按顺序运行，写入独立目录，保留旧权重；完成后记录指标和状态 JSON。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from amika_ng.selfmodel import speech_asr as A  # noqa: E402
from amika_ng.selfmodel import speech_pro as P  # noqa: E402

STATE = ROOT / "data" / "speech_multi" / "multimodal_speech_train_state.json"


def save_state(obj: dict) -> None:
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, STATE)


def main() -> int:
    speech_only = "--speech-only" in sys.argv
    state = {"pid": os.getpid(), "status": "running", "started_at": time.time(),
             "stages": [], "mode": "speech-only" if speech_only else "full"}
    save_state(state)
    try:
        if speech_only:
            print("[stage1] skipped (--speech-only)", flush=True)
        else:
            # 1) 自研 ASR 重训（字符级 CTC + 多语言语料 corpus_all）
            print("[stage1] ASR train start", flush=True)
            t0 = time.time()
            asr_out = ROOT / "data" / "speech_multi" / "pro_asr_week"
            r_asr = A.train_asr("data/speech_multi/corpus_all", str(asr_out),
                                epochs=60, lr=0.005, batch_size=8, verbose=True)
            print("[stage1] ASR done", r_asr.get("eval_cer"), "elapsed", round(time.time() - t0, 1), flush=True)
            old_cer = None
            try:
                old = json.loads((ROOT / "data" / "speech_multi" / "asr_eval_report.json").read_text(encoding="utf-8"))
                old_cer = old.get("overall_cer")
            except Exception:
                pass
            new_cer = r_asr.get("eval_cer")
            deployed_asr = False
            if new_cer is not None and (old_cer is None or float(new_cer) < float(old_cer)):
                dst = ROOT / "data" / "speech_multi" / "pro_asr"
                dst.mkdir(parents=True, exist_ok=True)
                for f in asr_out.iterdir():
                    if f.is_file():
                        shutil.copy2(f, dst / f.name)
                deployed_asr = True
                print(f"[stage1] ASR improved {old_cer} -> {new_cer}, deployed to pro_asr", flush=True)
            stage1 = {"name": "asr", "ok": True, "elapsed_s": round(time.time() - t0, 1),
                      "eval_cer": new_cer, "old_cer": old_cer, "deployed": deployed_asr,
                      "out": str(asr_out), "params": r_asr.get("params")}
            state["stages"].append(stage1)
            state["last"] = stage1
            save_state(state)

        # 2) 自研语音合成 speech6 在 corpus_all 上训练
        print("[stage2] speech6 train start", flush=True)
        t0 = time.time()
        pro_out = ROOT / "data" / "speech_multi" / "pro_all"
        r_pro = P.train_pro_speech("data/speech_multi/corpus_all", str(pro_out),
                                   epochs=50, verbose=True, batch_size=4096)
        print("[stage2] speech6 done loss_ac", r_pro.get("loss_acoustic"), "loss_voc",
              r_pro.get("loss_vocoder"), "elapsed", round(time.time() - t0, 1), flush=True)
        stage2 = {"name": "speech6", "ok": True, "elapsed_s": round(time.time() - t0, 1),
                  "weights": r_pro.get("weights"), "params": r_pro.get("params"),
                  "loss_acoustic": r_pro.get("loss_acoustic"),
                  "loss_vocoder": r_pro.get("loss_vocoder"),
                  "used_demo_corpus": r_pro.get("used_demo_corpus")}
        state["stages"].append(stage2)
        state["last"] = stage2
        save_state(state)
        state["status"] = "completed"
    except Exception as exc:
        state["status"] = "error"
        state["error"] = f"{type(exc).__name__}: {exc}"
        state["traceback"] = traceback.format_exc()
        print("ERROR", state["error"], flush=True)
        print(state["traceback"], flush=True)
    state["finished_at"] = time.time()
    save_state(state)
    print("MULTIMODAL_SPEECH_DONE", state["status"], flush=True)
    return 0 if state["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())