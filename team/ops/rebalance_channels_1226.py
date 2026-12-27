# -*- coding: utf-8 -*-
"""通道重排（2026-12-26 晚）：本地 DeepSeek 承担约一半，沐晨云栈只占一小部分。

老板口径（本轮两次纠正）：
  1.「本地 deepseek 不是用来托底的」→ 它必须进主模型位，不是 tail_backends；
  2.「它要顶一半的」→ 约 15/29 人主模型落本地三槽；
  3.「沐晨云栈的占一小部分」→ 付费中转只留 4 人，不做主力产能。

分配（29 人）：
  - 本地 deepseek-local-1/2/3（15 人，占 52%）：测试/文档/PMO/标注/检索/文献/安装包/前端等
    高频、文字型、可拆分任务。代码与对外结论走 code_model 升级到云端。
  - Copilot 订阅（10 人）：架构裁决、法务、财务、算法、设计/视觉、研发工程师——
    要深度推理或图形判断，且包月不按量计费。
  - 沐晨云栈付费（4 人）：后端代码、科研复现、HR 编制、交付发版——要稳定代码质量但量不大。

幂等：重复跑只覆盖同一批字段，配置/花名册均先备份。
"""
import json
import os
import shutil
import time

CFG = os.path.expanduser(r"~\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
ROSTER = os.path.expanduser(r"~\DoubaoWork\AmikaTest\team\roster.json")
TS = time.strftime("%Y%m%d-%H%M%S")

LOCAL_PROVIDERS = [
    {"name": "deepseek-local-1", "type": "openai", "enabled": True,
     "base_url": "http://127.0.0.1:8091/v1", "models": ["deepseek-local-1"]},
    {"name": "deepseek-local-2", "type": "openai", "enabled": True,
     "base_url": "http://127.0.0.1:8092/v1", "models": ["deepseek-local-2"]},
    {"name": "deepseek-local-3", "type": "openai", "enabled": True,
     "base_url": "http://127.0.0.1:8093/v1", "models": ["deepseek-local-3"]},
]

# 本地槽：GPU 槽给最重的文字活，两个 CPU 槽分摊其余
LOCAL = {
    "deepseek-local-1": ["bailu", "songjian", "m13", "shouzhuo", "caiwei"],
    "deepseek-local-2": ["yanzhou", "yunchi", "m24", "guanlan", "m19"],
    "deepseek-local-3": ["shiqu", "tingyun", "m27", "suwen", "lizhun"],
}

# 沐晨云栈付费：只留 4 人（约占 14%）
MUCEN = {
    "changeng": "kimi-k3.2-flash",   # 后端代码
    "xinhui": "glm-5.3",             # 科研复现
    "zhiwei": "glm-5.3",             # HR 编制
    "zhushan": "glm-5.3-flash",      # 交付发版
}

LOCAL_NOTE = ("主模型为本机 DeepSeek-R1-Distill-Qwen-1.5B（Q4_K_M，chatml 模板，三槽 8091/8092/8093）："
              "分诊、任务拆解、摘要、清单、复盘底稿这类文字活用它；代码、架构结论、对外交付升级到 "
              "code_model / model_fallbacks，不要用小模型硬出结论。")
LOCAL_FALLBACKS = ["glm-5.3-flash", "claude-sonnet-5.5"]

# 本地成员里需要把代码甩给云端的岗位：显式钉 code_model
CODE_MODEL = {
    "bailu": "claude-sonnet-5.5", "yanzhou": "claude-sonnet-5.5",
    "shiqu": "claude-sonnet-5.5", "tingyun": "claude-sonnet-5.5",
    "m27": "claude-sonnet-5.5", "m13": "claude-sonnet-5.5",
}


def clean_fallbacks(fb, extra=None):
    out = [x for x in (fb or []) if "deepseek-web" not in str(x)]
    for e in (extra or []):
        if e not in out:
            out.append(e)
    return out


def patch_config():
    cfg = json.load(open(CFG, encoding="utf-8"))
    shutil.copy2(CFG, CFG + ".bak-rebalance-" + TS)
    provs = cfg.setdefault("providers", [])
    for spec in LOCAL_PROVIDERS:
        hit = [p for p in provs if p.get("name") == spec["name"]]
        if hit:
            hit[0].update(spec)
        else:
            provs.append(dict(spec))
    # deepseek-web 已废：显式禁用，避免每次先失败再降级白耗墙钟
    for p in provs:
        if p.get("name") == "deepseek-web":
            p["enabled"] = False
            print("deepseek-web → enabled=False")
    router = cfg.setdefault("router", {})
    print("tail_backends 保持不变 =", router.get("tail_backends"))
    json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("config 写入完成；provider 数 =", len(provs))


def patch_roster():
    r = json.load(open(ROSTER, encoding="utf-8"))
    shutil.copy2(ROSTER, ROSTER + ".bak-rebalance-" + TS)
    slot_of = {}
    for slot, ids in LOCAL.items():
        for i in ids:
            slot_of[i] = slot
    rows = []
    for m in r.get("members", []):
        mid = m.get("id")
        old = str(m.get("model") or "")
        if mid in slot_of:
            m["model"] = slot_of[mid]
            m["model_note"] = LOCAL_NOTE
            m["model_fallbacks"] = clean_fallbacks(m.get("model_fallbacks"), LOCAL_FALLBACKS)
            if mid in CODE_MODEL:
                m["code_model"] = CODE_MODEL[mid]
        elif mid in MUCEN:
            m["model"] = MUCEN[mid]
            m["model_fallbacks"] = clean_fallbacks(m.get("model_fallbacks"), ["claude-sonnet-5.5"])
        else:
            m["model_fallbacks"] = clean_fallbacks(m.get("model_fallbacks"), ["glm-5.3-flash"])
        rows.append((mid, old, m["model"]))
    r["updated"] = time.strftime("%Y-%m-%d %H:%M")
    r["channel_plan_20261226"] = ("本地三槽 15 人（52%）顶产能；Copilot 订阅 10 人管架构/法务/财务/算法/设计；"
                                  "沐晨云栈付费仅 4 人（14%）；deepseek-web 通道停用。")
    json.dump(r, open(ROSTER, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for mid, old, new in rows:
        if old != new:
            print("remap %-8s %-22s -> %s" % (mid, old, new))
    print("成员数 =", len(rows))


if __name__ == "__main__":
    patch_config()
    patch_roster()