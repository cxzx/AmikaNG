import argparse
import hashlib
import json
from copy import deepcopy


def canonical(value):
  return json.dumps(
    value,
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
  )


def checksum(memory):
  return hashlib.sha256(
    canonical(memory).encode("utf-8")
  ).hexdigest()


def overlay(memory, overrides):
  for key, value in overrides.items():
    memory[key] = deepcopy(value)


def demo_answer(question, context):
  memory = context["memory"]
  return {
    "question": question,
    "branch": context["branch"],
    "assumptions": deepcopy(memory),
  }


def simulate(memory, question, branch_a, branch_b,
       answer_fn=demo_answer):
  original_hash = checksum(memory)

  premises = {
    "BASELINE": {},
    "BRANCH_A": deepcopy(branch_a),
    "BRANCH_B": deepcopy(branch_b),
  }

  result = {}

  for name, overrides in premises.items():
    snapshot = deepcopy(memory)

    overlay(snapshot, overrides)

    context = {
      "branch": name,
      "hypothetical": name != "BASELINE",
      "overrides": deepcopy(overrides),
      "memory": deepcopy(snapshot),
    }

    result[name] = {
      "premises": deepcopy(overrides),
      "answer": answer_fn(question, context),
    }

  baseline = result["BASELINE"]["answer"]

  result["DIFFERENCE"] = {
    name: {
      "different_from_baseline":
        result[name]["answer"] != baseline,
      "premise_changes": deepcopy(premises[name]),
    }
    for name in ("BRANCH_A", "BRANCH_B")
  }

  result["MEMORY_UNCHANGED"] = (
    checksum(memory) == original_hash
  )

  result["original_memory_sha256"] = original_hash

  return result


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument("--demo", action="store_true")
  args = parser.parse_args()

  if not args.demo:
    parser.error("当前版本请使用 --demo")

  memory = {
    "favorite_place": "海边",
    "trust_level": "普通",
  }

  result = simulate(
    memory,
    "龙女会建议去哪里？",
    {"favorite_place": "森林"},
    {"favorite_place": "雪山"},
  )

  print(json.dumps(
    result,
    ensure_ascii=False,
    indent=2,
    sort_keys=True,
  ))


if __name__ == "__main__":
  main()
