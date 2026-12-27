#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · 通道健康与自动切回（v2）

问题：主通道（Copilot 订阅 / DeepSeek 网页版登录态）挂掉时任务掉到备用（本机超模、付费 API）；
恢复后如果不主动切回，团队会一直用备用跑。

v2 相对 v1 修的真实故障：v1 用 ThreadPoolExecutor 并发探活，某条通道 socket 半死时
线程卡住不返回，整轮探活被拖死（channels.json 停在 20:28:25 不再刷新）。
v2 改成「每条通道独立 daemon 线程 + 硬超时 join」，卡死的探针直接丢弃，不影响整轮。

规则：
- 成功 1 次立即判活（切回要快）；连续 3 次失败才判死（避免网关排队时误杀）。
- 每轮结果写 channels.json，调度器每次派活前读它决定候选顺序，不重启就生效。
- 状态翻转写 journal(channel_switch)，可查「何时切回主通道」。
- 状态文件超过 240s 未刷新视为不可信，退回静态优先级，不跳过任何通道。

用法：
  python channel_health.py check            # 单次探测并打印
  python channel_health.py watch            # 常驻（默认 45s）
  python channel_health.py order            # 打印当前派活顺序
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
STATE = TEAM / "channels.json"
LOGS = TEAM / "logs"
JOURNAL = LOGS / "journal.jsonl"
WLOG = LOGS / "channel_watch.log"
GATEWAY = "http://127.0.0.1:5800/v1/chat/completions"

# 每条通道各自探活：Copilot 订阅、本机超模、DeepSeek 网页版（清洗后放行）、
# GLM 两条线、Kimi（muchenyun 独立密钥/独立分组，单独算一条通道）。
# 2026-12-25 教训：把 copilot 放进每 120s 的探活里，等于每两分钟往老板的
# Copilot 账号新建一个会话（他的历史里已经堆满「回复 ok」），微软按账号限流后
# 连他本人打开 Copilot 都提示「我们暂时无法响应这么多请求」。
# 所以 copilot 不再主动探活：只靠真实调用的结果回灌（note()）翻状态。
PREFERRED = ["amika-super-1", "deepseek-web-reasoner",
             "glm-5.3", "kimi-k3.2-flash"]

# Copilot 订阅下的具体模型共用一条登录态：家族里任一模型探活失败，
# 等价于 copilot 这条通道挂了。这里把它们都映射到 copilot 的健康状态。
ALIAS = {
    "copilot": "copilot",
    "claude-opus-5.5": "copilot",
    "claude-sonnet-5.5": "copilot",
    "claude-fable-5": "copilot",
    "gpt-6.2-sol": "copilot",
    "gpt-6.1-sol": "copilot",
    "deepseek-web-chat": "deepseek-web-chat",
    "deepseek-web-reasoner": "deepseek-web-reasoner",
    "amika-super-1": "amika-super-1",
    # GLM 与 Kimi 各自独立，不并到别的家族
    "glm-5.3": "glm-5.3",
    "glm-5.3-flash": "glm-5.3",
    "kimi-k3.2-flash": "kimi-k3.2-flash",
}



def _fresh_real(c: dict, sec: float) -> bool:
    """近 sec 秒内有过真实成功调用 → 通道实际是活的（探针可能被负载打挂）。"""
    lr = (c or {}).get("last_real") or ""
    if not lr:
        return False
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return (datetime.now() - datetime.strptime(lr, fmt)).total_seconds() < sec
        except Exception:
            continue
    return False


def _key(model: str) -> str:
    return ALIAS.get(model, model)
PROBE_PROMPT = "回复 ok 两个字符"
PROBE_TIMEOUT = 40      # 单条探针的 socket 超时（本机 8 并发长任务时 18s 会误判全死）
PROBE_HARD = 55         # 单条探针的硬上限（卡死就丢弃；须 > PROBE_TIMEOUT）
INTERVAL = 45
FAIL_TO_DEAD = 3
STALE_SEC = 240
LOCK_PORT = 5897


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with WLOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"channels": {}, "updated": ""}


def save(d: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE)


def _probe_once(model: str) -> tuple[bool, float, str]:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": PROBE_PROMPT}],
                       "max_tokens": 8}).encode("utf-8")
    req = urllib.request.Request(GATEWAY, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        msg = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        if not str(msg).strip():
            return False, time.time() - t0, "空回复"
        return True, time.time() - t0, ""
    except Exception as exc:  # noqa: BLE001
        return False, time.time() - t0, str(exc)[:120]


def probe(model: str, hard: float = PROBE_HARD) -> tuple[bool, float, str]:
    """带硬上限的探针：卡住的线程直接丢弃，绝不拖住整轮。"""
    box: dict = {}

    def run() -> None:
        box["v"] = _probe_once(model)

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(hard)
    if "v" not in box:
        return False, hard, "硬超时(线程卡死)"
    return box["v"]


def _stale(st: dict) -> bool:
    try:
        t = datetime.strptime(st.get("updated", ""), "%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return True
    return (datetime.now() - t).total_seconds() > STALE_SEC


def chans_now() -> dict:
    return load().get("channels") or {}


def _real_fresh(c: dict, sec: int = 120) -> bool:
    ts = c.get("last_real")
    if not ts:
        return False
    try:
        t = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return (datetime.now() - t).total_seconds() <= sec

def check(models: list[str] | None = None) -> dict:
    st = load()
    chans = st.get("channels") or {}
    targets = models or PREFERRED
    if not models:
        # 最近 120s 内有真实调用结果的通道不必再探，避免满负载下探针误判又占 CPU
        fresh = [m for m in targets if _real_fresh(chans_now().get(m) or {})]
        skip = [m for m in targets if m in fresh]
        if skip:
            targets = [m for m in targets if m not in skip]
            log("跳过已有真实结果的通道：" + ", ".join(skip))
        if not targets:
            return load()
    results: dict[str, tuple[bool, float, str]] = {}
    threads = []
    boxes: dict[str, dict] = {m: {} for m in targets}

    def run(m: str) -> None:
        boxes[m]["v"] = _probe_once(m)

    for m in targets:
        th = threading.Thread(target=run, args=(m,), daemon=True)
        th.start()
        threads.append((m, th))
    t0 = time.time()
    for m, th in threads:
        th.join(max(1.0, PROBE_HARD - (time.time() - t0)))
        results[m] = boxes[m].get("v") or (False, PROBE_HARD, "硬超时(线程卡死)")

    flips = []
    prev_ok = {}
    for m in targets:
        ok, sec, err = results[m]
        c = chans.get(m) or {"ok": False, "fails": 0}
        was = bool(c.get("ok"))
        prev_ok[m] = was
        c["latency"] = round(sec, 2)
        c["last_probe"] = now()
        if ok:
            c["ok"] = True
            c["fails"] = 0
            c["last_ok"] = now()
            c["error"] = ""
        else:
            # 真实调用比探针可信：近 10 分钟有成功调用说明通道活着，探活失败只记可疑，不累加失败
            if _fresh_real(c, 600):
                c["probe_suspect"] = True
                c["error"] = f"探活失败，但 {c.get('last_real')} 有真实成功调用（判为探活异常）"
            else:
                c["fails"] = int(c.get("fails", 0)) + 1
                c["error"] = err
                if c["fails"] >= FAIL_TO_DEAD:
                    c["ok"] = False
        chans[m] = c
        if bool(c["ok"]) != was:
            flips.append((m, was, bool(c["ok"])))

    # 探活误杀回补：ok=false 但近 10 分钟有真实成功调用的，直接复活（不让调度器把活通道当死）
    revived = []
    for m, c in list(chans.items()):
        if c.get("ok") is False and _fresh_real(c, 600):
            c["ok"] = True
            c["fails"] = 0
            c["error"] = ""
            revived.append(m)
    if revived:
        journal("channel_revive", models=revived, note="近 10 分钟有真实成功调用，撤销探活误杀")
        log(f"探活误杀回补：{revived}")
    # 全通道同时判死 = 探活本身被本机负载/网络抖动打挂，不能当成"所有通道都挂了"
    # 否则候选链被清空，派活会全链路重试超时。规则：保留上一次的 ok，只记可疑。
    if targets and not any(results[m][0] for m in targets):
        for m in targets:
            chans[m]["ok"] = prev_ok.get(m, True)
            chans[m]["probe_suspect"] = True
        flips = []
        journal("probe_suspect", targets=list(targets),
                note="全通道探活失败，判定为探活异常，保留上次候选链（可能本机负载过高）")
        log("探活异常：全通道同时失败，已保留上次候选链")
    st["channels"] = chans
    st["updated"] = now()
    save(st)
    brief = " ".join(f"{m}={'OK' if results[m][0] else 'FAIL'}({results[m][1]:.1f}s)" for m in targets)
    log(f"探活完成 {brief}")
    for m, was, isok in flips:
        journal("channel_switch", model=m, from_state="ok" if was else "down",
                to_state="ok" if isok else "down")
        log(f"通道切换 {m}: {'可用' if was else '不可用'} → {'可用' if isok else '不可用'}")
    return st


def order(cands: list[str]) -> list[str]:
    """当前健康的优先通道排最前；状态过期则退回静态优先级（不跳过任何通道）。"""
    st = load()
    chans = st.get("channels") or {}
    if _stale(st):
        head = [m for m in PREFERRED if m in cands]
        return head + [c for c in cands if c not in head]
    healthy = [m for m in PREFERRED if (chans.get(m) or {}).get("ok")]
    if not healthy:
        healthy = [m for m in PREFERRED if m in cands]
    # 具体模型按家族健康度决定去留，但保留模型本身的多样性顺序
    def is_ok(m: str) -> bool:
        c = chans.get(_key(m))
        return True if c is None else bool(c.get("ok"))

    head = [m for m in cands if m in PREFERRED and is_ok(m)]
    rest = [c for c in cands if c not in head]
    ok_rest = [c for c in rest if is_ok(c)]
    bad_rest = [c for c in rest if not is_ok(c)]
    return head + ok_rest + bad_rest


def is_down(model: str) -> bool:
    """这条模型（按家族）当前是否被判死；状态过期时一律当作没死，避免误降级。"""
    st = load()
    if _stale(st):
        return False
    c = (st.get("channels") or {}).get(_key(model))
    return bool(c) and c.get("ok") is False


def watch(interval: int = INTERVAL) -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
    except OSError:
        log(f"端口 {LOCK_PORT} 被占，已有通道看守在跑，本进程退出")
        return
    globals()["_LOCK"] = s
    log(f"通道看守启动，每 {interval}s 一轮：{', '.join(PREFERRED)}")
    while True:
        try:
            check()
        except Exception as exc:  # noqa: BLE001
            log(f"探活异常：{type(exc).__name__}: {exc}")
        time.sleep(interval)


def note(model: str, ok: bool, err: str = "") -> None:
    """真实调用结果驱动的健康更新。

    探针在高负载（本机 8 并发长任务）时会全部超时，误判“所有通道都死了”，
    而真实派发其实是成功的。所以以真实调用为准：成功立即判活，连续 3 次失败才判死。
    """
    st = load()
    chans = st.get("channels") or {}
    c = chans.get(model) or {"ok": True, "fails": 0}
    c["last_real"] = now()
    if ok:
        c["ok"] = True
        c["fails"] = 0
        c["last_ok"] = now()
        c["error"] = ""
    else:
        c["fails"] = int(c.get("fails", 0)) + 1
        c["error"] = str(err)[:200]
        if c["fails"] >= FAIL_TO_DEAD:
            c["ok"] = False
    chans[model] = c
    st["channels"] = chans
    st["updated"] = now()
    save(st)


def tail_once(n: int = 400) -> int:
    """从 journal 尾部把真实调用结果吸进通道状态（不需要重启编排器）。"""
    j = LOGS / "journal.jsonl"
    if not j.exists():
        return 0
    lines = j.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]
    applied = 0
    for ln in lines:
        try:
            e = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        ev = e.get("event")
        if ev == "dispatch" and e.get("model"):
            note(e["model"], True)
            applied += 1
        elif ev in ("fallback", "call_retry") and (e.get("failed") or e.get("model")):
            note(e.get("failed") or e.get("model"), False, e.get("error", ""))
            applied += 1
    return applied


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "check":
        st = check()
        for m in PREFERRED:
            c = (st["channels"] or {}).get(m) or {}
            print(f"{m:22s} ok={str(c.get('ok')):5s} latency={c.get('latency')} err={str(c.get('error'))[:60]}")
    elif cmd == "tail":
        itv = 60
        if "--interval" in sys.argv:
            itv = int(sys.argv[sys.argv.index("--interval") + 1])
        log(f"真实调用回灌启动，每 {itv}s 一轮")
        while True:
            try:
                k = tail_once()
                if k:
                    log(f"回灌 {k} 条真实调用结果")
            except Exception as exc:  # noqa: BLE001
                log(f"回灌异常：{exc}")
            time.sleep(itv)
    elif cmd == "watch":
        iv = INTERVAL
        if "--interval" in sys.argv:
            iv = int(sys.argv[sys.argv.index("--interval") + 1])
        watch(iv)
    elif cmd == "order":
        print(" → ".join(order(PREFERRED + ["deepseek-v4-pro", "glm-5.3"])))
    else:
        print(__doc__)
