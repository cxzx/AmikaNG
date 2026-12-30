# T256｜技术路线论证：长上下文外推走「KV 量化压缩」还是「位置编码外推」

- 任务：T256｜优先级 2｜技术路线论证
- 日期：2026-12-30
- 结论人：探源（自动席位，最终拍板仍归人）
- 状态：建议路线已给出，附可推翻条件

## 0. 问题定义（尚未定论）

青龙模型需要把有效上下文从当前规模扩到长文档/多轮会话场景。两条候选路线：

- **路线 A：KV Cache 量化压缩**——保持模型结构与训练不变，推理时把 KV cache 降到 8bit/4bit，用压缩换可容纳的上下文长度。
- **路线 B：位置编码外推（RoPE base / NTK / YaRN 类缩放）**——改旋转位置编码的频率基数并做少量长序列继续训练，让模型直接外推到更长上下文。

（第三条「隐状态记忆 vs 检索」属于不同的记忆架构问题，不在本次论证范围；若后续要做超长会话持久记忆，另开任务。）

## 1. 证据与现状（区分：仓库事实 / 外部常识 / 未验证）

### 1.1 仓库内可引用的事实

| 证据 | 出处 |
|---|---|
| 本地已有 mrd 量化体检工具，可真跑 `mrd:quant bits=4` 得到压缩率与误差 | L1 环境事实（调度器工具表） |
| 本地已有 `mrd:ckpt` / `mrd:train` / `mrd:eval`，可做小步训练与验证集 loss 对比 | L1 环境事实（调度器工具表） |
| 本地语料：`data/medical/cn`（15 份 jsonl）、`data/medical/en`（11 份）、`docs/datasets/*.manifest.json` | L1 环境事实 |
| 学术检索通道：`tools/lit_search.py`（PubMed/Europe PMC/arXiv/OpenAlex/Crossref 五源合并）、`team/plugins/websearch.py` 带来源 URL | 快照：D:\AmikaRepos\AmikaTeam\team\plugins\websearch.py 模块 docstring |
| 学术站入口 `team/tools/xueshu789.py`（中文/英文/医学三库，`list`/`entry` 子命令） | 快照：C:\Users\Terry\DoubaoWork\AmikaTest\team\tools\xueshu789.py 文件头 |

**找不到出处的、本轮不引用的东西**：青龙模型当前的上下文窗口数值、当前 RoPE base 配置、现有 KV cache 实现位置。这些在 L2 快照中没有出现，标「待核实」。取证的下一步命令（供人工/下一轮执行）：

```bash
git grep -n "rope" -- AmikaQinglong/ AmikaCore/
git grep -n "max_position\|context_length\|n_ctx" -- AmikaQinglong/
