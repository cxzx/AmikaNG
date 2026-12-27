"""真实通道 runner：把评测用例真正打到团队网关上，并留下可复核的证据。

为什么要这个文件：`tool_call_conformance.py --self-test` 用的是内置桩，只能证明评分器
自己算得对，不能证明任何真实模型达标。这里补上"真跑"的那一段，并且**每次都落原始输出**
（raw）、HTTP 状态、耗时、finish_reason、usage 与错误——验收要能被别人复核，不是一句"通过了"。

网关来自团队花名册 `team/roster.json` 的 `gateway.base` / `gateway.key`，
可用环境变量覆盖：AMIKA_ROSTER / AMIKA_GW_BASE / AMIKA_GW_KEY。

用法（命令行）：
  python eval/runner_gateway.py --model deepseek-local-1 --limit 16
  python eval/runner_gateway.py --model glm-5.3-flash --category simple --limit 8
  python eval/runner_gateway.py --list-models
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import tool_call_conformance as TCC  # noqa: E402

DEFAULT_ROSTER = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")

TOOL_SYSTEM = (
    "你是工具调用路由器。用户消息里给了可用工具（JSON 数组）。\n"
    "规则：\n"
    "1) 需要动作时只输出 JSON：{\"name\": 工具名, \"arguments\": {...}}，多个并行调用输出 JSON 数组；\n"
    "2) 不需要工具时直接用中文回答，不要输出任何 JSON 调用；\n"
    "3) 不要解释、不要 Markdown 代码围栏以外的文字。"
)

# ── 两个产品 + 一类算力，名字不能混（2026-12-27 老板定名）────────────
# ① Amika = 自研超级大模型（amika-super-* / qinglong-*）：**只做测评与训练**，
#    是研究资产，不对外出回答、不当线上主脑。它没有人格：评它只量能力，不套龙女身份。
# ② 龙女 = 助手（产品侧人格与形象）：面向用户的入口，身份是龙女；它背后可以是第三方通道，
#    但必须标出通道名，且**不许**说成"自研超模的回答"。
# ③ glm/claude/gpt/copilot/本地 Qwen = 算力与通道，**不是产品**，分数不进产品准出。
LONGNV_ASSISTANT_PERSONA = (
    "你是龙女，AmikaNG 的助手（产品侧人格）。\n"
    "身份铁律：\n"
    "1) 你的名字是龙女，不要说自己是其它公司的模型，也不要报别的产品名；\n"
    "2) 你不是华智冰，不是虚拟学生，不使用其名称与形象；研发方向可以说明参考其公开技术路线；\n"
    "3) 不确定的事就说不知道，不要编造数字、结论或文件内容；\n"
    "4) 回答简短、具体、可执行，不用空话套话。"
)

# 超模评测不加人格：只给"按题目作答"的最小约束，避免把"人设演得好"错算成"模型能力强"。
AMIKA_PERSONA = (
    "你是 Amika 超模（自研基础模型）。按题目直接作答，不要自我介绍、不要扮演任何角色。\n"
    "1) 不知道就说不知道，不要编造数字、结论或文件内容；\n"
    "2) 回答简短、具体，避免空话。"
)

AMIKA_MODEL_PREFIX = "amika-"


def is_amika_model(model: str) -> bool:
    """自研权重才算自研模型；第三方通道一律不算。"""
    return str(model).startswith(AMIKA_MODEL_PREFIX)


class RunnerError(RuntimeError):
    """通道调用失败（网络/鉴权/HTTP），与"模型答错"要分开记。"""


def gateway(roster: str | os.PathLike | None = None) -> dict:
    base = os.environ.get("AMIKA_GW_BASE")
    key = os.environ.get("AMIKA_GW_KEY")
    if base and key:
        return {"base": base, "key": key}
    p = Path(roster or os.environ.get("AMIKA_ROSTER") or DEFAULT_ROSTER)
    if not p.exists():
        raise RunnerError(f"找不到花名册 {p}，用 AMIKA_GW_BASE/AMIKA_GW_KEY 指一个网关")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    gw = dict(cfg.get("gateway") or {})
    if not gw.get("base") or not gw.get("key"):
        raise RunnerError(f"{p} 里没有 gateway.base/gateway.key")
    return {"base": gw["base"].rstrip("/"), "key": str(gw["key"])}


def list_models(roster=None) -> list[str]:
    gw = gateway(roster)
    req = urllib.request.Request(gw["base"] + "/models", headers={"Authorization": f"Bearer {gw['key']}"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [m.get("id") for m in data.get("data", [])]


def chat(model: str, messages: list[dict], *, max_tokens: int = 400, temperature: float = 0.2,
         timeout: int = 120, roster=None, retries: int = 1) -> dict:
    """调一次网关，返回证据字典；失败不抛，把错误放进 evidence.error。

    重试默认 1 次：评测要的是"这个通道现在行不行"，不是"重试三次能不能蒙对"。
    """
    gw = gateway(roster)
    body_dict = {"model": model, "messages": messages, "max_tokens": max_tokens,
                 "temperature": temperature, "stream": False}
    last, status, finish, usage = "", None, "", {}
    for attempt in range(1, retries + 2):
        t0 = time.time()
        body = json.dumps(body_dict).encode("utf-8")
        req = urllib.request.Request(gw["base"] + "/chat/completions", data=body, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {gw['key']}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = getattr(resp, "status", 200)
            data = json.loads(raw)
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            text = msg.get("content") or ""
            if not str(text).strip() and str(msg.get("reasoning_content") or "").strip():
                text = msg["reasoning_content"]
            finish, usage = str(choice.get("finish_reason") or ""), data.get("usage") or {}
            if str(text).strip():
                return {"ok": True, "model": model, "http_status": status,
                        "elapsed_ms": int((time.time() - t0) * 1000), "finish_reason": finish,
                        "usage": usage, "text": text, "error": "", "attempt": attempt}
            # 空回复要能说清为什么：推理型模型会把预算全烧在思考里（finish=length）。
            last = (f"空回复（finish={finish or 'unknown'}, "
                    f"prompt_tokens={usage.get('prompt_tokens')}, "
                    f"completion_tokens={usage.get('completion_tokens')}）")
            if "length" in finish and body_dict["max_tokens"] < 1600:
                body_dict["max_tokens"] = min(int(body_dict["max_tokens"]) * 2, 1600)
                last += f" → 预算提到 {body_dict['max_tokens']} 重试"
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", errors="replace")
            last = f"HTTP {e.code}: {detail}"
            status = e.code
        except Exception as exc:  # noqa: BLE001  网络/超时/JSON 都记下来，不中断整轮
            last = f"{type(exc).__name__}: {exc}"
            status = None
        if attempt <= retries:
            time.sleep(min(2 * attempt, 5))
    return {"ok": False, "model": model, "http_status": status, "text": "",
            "elapsed_ms": 0, "finish_reason": finish, "usage": usage,
            "error": last or "未知失败", "attempt": retries + 1}


def tool_messages(case: dict) -> list[dict]:
    tools = json.dumps(case.get("tools") or [], ensure_ascii=False)
    return [{"role": "system", "content": TOOL_SYSTEM},
            {"role": "user", "content": f"可用工具：\n{tools}\n\n用户消息：{case['message']}"}]


def run_tool_cases(cases: list[dict], model: str, *, out_dir=None, max_tokens: int = 400,
                   roster=None, timeout: int = 120) -> dict:
    """逐条真跑并打分；返回带证据的报告。evidence 里保留每条 prompt 与 raw 输出。"""
    rows, evidence = [], []
    for case in cases:
        case = TCC._normalize_case(case)
        msgs = tool_messages(case)
        res = chat(model, msgs, max_tokens=max_tokens, roster=roster, timeout=timeout)
        scored = TCC.score_case(case, res["text"]) if res["ok"] else {
            "id": case["id"], "category": case["category"], "score": 0,
            "reasons": [f"通道失败：{res['error'] or '空回复'}"], "calls": []}
        rows.append(scored)
        evidence.append({"case_id": case["id"], "model": model, "http_status": res["http_status"],
                         "elapsed_ms": res["elapsed_ms"], "finish_reason": res["finish_reason"],
                         "usage": res["usage"], "error": res["error"],
                         "prompt": msgs[-1]["content"], "raw": res["text"]})
    report = {"summary": TCC.aggregate(rows), "rows": rows, "evidence": evidence,
              "model": model, "generated": time.strftime("%Y-%m-%d %H:%M:%S")}
    if out_dir:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in model)
        (out / f"tool_call_live_{safe}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def make_stub_runner(case: dict) -> str:
    """离线占位：仅在明确知道不打真实通道时使用（不冒充真实结果）。"""
    return TCC._echo_runner(case)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="真实通道 runner（工具调用一致性）")
    ap.add_argument("--cases", default=str(REPO / "eval" / "fixtures" / "tool_call_cases.json"))
    ap.add_argument("--model", default="deepseek-local-1")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（0 = 全跑）")
    ap.add_argument("--category", default="", help="只跑某一类：simple/multiple/parallel/irrelevant")
    ap.add_argument("--output", default=str(REPO / "eval" / "reports"))
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args(argv)

    if a.list_models:
        for name in list_models():
            print(name)
        return 0

    cases = TCC.load_cases(a.cases)
    if a.category:
        cases = [c for c in cases if c["category"] == a.category]
    if a.limit:
        cases = cases[:a.limit]
    if not cases:
        print("没有用例可跑。")
        return 2
    report = run_tool_cases(cases, a.model, out_dir=a.output, timeout=a.timeout)
    s = report["summary"]
    failed = [e for e in report["evidence"] if e["error"]]
    print(f"模型 {a.model}｜用例 {s['total']}｜通过 {s['passed']}｜准确率 {s['accuracy']}")
    for cat, info in s["by_category"].items():
        print(f"  {cat}: {info['passed']}/{info['total']} = {info['accuracy']}")
    if failed:
        print(f"通道失败 {len(failed)} 条（这些不能算模型答错）：")
        for e in failed[:5]:
            print(f"  {e['case_id']}: {e['error'][:120]}")
    print(f"证据已写入 {a.output}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))