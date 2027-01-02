# T353 VoiceGender 冻结测试集封存与泄露审计诊断方案

## 结论

本轮只交诊断文档，不改源码、不封存数据。

冻结状态必须保持 `sealed=false`：

1. 未取得玄圃提供的原始冻结集逐字节 SHA-256 和实际行数。
2. 上次回归测试中的 13-gram 泄露审计未返回预期配对：要求数量为 `1`，实际为 `0`。

冻结集比例 15% 属任务口径；实际比例、冻结样本数和真实训练集位置均未验证。

## 根因

失败日志已确认 13-gram 棡侧未产出配对：

```text
result = audit(freeze, train)
assert len(result["long_ngram_leakage_pairs"]) == 1
E assert 0 == 1
E where 0 = []
