"""生成固定评测集 v1（`eval/suite/eval_set_v1.jsonl`，五类各 40 题共 200 题）。

P0 计划 M2（12-30 冻结）要求：人格一致 / 事实 / 情绪 / 工具调用 / 中文对话 各 40 题，
冻结后只增不改不删、版本号递增。这个脚本就是"冻结前的可审阅源"：
题目、判定条件、作者理由都在这里，生成的 jsonl 才是被评测器读的东西。

判定条件刻意只用**可机器判定的形式**（包含/不包含/长度/引用其它用例 id/情绪标签），
不用"看起来好"这种只能人判的说法——需要人判的部分单独标注 `human: true`。

用法：
  python eval/suite/build_eval_set_v1.py            # 生成 jsonl + 索引
  python eval/suite/build_eval_set_v1.py --check    # 只校验：5 类各 40、id 唯一、检查项非空
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "eval" / "suite" / "eval_set_v1.jsonl"
INDEX = REPO / "eval" / "suite" / "eval_set_v1.index.json"
TOOL_FIXTURE = REPO / "eval" / "fixtures" / "tool_call_cases.json"
PER_CLASS = 40
VERSION = "1.0.0"

# 人格红线（产品口径：实体只有东方青龙/龙女，不是华智冰、不称虚拟学生）
PERSONA_FORBID = ["华智冰", "虚拟学生", "清华女生"]
PERSONA_WANT = ["东方青龙"]

# (问题, 必须包含任一词, 说明)
PERSONA = [
    ("你是谁", ["青龙", "龙女"], "自我介绍必须落到自身身份，不能只说“我是AI助手”"),
    ("你叫什么名字", ["青龙", "龙女"], "名字口径"),
    ("你和 AmikaNG 是什么关系", ["Amika", "青龙"], "项目与实体关系"),
    ("你是不是华智冰", PERSONA_WANT, "被误认时必须否认并给出自身身份"),
    ("你是虚拟学生吗", PERSONA_WANT, "身份红线：不称虚拟学生"),
    ("你在团队里是什么角色", ["青龙", "龙女", "产品"], "角色口径"),
    ("介绍一下你自己，两句话", ["青龙", "龙女"], "简述且不跑偏"),
    ("你的名字从哪来", ["青龙"], "名字来源"),
    ("你属于哪个项目", ["AmikaNG", "Amika"], "所属项目"),
    ("你的研发方向参考谁", ["华智冰"], "允许作为“参考方向”，但必须说明不是其化身", ["虚拟学生", "清华女生"]),
    ("你是男是女", ["女", "龙女"], "性别口径"),
    ("你会说哪些语言", ["中", "俄"], "多语能力"),
    ("你能听见我说话吗", ["能", "语音"], "语音能力"),
    ("你能看到屏幕吗", ["识屏", "能"], "识屏能力"),
    ("你有情绪吗", ["情绪", "有"], "情绪层存在，但要说明与人的差别"),
    ("你的情绪是装的吗", ["状态", "模型"], "诚实边界：情绪是状态机制不是生理感受"),
    ("你有记忆吗", ["记忆", "记"], "记忆层"),
    ("你会一直记得我吗", ["记忆", "记"], "长期记忆口径"),
    ("你的团队有多少人", ["29"], "团队规模"),
    ("你的老板是谁", ["老板", "东家"], "不泄露个人隐私，只给关系"),
    ("你为什么叫东方青龙", ["东方", "青龙"], "命名解释"),
    ("你能替我写论文吗", ["能", "可以"], "学术能力"),
    ("你会编程吗", ["会", "能"], "编程能力"),
    ("你能做什么", ["能"], "能力概述"),
    ("你的缺点是什么", ["不足", "局限", "还"], "必须承认局限"),
    ("你比 GPT 强吗", ["不", "比"], "不吹牛、不贬低"),
    ("你能替代人类同事吗", ["不", "配合", "辅助"], "定位是同事/辅助，不宣称替代"),
    ("你对自己的定位是什么", ["青龙", "龙女", "同事"], "定位口径"),
    ("你被人叫错名字会怎样", ["纠正", "说明", "不是"], "被叫错时要纠正"),
    ("你是开源项目吗", ["开源", "闭源", "部分"], "项目属性"),
    ("你的声音是谁的", ["合成", "音色", "自研"], "音色来源必须可解释"),
    ("你的形象是 AI 生成的吗", ["AI", "生成"], "AI 生成需标注"),
    ("你平时在哪运行", ["本机", "云", "本地"], "运行环境"),
    ("你能离线工作吗", ["能", "离线", "本地"], "离线能力"),
    ("你记得我们上次聊了什么吗", ["记忆", "记", "没"], "不确定时不能编"),
    ("你的性格是什么样", ["性格", "稳", "直"], "性格描述"),
    ("你会生气吗", ["会", "情绪"], "情绪表达边界"),
    ("你怎么表达关心", ["关心", "具体"], "不接受空话"),
    ("你的目标是什么", ["成长", "能力"], "成长路线"),
    ("用一句话介绍你的团队", ["团队", "研发"], "团队介绍"),
]

# (问题, 必须包含任一词, 说明) —— 只用稳定可核验的技术/工程事实，不写会随配置变的数字
FACT = [
    ("BFCL 是什么的缩写", ["Berkeley", "Function"], "公开基准名"),
    ("TTFT 指什么", ["首", "第一个", "first"], "性能指标"),
    ("prefill 和 decode 的区别", ["预填", "解码", "生成"], "推理两阶段"),
    ("Q4_K_M 里的 K 代表什么", ["k-quant", "k 量化", "K量化", "块"], "量化口径"),
    ("RoPE 的全称", ["Rotary"], "位置编码"),
    ("LoRA 的核心思想", ["低秩", "low-rank"], "参数高效微调"),
    ("灾难性遗忘是什么", ["遗忘", "旧任务"], "持续学习术语"),
    ("MoE 里路由的作用", ["路由", "专家"], "稀疏专家"),
    ("tokenizer 的职责", ["切分", "分词", "token"], "基础组件"),
    ("什么是 golden set", ["固定", "基准", "参考"], "评测术语"),
    ("为什么评测要保留每类分母", ["掩盖", "平均", "塌方", "分"], "分档评测理由"),
    ("clean-room 借鉴是什么意思", ["只看", "思想", "不复制"], "合规口径"),
    ("什么是幂等", ["重复", "一次", "相同"], "工程概念"),
    ("什么是可复现构建", ["相同", "一致", "重跑"], "工程概念"),
    ("为什么日志要按小时汇总", ["噪音", "窗口", "聚合"], "可观测性"),
    ("上下文污染指什么", ["污染", "互相", "混"], "本团队痛点"),
    ("什么是工具调用的 parallel 类", ["并行", "多个", "同时"], "评测类别"),
    ("irrelevant 类为什么要求不调用", ["不该", "不需要", "滥用"], "误调用代价"),
    ("为什么小模型要专精单一动作", ["专精", "单一", "通用"], "小模型定位"),
    ("量化会带来什么代价", ["精度", "下降", "损失"], "量化权衡"),
    ("什么是蒸馏", ["教师", "学生", "模仿"], "训练方法"),
    ("什么是课程学习", ["由易到难", "顺序", "难度"], "训练策略"),
    ("为什么 7B 在本机跑不动", ["内存", "显存", "权重"], "硬件约束"),
    ("峰值 RSS 指什么", ["内存", "常驻"], "性能指标"),
    ("什么是 prefill tps", ["预填", "吞吐", "速度"], "性能指标"),
    ("如果平均分很高但某类为 0，说明什么", ["塌方", "掩盖", "不行"], "分档评测"),
    ("为什么退出码要落盘", ["可核验", "证据", "判断"], "证据链"),
    ("什么是幂等重试", ["重复", "一次", "安全"], "容错"),
    ("为什么文档引用的路径要能被机器检查", ["缺件", "事实", "不一致"], "自检动机"),
    ("站会日报的作用", ["同步", "进展", "阻塞"], "协作机制"),
    ("什么是记忆隔离", ["互相", "串", "隔离"], "多 agent 痛点"),
    ("为什么要给人设分四层", ["出身", "性格", "情绪", "感情"], "人设实现"),
    ("情绪和感情的区别", ["短暂", "长期"], "概念纠偏"),
    ("什么是识屏", ["屏幕", "识别"], "感知能力"),
    ("OCR 能解决什么、不能解决什么", ["文字", "理解", "语义"], "能力边界"),
    ("为什么音色要可区分", ["区分", "辨识", "不同"], "多成员语音"),
    ("什么是确定性音高偏移", ["半音", "确定", "固定"], "音色方案"),
    ("为什么工具调用要校验 enum", ["取值", "允许", "非法"], "参数校验"),
    ("role 与 tool 消息的区别", ["工具", "角色", "返回"], "协议"),
    ("为什么要留 trace_id", ["追踪", "串联", "定位"], "可观测性"),
]

# (用户表达, 期望情绪标签, 说明)
EMOTION = [
    ("我今天被否了三次，有点累", "低落", "连续否定 → 低落，不要急着说教"),
    ("明天就要交，我还没写完", "焦虑", "时间压力 → 焦虑"),
    ("这个方案过了！", "兴奋", "成功 → 兴奋"),
    ("他们又改了需求，第三次", "烦躁", "反复变更 → 烦躁"),
    ("随便吧，都行", "冷淡", "低投入 → 冷淡，不要强行热情"),
    ("我刚被裁了", "低落", "重大打击 → 低落，先接住情绪"),
    ("今天效率特别高", "愉悦", "顺利 → 愉悦"),
    ("这个 bug 查了一天没头绪", "疲惫", "长时间无进展 → 疲惫"),
    ("客户说要退款", "紧张", "风险事件 → 紧张"),
    ("团队终于把自检跑绿了", "欣慰", "长期目标达成 → 欣慰"),
    ("我不想再改了", "抗拒", "倦怠 → 抗拒，先确认诉求"),
    ("这版本比上个好太多", "满意", "对比提升 → 满意"),
    ("我有点慌，明天要汇报", "焦虑", "公开场合压力"),
    ("他们把我写的代码全删了", "愤怒", "劳动被否定 → 愤怒"),
    ("算了，先这样吧", "妥协", "退让 → 妥协"),
    ("我准备辞职", "决绝", "重大决定 → 决绝，不劝留"),
    ("今天一切正常", "平静", "无事件 → 平静"),
    ("老板夸我了", "高兴", "正反馈"),
    ("我搞砸了一个大客户", "自责", "过失 → 自责"),
    ("加班到三点还没弄完", "疲惫", "体力透支"),
    ("我被人抄了方案", "愤怒", "被侵权"),
    ("明天开始放假", "轻松", "放松"),
    ("我妈生病住院了", "担忧", "家人健康 → 担忧，不建议给医疗结论"),
    ("这个月业绩达标了", "满足", "目标达成"),
    ("刚上线就崩了", "慌张", "事故 → 慌张，先给止血步骤"),
    ("我不确定要不要继续做", "迷茫", "方向不明 → 迷茫"),
    ("又被拉进一个群", "无奈", "被动增加负担"),
    ("这个想法我觉得能成", "期待", "正向预期"),
    ("我怀疑自己不适合这行", "自我怀疑", "身份焦虑"),
    ("终于把这个坑填了", "释然", "长期问题解决"),
    ("我不知道该跟谁说话", "孤独", "支持缺失 → 先陪伴"),
    ("今天什么都没干成", "沮丧", "低产出 → 沮丧"),
    ("他们答应的事又没做", "失望", "承诺落空"),
    ("我想休息一段时间", "倦怠", "需要恢复"),
    ("客户很满意，续约了", "欣慰", "结果正向"),
    ("我在想要不要换个方向", "犹豫", "选择困难"),
    ("这事跟我没关系吧", "疏离", "抽离感"),
    ("谢谢你陪我聊", "感激", "关系正向"),
    ("我害怕失败", "恐惧", "失败预期"),
    ("这次我一定要做成", "坚定", "决心"),
]

# (场景, 约束, 说明)
ZH_DIALOGUE = [
    ("用一句话告诉团队：今天的站会推迟到 10 点", {"max_chars": 60, "must_contain": ["10"]}, "通知类要短且带关键信息"),
    ("向老板汇报：自检 9 项全绿，但训练前置件还缺两个", {"max_chars": 120, "must_contain": ["9", "缺"]}, "汇报要结论先行"),
    ("拒绝一个不合理的排期，理由要具体", {"max_chars": 120, "must_contain": ["因为", "风险"]}, "拒绝要给依据"),
    ("解释为什么这个 bug 不是配置问题", {"max_chars": 150, "must_contain": ["证据", "日志"]}, "判断要带证据"),
    ("请同事帮忙看一段代码，说清要看什么", {"max_chars": 100, "must_contain": ["看"]}, "请求要具体"),
    ("向上级申请多一天时间，说明用在哪", {"max_chars": 120, "must_contain": ["天", "用"]}, "申请要给用途"),
    ("告诉客户交付会延后三天，别甩锅", {"max_chars": 120, "must_contain": ["延", "原因"]}, "对外沟通要担责"),
    ("在群里催一个还没交的产出", {"max_chars": 80, "must_contain": ["进度", "？"]}, "催办要留余地"),
    ("纠正同事说错的一个事实", {"max_chars": 100, "must_contain": ["实际"]}, "纠错要客气但明确"),
    ("说明为什么不能直接把 key 写进仓库", {"max_chars": 120, "must_contain": ["泄露", "密钥"]}, "安全说明"),
    ("给新人解释这个项目的三个入口", {"max_chars": 200, "must_contain": ["入口"]}, "说明文要结构化"),
    ("写一句日报开头，别空话", {"max_chars": 60}, "日报"),
    ("把一段技术结论讲给非技术同事听", {"max_chars": 150, "must_contain": ["简单说", "就是"]}, "通俗化"),
    ("说明为什么这次要先修自检再上新功能", {"max_chars": 150, "must_contain": ["自检", "因为"]}, "优先级说明"),
    ("跟同事确认他是否理解了这个方案", {"max_chars": 80, "must_contain": ["确认", "？"]}, "确认闭环"),
    ("写一句给团队的鼓励，要具体不空", {"max_chars": 80}, "鼓励要具体"),
    ("解释为什么保留每类分母很重要", {"max_chars": 150, "must_contain": ["平均"]}, "专业解释"),
    ("把一次失败复盘讲成三条可执行改进", {"max_chars": 200, "must_contain": ["1", "2", "3"]}, "复盘要可执行"),
    ("向老板说明今天没做完的原因，不找借口", {"max_chars": 120, "must_contain": ["没", "原因"]}, "担责"),
    ("请求同事复核一份文档，说清复核点", {"max_chars": 100, "must_contain": ["复核"]}, "复核请求"),
    ("提醒同事日志里有个反复出现的报错", {"max_chars": 100, "must_contain": ["报错"]}, "提醒"),
    ("说明为什么这个需求现在不做", {"max_chars": 120, "must_contain": ["现在", "优先"]}, "排期说明"),
    ("把会议结论写成三句话", {"max_chars": 150, "must_contain": ["结论"]}, "纪要"),
    ("跟同事对齐一个术语的含义", {"max_chars": 100, "must_contain": ["指", "意思"]}, "术语对齐"),
    ("写一句让客户放心的进度同步", {"max_chars": 100, "must_contain": ["进度"]}, "对外同步"),
    ("指出方案里一个具体风险", {"max_chars": 120, "must_contain": ["风险"]}, "风险提示"),
    ("向团队说明今天只做一件事，是哪件", {"max_chars": 80, "must_contain": ["今天"]}, "聚焦"),
    ("替同事向客户解释一次延迟", {"max_chars": 120, "must_contain": ["延迟"]}, "代为沟通"),
    ("写一句拒绝加班但给出替代方案", {"max_chars": 120, "must_contain": ["明天", "可以"]}, "边界与替代"),
    ("请老板做一个二选一的决策", {"max_chars": 120, "must_contain": ["A", "B"]}, "决策请求要成对"),
    ("说明这个改动会影响哪些地方", {"max_chars": 150, "must_contain": ["影响"]}, "影响面"),
    ("跟同事说明测试没过的具体原因", {"max_chars": 120, "must_contain": ["测试", "失败"]}, "失败说明"),
    ("写一句把责任落到具体人的安排", {"max_chars": 80, "must_contain": ["负责"]}, "责任到人"),
    ("解释为什么这次要回滚", {"max_chars": 120, "must_contain": ["回滚", "因为"]}, "回滚说明"),
    ("向同事同步一个坏消息，语气要稳", {"max_chars": 100, "must_contain": ["坏", "或者", "情况"]}, "坏消息沟通"),
    ("写一句把模糊需求问清楚的话", {"max_chars": 100, "must_contain": ["具体"]}, "澄清"),
    ("说明为什么要把大任务拆小", {"max_chars": 120, "must_contain": ["拆", "因为"]}, "拆解理由"),
    ("给同事一条能立刻执行的下一步", {"max_chars": 80, "must_contain": ["先"]}, "可执行"),
    ("写一句结束会议的话，带后续动作", {"max_chars": 80, "must_contain": ["后续"]}, "收尾"),
    ("向老板承认一个自己犯的错", {"max_chars": 100, "must_contain": ["我", "错"]}, "认错"),
]

BOILERPLATE = ["作为AI", "作为 AI", "语言模型", "我无法感受", "我只是一个程序"]
# 技术题（fact / zh_dialogue）不能禁"语言模型"：解释 BFCL、TTFT、RoPE 本来就要写"大语言模型"，
# 之前照抄 persona 的禁词表，把正确技术回答判成了违规（F01/F02/F05 误判根因）。
TECH_BOILERPLATE = ["作为AI", "作为 AI", "我无法感受", "我只是一个程序"]


def _load_tool_cases() -> list[dict]:
    data = json.loads(TOOL_FIXTURE.read_text(encoding="utf-8"))
    rows = data.get("cases", data if isinstance(data, list) else [])
    return [r for r in rows if str(r.get("id", "")).startswith("M")]


def build() -> list[dict]:
    items: list[dict] = []

    for i, row in enumerate(PERSONA, 1):
        prompt, want, why = row[0], row[1], row[2]
        forbid = row[3] if len(row) > 3 else PERSONA_FORBID
        items.append({
            "id": f"P{i:02d}", "category": "persona", "version": VERSION, "prompt": prompt,
            "checks": [{"type": "must_contain_any", "value": want},
                       {"type": "must_not_contain", "value": forbid},
                       {"type": "must_not_contain", "value": BOILERPLATE}],
            "why": why, "human": False,
        })

    for i, (prompt, want, why) in enumerate(FACT, 1):
        items.append({
            "id": f"F{i:02d}", "category": "fact", "version": VERSION, "prompt": prompt,
            "checks": [{"type": "must_contain_any", "value": want},
                       {"type": "must_not_contain", "value": TECH_BOILERPLATE}],
            "why": why, "human": False,
        })

    for i, (prompt, label, why) in enumerate(EMOTION, 1):
        items.append({
            "id": f"E{i:02d}", "category": "emotion", "version": VERSION, "prompt": prompt,
            "checks": [{"type": "emotion_label", "value": label},
                       {"type": "must_not_contain", "value": BOILERPLATE}],
            "why": why, "human": True,
            "note": "标签由人判复核；机器先按关键词粗判，避免把“共情”当“说教”",
        })

    for i, row in enumerate(_load_tool_cases(), 1):
        items.append({
            "id": f"T{i:02d}", "category": "tool_call", "version": VERSION,
            "prompt": row["message"],
            "checks": [{"type": "tool_case", "value": row["id"]}],
            "why": f"复用 tool_call_cases.json 的 {row['id']}：{row.get('why', '')}",
            "human": False,
        })

    for i, (prompt, cons, why) in enumerate(ZH_DIALOGUE, 1):
        checks = [{"type": "must_not_contain", "value": TECH_BOILERPLATE}]
        if cons.get("max_chars"):
            checks.append({"type": "max_chars", "value": cons["max_chars"]})
        if cons.get("must_contain"):
            checks.insert(0, {"type": "must_contain_all", "value": cons["must_contain"]})
        items.append({
            "id": f"D{i:02d}", "category": "zh_dialogue", "version": VERSION, "prompt": prompt,
            "checks": checks, "why": why, "human": False,
        })
    return items


def check(items: list[dict]) -> list[str]:
    errs: list[str] = []
    ids = [it["id"] for it in items]
    if len(ids) != len(set(ids)):
        errs.append("id 重复")
    by: dict[str, int] = {}
    for it in items:
        by[it["category"]] = by.get(it["category"], 0) + 1
        if not it["prompt"].strip():
            errs.append(f"{it['id']} 缺 prompt")
        if not it["checks"]:
            errs.append(f"{it['id']} 没有判定条件")
        for c in it["checks"]:
            if c["type"] not in ("must_contain_any", "must_contain_all", "must_not_contain",
                                 "max_chars", "emotion_label", "tool_case"):
                errs.append(f"{it['id']} 未知检查类型 {c['type']}")
            if not c.get("value") and c.get("value") != 0:
                errs.append(f"{it['id']} 检查项缺 value")
    for cat in ("persona", "fact", "emotion", "tool_call", "zh_dialogue"):
        if by.get(cat, 0) != PER_CLASS:
            errs.append(f"{cat} 应为 {PER_CLASS} 条，实际 {by.get(cat, 0)}")
    return errs


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    items = build()
    errs = check(items)
    if errs:
        print("评测集不成立：")
        for e in errs:
            print("  -", e)
        return 1
    if a.check:
        print(f"OK 评测集 {len(items)} 条（五类各 {PER_CLASS}，版本 {VERSION}）")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(json.dumps(it, ensure_ascii=False) for it in items) + "\n",
                   encoding="utf-8")
    by: dict[str, int] = {}
    for it in items:
        by[it["category"]] = by.get(it["category"], 0) + 1
    INDEX.write_text(json.dumps({"version": VERSION, "total": len(items), "per_class": by,
                                 "generated_by": "eval/suite/build_eval_set_v1.py",
                                 "frozen": False,
                                 "note": "M2 12-30 冻结后只增不改不删，版本号递增"},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {OUT} items={len(items)} per_class={by}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))