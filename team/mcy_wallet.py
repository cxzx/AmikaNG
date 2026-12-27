"""沐晨云栈（muchenyun.cn）余额与用量同步：团队财务线专用。

做三件事：
1. 用已登录的 auth_token 调官方接口，拿到真实余额 / 今日消费 / 分模型消费；
2. 落盘到 team\data\muchenyun_wallet.json，并把真实余额写回 usage_config.json，
   让编排器的「每日额度 = 余额 / 剩余天数」自动跟着真实余额走；
3. 出事（接口 401 / 余额偏低）时写 journal，必要时用账号密码自动重新登录。

用法：
    python mcy_wallet.py fetch      # 只打印，不落盘
    python mcy_wallet.py sync       # 拉一次并落盘 + journal
    python mcy_wallet.py watch --interval 1800
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
AMIKA = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")
STATE = AMIKA / "build" / "mcy" / "storage_state.json"
ACCOUNT = AMIKA / "build" / "muchenyun_account.txt"
PROFILE = AMIKA / "data" / "muchenyun-profile"
OUT = TEAM / "data" / "muchenyun_wallet.json"
UC = TEAM / "usage_config.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"
BASE = "https://www.muchenyun.cn"
WALLET_UNTIL = "2027-01-31"
SECRET = re.compile(r"(sk-[A-Za-z0-9]{4})[A-Za-z0-9]+")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


# ---------------------------------------------------------------- 基础设施
def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def write_json(path: Path, data, tries: int = 6) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    last = None
    for _ in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as exc:  # 文件被别的进程短暂占用
            last = exc
            time.sleep(0.6)
    raise last  # type: ignore[misc]


def mask(text: str, n: int = 300) -> str:
    return SECRET.sub(r"\1***", str(text))[:n]


# ---------------------------------------------------------------- 登录态
def _state() -> dict:
    if not STATE.exists():
        return {}
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _ls(state: dict, key: str) -> str:
    for o in state.get("origins", []):
        for item in o.get("localStorage", []):
            if item.get("name") == key:
                return item.get("value", "")
    return ""


def _write_ls(state: dict, key: str, value: str) -> None:
    for o in state.get("origins", []):
        for item in o.get("localStorage", []):
            if item.get("name") == key:
                item["value"] = value
                return


def _creds() -> tuple[str, str]:
    email = os.environ.get("MCY_EMAIL", "")
    pwd = os.environ.get("MCY_PASS", "")
    if email and pwd:
        return email, pwd
    if ACCOUNT.exists():
        txt = ACCOUNT.read_text(encoding="utf-8", errors="ignore")
        e = re.search(r"邮箱[:：]\s*(\S+)", txt)
        p = re.search(r"密码[:：= ]{1,3}([^\s\r\n]+)", txt)
        email = email or (e.group(1) if e else "")
        pwd = pwd or (p.group(1) if p else "")
    return email, pwd


def _session(token: str) -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    st = _state()
    for c in st.get("cookies", []):
        try:
            s.cookies.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
        except Exception:  # noqa: BLE001
            pass
    s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json",
                      "Referer": f"{BASE}/usage", "User-Agent": UA})
    return s


def relogin() -> str:
    """用账号密码重新登录，刷新 storage_state，返回新 token。"""
    email, pwd = _creds()
    if not (email and pwd):
        raise RuntimeError("没有账号密码，无法自动重登")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=True,
            args=["--no-first-run", "--no-default-browser-check"],
            viewport={"width": 1440, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto(f"{BASE}/login", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(2500)
        boxes = page.query_selector_all("input")
        email_box = page.query_selector("input[type=email]") or (boxes[0] if boxes else None)
        pwds = page.query_selector_all("input[type=password]")
        if email_box is None or not pwds:
            ctx.close()
            raise RuntimeError("登录页没有邮箱/密码框")
        email_box.click()
        page.keyboard.type(email, delay=25)
        pwds[0].click()
        page.keyboard.type(pwd, delay=25)
        for label in ("登录", "登 录", "立即登录", "继续"):
            try:
                loc = page.get_by_text(label, exact=True).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=4000)
                    break
            except Exception:  # noqa: BLE001
                continue
        page.wait_for_timeout(7000)
        tok = page.evaluate("() => localStorage.getItem('auth_token') || ''")
        page.goto(f"{BASE}/usage", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(3000)
        ctx.storage_state(path=str(STATE))
        ctx.close()
    if not tok:
        raise RuntimeError("重登后仍无 auth_token")
    journal("wallet_relogin", ok=True, token_len=len(tok))
    return tok


def ensure_token(force: bool = False) -> str:
    st = _state()
    tok = _ls(st, "auth_token")
    exp = _ls(st, "token_expires_at")
    expired = False
    try:
        if exp and int(float(exp)) / (1000 if len(exp) > 12 else 1) < time.time() + 180:
            expired = True
    except Exception:  # noqa: BLE001
        expired = False
    if force or expired or not tok:
        tok = relogin()
    return tok


# ---------------------------------------------------------------- 取数
def _get(s: requests.Session, path: str) -> dict:
    r = s.get(BASE + path, timeout=30)
    if r.status_code == 401:
        raise PermissionError("401")
    r.raise_for_status()
    return r.json()


def fetch(day: str | None = None, retry: bool = True) -> dict:
    day = day or date.today().isoformat()
    tok = ensure_token()
    s = _session(tok)
    try:
        prof = _get(s, "/api/v1/user/profile")["data"]
        stats = _get(s, f"/api/v1/usage/stats?start_date={day}&end_date={day}&timezone=Europe/Moscow")["data"]
        models = _get(s, f"/api/v1/usage/dashboard/models?start_date={day}&end_date={day}&model_source=requested")["data"]
    except PermissionError:
        if not retry:
            raise
        tok = ensure_token(force=True)
        s = _session(tok)
        prof = _get(s, "/api/v1/user/profile")["data"]
        stats = _get(s, f"/api/v1/usage/stats?start_date={day}&end_date={day}&timezone=Europe/Moscow")["data"]
        models = _get(s, f"/api/v1/usage/dashboard/models?start_date={day}&end_date={day}&model_source=requested")["data"]

    rows = []
    raw = models.get("models") if isinstance(models, dict) else models
    for m in raw or []:
        if not isinstance(m, dict):
            continue
        rows.append({
            "model": m.get("model") or m.get("model_name") or "?",
            "requests": m.get("requests") or m.get("request_count") or 0,
            "tokens": m.get("total_tokens") or m.get("tokens") or 0,
            "actual_cost": round(float(m.get("actual_cost") or m.get("cost") or 0), 4),
            "cost": round(float(m.get("cost") or 0), 4),
        })
    rows.sort(key=lambda x: x["actual_cost"], reverse=True)

    days_left = max(1, (date(2027, 1, 31) - date.today()).days + 1)
    balance = round(float(prof.get("balance") or 0), 4)
    spent = round(float(stats.get("total_actual_cost") or 0), 4)
    return {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "day": day,
        "balance_yuan": balance,
        "frozen_yuan": round(float(prof.get("frozen_balance") or 0), 4),
        "total_recharged_yuan": prof.get("total_recharged"),
        "today_requests": stats.get("total_requests"),
        "today_tokens": stats.get("total_tokens"),
        "today_actual_cost": spent,
        "today_standard_cost": round(float(stats.get("total_cost") or 0), 4),
        "avg_duration_ms": round(float(stats.get("average_duration_ms") or 0), 1),
        "days_left": days_left,
        "daily_budget_yuan": round(balance / days_left, 3),
        "models": rows,
        "source": "muchenyun:/api/v1",
    }


# ---------------------------------------------------------------- 落盘
def sync(quiet: bool = False) -> dict:
    data = fetch()
    write_json(OUT, data)

    cfg = json.loads(UC.read_text(encoding="utf-8")) if UC.exists() else {}
    prev = cfg.get("paid_wallet_yuan")
    cfg["paid_wallet_yuan"] = data["balance_yuan"]
    cfg["paid_wallet_until"] = WALLET_UNTIL
    cfg["paid_wallet_synced_at"] = data["ts"]
    cfg["paid_daily_budget_synced"] = data["daily_budget_yuan"]
    cfg["paid_wallet_source"] = "muchenyun api (/api/v1/user/profile)"
    write_json(UC, cfg)

    journal("wallet_sync", balance=data["balance_yuan"], prev_balance=prev,
            today_cost=data["today_actual_cost"], today_requests=data["today_requests"],
            days_left=data["days_left"], daily_budget=data["daily_budget_yuan"],
            top_model=(data["models"][0]["model"] if data["models"] else None))

    if data["daily_budget_yuan"] and data["today_actual_cost"] > data["daily_budget_yuan"] * 1.5:
        journal("wallet_overpace", today=data["today_actual_cost"], budget=data["daily_budget_yuan"])
        # 老板 2026-12-25：这种事团队自己开会解决，不要上抛。超支就自动组会（12h 冷却）。
        try:
            import budget_review
            budget_review.spawn()
            journal("budget_meeting_spawned", today=data["today_actual_cost"],
                    budget=data["daily_budget_yuan"])
        except Exception as exc:  # noqa: BLE001
            journal("budget_meeting_spawn_fail", err=mask(exc, 160))
    if data["balance_yuan"] < data["daily_budget_yuan"] * 3:
        journal("wallet_low", balance=data["balance_yuan"], daily_budget=data["daily_budget_yuan"])

    if not quiet:
        print(json.dumps({k: data[k] for k in ("balance_yuan", "today_actual_cost", "today_requests",
                                               "days_left", "daily_budget_yuan")}, ensure_ascii=False))
    return data


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch"); p.add_argument("--day", default="")
    sub.add_parser("sync")
    w = sub.add_parser("watch"); w.add_argument("--interval", type=int, default=1800)
    a = ap.parse_args()

    if a.cmd == "fetch":
        d = fetch(a.day or None)
        print(json.dumps(d, ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "sync":
        sync()
        return 0
    # watch
    fails = 0
    while True:
        try:
            d = sync()
            fails = 0
            print(f"[{time.strftime('%H:%M:%S')}] 余额 ¥{d['balance_yuan']:.2f} "
                  f"今日 ¥{d['today_actual_cost']:.3f}/{d['daily_budget_yuan']:.2f} "
                  f"({d['today_requests']} 次)", flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            journal("wallet_sync_fail", err=mask(exc, 200), fails=fails)
            print(f"[{time.strftime('%H:%M:%S')}] 同步失败({fails}): {mask(exc, 200)}", flush=True)
        time.sleep(max(120, a.interval))


if __name__ == "__main__":
    raise SystemExit(main())