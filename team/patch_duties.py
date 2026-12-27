"""把 DeepSeek 招聘岗位族映射成青龙研发组各成员的兼管职能（写回 roster.json）。"""
import json
from pathlib import Path

ROSTER = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")

DUTIES = {
    "moyan": ["Agent Harness 架构（全栈研发骨架）", "AI 云服务解决方案架构师", "技术裁决与 ADR"],
    "yunchi": ["AI 产品经理", "AI 产品运营", "数据分析师", "AGI 业务管培（梯队轮岗与成长路径）"],
    "songjian": ["模型策略产品经理", "Agent 数据策略（芯片/安全/游戏/具身）", "文档与知识库"],
    "qinglan": ["前端/客户端开发（客户端侧）", "具身研发（数字人具身表现）", "多模态理解的具身侧"],
    "tingyun": ["前端/客户端开发工程师", "Agent 平台开发工程师", "Agent Harness 前端"],
    "bailu": ["测试开发工程师", "评测闸门与回归", "视觉/语音验收"],
    "changeng": ["AI 平台运维工程师", "IT 基础设施", "IDC 与资源台账", "超算集群研发",
                  "高性能分布式存储", "Agent 弹性计算研发", "大模型训练/推理框架工程"],
    "yanzhou": ["预训练数据工程师", "数仓基建工程师", "预训练（数据）研究员",
                "后训练（数据）研究员", "语料质量闸"],
    "xuanpu": ["高性能算子/通信/编译器", "预训练（算法）研究员", "后训练（算法）研究员",
               "Frontier（持续学习/自进化/新范式）研究员", "多模态理解（算法）研究员",
               "Agent 训练框架工程师", "AI 搜索算法"],
}

r = json.loads(ROSTER.read_text(encoding="utf-8"))
for m in r["members"]:
    m["duties"] = DUTIES.get(m["id"], [])
r["updated"] = "2026-12-24 13:10:00"
r["duty_source"] = "参考 DeepSeek 招聘岗位族（ent.deepseek.com 公开招聘页，2026-12-24 浏览）；仅映射职能，不涉及其源码/内部资料"
ROSTER.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
print("members:", len(r["members"]))
for m in r["members"]:
    print(f"  {m['name']:<4} {len(m['duties'])} 项：{m['duties'][0] if m['duties'] else '-'}")