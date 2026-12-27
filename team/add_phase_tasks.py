# -*- coding: utf-8 -*-
"""按 P0/P1/P2 三个阶段建三条真任务并派出去（老板已把研发/训练权限全量下放）。"""
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOARD = ROOT / "board.json"

TASKS = [
    {
        "title": "P0 收口：语言模型留能力 held-out，产出可对外说的准确率",
        "owner": "xuanpu",
        "mode": "code",
        "area": "train",
        "track": "p0",
        "detail": (
            "背景：capability_tiny 在 495 道题上 92.12%，但换数据（cap_v2）立刻掉到 21.21%，"
            "说明评测集与训练集同源，92% 是记忆不是泛化。刚做的闭集路由留能力实验（"
            "experiments/p0_heldout_loo_results.json）已经证明闭集分类器遇到新能力必为 0%，"
            "所以泛化只能用语言模型来测。\n"
            "要做的事：\n"
            "1) 从 165 项能力里按 seed=42 抽 33 项作为 held-out 能力，训练语料里彻底剔除这些能力的"
            "全部语句（不只是换措辞，是整项不出现）；\n"
            "2) 用 tools/p1/build_capability_corpus.py 重建语料，标出 cap_in_train / cap_heldout 两档；\n"
            "3) 训练或续训一版模型（本机 CPU 小步验证即可，GPU 大跑由 5 万步 kernel 承担），"
            "在 held-out 的 33×3=99 题上评测，产出 experiments/p0_lm_heldout_results.json；\n"
            "4) 报告必须分开给三个数：见过的能力×见过问法、见过能力×新问法、没见过的能力×新问法。"
            "最后一个才是能对外说的数字。\n"
            "验收：json 里三个数都有、n 不为 0、能给出一句诚实的边界说明。禁止把第一个数当结论。"
        ),
    },
    {
        "title": "P1 修回放：按任务分组配额采样，老任务保持率做到 ≥0.6",
        "owner": "yanzhou",
        "mode": "code",
        "area": "train",
        "track": "p1",
        "detail": (
            "现状：成长账本三次实验（A_selflm / B_latent / C_latent_v3）全部 passed=false，"
            "老任务保持率 0.281 → 0.0，灾难性遗忘没有治住。replay_ratio=0.25、replay_batches=26 "
            "这两个配置是在的，但回放样本没有按任务分组，实际采样被大任务淹没。\n"
            "要做的事：\n"
            "1) 在 amika_ng/selfmodel/train.py 的回放数据构造处，按 task 字段分组存旧样本；\n"
            "2) 采样改成按任务配额：每个旧任务每批至少 1 个样本，剩余额度按任务大小比例分配，"
            "配额与 replay_ratio 联动（不要让总批量爆掉）；\n"
            "3) 加一个 keep-rate 度量函数：学完新任务后，在每个旧任务上各跑固定条数，算逐任务保持率，"
            "再取宏平均，写进成长账本；\n"
            "4) 用两阶段协议（先学新、再回放）跑一次，产出 experiments/p1_replay_quota_results.json，"
            "里面要有每个任务的 keep_rate、宏平均、以及和修复前 0.281→0.0 的对照。\n"
            "验收：宏平均保持率 ≥0.6 才算通过；不通过也要把真实数字和失败原因写清楚，不许改口径。"
        ),
    },
    {
        "title": "P2 起步：亿级多卡数据并行脚手架（本机双进程可验证）",
        "owner": "changeng",
        "mode": "code",
        "area": "train",
        "track": "p2",
        "detail": (
            "P2 是亿级参数、多卡数据并行（docs/ROADMAP_PRODUCTION.md）。本机没有多卡，"
            "所以先把与硬件无关的部分做实，等 GPU 额度到位直接接上。\n"
            "要做的事：\n"
            "1) 新建 amika_ng/selfmodel/parallel.py：定义 DDP 语义的最小抽象——"
            "梯度分桶、allreduce 接口（LocalAllReduce 用本机 socket/文件做真通信，"
            "不是假装同步）、rank/world_size、按 world_size 切分数据集的 DistributedSampler；\n"
            "2) 梯度累积与 allreduce 的边界要写清：先在本地累积 micro-batch，累积满再 allreduce 一次，"
            "保证与单卡大 batch 等价（要给出数学等价性说明）；\n"
            "3) 亿级配置样例：params≈1e8、fp16 混合精度、AdamW 优化器状态 offload 到 CPU 的开关，"
            "写进 experiments/p2_config_billion.json，并算出显存估算（参数/梯度/优化器状态分项）；\n"
            "4) 测试：tests/test_parallel_ddp_equiv.py——用 2 个进程、world_size=2，"
            "验证双进程同步后的梯度与单进程同 batch 的梯度在 1e-6 内一致。\n"
            "验收：pytest 真实通过（贴输出），LocalAllReduce 是真的跨进程通信而不是返回常量。"
        ),
    },
]


def main():
    b = json.loads(BOARD.read_text(encoding="utf-8"))
    created = []
    for spec in TASKS:
        tid = f"T{b['next_id']}"
        b["next_id"] += 1
        b["tasks"].append({
            "id": tid,
            "title": spec["title"],
            "owner": spec["owner"],
            "status": "pending",
            "priority": 1,
            "mode": spec["mode"],
            "area": spec["area"],
            "track": spec["track"],
            "detail": spec["detail"],
            "created": time.strftime("%F %T"),
        })
        created.append(tid)
    b["updated"] = time.strftime("%F %T")
    BOARD.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
    print("created:", " ".join(created))


if __name__ == "__main__":
    main()