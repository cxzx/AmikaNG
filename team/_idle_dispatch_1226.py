import json, subprocess, sys
sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
import autonomy

PYW = r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\pythonw.exe"
TEAM = r"C:\Users\Terry\DoubaoWork\AmikaTest\team"

# 1) 常驻：Kaggle 每日学习（21 点一次，隐藏窗口）
subprocess.Popen([PYW, "kaggle_daily.py", "watch", "--hour", "21"], cwd=TEAM,
                 creationflags=0x00000008 | 0x00000200)

# 2) 空闲人员的活（全部来自今天 Kaggle 简报里的真实条目）
JOBS = [
    ("shiqu", "接入 RAVDESS+TESS 情感语音数据集为语音链路评测基线（只做下载清单+标签规范+10 条抽检，不拉全量）",
     "数据集：kaggle datasets uwrfkaggler/ravdess-emotional-speech-audio（755 赞）、ejlok1/toronto-emotional-speech-set-tess（297 赞）。"
     "交付：docs/study/voice_baseline_2026-12-26.md，含两类数据集的情绪标签集合、采样率/时长统计、与龙女情绪状态机的标签映射草案；"
     "禁止整包下载，先列清单和抽检脚本。"),
    ("m19", "对比 Kaggle「Day 3b - Agent Memory」notebook 的会话记忆结构，产出与我们记忆模块的差异清单",
     "notebook：kaggle5daysofai/day-3b-agent-memory（41108 赞）。读其 session/memory 组织方式，与 team 的短期+长期记忆实现逐项对比，"
     "交付 docs/study/agent_memory_diff_2026-12-26.md，只给差异和可借鉴点，不写代码改造。"),
    ("tanyuan", "调研 name-that-llm、generalist-gaming-agent 两个进行中比赛的赛题口径，判断能否当 Amika 外部评测基准",
     "name-that-llm 截止 2027-01-14（11514 队，50k USD）、generalist-gaming-agent 截止 2027-03-01（3623 队）。"
     "只读赛题页（kaggle CLI 或网页），产出 docs/study/kaggle_bench_review_2026-12-26.md：评测什么能力、数据能否本地复现、是否适合做我们准出基准。"),
    ("yanwei", "复现 quantization 方向高分 notebook 的最小实验：本地同一模型 4bit/8bit 对比",
     "目标是在本机可跑规模上做单变量对比（同模型、同输入、只改量化位宽），记录显存占用、首 token 延迟、输出一致性；"
     "交付 docs/study/quant_ab_2026-12-26.md，跑不动就写清卡在哪（显存/算子），不要编数据。"),
    ("m24", "用 Kaggle 公开数据构造 Amika 互动评测集 v0（50 条：记忆/情绪/角色一致性各若干）",
     "样本来源优先 RAVDESS 情绪标签体系与 100-llm-papers-to-explore 数据集里的题型；交付 data/eval/amika_eval_v0.jsonl（50 条，"
     "字段：id/scene/input/expects/rubric），并给一份评分 rubric 说明。"),
    ("m27", "评估 RAVDESS 的 8 类情绪能否映射到龙女情绪状态机，给出映射表与缺口",
     "RAVDESS 标签为 neutral/calm/happy/sad/angry/fearful/disgust/surprised。逐条对照现有情绪状态机（见 team 语音链路与人格表达模块），"
     "交付 docs/study/emotion_mapping_2026-12-26.md：能一一对应的、需要合并的、状态机缺的，以及 TTS 侧要不要补 prosody 参数。"),
]
made = []
for owner, title, detail in JOBS:
    tid = autonomy.create_task(title, owner, detail=detail, priority=2, by="mingshu")
    made.append(f"{tid} -> {owner}")
print("\n".join(made))