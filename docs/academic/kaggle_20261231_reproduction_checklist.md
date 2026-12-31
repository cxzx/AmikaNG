# Kaggle 2026-12-31 学习笔记补齐与复现清单（任务 T311）

维护人：观澜（学术研究负责人）
日期：2026-12-31
任务：T311（优先级 2）

## 0. 证据分级与本轮边界

- 本轮为纯模型推理交付（L1 末段约束），未执行任何命令，以下未实测项一律标「未验证」。
- 证据分级：
  - A 级（本机真实文件/命令输出）：本轮无（零工具调用）。
  - B 级（会议存档/二手转述）：12-31 团队会议资料，仅作线索，不作事实。
  - C 级（本人旧结论，内部矛盾）：「seed=42」「notebook 全名 name-that-llm.ipynb」与另一条存档「全名均被截断」互相矛盾，判「未验证」，不引用。
- L0 规则 2 遵守：资料中截断/未出现的字段（notebook 全名、数据集全名、提交格式）均找不到出处，标「未验证」。

## 1. 三条核验点（当前状态：全部未验证，附取证命令）

| # | 核验点 | 当前状态 | 下一轮取证命令 | 判定标准 |
|---|--------|----------|----------------|----------|
| 1 | notebook 原名 | 未验证（快照与存档中全名截断/互相矛盾） | `[[shell:Test-Path kaggle/2026-12-31; Get-ChildItem kaggle/2026-12-31 -Recurse -Filter *.ipynb \| Select-Object Name]]` | 文件真实存在且名字可点开到路径 |
| 2 | voicegender 数据来源口径 | 未验证（存档仅说「来自 Kaggle 的语音性别识别数据集」，无一手来源 URL） | `[[shell:Test-Path kaggle/voicegender; Get-ChildItem kaggle/voicegender]]` + 对应 README/dataset 元数据 | 来源 URL/owner/slug 落盘，能指向 Kaggle 页面 |
| 3 | generalist-gaming-agent 详情 | 未验证（本资料未贴出该仓库/说明原文） | `[[fetch:https://www.kaggle.com/competitions/generalist-gaming-agent]]` 或 [[find:generalist-gaming-agent]] | 官方页面/本地文档原文可引行号 |

## 2. 复现清单模板（通用，字段按硬规先定）

复现任一 notebook 必须逐项填写，空值视为未复现：

1. notebook 原名：`<待填，需一手文件路径>`
2. 数据集：名称、来源 URL/owner/slug、下载日期、数据哈希（文件级 SHA-256）
3. 固定切分：**按文件级哈希指纹固定切分，禁止运行时随机切分**（团队既定口径）
4. 随机种子：必须给出具体整数（如 `<待填>`），空值视为未复现
5. 环境与依赖：requirements 版本、Python 版本
6. 指标口径：主指标 + 计算方式，区分「竞赛评测口径」与「本地基线口径」（防止把基线指标误当竞赛指标，待 @云迟 核对）
7. 复跑命令与日志路径：`team/logs/kaggle-<日期>-<slug>.log`
8. 泄漏审计：train/test 是否有重叠指纹（哈希集合交集）；特征是否含目标泄漏（单变量排查）
9. 结果与提交格式：提交 CSV 字段与官方要求比对

### 泄漏审计最小脚本（clean-room，自研）

```python
# scripts/leak_audit.py —— 用法: python scripts/leak_audit.py train.csv test.csv id列名
import hashlib
import sys


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> None:
    import csv

    train_path, test_path, id_col = sys.argv[1], sys.argv[2], sys.argv[3]
    with open(train_path, newline="", encoding="utf-8") as f:
        train_ids = {row[id_col] for row in csv.DictReader(f)}
    with open(test_path, newline="", encoding="utf-8") as f:
        test_ids = {row[id_col] for row in csv.DictReader(f)}
    overlap = train_ids & test_ids
    print(f"train={len(train_ids)} test={len(test_ids)} overlap={len(overlap)}")
    for rid in sorted(overlap)[:10]:
        print("LEAK:", _sha(str(rid)), rid)
    if overlap:
        sys.exit(1)


if __name__ == "__main__":
    main()
