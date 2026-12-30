# T302 引用证据分级审计：诊断与最小修复方案

## 结论

本轮应交付诊断方案，不再落源码。连续三次落盘失败后，任务已按自动裁决降级；上次真实失败原因是代码校验未通过且发生回滚，落盘边界收紧为只允许 `amika_ng`、`experiments`、`scripts`、`tests`、`docs`、`team`、`os`、`outbox`。本轮唯一交付为本文档。

## 根因证据

| 项目 | 证据 | 判定 |
|---|---|---|
| 降级状态 | 任务快照中的“本题代码落地已多次被驳回，已自动降级为诊断方案文档任务” | 本轮不得改源码 |
| 上次失败原因 | 任务快照中的“连续 3 次落盘失败，自动改交诊断/最小修复方案”及“代码校验未通过，已回滚” | 已有真实失败；快照未提供校验命令、原始日志或失败行 |
| 权限边界 | 任务快照拒绝 `D:/[凭据].py`，只允许向 `amika_ng`、`experiments`、`scripts`、`tests`、`docs`、`team`、`os`、`outbox` 下落盘 | 原方案若绕过目录边界会再次整批回滚 |
| 缺失实现证据 | 可见只读快照只展示占位片段：`# 完整实现见上方下载文件`、证据分级 A/B/C/D、通过/降级/驳回、最低等级 B、URL拒收 | 不足以确认原脚本完整逻辑、接口或真实校验结果 |
| 审计范围未定 | 快照未给出本轮选定的 3 篇论文标题、作者、年份、原文链接或失败文件行 | 不应虚构论文、链接、通过/降级/驳回数量或审计记录 |

证据来源：`prompt-88644-1798647868740.txt` 的任务快照与只读资料摘录；其中本轮命名、人工结论和旧结论均受 L1 降级规则约束。

## 最小修复方案

1. 先恢复并锁定目录边界：
   - 创建审计产物时只允许修改 `docs/research/citation_audit.md`、`docs/research/citation_audit.json` 和 `scripts/academic/audit_citations.py`。
   - 不允许修改仓库根 README、产品配置、模型、训练、数据或构建产物。
   - 不允许保存或输出密钥、凭据或付费文献正文。

2. 编写最小脚本接口：
   - 输入：一份 JSON 审计清单。
   - 校验项：引用结构、可访问 URL 格式、证据等级。
   - 输出：逐条状态 `通过`、`降级`、`驳回`。
   - 默认最低等级：B；低于 B 的结论标记待核验或驳回。
   - 只接受 arXiv、DOI 或官网原始来源；拒绝二手博客替代原始来源。
   - 不读取、下载或抄录论文正文，不把推断写成实验事实。

3. 建立逐条审计记录：
   - 原文链接；
   - 引用位置；
   - 证据等级；
   - 复核状态；
   - 是否能支持结论；
   - 驳回原因。

4. 选定论文后逐条执行脚本，并在 Markdown 中记录：
   - songjian 派给自己审计本轮选定的 3 篇论文；
   - 每篇的通过、降级或驳回状态；
   - 总计；
   - 失败文件行；
   - 可访问原文 URL。

## 建议代码片段

此处只给最小接口骨架，不落盘、不替代真实实现：

```python
MIN_LEVEL = "B"
LEVEL_ORDER = {"A": 4, "B": 3, "C": 2, "D": 1}


def audit_record(record):
    url = record.get("source_url", "")
    level = record.get("evidence_level", "").upper()

    if level not in LEVEL_ORDER:
        return "驳回", "证据等级不合法"
    if not url.startswith(("https://arxiv.org/", "https://doi.org/", "https://")):
        return "驳回", "原文链接格式不合规"
    if LEVEL_ORDER[level] < LEVEL_ORDER[MIN_LEVEL]:
        return "降级", "证据等级低于最低阈值 B"
    if not record.get("supports_conclusion"):
        return "驳回", "引用不能支持结论"
    return "通过", ""
