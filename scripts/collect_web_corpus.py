"""AmikaNG 自研超模型 —— 后台联网语料采集器。

从维基百科公开 API 随机抓取各语言条目摘要，转换成简短的「问题-回答」对，
供自研模型继续训练。仅保存摘要级短文本和来源标题/语言/时间戳，不保存图片或全文。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "supermodel" / "web_corpus"
OUT_DIR.mkdir(parents=True, exist_ok=True)
PAIRS_PATH = OUT_DIR / "web_pairs.jsonl"
STATE_PATH = OUT_DIR / "collector_state.json"
STOP_FLAG = OUT_DIR / "stop_collector.flag"

LANGS = [
    ("zh", "zh.wikipedia.org", lambda t: f"介绍一下{t}"),
    ("en", "en.wikipedia.org", lambda t: f"What is {t}?"),
    ("ru", "ru.wikipedia.org", lambda t: f"Что такое {t}?"),
    ("ja", "ja.wikipedia.org", lambda t: f"{t}とは何ですか？"),
    ("de", "de.wikipedia.org", lambda t: f"Was ist {t}?"),
    ("es", "es.wikipedia.org", lambda t: f"¿Qué es {t}?"),
    ("fr", "fr.wikipedia.org", lambda t: f"Qu'est-ce que {t} ?"),
    ("ko", "ko.wikipedia.org", lambda t: f"{t}은 무엇인가요?"),
]


def clean_extract(text: str) -> str:
    if not text:
        return ""
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    out = " ".join(lines)
    for ch in ("\u200b", "\ufeff", "\x00"):
        out = out.replace(ch, "")
    return out


def short_answer(extract: str, max_len: int = 110) -> str:
    text = clean_extract(extract)
    if not text:
        return ""
    # 取前 1~2 个完整句子，控制在短上下文内
    for sep in ("。", ". ", "！", "!", "？", "?", "۔"):
        if sep in text[:max_len]:
            idx = text.find(sep, 8)
            if 8 <= idx <= max_len:
                text = text[: idx + len(sep)].strip()
                break
    if len(text) > max_len:
        text = text[:max_len].rstrip(" ，,、；;:：") + "…"
    return text


def fetch_random(lang: str, host: str, count: int = 8, timeout: int = 20) -> list[tuple[str, str]]:
    query = urllib.parse.urlencode({
        "action": "query", "generator": "random", "grnnamespace": "0", "grnlimit": str(count),
        "prop": "extracts", "exintro": "1", "explaintext": "1", "exlimit": "max", "format": "json",
    })
    url = f"https://{host}/w/api.php?{query}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "AmikaNG/0.31 personal offline training bot (educational; low rate)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", errors="replace"))
    pages = list(((data.get("query") or {}).get("pages") or {}).values())
    out = []
    for p in pages:
        title = str(p.get("title") or "").strip()
        extract = str(p.get("extract") or "").strip()
        if not title or len(title) > 40 or not extract or len(extract) < 25:
            continue
        ans = short_answer(extract)
        if len(ans) < 12:
            continue
        out.append((title, ans))
    return out


def atomic_state(obj: dict) -> None:
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=72.0)
    ap.add_argument("--max-pairs", type=int, default=6000)
    ap.add_argument("--interval", type=float, default=3.0, help="每次请求间隔秒")
    args = ap.parse_args()

    existing_questions: set[str] = set()
    total = 0
    if PAIRS_PATH.exists():
        for line in PAIRS_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
                q = rec.get("user")
                if q:
                    existing_questions.add(q)
                total += 1
            except Exception:
                continue

    started = time.time()
    deadline = started + args.hours * 3600.0
    state = {"pid": os.getpid(), "status": "running", "started_at": started,
             "deadline": deadline, "total_pairs": total, "lang_counts": {},
             "last_lang": "", "last_title": "", "errors": 0}
    atomic_state(state)
    if STOP_FLAG.exists():
        STOP_FLAG.unlink()
    idx = 0
    with PAIRS_PATH.open("a", encoding="utf-8") as f:
        while time.time() < deadline and total < args.max_pairs:
            if STOP_FLAG.exists():
                state["status"] = "stopped_by_flag"
                break
            lang, host = LANGS[idx % len(LANGS)][0], LANGS[idx % len(LANGS)][1]
            qfn = LANGS[idx % len(LANGS)][2]
            idx += 1
            try:
                items = fetch_random(lang, host, count=8)
                added = 0
                for title, ans in items:
                    q = qfn(title)
                    if q in existing_questions:
                        continue
                    rec = {"user": q, "assistant": ans, "topic": title, "lang": lang,
                           "source": f"wiki:{lang}", "license": "CC BY-SA 4.0",
                           "collected_at": time.time()}
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                    existing_questions.add(q)
                    total += 1
                    added += 1
                    state["lang_counts"][lang] = int(state["lang_counts"].get(lang, 0)) + 1
                    state["last_title"] = title
                state["last_lang"] = lang
                state["total_pairs"] = total
                state["status"] = "running" if total < args.max_pairs else "max_pairs_reached"
                atomic_state(state)
            except Exception as exc:
                state["errors"] = int(state.get("errors") or 0) + 1
                state["last_error"] = f"{type(exc).__name__}: {exc}"
                atomic_state(state)
            time.sleep(args.interval)
    if state.get("status") == "running":
        state["status"] = "completed"
    state["finished_at"] = time.time()
    state["total_pairs"] = total
    atomic_state(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())