"""AmikaNG 自研超模型 —— 3 天连续训练闭环。

用法:
    python scripts/train_3days.py --hours 72

特点:
  - 独立后台进程运行，每轮保存 checkpoint 与状态 JSON；
  - 只使用已有教师语料 + 问法改写，不依赖任何外部模型或本地模型托底；
  - 验证集固定；若某轮未改善验证损失，train_from_config 自动保留该轮起始权重，
    并由本脚本额外保存全局最佳权重到 data/supermodel/best_3day/；
  - 学习率按停滞轮数缓慢衰减，避免长期训练来回震荡；
  - 到达 --hours 或验证损失 <= --target-val 时优雅退出并写最终报告。
"""
from __future__ import annotations

import argparse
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

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from amika_ng.config import load_config  # noqa: E402
from amika_ng.selfmodel import corpus as corpus_mod  # noqa: E402
from amika_ng.selfmodel import distill as distill_mod  # noqa: E402
from amika_ng.selfmodel import train as train_mod  # noqa: E402
from amika_ng.supertrain import TEACHER_PAIRS  # noqa: E402

VARIANTS = [
    lambda q: f"请回答：{q}",
    lambda q: f"阿米卡，{q}",
    lambda q: f"请告诉我：{q}",
    lambda q: f"{q}（请简短回答）",
]


def variant_pairs() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for i, (q, a) in enumerate(TEACHER_PAIRS):
        for j, fn in enumerate(VARIANTS):
            # 每隔几个问题换一种问法，避免一次性塞入过多近似样本
            if (i + j) % 2 == 0:
                out.append((fn(q), a))
    return out


def collect_variants(path: Path) -> int:
    added = 0
    for q, a in variant_pairs():
        try:
            if corpus_mod.collect_dialogue(path, q, a, source="distill:paraphrase"):
                added += 1
        except Exception:
            pass
    return added


def atomic_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def ingest_web_pairs(conv_path: Path, web_path: Path, ingest_state: Path,
                     limit: int, max_ingested: int) -> int:
    """从采集器写入的 web_pairs.jsonl 顺序导入少量高质量问答到训练库。"""
    if not web_path.exists():
        return 0
    try:
        st = json.loads(ingest_state.read_text(encoding="utf-8")) if ingest_state.exists() else {}
    except Exception:
        st = {}
    cursor = int(st.get("line_cursor") or 0)
    ingested = int(st.get("ingested") or 0)
    if ingested >= max_ingested:
        return 0
    try:
        lines = web_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return 0
    added = 0
    new_cursor = cursor
    for i in range(cursor, len(lines)):
        line = lines[i].strip()
        if not line:
            new_cursor = i + 1
            continue
        try:
            rec = json.loads(line)
        except Exception:
            # 最后一行可能正在写入，留待下一轮
            break
        new_cursor = i + 1
        q, a = str(rec.get("user") or "").strip(), str(rec.get("assistant") or "").strip()
        if not q or not a or len(q) > 60 or len(a) > 130:
            continue
        try:
            ok = corpus_mod.collect_dialogue(conv_path, q, a, source="web:" + str(rec.get("source") or "wiki"))
        except Exception:
            ok = False
        if ok:
            added += 1
            ingested += 1
            if added >= limit or ingested >= max_ingested:
                break
    ingest_state.write_text(json.dumps({"line_cursor": new_cursor, "ingested": ingested},
                                       ensure_ascii=False, indent=2), encoding="utf-8")
    return added


def next_web_batch(web_path: Path, ingest_state: Path, limit: int, max_ingested: int):
    """取出下一批联网问答，交给 distill_data 做清洗/去重/蒸馏/回滚。"""
    if not web_path.exists():
        return [], 0, 0
    try:
        st = json.loads(ingest_state.read_text(encoding="utf-8")) if ingest_state.exists() else {}
    except Exception:
        st = {}
    cursor = int(st.get("line_cursor") or 0)
    ingested = int(st.get("ingested") or 0)
    if ingested >= max_ingested:
        return [], cursor, ingested
    try:
        lines = web_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return [], cursor, ingested
    pairs, new_cursor, taken = [], cursor, 0
    for i in range(cursor, len(lines)):
        line = lines[i].strip()
        if not line:
            new_cursor = i + 1
            continue
        try:
            rec = json.loads(line)
        except Exception:
            break
        new_cursor = i + 1
        q = str(rec.get("user") or "").strip()
        a = str(rec.get("assistant") or "").strip()
        if not q or not a or len(q) > 60 or len(a) > 130:
            continue
        pairs.append((q, a))
        taken += 1
        if len(pairs) >= limit or ingested + taken >= max_ingested:
            break
    return pairs, new_cursor, ingested + taken


def snapshot_best(store: Path, best_dir: Path) -> None:
    best_dir.mkdir(parents=True, exist_ok=True)
    for name in ("model.npz", "tokenizer.json", "meta.json"):
        src = store / name
        if src.exists():
            shutil.copy2(src, best_dir / name)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=72.0)
    ap.add_argument("--steps", type=int, default=180, help="每轮续训步数")
    ap.add_argument("--lr", type=float, default=0.0009, help="初始学习率")
    ap.add_argument("--target-val", type=float, default=0.30)
    ap.add_argument("--max-web-pairs", type=int, default=1200, help="最多导入多少条联网语料")
    ap.add_argument("--web-per-round", type=int, default=4, help="兼容旧参数")
    ap.add_argument("--distill-every", type=int, default=5, help="每隔多少轮做一次教师蒸馏")
    ap.add_argument("--distill-pairs-per-round", type=int, default=24, help="每次蒸馏导入的联网语料上限")
    ap.add_argument("--distill-steps", type=int, default=140, help="每次蒸馏后续训步数")
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    args = ap.parse_args()

    cfg = load_config(args.config)
    store = Path((cfg.get("selfmodel") or {}).get("store_dir") or "data/supermodel")
    if not store.is_absolute():
        store = ROOT / store
    store.mkdir(parents=True, exist_ok=True)
    conv_path = store / "conversations.jsonl"
    state_path = store / "train_3day_state.json"
    best_dir = store / "best_3day"
    log_path = store / "train_3day.log"

    def log(msg: str) -> None:
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
        print(line, flush=True)

    log("=== 3 天连续训练启动 ===")
    added = collect_variants(conv_path)
    log(f"问法改写新增 {added} 对（已存在则跳过）")

    # 读取当前最佳验证损失
    meta_path = store / "meta.json"
    best_val = 9.0
    steps_total0 = 0
    if meta_path.exists():
        try:
            m = json.loads(meta_path.read_text(encoding="utf-8"))
            best_val = float(m.get("val_loss") or 9.0)
            steps_total0 = int(m.get("steps_total") or 0)
        except Exception:
            pass
    if not best_dir.exists():
        snapshot_best(store, best_dir)
    log(f"起始 best_val={best_val:.4f} steps_total={steps_total0}")

    started = time.time()
    deadline = started + args.hours * 3600.0
    state = {
        "pid": os.getpid(), "status": "running", "started_at": started,
        "deadline": deadline, "hours": args.hours, "best_val": best_val,
        "global_min_val": best_val, "generation": 0, "web_ingested": 0,
        "round": 0, "rounds_improved": 0, "rounds_stagnant": 0,
        "steps_round": args.steps, "target_val": args.target_val,
        "paraphrase_added": added, "history": [],
    }
    atomic_json(state_path, state)

    lr0 = float(args.lr)
    stagnant = 0
    round_no = 0
    generation_best = best_val
    global_min = best_val
    corpus_gen = 0
    web_path = store / "web_corpus" / "web_pairs.jsonl"
    web_ingest_state = store / "web_ingest_state.json"
    try:
        while time.time() < deadline:
            round_no += 1
            lr = max(0.00012, lr0 / (1.0 + 0.12 * stagnant))
            t_round = time.time()
            added_web = 0
            did_distill = False
            summary = {}
            val, before, improved = 9.0, None, False
            distill_status = None
            if (args.distill_every > 0 and round_no % args.distill_every == 0
                    and args.max_web_pairs > 0):
                batch, new_cursor, new_ing = next_web_batch(
                    web_path, web_ingest_state, args.distill_pairs_per_round, args.max_web_pairs)
                if batch:
                    rec = distill_mod.distill_data(
                        cfg, pairs=batch, steps=args.distill_steps, verbose=False)
                    distill_status = rec.get("status")
                    if distill_status != "train_error":
                        web_ingest_state.write_text(json.dumps(
                            {"line_cursor": new_cursor, "ingested": new_ing},
                            ensure_ascii=False, indent=2), encoding="utf-8")
                        did_distill = True
                        corpus_gen += 1
                        added_web = int(rec.get("added_pairs") or 0)
                        before = rec.get("prev_val")
                        if distill_status == "rolled_back":
                            val = float(before or 9.0)
                        else:
                            val = float(rec.get("new_val") or before or 9.0)
                        if before is not None:
                            generation_best = float(before)
                        improved = (distill_status == "promoted" and before is not None
                                    and val <= float(before) - 1e-4)
                        state["distill_rounds"] = int(state.get("distill_rounds") or 0) + 1
                        summary = {"steps_total": None, "train_loss": rec.get("train_loss"),
                                   "elapsed_s": None}
                        if improved:
                            generation_best = val
                            snapshot_best(store, best_dir)
            if not did_distill:
                summary = train_mod.train_from_config(
                    cfg, steps=args.steps, lr=lr, fresh=False, verbose=False)
                val = float(summary.get("val_loss") or 9.0)
                before = summary.get("val_loss_before")
                improved = val < generation_best - 1e-4
            if improved:
                if not did_distill:
                    generation_best = val
                stagnant = 0
                snapshot_best(store, best_dir)
                state["rounds_improved"] = int(state.get("rounds_improved") or 0) + 1
            else:
                stagnant += 1
                state["rounds_stagnant"] = int(state.get("rounds_stagnant") or 0) + 1
            global_min = min(global_min, val)
            state["web_ingested"] = int(state.get("web_ingested") or 0) + added_web
            row = {
                "round": round_no, "ts": time.time(), "lr": round(lr, 7),
                "did_distill": did_distill, "distill_status": distill_status,
                "val_before": before, "val": val, "best_val": generation_best,
                "global_min": global_min, "added_web": added_web,
                "generation": corpus_gen,
                "steps_total": summary.get("steps_total"),
                "train_loss": summary.get("train_loss"),
                "elapsed_s": summary.get("elapsed_s"), "improved": improved,
            }
            state["round"] = round_no
            state["best_val"] = generation_best
            state["global_min_val"] = global_min
            state["generation"] = corpus_gen
            state["last"] = row
            hist = list(state.get("history") or [])
            hist.append(row)
            state["history"] = hist[-200:]
            atomic_json(state_path, state)
            log(f"round={round_no} lr={lr:.6f} {'DISTILL:'+str(distill_status) if did_distill else 'train'} "
                f"web+{added_web}({state['web_ingested']}) "
                f"before={before} val={val:.4f} gen_best={generation_best:.4f} "
                f"global_min={global_min:.4f} steps_total={summary.get('steps_total')} "
                f"improved={improved} 用时={time.time()-t_round:.1f}s "
                f"剩余={max(0.0,(deadline-time.time())/3600):.2f}h")
            if global_min <= args.target_val:
                state["status"] = "target_reached"
                log(f"达到目标验证损失 {args.target_val}，提前完成")
                break
            # 极端异常（连续 40 轮无改善且 lr 已到地板）不死循环空转，仍按时间继续探索
        else:
            state["status"] = "completed"
    except KeyboardInterrupt:
        state["status"] = "interrupted"
        log("收到中断，保存状态退出")
    except Exception as exc:
        state["status"] = "error"
        state["error"] = f"{type(exc).__name__}: {exc}"
        state["traceback"] = traceback.format_exc()
        log(f"训练异常: {state['error']}")
        log(state["traceback"])

    state["finished_at"] = time.time()
    state["best_val"] = generation_best
    state["global_min_val"] = global_min
    atomic_json(state_path, state)
    final_meta = {}
    if meta_path.exists():
        try:
            final_meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    report = {
        "started_at": started, "finished_at": time.time(),
        "hours_requested": args.hours, "rounds": round_no,
        "best_val": generation_best, "global_min_val": global_min,
        "web_ingested": int(state.get("web_ingested") or 0), "status": state["status"],
        "model_meta": {k: final_meta.get(k) for k in ("steps_total", "val_loss", "params", "vocab_size", "collected_pairs")},
        "best_dir": str(best_dir), "state_path": str(state_path),
    }
    atomic_json(store / "train_3day_report.json", report)
    log(f"=== 3 天训练结束 status={state['status']} rounds={round_no} gen_best={generation_best:.4f} global_min={global_min:.4f} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())