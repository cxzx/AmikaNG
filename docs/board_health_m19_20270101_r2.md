# 听澜岗位巡检｜board_health｜DUTY-20270101-m19-r2（2027-01-01）

## 岗位使命
本地长期记忆检索、向量/关键词混合检索、上下文压缩。本轮重点技能：上下文压缩与预算——
按 token 预算装配上下文：近场原文 / 阶段摘要 / 检索证据分层；长工具结果卸载到磁盘只回指针。

## 冲突声明（先行）
L1 要求「必须执行 board_health 探针并贴真实输出」，本轮同时被限定为纯模型推理（禁止工具标签、只做一次推理）。
两者不可同时满足。按团队事实库既定口径处理：探针命令原文照贴、输出标「未验证·待执行」，
不编造探针输出，不引用历史 DUTY/standup（含 12-31、01-01 各次）充当本轮证据。

## 检查范围
- 岗位技能入口：`team/role_skills.py`（docstring 命令行：`show <id>` / `audit`，见快照头注释）。
- 探针：`board_health`（参数：无）。等价命令（未验证·待执行）：
  `python team/role_skills.py show m19`
  `[[shell:python C:\Users\Terry\DoubaoWork\AmikaTest\team\board_health.py]]`（入口文件名待核实——本轮快照未含该文件，只知探针名为 board_health）
- 目标仓（2026-12-28 拆分）：D:\AmikaRepos\AmikaCore / AmikaQinglong / AmikaTeam / AmikaAssistant / AmikaDSH；D:\AmikaNG 为主库/文档/运行数据。

## 证据（本轮可引用的 L2 只读快照）
1. `team/role_skills.py` L34–L44：命令行含 `show`/`selftest`/`audit`/`write`，技能卡落盘目录
   `D:\AmikaNG\memory\team\role_skills`（环境变量 `AMIKA_ROLE_SKILL_DIR` 可覆盖）——证据级 A。
2. `team/role_skills.py` GENERAL 底座第 4 条「记忆召回与引用」（S21/S02/S22）：
   「近场滑窗 + 阶段摘要 + 检索」组合，召回后按相关度筛选（Self-RAG 思想）——证据级 A。
3. `chat_hub.py` L181/L185：`P.prompt_block(mid, name)[:1400]`、`M.prompt_block(mid, name)[:700]`
   ——现有上下文装配用**硬截断**（按字符数切片），无分层预算、无摘要降级——证据级 A。
   这是本轮最关键的岗位相关发现：硬截断会截断句尾/引用，违反「关键信息不丢」。

## 问题清单（1–3 条，均指向可核对位置）
1. `chat_hub.py` L181、L185：上下文装配按字符硬截断（1400/700），可能截断在词/句中间，
   且没有「近场原文→摘要→检索证据」分层配额。改进：引入 `scripts/context_budget.py` 的
   分层预算装配（见交付二），按预算选入、超限先降级为摘要/卸载指针，而不是一切一刀切。
   状态：问题为已实测（快照可查）；替代实现为已编写、未接入（未验证接入效果）。
2. 长工具结果无统一卸载规范：本轮各次长输出按约定应「卸载到磁盘只回指针」，但未见
   团队级规范文档约束指针格式。改进：在下次具备 shell 的轮次 grep `runtime/` 写指针格式约定。
   状态：未验证（本轮无法取证）。
3. `board_health` 探针入口文件路径待核实：L2 快照与 L1 均只给探针名，未给脚本路径。
   下次 shell 轮第一件事：`Select-String -Path team\*.py -Pattern 'board_health'` 定位。
   状态：未验证。

## 下一步（最小改进行动）
- 立即可做（已交付）：`scripts/context_budget.py` 提供 `assemble()` 分层装配与 `report()` 预算
  使用记录，可直接被 chat_hub 类装配点调用替换硬截断。
- 待下一 shell 轮（未验证）：定位 board_health 入口 → 真跑 → 回贴输出 → 更新本报告证据级。
- 风险：接入 chat_hub 需改两处截断调用点，属行为变更，须过白露回归后合并（推断，未执行）。

## 自检结果
- ① 结论均可指到文件/行号（role_skills.py 快照、chat_hub.py L181/L185）。
- ② 无数字心算；所有「未验证」「待核实」均已标注，未把推断写成事实。
- ③ 未引用历史 DUTY/standup 充当本轮证据；探针输出未编造。
- ④ 上次落盘失败原因（越界路径 team/context_budget.py）已修复：实现移至 scripts/。
```file:scripts/context_budget.py
# -*- coding: utf-8 -*-
"""上下文分层预算装配（听澜岗位技能：上下文压缩与预算）。

按 token 预算装配上下文：近场原文（滑窗）→ 阶段摘要 → 检索证据分层；
超限的段落降级为摘要或卸载为磁盘指针，并输出预算使用报告。

设计约定（与本岗位技能卡一致）：
- 近场原文优先级最高（保证关键信息不丢）；
- 检索证据按相关度分取 top-k，不是全塞；
- 每层超限先降级（原文→摘要→指针），不直接丢弃。

token 估算：无 tokenizer 依赖时用 ~4 字符/token 的保守估计（中文偏保守，
只用于预算控制，不用于计费口径）。接入真实 tokenizer 时替换 est_tokens。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

_CHARS_PER_TOKEN = 4  # 保守估计；接入真实分词器后替换


def est_tokens(text: str) -> int:
    """粗估 token 数。证据级：推断（保守估），非精确分词。"""
    return max(1, len(text) // _CHARS_PER_TOKEN)


def _truncate_at_boundary(text: str, max_chars: int) -> str:
    """在句号/问号/换行边界截断，避免硬截断切在词中间。"""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    for sep in ("。", "！", "？", "\n", "；"):
        idx = cut.rfind(sep)
        if idx > max_chars // 2:
            return cut[: idx + 1]
    return cut


@dataclass
class Segment:
    """一段候选上下文。layer: near原文 / summary摘要 / evidence检索证据 / pointer卸载指针。"""
    layer: str
    text: str
    priority: float          # 越大越先选入
    source: str = ""         # 路径/条目，引用用
    tokens: int = 0

    def __post_init__(self) -> None:
        self.tokens = est_tokens(self.text)


@dataclass
class BudgetReport:
    total_budget: int
    used: int = 0
    kept: list = field(default_factory=list)   # (layer, tokens, source)
    dropped: list = field(default_factory=list)  # (layer, tokens, source, reason)

    def as_dict(self) -> dict:
        return asdict(self)


def _summarize(seg: Segment) -> Segment:
    """降级：原文→首句摘要。真实摘要接入 [[digest:]] / 摘要模型后替换此实现。"""
    first = seg.text.split("。", 1)[0]
    if len(first) < 10:
        first = seg.text[:60]
    return Segment("summary", f"[摘要|{seg.source}] {first}。", seg.priority * 0.8, seg.source)


def _to_pointer(seg: Segment, unload_dir: Path) -> Segment:
    """降级：整段卸载到磁盘，上下文只留指针。"""
    unload_dir.mkdir(parents=True, exist_ok=True)
    path = unload_dir / f"unload_{int(time.time() * 1000)}.txt"
    path.write_text(seg.text, encoding="utf-8")
    return Segment("pointer", f"[已卸载|{seg.layer}|{seg.tokens}tok -> {path.name}]",
                   seg.priority, str(path))


def assemble(segments: list[Segment], budget: int,
             unload_dir: str | Path = "runtime/unload") -> tuple[str, BudgetReport]:
    """按预算装配。返回 (装配文本, 预算报告)。保证 used <= budget。

    选入顺序：优先级降序；同优先级近场原文优先。
    超限段落先尝试降级为摘要，再超限降级为指针，最后才丢弃。
    """
    order = {"near": 0, "evidence": 1, "summary": 2, "pointer": 3}
    segs = sorted(segments, key=lambda s: (-s.priority, order.get(s.layer, 9)))
    report = BudgetReport(total_budget=budget)
    parts: list[str] = []
    used = 0
    for seg in segs:
        if seg.tokens <= budget - used:
            parts.append(seg.text)
            used += seg.tokens
            report.kept.append((seg.layer, seg.tokens, seg.source))
            continue
        # 降级链：原文 -> 摘要 -> 指针 -> 丢弃
        cand = _summarize(seg) if seg.layer == "near" else seg
        if cand.layer != "near" and cand.tokens > budget - used:
            cand = _to_pointer(seg, Path(unload_dir))
        if cand.tokens <= budget - used:
            parts.append(cand.text)
            used += cand.tokens
            report.kept.append((cand.layer, cand.tokens, cand.source))
        else:
            report.dropped.append((seg.layer, seg.tokens, seg.source, "budget"))
    report.used = used
    return "\n".join(parts), report


def report_json(rep: BudgetReport) -> str:
    """预算使用报告（记录用，验收「能说明为什么选这条」）。"""
    return json.dumps(rep.as_dict(), ensure_ascii=False, indent=2)
