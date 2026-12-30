def evaluate(rows):
  if len(rows) != 30:
    raise ValueError(
      f"expected exactly 30 queries, got {len(rows)}"
    )

  if len({row["query"] for row in rows}) != 30:
    raise ValueError("queries must be unique")

  scores = []

  for row in rows:
    gold = set(row["relevant_ids"])
    top = row["retrieved_ids"][:10]

    if not gold:
      raise ValueError("relevant_ids must not be empty")

    rank = next(
      (i + 1 for i, doc in enumerate(top) if doc in gold),
      None,
    )

    scores.append({
      "recall_at_10": len(gold.intersection(top)) / len(gold),
      "hit_at_1": int(rank == 1),
      "hit_at_5": int(rank is not None and rank <= 5),
      "mrr_at_10": 1 / rank if rank else 0,
    })

  metrics = {
    key: sum(row[key] for row in scores) / 30
    for key in (
      "recall_at_10",
      "hit_at_1",
      "hit_at_5",
      "mrr_at_10",
    )
  }

  return {
    "count": 30,
    "metrics": metrics,
    "per_query": scores,
  }
