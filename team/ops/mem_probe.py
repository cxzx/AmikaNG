#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
T603 - Three-slot memory probe.

Default:
  interval: 10 seconds
  duration: 300 seconds
  samples: 31

Outputs:
  team/outbox/mem_probe.csv
  team/outbox/mem_probe.json

Dependencies:
  psutil

Optional:
  nvidia-smi
"""

import argparse
import csv
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil


ROOT = Path(__file__).resolve().parents[2]
OUTBOX = ROOT / "team" / "outbox"

DEFAULT_PORTS = [8090, 8091, 8092]


def timestamp():
  return datetime.now(timezone.utc).isoformat()


def get_processes_by_port(port):
  pids = set()

  for conn in psutil.net_connections(kind="inet"):
    if conn.laddr and conn.laddr.port == port:
      if conn.pid is not None:
        pids.add(conn.pid)

  return pids


def process_memory(port):
  working_set = 0
  private_bytes = 0
  process_count = 0

  for pid in get_processes_by_port(port):
    try:
      process = psutil.Process(pid)

      info = process.memory_info()

      working_set += info.rss

      # Windows private bytes
      private_bytes += getattr(
        info,
        "private",
        getattr(info, "uss", 0)
      )

      process_count += 1

    except (
      psutil.NoSuchProcess,
      psutil.AccessDenied,
      psutil.ZombieProcess,
    ):
      continue

  return {
    "working_set_mb": round(
      working_set / 1024**2, 2
    ),
    "private_bytes_mb": round(
      private_bytes / 1024**2, 2
    ),
    "process_count": process_count,
  }


def system_memory():
  vm = psutil.virtual_memory()
  swap = psutil.swap_memory()

  return {
    "available_ram_mb": round(
      vm.available / 1024**2, 2
    ),
    "swap_used_mb": round(
      swap.used / 1024**2, 2
    ),
  }


def gpu_memory():
  try:
    result = subprocess.run(
      [
        "nvidia-smi",
        "--query-gpu=memory.used",
        "--format=csv,noheader,nounits",
      ],
      capture_output=True,
      text=True,
      timeout=5,
      check=True,
    )

    values = [
      int(line.strip())
      for line in result.stdout.splitlines()
      if line.strip()
    ]

    return sum(values) if values else None

  except (
    FileNotFoundError,
    subprocess.SubprocessError,
    ValueError,
  ):
    return None


def collect_sample(index, ports):
  sample = {
    "sample": index,
    "timestamp": timestamp(),
  }

  for port in ports:
    data = process_memory(port)

    prefix = f"port_{port}"

    for key, value in data.items():
      sample[f"{prefix}_{key}"] = value

  sample.update(system_memory())

  sample["gpu_used_mb"] = gpu_memory()

  return sample


def save_csv(samples, path):
  if not samples:
    return

  with path.open(
    "w",
    newline="",
    encoding="utf-8",
  ) as file:
    writer = csv.DictWriter(
      file,
      fieldnames=list(samples[0].keys()),
    )

    writer.writeheader()
    writer.writerows(samples)


def save_json(samples, path, config):
  payload = {
    "config": config,
    "samples": samples,
  }

  with path.open(
    "w",
    encoding="utf-8",
  ) as file:
    json.dump(
      payload,
      file,
      ensure_ascii=False,
      indent=2,
    )


def main():
  parser = argparse.ArgumentParser(
    description="T603 three-slot memory sampling"
  )

  parser.add_argument(
    "--interval",
    type=float,
    default=10,
  )

  parser.add_argument(
    "--duration",
    type=float,
    default=300,
  )

  parser.add_argument(
    "--ports",
    type=int,
    nargs=3,
    default=DEFAULT_PORTS,
  )

  parser.add_argument(
    "--outdir",
    type=Path,
    default=OUTBOX,
  )

  args = parser.parse_args()

  if args.interval <= 0:
    parser.error("--interval must be positive")

  if args.duration < 0:
    parser.error("--duration must be non-negative")

  if len(set(args.ports)) != 3:
    parser.error("--ports must contain three distinct ports")

  args.outdir.mkdir(
    parents=True,
    exist_ok=True,
  )

  sample_count = (
    int(args.duration / args.interval) + 1
  )

  config = {
    "interval_seconds": args.interval,
    "duration_seconds": args.duration,
    "sample_count": sample_count,
    "ports": args.ports,
    "started_at": timestamp(),
  }

  samples = []

  csv_path = args.outdir / "mem_probe.csv"
  json_path = args.outdir / "mem_probe.json"

  print(
    f"[T603] Starting memory probe: "
    f"{sample_count} samples"
  )

  start = time.monotonic()

  try:
    for index in range(sample_count):
      target = start + index * args.interval

      delay = target - time.monotonic()

      if delay > 0:
        time.sleep(delay)

      sample = collect_sample(
        index,
        args.ports,
      )

      samples.append(sample)

      print(
        f"[{index + 1}/{sample_count}] "
        f"RAM available: "
        f"{sample['available_ram_mb']} MB; "
        f"GPU: {sample['gpu_used_mb']} MB",
        flush=True,
      )

  except KeyboardInterrupt:
    print("[T603] Interrupted; saving samples.")

  finally:
    config["finished_at"] = timestamp()
    config["collected_samples"] = len(samples)

    save_csv(samples, csv_path)
    save_json(samples, json_path, config)

    print(f"[T603] CSV: {csv_path}")
    print(f"[T603] JSON: {json_path}")


if __name__ == "__main__":
  main()
