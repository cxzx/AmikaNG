"""两个产品、一条硬红线：自研产品线不许套第三方模型（本地 Qwen、云端 glm/claude/gpt、Copilot 一律算第三方）。

为什么单独成文件：这不只是"配置选错了"的问题，而是**对外身份与能力归属**的合规线。
一旦自研产品（东方青龙/龙女）的回复其实出自第三方模型，就等于拿着别人的模型冒充自研，
用户追问"这是我们自研超模缺口吗"时也就永远答不清。所以把判定写成代码 + 可执行检查，
让评审、CI、自检都能直接拒绝，而不是靠人记得。

口径（与产品线一致，2026-12-27 老板定名）：
  ① **Amika = 自研超级大模型（超模）**：`amika_super / amika_self / amika_p1`，**只做测评与训练**，
     是研究资产，不对外出回答、不当线上主脑，也没有人格。
  ② **龙女 = 助手**：面向用户的产品侧人格与形象，背后可以是第三方通道，但必须标出通道名，
     且不得说成"Amika 超模的回答"。
  ③ 团队内部产能线：本地 3B、云端 flash、Copilot 等只是算力，不进任何对外产品身份。

两条硬红线：
  · 不许拿第三方模型冒充自研能力（评测里 product=amika 只认 amika-* 权重）；
  · 不许把自研原型塞进线上主链（product_line.self_serving=false 时路由层直接剔除）。

用法：
  python -m amika_ng.product_policy --check-config amika_config.json   # 校验配置里产品线是否混入第三方
  python -m amika_ng.product_policy --classify glm-5.3-flash deepseek-local-1 amika-super-1
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Iterable

SELF_PROVIDER_TYPES = {"amika_super", "amika_self", "amika_p1"}
SELF_MODEL_PREFIXES = ("amika-", "amika_", "qinglong-", "qinglong_")
SELF_MODEL_NAMES = {"amika", "amikasuper", "amika-super", "qinglong"}

# 云端 API 家族
CLOUD_HINTS = (
    "copilot", "glm", "gpt", "claude", "kimi", "moonshot", "gemini", "ernie",
    "spark", "hunyuan", "doubao", "seed", "deepseek", "deep-seek", "batch-",
)
# 开源权重家族（本地跑也是第三方权重，只是不联网）
OPEN_WEIGHT_HINTS = (
    "qwen", "llama", "mistral", "internlm", "chatglm", "baichuan", "yi-",
    "vicuna", "phi-", "gemma", "falcon", "mpt-",
)
LOCAL_MARKERS = ("local", "ollama", "127.0.0.1", "localhost", ":8091", ":8092", ":11434")

# 明确不是产品的用途，避免有人把"团队算力"当成"产品能力"写进汇报。
PURPOSES = ("self_product", "assistant_product", "team_capacity")

# 第三方通道（Copilot 直连 / 云端 key / 本地开源权重）的唯一合法用途：**研发与开发**。
# 它们给团队写代码、跑评测、当蒸馏教师；不进 Amika 超模的推理链路，也不伪装成超模的回答。
CHANNEL_SCOPE = "research_dev_only"


def channel_scope() -> str:
    """第三方通道的用途口径（唯一合法值）：只服务研发/开发。"""
    return CHANNEL_SCOPE


class ProductPolicyError(ValueError):
    """自研产品线混入第三方模型（或反之）。"""


def classify(model: str) -> str:
    """返回 'self' | 'third_party_local' | 'third_party_open' | 'third_party_cloud' | 'unknown'。"""
    m = str(model or "").strip().lower()
    if not m:
        return "unknown"
    if m.startswith(SELF_MODEL_PREFIXES) or m in SELF_MODEL_NAMES:
        return "self"
    local = any(k in m for k in LOCAL_MARKERS)
    if any(h in m for h in CLOUD_HINTS):
        return "third_party_local" if local else "third_party_cloud"
    if any(h in m for h in OPEN_WEIGHT_HINTS):
        # 开源权重：本地跑=第三方本地权重；不写 local 的按第三方权重记，仍不是自研。
        return "third_party_local" if local else "third_party_open"
    if local:
        return "third_party_local"
    return "unknown"


def is_self_developed(model: str) -> bool:
    return classify(model) == "self"


def is_third_party(model: str) -> bool:
    return classify(model).startswith("third_party")


def assert_self_product_models(models: Iterable[str]) -> None:
    """自研产品线的模型清单必须是自研权重；有任何第三方就直接抛错。"""
    bad = [m for m in models if not is_self_developed(m)]
    if bad:
        raise ProductPolicyError(
            "自研产品线（东方青龙/龙女）禁止使用第三方模型："
            + ", ".join(bad)
            + "。第三方只能用于助手线（需标注通道）或团队内部产能，不得作为自研能力对外。"
        )


def check_provider_types(types: Iterable[str]) -> list[str]:
    """返回产品线里混入的非自研后端类型。"""
    return [t for t in types if str(t) not in SELF_PROVIDER_TYPES]


def check_serving_chain(types: Iterable[str]) -> list[str]:
    """返回线上主链里不该出现的自研后端类型（自研仅测评/训练）。"""
    return [str(t) for t in types if str(t) in SELF_PROVIDER_TYPES]


def assert_serving_allows_self(types: Iterable[str]) -> None:
    bad = check_serving_chain(types)
    if bad:
        raise ProductPolicyError(
            "自研模型仅用于测评与训练，不能作为线上主链：" + ", ".join(bad)
            + "。线上请用助手线通道（并标注通道名），自研只在 eval/ 与训练脚本里加载。"
        )


def check_config(config: dict) -> dict:
    """校验一份 AmikaNG 配置，两种口径都查：
    · product_line.self_only=true    → 主链必须是自研（研究/离线对比模式）；
    · product_line.self_serving=false → 主链不得有自研（自研仅测评/训练，线上用通道）。
    都没写就不拦（默认不校验），避免把老配置一把打死。
    """
    pl = config.get("product_line") or {}
    if not isinstance(pl, dict):
        return {"checked": False, "reason": "product_line 不是对象"}
    self_only = bool(pl.get("self_only"))
    self_serving = pl.get("self_serving")
    if not self_only and self_serving is not False:
        return {"checked": False,
                "reason": "未声明 product_line.self_only / self_serving（默认不校验）"}
    providers = config.get("providers") or []
    types, names = [], []
    if isinstance(providers, list):
        for p in providers:
            if isinstance(p, dict):
                types.append(str(p.get("type") or ""))
                names.append(str(p.get("name") or p.get("model") or ""))
    problems = []
    if self_only:
        bad_types = check_provider_types(types)
        bad_models = [n for n in names if n and not is_self_developed(n) and n not in ("auto", "amika-auto")]
        if bad_types:
            problems.append("研究模式下混入非自研后端类型：" + ", ".join(bad_types))
        if bad_models:
            problems.append("研究模式下混入非自研模型名：" + ", ".join(bad_models))
    if self_serving is False:
        bad = check_serving_chain(types)
        if bad:
            problems.append("线上主链出现自研后端（自研仅测评/训练）：" + ", ".join(bad))
    return {"checked": True, "ok": not problems, "problems": problems,
            "self_only": self_only, "self_serving": self_serving,
            "rules": "自研（amika_super/amika_self/amika_p1、amika-*/qinglong-*）= 只做测评与训练；"
                     "线上走助手线通道并标注通道名"}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-config", default="")
    ap.add_argument("--classify", nargs="*", default=[])
    a = ap.parse_args(argv)
    rc = 0
    if a.classify:
        for m in a.classify:
            print(f"{m}\t{classify(m)}")
    if a.check_config:
        cfg = json.loads(open(a.check_config, encoding="utf-8").read())
        res = check_config(cfg)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if res.get("checked") and not res.get("ok"):
            rc = 1
    if not a.classify and not a.check_config:
        ap.print_help()
        return 2
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))