"""通道性能体检（TTFT / prefill tps / decode tps / 峰值内存）——真流式测，不估。

为什么单独一个文件：`tool_call_conformance.perf_record()` 只规定"该记哪些字段、怎么算越界"，
不负责采集。这边补采集：按 Kaggle 模型卡（google/functiongemma）那张端侧表的可比口径，
固定一段 ~512 token 的 prefill + 固定 32 token 的 decode，流式读回来算：
  · TTFT：从发请求到收到第一个非空 content 片段的秒数；
  · decode_tps：非空片段数 /（最后一片 - 第一片）秒数（片段≈token，够做横向对比）；
  · prefill_tps：prompt_tokens / TTFT（prompt_tokens 取自网关返回的 usage，没有则用估算）。

诚实边界：片段计数不是精确 token 计数（不同模型 chunk 粒度不同），所以这是**同口径相对比较**，
不是绝对吞吐；要绝对数必须上模型内部计数。本脚本把这一点写进每条记录（`token_count: "chunk"`）。

用法：
  python eval/perf_probe.py --model deepseek-local-1 --weights "C:\\...\\qwen2.5-3b-instruct-q4_k_m.gguf"
  python eval/perf_probe.py --model glm-5.3-flash --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import tool_call_conformance as TCC  # noqa: E402
import runner_gateway as RG  # noqa: E402

REPORT_DIR = REPO / "eval" / "reports"
PREFILL_WORDS = 380          # ≈512 token（中文/英文混合经验值，脚本会按 usage 回填真实值）
DECODE_TOKENS = 32

FILLER = ("在评测通道时必须固定上下文长度与生成长度，否则不同模型之间的速度没有可比性。"
          "The measurement should keep the same prefill length and decode length. ")


def build_prompt(words: int = PREFILL_WORDS) -> str:
    body = FILLER * (words // 8 + 1)
    return ("请复述下面这段材料的要点，只输出要点，不要解释：\n\n" + body)[: words * 3]


def model_mb_from_weights(path: str | None) -> float:
    if not path:
        return 0.0
    p = Path(path)
    if not p.exists():
        return 0.0
    total = p.stat().st_size
    for extra in (".data", ".index.json"):
        q = Path(str(p) + extra)
        if q.exists():
            total += q.stat().st_size
    return round(total / (1024 * 1024), 1)


def rss_mb() -> float:
    """当前 Python 进程峰值 RSS；测网关进程需要外部工具，这里只做参考值。"""
    try:
        import psutil  # type: ignore

        return round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 1)
    except Exception:  # noqa: BLE001
        return 0.0


def probe(model: str, *, roster=None, max_tokens: int = DECODE_TOKENS, timeout: int = 180,
          weights: str | None = None) -> dict:
    """流式测一次；若上游把预算全花在思考上（delta 空、finish=length），自动放宽预算重试。"""
    attempts = []
    budget = max_tokens
    rec = _probe_once(model, roster=roster, max_tokens=budget, timeout=timeout, weights=weights)
    attempts.append({"max_tokens": budget, "ok": rec.get("ok"), "error": rec.get("error", "")})
    while not rec.get("ok") and budget < 256:
        budget *= 2
        rec = _probe_once(model, roster=roster, max_tokens=budget, timeout=timeout, weights=weights)
        attempts.append({"max_tokens": budget, "ok": rec.get("ok"), "error": rec.get("error", "")})
    rec["attempts"] = attempts
    rec["decode_budget"] = budget
    return rec


def _probe_once(model: str, *, roster, max_tokens: int, timeout: int, weights: str | None) -> dict:
    gw = RG.gateway(roster)
    prompt = build_prompt()
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": max_tokens, "temperature": 0.0, "stream": True}).encode("utf-8")
    req = urllib.request.Request(gw["base"] + "/chat/completions", data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {gw['key']}"})
    t0 = time.time()
    ttft = None
    chunks = 0
    usage: dict = {}
    err = ""
    finish = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload in ("[DONE]", ""):
                    continue
                try:
                    data = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if data.get("usage"):
                    usage = data["usage"]
                choice = (data.get("choices") or [{}])[0]
                finish = str(choice.get("finish_reason") or finish)
                delta = choice.get("delta") or {}
                piece = delta.get("content") or ""
                if piece:
                    if ttft is None:
                        ttft = max(time.time() - t0, 1e-3)
                    chunks += 1
    except urllib.error.HTTPError as e:
        err = f"HTTP {e.code}: {e.read()[:200].decode('utf-8', errors='replace')}"
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    total = time.time() - t0
    if err:
        return {"ok": False, "model": model, "error": err, "elapsed_s": round(total, 2)}

    prompt_tokens = int(usage.get("prompt_tokens") or 0) or len(prompt) // 3
    if chunks == 0:
        # 有的上游不吐增量（或预算全烧在思考里）：退回"整包口径"，并明确标注不可比。
        comp = int(usage.get("completion_tokens") or 0)
        if not comp:
            return {"ok": False, "model": model, "elapsed_s": round(total, 2),
                    "error": f"没有 content 片段且无 completion_tokens（finish={finish or 'unknown'}）",
                    "finish_reason": finish}
        return {"ok": True, "model": model, "stream": "whole", "token_count": "usage",
                **TCC.perf_record(quant=str(usage.get("quant") or "unknown"),
                                  context_len=prompt_tokens + comp,
                                  prefill_tps=round(prompt_tokens / max(total, 1e-3), 2),
                                  decode_tps=round(comp / max(total, 1e-3), 2),
                                  ttft_s=round(total, 3),
                                  model_mb=model_mb_from_weights(weights),
                                  rss_mb=rss_mb()),
                "prompt_tokens": prompt_tokens, "decode_chunks": 0, "decode_tokens": comp,
                "finish_reason": finish, "usage": usage,
                "note_scope": "上游未吐增量：TTFT 记为总耗时，decode 用 usage 的 completion_tokens 估算，"
                              "只能与同样整包返回的通道比"}

    decode_window = max(total - ttft, 1e-3)
    decode_tps = round(chunks / decode_window, 2)
    prefill_tps = round(prompt_tokens / max(ttft, 1e-3), 2)
    rec = TCC.perf_record(quant=str(usage.get("quant") or "unknown"),
                          context_len=prompt_tokens + chunks,
                          prefill_tps=prefill_tps, decode_tps=decode_tps, ttft_s=round(ttft, 3),
                          model_mb=model_mb_from_weights(weights),
                          rss_mb=rss_mb())
    rec.update({"ok": True, "model": model, "stream": "sse", "prompt_tokens": prompt_tokens,
                "decode_chunks": chunks, "token_count": "chunk", "finish_reason": finish,
                "elapsed_s": round(total, 2), "usage": usage,
                "note_scope": "同口径相对比较；chunk≠精确 token，绝对吞吐需模型内部计数"})
    return rec


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="deepseek-local-1")
    ap.add_argument("--weights", default=None, help="本地权重路径，用于算 model_mb")
    ap.add_argument("--output", default=str(REPORT_DIR))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rec = probe(a.model, weights=a.weights)
    if a.json:
        print(json.dumps(rec, ensure_ascii=False, indent=2))
    else:
        if not rec.get("ok"):
            print(f"{a.model}: 体检失败 —— {rec['error']}")
        else:
            print(f"{a.model}: TTFT {rec['ttft_s']}s｜decode {rec['decode_tps']} 片/s｜"
                  f"prefill {rec['prefill_tps']} tok/s｜权重 {rec['model_mb']}MB｜"
                  f"rss/model {rec['rss_over_model']}")
            for n in rec["notes"]:
                print("  ! " + n)
    try:
        out = Path(a.output)
        out.mkdir(parents=True, exist_ok=True)
        with (out / "perf.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({**rec, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                               ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        print(f"（写 perf.jsonl 失败：{exc}）", file=sys.stderr)
    return 0 if rec.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))