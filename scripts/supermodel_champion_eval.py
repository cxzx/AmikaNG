"""自研超模型冠军评测器：用固定 held-out 基准持续判断新权重是否“超过上一版自己”。

每 10 分钟评估当前 data/supermodel/model.npz，在固定 15 条跨模态/聊天/多语言基准上的平均损失；
若严格低于历史冠军，则更新冠军快照 data/supermodel/champion/ 与 champion.json。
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
except Exception:
    pass

from amika_ng.config import load_config  # noqa: E402
from amika_ng.selfmodel import train as tr  # noqa: E402

STORE = ROOT / "data" / "supermodel"
BENCH = STORE / "eval_benchmark.json"
CHAMP_DIR = STORE / "champion"
CHAMP_JSON = STORE / "champion.json"
HISTORY = STORE / "champion_history.jsonl"


def atomic_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def main() -> int:
    pairs = [(r["user"], r["assistant"]) for r in json.loads(BENCH.read_text(encoding="utf-8"))]
    cfg = load_config(str(ROOT / "config.json"))
    deadline = time.time() + 31 * 24 * 3600
    best = None
    if CHAMP_JSON.exists():
        try:
            best = json.loads(CHAMP_JSON.read_text(encoding="utf-8"))
        except Exception:
            best = None
    interval = 600
    while time.time() < deadline:
        try:
            loaded = tr.load_model(cfg)
            if loaded is None:
                time.sleep(30)
                continue
            model, tok = loaded
            max_seq = int(model.cfg.get("max_seq") or 160) - 1
            loss = float(tr.evaluate(model, tok, pairs, max_seq))
            score = 9.0 if loss != loss else loss
            ts = time.time()
            rec = {"ts": ts, "bench_loss": score, "steps": model.meta.get("steps_total"),
                   "meta_val": model.meta.get("val_loss")}
            improved = best is None or score < float(best.get("bench_loss") or 9.0) - 1e-4
            rec["improved"] = improved
            if improved:
                CHAMP_DIR.mkdir(parents=True, exist_ok=True)
                for name in ("model.npz", "tokenizer.json", "meta.json"):
                    src = STORE / name
                    if src.exists():
                        shutil.copy2(src, CHAMP_DIR / name)
                best = {**rec, "champion_saved_at": ts}
                atomic_json(CHAMP_JSON, best)
                print(f"[{time.strftime('%H:%M:%S')}] NEW CHAMPION bench_loss={score:.4f} steps={rec['steps']}", flush=True)
            else:
                print(f"[{time.strftime('%H:%M:%S')}] bench_loss={score:.4f} best={best.get('bench_loss'):.4f} steps={rec['steps']}", flush=True)
            with HISTORY.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception as exc:
            print("eval error", type(exc).__name__, exc, flush=True)
            with (STORE / "champion_errors.log").open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
        time.sleep(interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())