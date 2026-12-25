def evaluate_synonyms(rows, predictors):
  results = {}

  for name, predict in predictors.items():
    correct = 0
    abstained = 0
    details = []

    for row in rows:
      pred = predict(row["prompt"])

      is_abstain = pred is None or pred == ""
      is_correct = pred == row["capability"]

      correct += int(is_correct)
      abstained += int(is_abstain)

      details.append({
        "prompt": row["prompt"],
        "gold": row["capability"],
        "pred": pred,
        "correct": is_correct,
        "abstained": is_abstain,
        "rewrite_type": row["rewrite_type"],
      })

    n = len(rows)

    results[name] = {
      "total": n,
      "top1": round(correct / n, 4) if n else None,
      "abstain_rate": round(abstained / n, 4) if n else None,
      "details": details,
    }

  return results
