# 语料数据收集（社区共建）

目标：为自研模型（P0 超模 → P1 千万参数）收集高质量对话语料。**结构/权重自研，语料靠社区共建**；
所有入库语料经过校验、去重、评测门防回退三道关。

## 贡献通道

1. **GitHub Issue**：选「语料贡献」模板，粘贴 JSONL（每行 `{"prompt":..., "response":...}`）。
2. **GitHub PR**：把 `.jsonl` 文件放进 `corpus/contrib/`，文件名 `主题_日期.jsonl`，PR 描述写许可与出处。
3. **Kaggle**：公开数据集 `amika-ng-seed-corpus` 的评论/建议区提交配对或纠错（账号就绪后开通）。
4. 纠错同样欢迎：对现有回答给出更好的 response，注明原 prompt。

## 红线（违反即拒收）

- 不含个人身份信息：真实姓名、电话、邮箱、住址、证件号、账号密码。
- 不含未授权版权文本（书籍/论文/歌词大段摘录）；引用需许可兼容并注明出处。
- 不含违法、仇恨、色情、自伤教唆内容；工具/隐私类样本必须是**拒答或安全示范**。
- 许可仅限：原创同意 MIT、CC0、CC-BY、Apache-2.0。

## 入库管线

```
corpus/contrib/*.jsonl  或  issue 粘贴
   → tools/corpus_ingest.py  校验(PII/许可/长度) + 去重 + 规范化
   → data/p1/corpus_contrib.jsonl（本机，不入库）
   → 合并进训练语料 → tools/p1/train.py（评测门不回退才存 best）
```

校验器会拒收：空串、超长（prompt>2000 / response>4000 字符）、命中 PII 正则、许可不在白名单、重复对。
运行：`python tools/corpus_ingest.py --in 贡献.jsonl --out 合并.jsonl [--dry-run]`

## 隐私与合规

- 收集过程不记录贡献者身份以外的任何信息；issue/PR 公开可见，请勿粘贴私密内容。
- 训练产物按 AI 合规标识要求标注；语料来源清单随版本发布（`corpus/contrib/` 保留出处）。