# T234 青龙 80M｜质量门禁与回归回滚标准

实现：`scripts/80m_gate.py`；实测输出：`data/supermodel_80m/gate_10m.json`、`data/supermodel_80m/gate_80m_candidate.json`。

## 必须通过项（硬门禁）
1. 参数量：10M=10,067,328；80M=78,536,448；两者均由 npz 实际数组尺寸求和得出。
2. 结构：d_model/n_layers/n_heads/n_kv_heads/d_ff/max_seq 与档位配置完全一致（10M: 384/6/8/4/1024/320；80M: 768/12/12/6/2048/1024）。
3. 权重可加载：所有期望键存在、shape 无缺失/多余，且全部有限（无 NaN/Inf）。
4. 不是候选/空壳：80M 候选必须 `trained != False` 且 `steps > 0`；10M v3 实测是600步续训检查点，通过。
5. 指标：`val_loss` 必须存在且 ≤0.90（10M）/ ≤0.86（80M）；`token_acc` ≥0.75。
6. 反作弊：门禁不读取任何评测答案；不得把检索/后处理结果写入权重或冒充模型本体；中间 checkpoint 必须带 step 元信息，未验收的候选带 `candidate=true`、`trained=false`，直接判失败。

## 观察项（报告但不单独否决）
- 旧任务保持率（目标 ≥0.8）、生成探针 clean/pass（10M 证据：clean 10/10、pass 9/10）。80M 尚无该数据，不能写成已达标。

## 实测样例
- 10M v3：**PASS**。7 项全通过：params=10,067,328、结构一致、shape 完整、全有限、steps=600、val_loss=0.8595、token_acc=0.8242。
- 80M 候选：**FAIL**。结构、参数量、shape、有限性通过；因 `trained=False, steps=0`、缺 val_loss/token_acc 被拒，符合“候选不得上线”。

## 回滚命令
```powershell
# 线上 meta.json 的 model_path 必须指回 10M v3；禁止候选覆盖
python -c "import json,pathlib; p=pathlib.Path(r'D:/AmikaNG/data/supermodel/meta.json'); m=json.loads(p.read_text(encoding='utf-8')); m['model_path']=r'D:/AmikaNG/data/supermodel/model.npz'; p.write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')"
# 重启网关（D:\AmikaNG\AmikaNG-Service.py）后运行 gate 复验 10M
```
