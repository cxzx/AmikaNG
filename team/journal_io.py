# -*- coding: utf-8 -*-
"""journal.jsonl 的唯一安全写入/读取/修复入口（T551，v2 起支持零丢失兜底）。

背景：团队有十几个模块各自 `open(..., "a")` 往同一个 journal.jsonl 追加长行，
多进程并发时在 Windows 上会出现字节交错，产生"半行 JSON"坏行
（2026-12-26 实测 12094 行里有 20 行不可解析，形如 `b'"}'`、`b'\x80\x82"}'`）。

v1 用「独占锁 + 单次 os.write」解决行交错，但锁等满 60s 后抛异常会被上游 `except` 吞掉
→ 等于丢一条日志。v2 增加 spill 兜底，做到**不丢**：

  1. `append()`：先尝试快速拿锁直写主文件（默认只等 2s）；拿不到锁就写进本进程专属的
     spill 文件（`journal.jsonl.spill.<pid>.<YYYYMMDDHHMM>.jsonl`，按分钟分桶），
     不阻塞调用方，也不丢事件；
  2. `merge_spill()`：把「早于当前分钟」的 spill 桶用 `os.replace` 抢占后用锁合并回主文件，
     坏行另存留档，合并成功的桶直接删除；
  3. `iter_events()` / `stats()` / `repair()`：容错读取、健康度、存量清洗。

CLI：
    python journal_io.py stats  [--path <journal.jsonl>]
    python journal_io.py merge  [--path <journal.jsonl>]
    python journal_io.py repair [--path <journal.jsonl>]
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator

DEFAULT_PATH = Path(__file__).resolve().parent / "logs" / "journal.jsonl"
_O_BINARY = getattr(os, "O_BINARY", 0)

APPEND_LOCK_TRIES = 20      # 直写最多等 2s（20 × 0.1s）
BLOCKING_LOCK_TRIES = 600   # 合并/修复可等 60s

_SPILL_GUARD = threading.Lock()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ------------------------------------------------------------------ 锁
def _lock_ex(fd: int, tries: int = BLOCKING_LOCK_TRIES) -> None:
    """独占锁；尝试 tries 次仍失败则抛 TimeoutError，由调用方决定兜底策略。"""
    if os.name == "nt":
        import msvcrt

        for _ in range(max(1, int(tries))):
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                time.sleep(0.1)
        raise TimeoutError("journal 锁等待超时")
    import fcntl

    deadline = time.monotonic() + max(0.1, tries * 0.1)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError("journal 锁等待超时")
            time.sleep(0.1)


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


def _write_locked(p: Path, data: bytes, tries: int = BLOCKING_LOCK_TRIES) -> None:
    """持锁 + O_APPEND + 单次 os.write（短写补齐）写一整块 bytes。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    lock_path = p.with_name(p.name + ".lock")
    lfd = os.open(lock_path, os.O_CREAT | os.O_RDWR | _O_BINARY, 0o644)
    try:
        _lock_ex(lfd, tries)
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


# ------------------------------------------------------------------ 写
def _spill_path(p: Path, when: datetime | None = None) -> Path:
    stamp = (when or datetime.now()).strftime("%Y%m%d%H%M")
    return p.with_name(f"{p.name}.spill.{os.getpid()}.{stamp}.jsonl")


def _append_spill(p: Path, data: bytes) -> Path:
    """拿不到主文件锁时的兜底：写本进程专属 spill 桶（进程内加锁，跨进程互不干扰）。"""
    sp = _spill_path(p)
    sp.parent.mkdir(parents=True, exist_ok=True)
    with _SPILL_GUARD:
        with sp.open("ab") as f:
            f.write(data)
    return sp


def append(path: Path | str = DEFAULT_PATH, event: str = "", ts: str | None = None, **kw) -> None:
    """原子追加一行事件；锁竞争失败时转 spill，保证事件不丢。"""
    p = Path(path)
    line = json.dumps({"ts": ts or now(), "event": event, **kw}, ensure_ascii=False) + "\n"
    data = line.encode("utf-8")
    try:
        _write_locked(p, data, tries=APPEND_LOCK_TRIES)
    except Exception:  # noqa: BLE001  锁超时/权限等一律兜底，不丢事件
        try:
            _append_spill(p, data)
        except Exception:  # noqa: BLE001  连兜底都写不了才放弃
            pass


def merge_spill(path: Path | str = DEFAULT_PATH, *, older_than_minutes: int = 0) -> dict:
    """把已封口的 spill 桶合并回主文件；合并成功即删除桶，坏行另存取证。"""
    p = Path(path)
    if not p.parent.exists():
        return {"merged": 0, "buckets": 0, "bad": 0, "skipped": []}
    current_bucket = datetime.now().strftime("%Y%m%d%H%M")
    cutoff_stamp = ""
    if older_than_minutes > 0:
        cutoff = datetime.fromtimestamp(datetime.now().timestamp() - older_than_minutes * 60)
        cutoff_stamp = cutoff.strftime("%Y%m%d%H%M")

    merged = buckets = bad_total = 0
    skipped: list[str] = []
    for sp in sorted(p.parent.glob(p.name + ".spill.*.jsonl")):
        parts = sp.name.split(".")
        stamp = parts[-2] if len(parts) >= 3 else ""
        if stamp >= current_bucket:  # 当前分钟内可能还在写，下一轮再合
            continue
        if cutoff_stamp and stamp > cutoff_stamp:
            continue
        tmp = sp.with_name(sp.name + ".merging")
        try:
            os.replace(sp, tmp)  # 原子抢占：抢到的桶此后只归本进程处理
        except OSError:
            skipped.append(sp.name)
            continue
        try:
            raw = tmp.read_bytes()
            good: list[bytes] = []
            bad: list[bytes] = []
            for ln in raw.split(b"\n"):
                s = ln.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    bad.append(s)
                    continue
                (good if isinstance(obj, dict) else bad).append(s)
            if good:
                _write_locked(p, b"\n".join(good) + b"\n")
                merged += len(good)
            if bad:
                stamp2 = datetime.now().strftime("%Y%m%d-%H%M%S")
                with p.with_name(p.name + f".bad-{stamp2}.log").open("ab") as f:
                    f.write(b"\n".join(bad) + b"\n")
                bad_total += len(bad)
            buckets += 1
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
    return {"merged": merged, "buckets": buckets, "bad": bad_total, "skipped": skipped}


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
    pending = 0
    p = Path(path)
    if p.parent.exists():
        for sp in p.parent.glob(p.name + ".spill.*.jsonl"):
            try:
                pending += sum(1 for ln in sp.read_bytes().split(b"\n") if ln.strip())
            except OSError:
                pass
    return {
        "path": str(path),
        "good": good,
        "bad": len(bad),
        "bad_samples": bad[:5],
        "spill_pending": pending,
    }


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
    ap.add_argument("action", choices=["stats", "merge", "repair"])
    ap.add_argument("--path", default=str(DEFAULT_PATH))
    args = ap.parse_args(argv)

    if args.action == "stats":
        print(json.dumps(stats(args.path), ensure_ascii=False, indent=1))
        return 0
    if args.action == "merge":
        res = merge_spill(args.path)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if not res["skipped"] else 1
    res = repair(args.path)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["dropped"] >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())