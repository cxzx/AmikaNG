"""IM 机器人：把日报、告警、待决策推到群里。

provider:
  feishu   —— 用 lark-cli 以当前账号身份发到指定群（默认，已验证可用）
  webhook  —— 飞书群自定义机器人 webhook（把 URL 填 registry.json 的 im_bot.webhook）
  telegram —— Bot API（填 telegram_token + telegram_chat_id）
"""
from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path

from . import TEAM, cfg, journal

BOARD = TEAM / "board.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"


def _lark(text: str, chat_id: str) -> dict:
    for content in (json.dumps({"text": text}, ensure_ascii=False), text):
        p = subprocess.run(
            ["lark-cli", "im", "+messages-send", "--chat-id", chat_id,
             "--msg-type", "text", "--content", content, "--as", "user", "--format", "json"],
            capture_output=True, text=True, timeout=90, shell=False)
        out = (p.stdout or "") + (p.stderr or "")
        if p.returncode == 0 and '"ok": true' in out.replace("\n", " ").lower():
            try:
                data = json.loads(p.stdout).get("data") or {}
            except Exception:  # noqa: BLE001
                data = {}
            return {"provider": "feishu", "ok": True, "chat_id": chat_id,
                    "message_id": data.get("message_id")}
        last = out[:400]
    return {"provider": "feishu", "ok": False, "error": last}


def _webhook(text: str, url: str) -> dict:
    body = json.dumps({"msg_type": "text", "content": {"text": text}}, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return {"provider": "webhook", "ok": True, "resp": r.read().decode("utf-8", "replace")[:200]}


def _telegram(text: str, token: str, chat: str) -> dict:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = json.dumps({"chat_id": chat, "text": text}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return {"provider": "telegram", "ok": True, "resp": r.read().decode("utf-8", "replace")[:200]}


def send(text: str, provider: str | None = None) -> dict:
    c = cfg("im_bot")
    prov = (provider or c.get("provider") or "feishu").lower()
    text = (text or "").strip()
    if not text:
        raise ValueError("空消息不发送")
    limit = int(c.get("max_chars") or 4000)
    if len(text) > limit:
        text = text[: limit - 20] + "\n…（已截断）"
    if prov == "feishu":
        chat_id = str(c.get("chat_id") or "")
        if not chat_id:
            raise RuntimeError("im_bot.chat_id 为空：先把群 chat_id 填进 registry.json")
        res = _lark(text, chat_id)
    elif prov == "webhook":
        url = str(c.get("webhook") or "")
        if not url:
            raise RuntimeError("im_bot.webhook 为空：把飞书群自定义机器人 webhook 填进 registry.json")
        res = _webhook(text, url)
    elif prov == "telegram":
        res = _telegram(text, str(c.get("telegram_token") or ""), str(c.get("telegram_chat_id") or ""))
    else:
        raise RuntimeError(f"未知 IM provider：{prov}")
    journal("im_send", provider=prov, ok=res.get("ok"), chars=len(text),
            chat=res.get("chat_id") or None, error=res.get("error"))
    return res


def daily_report(hours: int = 24) -> str:
    """从 board + journal 里拼一份可以发群里的日报（真实数字，没有就不写）。"""
    lines = [f"青龙研发组值班简报 · {datetime.now().strftime('%m-%d %H:%M')}"]

    try:
        b = json.loads(BOARD.read_text(encoding="utf-8"))
        tasks = b.get("tasks") if isinstance(b, dict) else b
        stat = {}
        for t in tasks:
            stat[t.get("status")] = stat.get(t.get("status"), 0) + 1
        doing = [t for t in tasks if t.get("status") == "doing"]
        lines.append(f"看板：{len(tasks)} 张任务，done {stat.get('done',0)} / doing {len(doing)} / "
                     f"pending {stat.get('pending',0)} / blocked {stat.get('blocked',0)}")
        for t in doing[:5]:
            lines.append(f"  · 进行中 {t.get('id')} {str(t.get('title'))[:36]}（{t.get('owner')}）")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"看板读取失败：{exc}")

    try:
        rows = []
        for line in JOURNAL.read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]:
            try:
                rows.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
        cut = datetime.now().timestamp() - hours * 3600
        def _ts(r):
            s = str(r.get("ts") or "").replace("/", "-")
            for f in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                try:
                    return datetime.strptime(s, f).timestamp()
                except Exception:  # noqa: BLE001
                    continue
            return 0
        recent = [r for r in rows if _ts(r) >= cut]
        disp = [r for r in recent if r.get("event") == "dispatch"]
        loc = [r for r in disp if str(r.get("model", "")).startswith("deepseek-local")]
        esc = [r for r in recent if r.get("event") == "local_escalate"]
        lines.append(f"近 {hours}h：dispatch {len(disp)} 次，本地 {len(loc)} 次"
                     f"（{round(100*len(loc)/max(1,len(disp)))}%），本地升云 {len(esc)} 次")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"日志读取失败：{exc}")

    # 网络链路（真实体检，代理不通就直接说，不粉饰）
    try:
        try:
            from . import net  # type: ignore
        except Exception:  # noqa: BLE001
            from plugins import net  # type: ignore
        nt = net.probe(save=True)
        lines.append(f"网络：代理 {nt['proxy'] or '未发现'}，连通 {nt['ok_count']}/{nt['total']}")
        bad = [r["host"] for r in nt["rows"] if not r["ok"]]
        if bad:
            lines.append(f"  打不通：{', '.join(bad)}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"网络体检失败：{exc}")

    return "\n".join(lines)


def push_daily() -> dict:
    return send(daily_report())