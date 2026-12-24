"""
T112 Shortcut Probe

STATUS: EXPERIMENTAL PROTOTYPE
PURPOSE: Synthetic shortcut-dependence diagnosis
DEPENDENCY: numpy only

This prototype does not evaluate the proprietary model.
"""

import argparse
import json

import numpy as np


MU_A = 1.5
MU_B = 2.0

TRAIN_SIZE = 4000
TEST_SIZE = 2000

SEEDS = (42, 43, 44, 45, 46)


def make_data(n, mode, rng):
  y = rng.choice(
    np.array([-1.0, 1.0]),
    size=n,
  )

  a = MU_A * y + rng.normal(size=n)

  if mode in ("train", "iid"):
    b = MU_B * y + rng.normal(size=n)

  elif mode == "flip":
    b = -MU_B * y + rng.normal(size=n)

  elif mode == "neutral":
    b = rng.normal(size=n)

  else:
    raise ValueError(f"Unknown mode: {mode}")

  x = np.column_stack([a, b])

  return x, y


def sigmoid(z):
  z = np.clip(z, -40.0, 40.0)
  return 1.0 / (1.0 + np.exp(-z))


def train_logistic(
  x,
  y,
  steps=1000,
  lr=0.1,
):
  weights = np.zeros(x.shape[1])
  bias = 0.0

  targets = (y + 1.0) / 2.0

  for _ in range(steps):
    logits = x @ weights + bias
    probabilities = sigmoid(logits)

    error = probabilities - targets

    grad_w = x.T @ error / len(x)
    grad_b = np.mean(error)

    weights -= lr * grad_w
    bias -= lr * grad_b

  return weights, bias


def accuracy(x, y, weights, bias):
  logits = x @ weights + bias

  predictions = np.where(
    logits >= 0.0,
    1.0,
    -1.0,
  )

  return float(np.mean(predictions == y))


def label_alignment(feature, y):
  return float(np.mean(feature * y))


def evaluate(seed):
  rng = np.random.default_rng(seed)

  x_train, y_train = make_data(
    TRAIN_SIZE,
    "train",
    rng,
  )

  x_iid, y_iid = make_data(
    TEST_SIZE,
    "iid",
    rng,
  )

  x_flip, y_flip = make_data(
    TEST_SIZE,
    "flip",
    rng,
  )

  x_neutral, y_neutral = make_data(
    TEST_SIZE,
    "neutral",
    rng,
  )

  # Validate the intended synthetic mechanism.
  assert label_alignment(x_train[:, 0], y_train) > 0
  assert label_alignment(x_train[:, 1], y_train) > 0

  assert label_alignment(x_flip[:, 0], y_flip) > 0
  assert label_alignment(x_flip[:, 1], y_flip) < 0

  weights, bias = train_logistic(
    x_train,
    y_train,
  )

  x_a_only = x_iid.copy()
  x_a_only[:, 1] = 0.0

  x_b_only = x_iid.copy()
  x_b_only[:, 0] = 0.0

  acc_iid = accuracy(
    x_iid, y_iid, weights, bias
  )

  acc_flip = accuracy(
    x_flip, y_flip, weights, bias
  )

  acc_neutral = accuracy(
    x_neutral, y_neutral, weights, bias
  )

  acc_a_only = accuracy(
    x_a_only, y_iid, weights, bias
  )

  acc_b_only = accuracy(
    x_b_only, y_iid, weights, bias
  )

  shortcut_gap = acc_iid - acc_flip
  neutral_gap = acc_iid - acc_neutral

  return {
    "seed": seed,
    "acc_iid": acc_iid,
    "acc_flip": acc_flip,
    "acc_neutral": acc_neutral,
    "acc_a_only": acc_a_only,
    "acc_b_only": acc_b_only,
    "shortcut_gap": shortcut_gap,
    "neutral_gap": neutral_gap,
    "weights": weights.tolist(),
    "bias": float(bias),
    "train_a_alignment": label_alignment(
      x_train[:, 0], y_train
    ),
    "train_b_alignment": label_alignment(
      x_train[:, 1], y_train
    ),
    "flip_a_alignment": label_alignment(
      x_flip[:, 0], y_flip
    ),
    "flip_b_alignment": label_alignment(
      x_flip[:, 1], y_flip
    ),
  }


def summarize(results):
  metrics = (
    "acc_iid",
    "acc_flip",
    "acc_neutral",
    "acc_a_only",
    "acc_b_only",
    "shortcut_gap",
    "neutral_gap",
  )

  summary = {}

  for metric in metrics:
    values = np.array(
      [row[metric] for row in results]
    )

    summary[metric] = {
      "mean": float(values.mean()),
      "std": float(values.std(ddof=1)),
    }

  return summary


def main():
  parser = argparse.ArgumentParser()

  parser.add_argument(
    "--seed",
    type=int,
    default=None,
  )

  args = parser.parse_args()

  seeds = (
    (args.seed,)
    if args.seed is not None
    else SEEDS
  )

  results = [
    evaluate(seed)
    for seed in seeds
  ]

  output = {
    "task": "T112",
    "status": "synthetic_baseline_only",
    "config": {
      "mu_a": MU_A,
      "mu_b": MU_B,
      "train_size": TRAIN_SIZE,
      "test_size": TEST_SIZE,
      "steps": 1000,
      "learning_rate": 0.1,
      "seeds": list(seeds),
    },
    "results": results,
  }

  if len(results) >= 2:
    output["summary"] = summarize(results)

    gap = output["summary"][
      "shortcut_gap"
    ]["mean"]

    output["diagnostic"] = (
      "shortcut_risk_flag"
      if gap >= 0.15
      else "no_large_gap_detected"
    )

  print(
    json.dumps(
      output,
      indent=2,
      ensure_ascii=False,
    )
  )


if __name__ == "__main__":
  main()
