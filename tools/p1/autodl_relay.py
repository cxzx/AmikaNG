# -*- coding: utf-8 -*-
"""AutoDL GPU 接力守护（B 路线，驱动可放云主机，零本机占用）。

前置：用户在 AutoDL 支付宝充值并创建 4090 按量实例，把 SSH 命令/密码存入
私有文件 ~/.config/amika/autodl_cred（host/port/user/password），并设定时关机兜底。
子命令：
  push   scp 上传 kit + 接力检查点 + 语料到实例 ~/p1
  run    ssh nohup 起 GPU 续训（--max-hours 封顶，到点 kill 训练并回收）
  pull   scp 回收 ckpt/best.npz/日志到本机 out
  stop   ssh 关机（按量停机不计费）
依赖：paramiko（pydeps / pip）。预算闸：默认 --max-hours 6（4090≈12 元/会话）。
"""
import argparse
import os
import sys
import time
from pathlib import Path

CFG = Path.home() / ".config" / "amika"
CRED = CFG / "autodl_cred"
OUT = Path(os.environ.get("AUTODL_OUT", str(Path.home() / "autodl_out")))


def cred():
    d = {}
    for line in CRED.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def conn():
    import paramiko
    c = cred()
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(c["host"], port=int(c.get("port", 22)), username=c.get("user", "root"),
                password=c["password"], timeout=30)
    return cli


def sh(cli, cmd, timeout=60):
    _, o, e = cli.exec_command(cmd, timeout=timeout)
    return o.read().decode() + e.read().decode()


def cmd_push(a):
    cli = conn()
    sftp = cli.open_sftp()
    sh(cli, "mkdir -p ~/p1/ckpt")
    kit = Path(a.kit)
    for n in ["model.py", "train.py", "convert.py", "p1.json", "seed_corpus.jsonl", "eval_gate.jsonl", "requirements.txt"]:
        f = kit / n
        if f.is_file():
            sftp.put(str(f), f"/root/p1/{n}")
    if a.ckpt and Path(a.ckpt).is_file():
        sftp.put(a.ckpt, "/root/p1/ckpt/best.pt")
    print("PUSH_OK", flush=True)
    cli.close()
    return 0


def cmd_run(a):
    cli = conn()
    sh(cli, "pip install -q 'tokenizers<1.0'")
    resume = "--resume /root/p1/ckpt/best.pt" if a.resume else ""
    cmd = (f"cd /root/p1 && nohup python train.py --corpus seed_corpus.jsonl --config p1.json "
           f"--eval-gate eval_gate.jsonl --ckpt-dir /root/p1/ckpt --steps {a.steps} "
           f"--batch {a.batch} --accum {a.accum} --save-every 300 --device cuda {resume} "
           f"> /root/p1/train.log 2>&1 &")
    sh(cli, cmd)
    deadline = time.time() + a.max_hours * 3600
    while time.time() < deadline:
        time.sleep(60)
        log = sh(cli, "tail -c 800 /root/p1/train.log")
        print(log[-400:], flush=True)
        if '"done": true' in log:
            break
    sh(cli, "pkill -f 'train.py --corpus' || true")
    print("SESSION_END", flush=True)
    cli.close()
    return 0


def cmd_pull(a):
    cli = conn()
    sftp = cli.open_sftp()
    OUT.mkdir(parents=True, exist_ok=True)
    sh(cli, "cd /root/p1 && python convert.py to_npz ckpt/best.pt ckpt/best.npz || true")
    for n in ["best.pt", "last.pt", "best.npz", "tokenizer.json", "train.log"]:
        try:
            sftp.get(f"/root/p1/ckpt/{n}" if n != "train.log" else "/root/p1/train.log", str(OUT / n))
            print("SAVED", n, flush=True)
        except Exception as e:
            print("MISS", n, e, flush=True)
    cli.close()
    return 0


def cmd_stop(a):
    cli = conn()
    print(sh(cli, "shutdown -h now || poweroff || true"), flush=True)
    cli.close()
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pu = sub.add_parser("push")
    pu.add_argument("--kit", required=True)
    pu.add_argument("--ckpt", default="")
    ru = sub.add_parser("run")
    ru.add_argument("--steps", type=int, default=6000)
    ru.add_argument("--batch", type=int, default=16)
    ru.add_argument("--accum", type=int, default=2)
    ru.add_argument("--max-hours", type=float, default=6.0)
    ru.add_argument("--resume", action="store_true")
    pl = sub.add_parser("pull")
    sub.add_parser("stop")
    a = ap.parse_args()
    return {"push": cmd_push, "run": cmd_run, "pull": cmd_pull, "stop": cmd_stop}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())