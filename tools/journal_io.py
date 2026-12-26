# -*- coding: utf-8 -*-
"""journal.jsonl 的唯一安全写入/读取/修复入口（T551）。

背景：团队有十几个模块各自 `open(..., "a")` 往同一个 journal.jsonl 追加长行，
多进程并发时在 Windows 上会出现字节交错，产生"半行 JSON"坏行
（2026-12-26 实测 12094 行里有 20 行不可解析，形如 `b'"}'`、`b'\\x80\\x82"}'`）。

本模块做三件事：
  1. `append()`：拿独占锁 + `O_APPEND` 单次 `os.write` 写完整一行，保证行不被拆开；
  2. `iter_events()`：容错读取，坏行跳过并计数，不因为一行坏掉就读不出后面的事件；
  3. `repair()`：备份 → 剔除坏行 → 原子替换，坏行原文另存取证。

CLI：
    python journal_io.py stats  [--path <journal.jsonl>]
    python journal_io.py repair [--path <journal.jsonl>]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator

DEFAULT_PATH = Path(__file__).resolve().parent / "logs" / "journal.jsonl"
_O_BINARY = getattr(os, "O_BINARY", 0)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------ 锁
def _lock_ex(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        for _ in range(600):  # 最多等 60s
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                time.sleep(0.1)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # 兜底：阻塞式
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------ 写
def append(path: Path | str = DEFAULT_PATH, event: str = "", ts: str | None = None, **kw) -> None:
    """原子追加一行事件；行内容与历史格式一致（ts / event / 其余字段）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": ts or now(), "event": event, **kw}, ensure_ascii=False) + "\n"
    data = line.encode("utf-8")
    lock_path = p.with_name(p.name + ".lock")
    lfd = os.open(lock_path, os.O_CREAT | os.O_RDWR | _O_BINARY, 0o644)
    try:
        _lock_ex(lfd)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND | _O_BINARY, 0o644)
        try:
            written = os.write(fd, data)
            if written != len(data):  # 短写：补写剩余（极少见，但别吞掉）
                rest = memoryview(data)[written:]
                while rest:
                    n = os.write(fd, bytes(rest))
                    rest = rest[n:]
        finally:
            os.close(fd)
    finally:
        _unlock(lfd)
        os.close(lfd)


# ------------------------------------------------------------------ 读
def iter_events(path: Path | str = DEFAULT_PATH, *, on_bad=None) -> Iterator[dict]:
    """容错逐行读取；坏行交给 on_bad(lineno, raw) 后跳过。"""
    p = Path(path)
    if not p.exists():
        return
    with p.open("rb") as f:
        for lineno, raw in enumerate(f, 1):
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s.decode("utf-8"))
            except Exception:  # noqa: BLE001
                if on_bad is not None:
                    on_bad(lineno, s)
                continue
            if isinstance(obj, dict):
                yield obj
            elif on_bad is not None:
                on_bad(lineno, s)


def stats(path: Path | str = DEFAULT_PATH) -> dict:
    bad: list[tuple[int, str]] = []

    def _bad(lineno, raw):
        bad.append((lineno, raw[:200].decode("utf-8", "replace")))

    good = sum(1 for _ in iter_events(path, on_bad=_bad))
    return {"path": str(path), "good": good, "bad": len(bad), "bad_samples": bad[:5]}


# ------------------------------------------------------------------ 修
def repair(path: Path | str = DEFAULT_PATH, *, keep_backup: bool = True) -> dict:
    """剔除坏行并原子替换；坏行原文另存 .bad-<时间戳>.log 供取证。"""
    p = Path(path)
    raw = p.read_bytes()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if keep_backup:
        (p.with_name(p.name + f".bak-{stamp}")).write_bytes(raw)

    lines = raw.split(b"\n")
    good_bytes: list[bytes] = []
    bad_lines: list[bytes] = []
    for ln in lines:
        s = ln.strip(b"\r").strip()
        if not s:
            continue
        try:
            obj = json.loads(s.decode("utf-8"))
        except Exception:  # noqa: BLE001
            bad_lines.append(s)
            continue
        if isinstance(obj, dict):
            good_bytes.append(s)
        else:
            bad_lines.append(s)

    tmp = p.with_name(p.name + ".tmp")
    with tmp.open("wb") as f:
        f.write(b"\n".join(good_bytes) + (b"\n" if good_bytes else b""))
    os.replace(tmp, p)

    if bad_lines:
        (p.with_name(p.name + f".bad-{stamp}.log")).write_bytes(b"\n".join(bad_lines) + b"\n")
    return {"path": str(p), "kept": len(good_bytes), "dropped": len(bad_lines), "stamp": stamp}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="journal.jsonl 安全写入与修复")
    ap.add_argument("action", choices=["stats", "repair"])
    ap.add_argument("--path", default=str(DEFAULT_PATH))
    args = ap.parse_args(argv)

    if args.action == "stats":
        print(json.dumps(stats(args.path), ensure_ascii=False, indent=1))
        return 0
    res = repair(args.path)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["dropped"] >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
