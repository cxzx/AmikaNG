import json, shutil
from datetime import datetime
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
shutil.copy(P, P.with_suffix(f".json.bak-{datetime.now():%m%d-%H%M}"))
d = json.loads(P.read_text(encoding="utf-8"))

# Copilot 订阅里其实有 5 个不同模型，都能用（已实测）：
#   copilot(自动)、claude-opus-5.5、claude-sonnet-5.5、claude-fable-5、gpt-6.2-sol、gpt-6.1-sol
# 之前统一写成一个 "copilot" 是把模型多样性抹掉了。这里按岗位分工指定具体模型，
# 全部走 Copilot 订阅（不花钱），付费 API 只留在兜底尾巴上。
ASSIGN = {
    "moyan":    ("claude-opus-5.5",    "架构裁决/代码评审要深度推理"),
    "qinglan":  ("claude-fable-5",     "视觉与创作要发散"),
    "songjian": ("claude-sonnet-5.5",  "文档写作长文稳定"),
    "yunchi":   ("gpt-6.2-sol",        "调度与拆解要结构化"),
    "bailu":    ("claude-sonnet-5.5",  "测试用例要细致"),
    "changeng": ("gpt-6.2-sol",        "后端代码与工具调用"),
    "yanzhou":  ("claude-sonnet-5.5",  "数据管线与训练脚本"),
    "xuanpu":   ("claude-opus-5.5",    "算法研究要深推理"),
    "tingyun":  ("gpt-6.1-sol",        "前端实现与快速迭代"),
    "zhiwei":   ("gpt-6.1-sol",        "HR 台账与结构化统计"),
    "shouzhuo": ("gpt-6.1-sol",        "行政流程与清单"),
    "zhiheng":  ("claude-opus-5.5",    "合规判断要严谨"),
    "m13":      ("claude-sonnet-5.5",  "打包脚本与兼容问题"),
    "zhushan":  ("gpt-6.2-sol",        "交付与发版工程"),
    "shiqu":    ("gpt-6.2-sol",        "安装包与安装器实现"),
    "guanlan":  ("claude-opus-5.5",    "学术判断与证据分级"),
    "xinhui":   ("claude-sonnet-5.5",  "实验复现与对照"),
    "caiwei":   ("gpt-6.1-sol",        "招聘台账与跟进"),
}
FAMILY = ["claude-opus-5.5", "claude-sonnet-5.5", "claude-fable-5", "gpt-6.2-sol", "gpt-6.1-sol", "copilot"]
TAIL = ["deepseek-web-chat", "deepseek-web-reasoner", "amika-super-1",
        "deepseek-v4.1-flash-1214", "deepseek-v4-pro", "glm-5.3"]

for m in d["members"]:
    primary, why = ASSIGN.get(m["id"], ("copilot", ""))
    m["model"] = primary
    m["code_model"] = primary
    # 兜底：同族其它 Copilot 模型 → DeepSeek 网页版 → 本机超模 → 付费 API
    chain = [x for x in FAMILY if x != primary] + TAIL
    m["model_fallbacks"] = chain
    m["model_note"] = f"主用 {primary}（Copilot 订阅，{why}）；同族其它模型 + DeepSeek 网页版 + 本机超模兜底，付费 API 排最后。"

d["perm_grants"].append({
    "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "by": "MainAgent（老板：copilot 里的 GPT 和 claude 要拉出来）",
    "action": "restore_model_diversity",
    "note": "把统一的 copilot 拆回具体模型：opus/sonnet/fable/gpt-6.2/6.1 按岗位分工，全部走 Copilot 订阅，付费 API 仅兜底",
    "assign": {k: v[0] for k, v in ASSIGN.items()},
})
d["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
P.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

for m in d["members"]:
    print(f"{m['id']:9s} {m['name']:4s} {m['model']:18s} fb={m['model_fallbacks'][:3]}")