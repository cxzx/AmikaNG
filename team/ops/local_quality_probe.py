import argparse
import json
import time
import urllib.request
from pathlib import Path

MODELS = {
  "deepseek-local-1": "http://127.0.0.1:8091/v1/chat/completions",
  "deepseek-local-2": "http://127.0.0.1:8092/v1/chat/completions",
  "deepseek-local-3": "http://127.0.0.1:8093/v1/chat/completions",
}


def request_model(model, prompt, timeout=120):
  payload = {
    "model": model,
    "messages": [
      {
        "role": "system",
        "content": (
          "只给结论。"
          "不得编造文件、路径、命令或执行结果。"
          "信息不足时明确说明。"
        ),
      },
      {"role": "user", "content": prompt},
    ],
    "temperature": 0,
    "stream": False,
  }

  data = json.dumps(payload).encode("utf-8")

  req = urllib.request.Request(
    MODELS[model],
    data=data,
    headers={"Content-Type": "application/json"},
    method="POST",
  )

  start = time.perf_counter()

  with urllib.request.urlopen(req, timeout=timeout) as response:
    result = json.load(response)

  elapsed = time.perf_counter() - start

  text = result["choices"][0]["message"]["content"]

  usage = result.get("usage") or {}
  tokens = usage.get("completion_tokens")

  return {
    "model": model,
    "output": text,
    "elapsed_seconds": elapsed,
    "completion_tokens": tokens,
    "tokens_per_second": (
      tokens / elapsed
      if isinstance(tokens, (int, float)) and elapsed > 0
      else None
    ),
    "raw_response": result,
  }


def main():
  parser = argparse.ArgumentParser()
  parser.add_argument("--board", default="team/board.json")
  parser.add_argument("--samples", type=int, default=30)
  parser.add_argument(
    "--output",
    default="team/ops/local_quality_results.json",
  )
  args = parser.parse_args()

  board = json.loads(
    Path(args.board).read_text(encoding="utf-8")
  )

  print("Board loaded.")
  print("Top-level type:", type(board).__name__)
  print("Requested samples:", args.samples)
  print("Available models:", list(MODELS))

  raise SystemExit(
    "需要依据真实 board.json 结构实现任务筛选、"
    "分层抽样、90 次请求及评分。"
  )


if __name__ == "__main__":
  main()
