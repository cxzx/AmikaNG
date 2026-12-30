# T234 青龙 80M｜质量门禁与回归回滚标准 v2

> **后续口径修正（2026-12-30）**：门禁已改为逐元素非零率（全参数零率与逐层零率均须 ≤2%）、默认读取 `data_audit_v3.json` 并校验 `end_id_ok=true`；下文旧候选“零输出层占比 16.52%、数据近重复 71.43%”是旧版整张量统计与旧审计结果，最新门禁结果以 `gate_80m_candidate.json` 为准。

实现：`scripts/80m_gate.py`；实测输出：`data/supermodel_80m/gate_10m.json`、`data/supermodel_80m/gate_80m_candidate.json`。  
2026-12-30 起，80M 数据审计、生成探针、旧任务保持率、多顺序持续学习从观察项升级为硬门禁。

## 硬门禁（全部通过才可上线）

1. 参数量：10M=10,067,328；80M=78,536,448；由 npz 实际数组尺寸求和。
2. 结构：d_model/n_layers/n_heads/n_kv_heads/d_ff/max_seq 与档位配置完全一致（10M: 384/6/8/4/1024/320；80M: 768/12/12/6/2048/1024）。
3. 权重可加载：期望键无缺失/多余、shape 一致、全部有限。
4. 非候选/非空壳：80M 必须显式 `trained=true` 且 `steps>=1200`；零输出层参数占比 `<=2%`（防止插入层 wo/w2 未训练仍为零）。
5. 指标：`val_loss <=0.90`（10M）/ `<=0.86`（80M）；`token_acc >=0.75`。
6. 数据审计（80M）：`exact_train_val_leak==0`；`val_near_dup_5gram_rate<=0.30`；`tokens>=1× params`（`data_adequate_1x=true`）。
7. 生成探针（80M）：至少 12 条，`clean>=90%`、`pass>=80%`，且 Wilson 95% 置信下界 `clean_lower>=0.60`、`pass_lower>=0.50`。
8. 旧任务保持率（80M）：`old_task_retention>=0.75`。
9. 多顺序持续学习（80M）：`continual_order_report.status=="ok"`、`n_orders>=2`、`order_sensitive==false`。
10. 反作弊：门禁不读取评测答案；不得把检索/后处理结果写入权重或冒充模型本体；候选必须带 `candidate=true`、`trained=false`。

## 观察项（报告但不单独否决）

- 非零权重/总权重、零输出张量列表；
- 10M 的旧任务保持率与生成探针（10M 证据：clean 10/10、pass 9/10；不作为 80M 达标证据）。

## 实测样例（2026-12-30）

- 10M v3：**PASS**。参数量/结构/shape/有限性/非候选/val_loss=0.8595/token_acc=0.8242 全部通过。
- 80M 候选：**FAIL**。结构、参数量、shape、有限性通过；因 `trained=false, steps=0`、零输出层占比 16.52%、缺 val_loss/token_acc、数据近重复 71.43%、tokens/param 0.0062、缺探针/保持率/多顺序报告被拒，符合“候选不得上线”。

## 回滚命令

```powershell
# 线上 meta.json 的 model_path 必须指回 10M v3；禁止候选覆盖
python -c "import json,pathlib; p=pathlib.Path(r'D:/AmikaNG/data/supermodel/meta.json'); m=json.loads(p.read_text(encoding='utf-8')); m['model_path']=r'D:/AmikaNG/data/supermodel/model.npz'; p.write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')"
# 重启网关（D:\AmikaNG\AmikaNG-Service.py）后运行 gate 复验 10M
```