#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
T586: Single Agent vs Three-Agent Meeting

Python 3.10+

No third-party dependencies.

Agent adapter contract:

1. Prompt is passed through stdin.
2. The command returns a JSON object through stdout.
3. JSON format:

{
  "text": "final response",
  "usage": {
    "input_tokens": 100,
    "output_tokens": 200
  }
}

If usage is unavailable, use null.

Never invent token counts.

Task input JSON format:

{
  "tasks": [
    {
      "id": "T1",
      "kind": "document",
      "title": "Real task title",
      "prompt": "Complete real task requirements"
    }
  ]
}

Usage:

python team/ops/ab_single_vs_multi.py init

python team/ops/ab_single_vs_multi.py run \
 --tasks team/ops/t586_tasks.json \
 --agent-cmd "python existing_agent_adapter.py"

python team/ops/ab_single_vs_multi.py report \
 --run-dir team/ops/t586_runs/<run_id> \
 --scores team/ops/t586_scores.csv

Important:

The agent adapter must preserve real usage statistics.
The evaluator is human, not a participating model.
"""

import argparse
import csv
import json
import random
import shlex
import subprocess
import sys
import time
import uuid

from datetime import datetime, timezone
from pathlib import Path


CONFIGS = ("A", "B", "C")

KINDS = ("document", "code", "diagnosis")

SCORE_FIELDS = (
  "correctness",
  "completeness",
  "evidence",
  "maintainability",
  "constraints",
)

SCORE_MAX = {
  "correctness": 40,
  "completeness": 20,
  "evidence": 20,
  "maintainability": 10,
  "constraints": 10,
}

DEFAULT_ROOT = Path("team/ops/t586_runs")


def utc_now():
  return datetime.now(timezone.utc).isoformat()


def save_json(path, value):
  path = Path(path)
  path.parent.mkdir(parents=True, exist_ok=True)

  path.write_text(
    json.dumps(value, ensure_ascii=False, indent=2),
    encoding="utf-8",
  )


def load_json(path):
  return json.loads(
    Path(path).read_text(encoding="utf-8")
  )


def save_text(path, value):
  path = Path(path)
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(value, encoding="utf-8")


def validate_tasks(data):
  tasks = data.get("tasks")

  if not isinstance(tasks, list) or not tasks:
    raise ValueError("tasks must be a non-empty list")

  seen = set()

  for task in tasks:
    for field in ("id", "kind", "title", "prompt"):
      if not isinstance(task.get(field), str):
        raise ValueError(
          f"Task missing string field: {field}"
        )

      if not task[field].strip():
        raise ValueError(
          f"Task field cannot be empty: {field}"
        )

    if task["kind"] not in KINDS:
      raise ValueError(
        f"Unsupported task kind: {task['kind']}"
      )

    if task["id"] in seen:
      raise ValueError(
        f"Duplicate task ID: {task['id']}"
      )

    seen.add(task["id"])

  return tasks


def validate_usage(usage):
  if usage is None:
    return None, None, None

  if not isinstance(usage, dict):
    raise ValueError("usage must be an object or null")

  input_tokens = usage.get("input_tokens")
  output_tokens = usage.get("output_tokens")

  for value in (input_tokens, output_tokens):
    if value is not None:
      if type(value) is not int or value < 0:
        raise ValueError(
          "Token counts must be non-negative integers"
        )

  total = None

  if input_tokens is not None and output_tokens is not None:
    total = input_tokens + output_tokens

  return input_tokens, output_tokens, total


def invoke_agent(command, prompt, timeout):
  """
  Execute the existing agent command.

  Command receives prompt via stdin.

  stdout must be one JSON object.
  stderr is preserved for evidence.
  """

  started = time.perf_counter()

  try:
    process = subprocess.run(
      command,
      input=prompt,
      text=True,
      capture_output=True,
      encoding="utf-8",
      errors="replace",
      timeout=timeout,
      shell=False,
    )

    elapsed = time.perf_counter() - started

  except subprocess.TimeoutExpired as exc:
    return {
      "ok": False,
      "text": "",
      "input_tokens": None,
      "output_tokens": None,
      "total_tokens": None,
      "elapsed_seconds": (
        time.perf_counter() - started
      ),
      "returncode": None,
      "stderr": str(exc),
      "error": "Agent command timed out",
    }

  except OSError as exc:
    return {
      "ok": False,
      "text": "",
      "input_tokens": None,
      "output_tokens": None,
      "total_tokens": None,
      "elapsed_seconds": (
        time.perf_counter() - started
      ),
      "returncode": None,
      "stderr": str(exc),
      "error": "Failed to start agent command",
    }

  result = {
    "ok": False,
    "text": "",
    "input_tokens": None,
    "output_tokens": None,
    "total_tokens": None,
    "elapsed_seconds": elapsed,
    "returncode": process.returncode,
    "stderr": process.stderr,
    "error": None,
  }

  if process.returncode != 0:
    result["error"] = "Agent command returned nonzero"
    return result

  try:
    payload = json.loads(process.stdout)

    if not isinstance(payload, dict):
      raise ValueError("Response must be JSON object")

    text = payload.get("text")

    if not isinstance(text, str):
      raise ValueError("Response text must be string")

    if not text.strip():
      raise ValueError("Response text is empty")

    usage = payload.get("usage")

    inp, out, total = validate_usage(usage)

    result.update({
      "ok": True,
      "text": text,
      "input_tokens": inp,
      "output_tokens": out,
      "total_tokens": total,
    })

  except (ValueError, TypeError) as exc:
    result["error"] = (
      f"Invalid agent JSON response: {exc}"
    )
    result["raw_stdout"] = process.stdout

  return result


def make_prompt(role, task, context=""):
  base = (
    "你正在参与 T586 对照实验。\n"
    "必须完成真实任务，不得虚构测试结果。\n"
    "不得声称运行了未实际执行的命令。\n"
    "不得读取其他实验配置的成果。\n\n"
    f"任务编号：{task['id']}\n"
    f"任务类型：{task['kind']}\n"
    f"任务标题：{task['title']}\n\n"
    f"任务要求：\n{task['prompt']}\n\n"
  )

  if role == "single":
    return (
      base
      + "角色：唯一执行 Agent。\n"
      + "独立完成任务，直接给出最终成果。\n"
    )

  if role == "proposer":
    return (
      base
      + "角色：提案者。\n"
      + "生成完整初稿，并明确证据与限制。\n"
    )

  if role == "critic":
    return (
      base
      + "角色：独立 Critic。\n"
      + "只审查已有成果，不要重写全文。\n"
      + "指出具体问题、证据和最小修复建议。\n"
      + "不得给最终成果打质量分。\n\n"
      + f"待审查成果：\n{context}\n"
    )

  if role == "judge":
    return (
      base
      + "角色：会议裁决者。\n"
      + "综合初稿和 Critic 意见。\n"
      + "裁决必须有理由。\n"
      + "输出最终完整成果。\n"
      + "不得给自己的成果打质量分。\n\n"
      + context
    )

  if role == "revise":
    return (
      base
      + "角色：Writer 修订。\n"
      + "根据 Critic 的具体意见修订初稿。\n"
      + "输出最终完整成果。\n"
      + "不得自行填写质量评分。\n\n"
      + context
    )

  raise ValueError(f"Unknown role: {role}")


def run_config(task, config, command, output_dir, timeout):
  """
  A: single
  B: proposer -> critic -> judge
  C: writer -> critic -> writer revision

  Configurations are sequential by design.
  """

  output_dir.mkdir(parents=True, exist_ok=True)

  stages = []

  def stage(role, context=""):
    prompt = make_prompt(role, task, context)

    index = len(stages) + 1

    prefix = output_dir / f"{index:02d}_{role}"

    save_text(
      str(prefix) + ".prompt.txt",
      prompt,
    )

    result = invoke_agent(command, prompt, timeout)

    save_json(
      str(prefix) + ".result.json",
      result,
    )

    save_text(
      str(prefix) + ".output.md",
      result["text"],
    )

    stages.append({
      "role": role,
      "result": result,
    })

    if not result["ok"]:
      raise RuntimeError(
        f"{role}: {result['error']}"
      )

    return result["text"]

  failure = None
  final_text = ""

  started = time.perf_counter()

  try:
    if config == "A":
      final_text = stage("single")

    elif config == "B":
      proposal = stage("proposer")

      criticism = stage(
        "critic",
        proposal,
      )

      context = (
        "【提案】\n"
        + proposal
        + "\n\n【Critic 意见】\n"
        + criticism
      )

      final_text = stage("judge", context)

    elif config == "C":
      draft = stage("proposer")

      criticism = stage(
        "critic",
        draft,
      )

      context = (
        "【初稿】\n"
        + draft
        + "\n\n【Critic 意见】\n"
        + criticism
      )

      final_text = stage("revise", context)

    else:
      raise ValueError("Unknown configuration")

  except RuntimeError as exc:
    failure = str(exc)

  elapsed = time.perf_counter() - started

  all_results = [s["result"] for s in stages]

  def aggregate(field):
    values = [r[field] for r in all_results]

    if not values:
      return None

    if any(value is None for value in values):
      return None

    return sum(values)

  completed = failure is None

  if completed:
    save_text(
      output_dir / "final.md",
      final_text,
    )

  summary = {
    "task_id": task["id"],
    "task_kind": task["kind"],
    "config": config,
    "completed": completed,
    "error": failure,
    "input_tokens": aggregate("input_tokens"),
    "output_tokens": aggregate("output_tokens"),
    "total_tokens": aggregate("total_tokens"),
    "elapsed_seconds": elapsed,
    "stage_count": len(stages),
    "quality_score": None,
    "critical_failure": None,
    "output_path": (
      str(output_dir / "final.md")
      if completed else None
    ),
  }

  save_json(
    output_dir / "summary.json",
    summary,
  )

  return summary


def write_results_csv(path, results):
  fields = [
    "task_id",
    "task_kind",
    "config",
    "completed",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "elapsed_seconds",
    "quality_score",
    "critical_failure",
    "error",
    "output_path",
  ]

  with Path(path).open(
    "w",
    newline="",
    encoding="utf-8-sig",
  ) as handle:

    writer = csv.DictWriter(
      handle,
      fieldnames=fields,
      extrasaction="ignore",
    )

    writer.writeheader()

    for row in results:
      writer.writerow(row)


def make_scores_template(path, results):
  fields = [
    "task_id",
    "config",
    "correctness",
    "completeness",
    "evidence",
    "maintainability",
    "constraints",
    "critical_failure",
    "reviewer",
    "notes",
  ]

  with Path(path).open(
    "w",
    newline="",
    encoding="utf-8-sig",
  ) as handle:

    writer = csv.DictWriter(
      handle,
      fieldnames=fields,
    )

    writer.writeheader()

    for result in results:
      if not result["completed"]:
        continue

      writer.writerow({
        "task_id": result["task_id"],
        "config": result["config"],
        "correctness": "",
        "completeness": "",
        "evidence": "",
        "maintainability": "",
        "constraints": "",
        "critical_failure": "",
        "reviewer": "",
        "notes": "",
      })


def load_scores(path):
  scores = {}

  with Path(path).open(
    "r",
    newline="",
    encoding="utf-8-sig",
  ) as handle:

    reader = csv.DictReader(handle)

    for row in reader:
      task_id = row["task_id"].strip()
      config = row["config"].strip()

      if config not in CONFIGS:
        raise ValueError(
          f"Invalid score config: {config}"
        )

      key = (task_id, config)

      if key in scores:
        raise ValueError(
          f"Duplicate score: {key}"
        )

      reviewer = row["reviewer"].strip()

      if not reviewer:
        raise ValueError(
          f"Missing human reviewer: {key}"
        )

      total = 0

      for field in SCORE_FIELDS:
        value = float(row[field])

        if not (
          0 <= value <= SCORE_MAX[field]
        ):
          raise ValueError(
            f"Score outside range: "
            f"{key} {field}"
          )

        total += value

      failure_raw = (
        row["critical_failure"]
        .strip()
        .lower()
      )

      if failure_raw not in ("true", "false"):
        raise ValueError(
          f"critical_failure must be true/false: "
          f"{key}"
        )

      scores[key] = {
        "total": total,
        "critical_failure": (
          failure_raw == "true"
        ),
        "reviewer": reviewer,
        "notes": row.get("notes", ""),
      }

  return scores


def write_report(run_dir, scores_path):
  results = load_json(
    run_dir / "results.json"
  )

  scores = load_scores(scores_path)

  for row in results:
    key = (
      row["task_id"],
      row["config"],
    )

    if key in scores:
      row["quality_score"] = scores[key]["total"]
      row["critical_failure"] = (
        scores[key]["critical_failure"]
      )

  save_json(
    run_dir / "scored_results.json",
    results,
  )

  write_results_csv(
    run_dir / "scored_results.csv",
    results,
  )

  lines = [
    "# T586 实验结果",
    "",
    "说明：质量分来自独立人工评分文件。",
    "缺失数据不参与自动裁决。",
    "",
    "|任务|配置|总 token|耗时(s)|质量分|关键失败|",
    "|---|---|---:|---:|---:|---|",
  ]

  for row in results:
    def show(value):
      if value is None:
        return "未实测"
      return str(value)

    lines.append(
      "|"
      + "|".join([
        row["task_id"],
        row["config"],
        show(row["total_tokens"]),
        show(row["elapsed_seconds"]),
        show(row["quality_score"]),
        show(row["critical_failure"]),
      ])
      + "|"
    )

  lines += [
    "",
    "## 裁决",
    "",
    "默认不批准制度变更。",
    "必须先明确实际现行配置。",
    "候选配置需在相同任务 eval 中质量不下降，",
    "且不得新增关键验收失败。",
    "质量门槛通过后，才比较 token 与耗时。",
    "",
  ]

  save_text(
    run_dir / "report.md",
    "\n".join(lines),
  )


def command_init(args):
  example = {
    "tasks": [
      {
        "id": "T1",
        "kind": "document",
        "title": "待填写的真实文档任务",
        "prompt": "REPLACE_WITH_REAL_TASK",
      },
      {
        "id": "T2",
        "kind": "code",
        "title": "待填写的真实代码任务",
        "prompt": "REPLACE_WITH_REAL_TASK",
      },
      {
        "id": "T3",
        "kind": "diagnosis",
        "title": "待填写的真实排查任务",
        "prompt": "REPLACE_WITH_REAL_TASK",
      },
    ]
  }

  path = Path(args.output)

  if path.exists():
    raise FileExistsError(
      f"Refusing to overwrite: {path}"
    )

  save_json(path, example)

  print(f"Created task template: {path}")
  print("Replace placeholders with real tasks.")


def command_run(args):
  tasks = validate_tasks(
    load_json(args.tasks)
  )

  for task in tasks:
    if "REPLACE_WITH_REAL_TASK" in task["prompt"]:
      raise ValueError(
        f"Task not initialized: {task['id']}"
      )

  command = shlex.split(
    args.agent_cmd,
    posix=(sys.platform != "win32"),
  )

  if not command:
    raise ValueError("Empty agent command")

  run_id = (
    datetime.now(timezone.utc).strftime(
      "%Y%m%dT%H%M%SZ"
    )
    + "-"
    + uuid.uuid4().hex[:8]
  )

  run_dir = Path(args.output_root) / run_id

  run_dir.mkdir(
    parents=True,
    exist_ok=False,
  )

  save_json(
    run_dir / "manifest.json",
    {
      "run_id": run_id,
      "created_at": utc_now(),
      "task_file": args.tasks,
      "agent_command": command,
      "timeout": args.timeout,
      "seed": args.seed,
      "model": args.model,
      "status": "started",
    },
  )

  save_json(
    run_dir / "tasks_snapshot.json",
    {"tasks": tasks},
  )

  combinations = [
    (task, config)
    for task in tasks
    for config in CONFIGS
  ]

  rng = random.Random(args.seed)
  rng.shuffle(combinations)

  results = []

  for task, config in combinations:
    print(
      f"Running {task['id']} / {config}",
      flush=True,
    )

    output_dir = (
      run_dir
      / task["id"]
      / config
    )

    summary = run_config(
      task,
      config,
      command,
      output_dir,
      args.timeout,
    )

    results.append(summary)

    save_json(
      run_dir / "results.json",
      results,
    )

    write_results_csv(
      run_dir / "results.csv",
      results,
    )

  make_scores_template(
    run_dir / "scores_template.csv",
    results,
  )

  manifest = load_json(
    run_dir / "manifest.json"
  )

  manifest["finished_at"] = utc_now()
  manifest["status"] = "finished"

  save_json(
    run_dir / "manifest.json",
    manifest,
  )

  print(f"Results: {run_dir}")
  print("Human scoring is required.")
  print("No scores were generated automatically.")


def command_report(args):
  run_dir = Path(args.run_dir)

  write_report(
    run_dir,
    args.scores,
  )

  print(
    f"Report: {run_dir / 'report.md'}"
  )


def main():
  parser = argparse.ArgumentParser(
    description=(
      "T586 controlled Agent comparison"
    )
  )

  sub = parser.add_subparsers(
    dest="command",
    required=True,
  )

  init_parser = sub.add_parser("init")

  init_parser.add_argument(
    "--output",
    default="team/ops/t586_tasks.json",
  )

  init_parser.set_defaults(
    func=command_init
  )

  run_parser = sub.add_parser("run")

  run_parser.add_argument(
    "--tasks",
    required=True,
  )

  run_parser.add_argument(
    "--agent-cmd",
    required=True,
  )

  run_parser.add_argument(
    "--model",
    default="existing-model-tier",
  )

  run_parser.add_argument(
    "--output-root",
    default=str(DEFAULT_ROOT),
  )

  run_parser.add_argument(
    "--timeout",
    type=int,
    default=600,
  )

  run_parser.add_argument(
    "--seed",
    type=int,
    default=586,
  )

  run_parser.set_defaults(
    func=command_run
  )

  report_parser = sub.add_parser("report")

  report_parser.add_argument(
    "--run-dir",
    required=True,
  )

  report_parser.add_argument(
    "--scores",
    required=True,
  )

  report_parser.set_defaults(
    func=command_report
  )

  args = parser.parse_args()

  try:
    args.func(args)

  except (
    ValueError,
    OSError,
    json.JSONDecodeError,
  ) as exc:
    print(
      f"ERROR: {exc}",
      file=sys.stderr,
    )
    sys.exit(1)


if __name__ == "__main__":
  main()
