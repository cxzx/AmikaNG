"""T261: MoE Proxy deterministic routing baseline.

This experiment is a synthetic routing sanity check, not a reproduction
of a published MoE result or a measurement of AmikaNG production models.
"""

import argparse
import json
from pathlib import Path

import numpy as np


def run_experiment(
  seed: int = 261,
  tokens: int = 1024,
  experts: int = 8,
  top_k: int = 2,
  hidden_size: int = 64,
) -> dict:
  if tokens <= 0 or experts <= 0 or hidden_size <= 0:
    raise ValueError("tokens, experts and hidden_size must be positive")
  if not 1 <= top_k <= experts:
    raise ValueError("top_k must satisfy 1 <= top_k <= experts")

  rng = np.random.default_rng(seed)

  x = rng.standard_normal((tokens, hidden_size))
  weights = rng.standard_normal((hidden_size, experts))

  logits = (x @ weights) / np.sqrt(hidden_size)

  # Stable softmax.
  shifted = logits - logits.max(axis=1, keepdims=True)
  exp_logits = np.exp(shifted)
  probabilities = exp_logits / exp_logits.sum(axis=1, keepdims=True)

  # Stable tie-breaking: lower expert index wins.
  ranked = np.argsort(-probabilities, axis=1, kind="stable")
  selected = ranked[:, :top_k]

  counts = np.bincount(
    selected.reshape(-1),
    minlength=experts,
  )

  total_assignments = int(counts.sum())
  expected_assignments = total_assignments / experts

  load_cv = float(
    np.std(counts) / expected_assignments
  )

  entropy = -np.sum(
    probabilities * np.log(np.clip(probabilities, 1e-12, 1.0)),
    axis=1,
  )

  return {
    "experiment": "t261_moe_proxy",
    "status": "synthetic_baseline",
    "config": {
      "seed": seed,
      "tokens": tokens,
      "experts": experts,
      "top_k": top_k,
      "hidden_size": hidden_size,
    },
    "metrics": {
      "total_assignments": total_assignments,
      "expert_loads": counts.tolist(),
      "load_cv": load_cv,
      "mean_router_entropy": float(entropy.mean()),
      "min_expert_load": int(counts.min()),
      "max_expert_load": int(counts.max()),
    },
  }


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--seed", type=int, default=261)
  parser.add_argument("--tokens", type=int, default=1024)
  parser.add_argument("--experts", type=int, default=8)
  parser.add_argument("--top-k", type=int, default=2)
  parser.add_argument("--hidden-size", type=int, default=64)
  parser.add_argument(
    "--output",
    type=Path,
    default=Path("experiments/t261_moe_proxy_results.json"),
  )

  args = parser.parse_args()

  result = run_experiment(
    seed=args.seed,
    tokens=args.tokens,
    experts=args.experts,
    top_k=args.top_k,
    hidden_size=args.hidden_size,
  )

  args.output.parent.mkdir(parents=True, exist_ok=True)
  args.output.write_text(
    json.dumps(result, indent=2, ensure_ascii=False) + "\n",
    encoding="utf-8",
  )

  print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
  main()
