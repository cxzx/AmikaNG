# 社区语料贡献目录

把 `.jsonl` 放这里（每行 `{"prompt": "...", "response": "..."}`，可选 `source`/`license` 字段），
提 PR 并在描述声明许可与出处。规则见 [../docs/DATA_COLLECTION.md](../docs/DATA_COLLECTION.md)。

入库前会经 `tools/corpus_ingest.py` 校验（PII/许可/长度/去重）。不含个人身份信息是硬红线。