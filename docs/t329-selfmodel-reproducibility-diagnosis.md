# T329 训练课程与检查点可复现验收：根因分析与最小修复方案（降级交付）

## 0. 交付性质与范围说明

- 本文件是 T329 连续 3 次代码落盘失败后的**自动裁决降级产物**：只做根因分析、最小修复方案与验证步骤，**不修改 `train.py`、`supertrain.py` 或任何测试源码**。
- 任务范围以 L1 为准。调度器推理骨架中混入的「`visual\lip-sync-events.md` 不存在」字样属于其他任务残留，按 L0 规则不予执行。
- 证据分级：凡引用调度器贴出的失败日志与 `train.py` 快照的内容标「已证实（有原文）」；对 `train.py` / `model.py` 未贴出段落的内部实现判断一律标「未验证（待核实）」，不编造行号或函数签名。

## 1. 验收目标（引自 L1）

1. 固定 seed 小规模训练两次，loss 序列完全一致。
2. 保存检查点后，加载续训结果与连续训练结果一致。
3. 新增 pytest 用例全通过，输出损失与检查点元数据。
4. 降级口径：缩小 steps / batch 跑 CPU 冒烟，**不跳过一致性断言**。

## 2. 已有证据（可复算出处）

### 2.1 上次落盘的 pytest 失败摘要（原文摘录）

调度器在 L1「上次没通过的真实原因」中给出：

- 结果：`2 failed in 222.67s (0:03:42)`，失败文件为 `test_selfmodel_reproducibility.py`（原文两处 `FAILED [凭据].py::[凭据]` 为脱敏占位）。
- 关键警告（出现 2 次，分别对应连续训练产物与续训产物目录）：
  - `WARNING amika_ng.selfmodel.model:model.py:590 GQA 迁移：C:\Users\Terry\AppData\Local\Temp\pytest-of-Terry\pytest-316\test_checkpoint_resume_matches0\continuous\model.npz 由全宽 K/V 收窄为 2 份 KV 头（旧权重，效果会下降，需重训）`
  - 同警告作用于 `...\resumed_target_steps\model.npz`。

由此可直接确认的事实：
1. 失败用例之一路径为 `test_checkpoint_resume_matches...`，即「检查点续训 vs 连续训练」一致性用例（`test_checkpoint_resume_matches...` 名称前缀为日志原文）。
2. 测试运行时**保存出来的 `model.npz` 在重新加载时触发了 GQA 迁移**：加载器判定磁盘权重是「全宽 K/V（旧格式）」，需要把 K/V 投影权重**收窄到 2 份 KV 头**。
3. 两个失败用例合计耗时 222.67 秒，单个用例平均约 111 秒量级（精确分项耗时未在日志中给出，属推断），对 CPU 冒烟而言过重，且说明当前测试用的模型/数据规模不小。

### 2.2 `train.py` 快照头部事实

`D:\AmikaRepos\AmikaQinglong\amika_ng\selfmodel\train.py` 开头快照显示：
- 常量：`MODEL_FILE = "model.npz"`、`TOKENIZER_FILE = "tokenizer.json"`、`META_FILE = "meta.json"`、`OPT_STATE_FILE = "optimizer.npz"`。
- `DEFAULT_TRAIN` 默认值（部分）：`"steps": 500, "batch": 8, "lr": 3e-3, "warmup": 30, "seed": 20261220, "val_ratio": 0.08`。
- 导入中包含 `DEFAULT_MODEL_CONFIG` 与 `旧版MoE模型（已清理）` / `DEFAULT_LM_CONFIG` 两套模型入口（说明训练函数可能按配置选择不同模型类，具体分支条件未贴出，待核实）。

## 3. 根因假设（按优先级排序，均可证伪）

### H1（最高优先级，有日志直接支持）：保存配置与加载默认配置不一致，触发 GQA 权重改写

- 现象解释：`model.npz` 落盘的是全宽 K/V 权重（或 `meta.json` 中记录的模型配置未被加载侧采用，加载侧用了默认 `num_key_value_heads=2` 去实例化/解释权重），于是 `model.py:590` 的兼容迁移把 K/V 从全宽投影切到 2 个 KV 头。
- 对两条验收的影响：
  - 续训用例：连续训练的参照模型与「保存→加载→续训」模型在加载瞬间权重形状/数值已被改写，后续 loss 与权重严格相等必然失败；即使不续训，仅「保存后加载前向一致」也会失败。
  - 同种子双跑用例：若该用例也比较了「保存后重新加载」的权重或最终 loss（或者模型初始化本身就用默认配置覆盖了传入 config），同样会被 GQA 迁移污染。具体断言位置未贴出，标「未验证」。
- 证伪/证实方法（只读脚本即可）：
  1. 用 `np.load(..., allow_pickle=False)` 打印连续训练目录 `model.npz` 所有数组的 `shape` 与键名，并与新建 `SelfLM` 实例的参数字典 shape 对比；再读同目录 `meta.json` 看保存时记录的模型配置字段（如 KV 头数 / `n_kv_heads` / `num_key_value_heads`，具体字段名以实际文件为准）。
  2. 预测：若磁盘 K/V 权重宽度对应 `n_heads`（全宽），而加载后模型 K/V 权重 shape 变为 2 头宽度，且 `meta.json` 中 KV 头配置缺失或与默认值不同，则 H1 成立。
  3. 若 `model.npz` 落盘时 K/V 就已经是 2 头宽度却仍报 GQA 迁移，则说明迁移判据本身误判（例如判据只看配置默认值、不看权重 shape），此时根因转为 `model.py:590` 判据缺陷（代码位置已有行号证据：`model.py:590`）。

### H2：续训未完整恢复优化器状态与 RNG 状态

- 依据：`train.py` 定义了 `OPT_STATE_FILE = "optimizer.npz"`，但快照未证明加载续训路径一定恢复了 AdamW 的一/二阶矩与步数 `t`（影响 lr 与偏差修正），也未证明恢复了全局 `np.random` 状态（影响后续 batch 采样顺序与 dropout）。
- 预测：若仅修 H1（消除 GQA 迁移）后续训仍在第 1 个续训 step 就与连续训练分叉，而分叉前加载后首次前向 loss 完全一致，则是优化器状态或数据采样 RNG 未恢复，而非权重加载问题。
- 状态：未验证（需读 `train.py` 保存/加载函数与 `supertrain.py` 确认）。

### H3：同种子双跑失败源于全局 RNG 或数据顺序依赖

- 假设：训练前未重置 `np.random.seed(seed)`，或数据集切分（`val_ratio`）在两次运行间消费了不同 RNG 流，或线程/BLAS 非确定性（CPU numpy 小矩阵一般确定，优先级低）。
- 预测：若两次运行第 0 步初始权重 hash 相同但第 1 步 loss 就不同，则问题在 batch 采样 RNG；若第 0 步初始权重 hash 就不同，则问题在模型初始化 RNG 未受 seed 控制。
- 状态：未验证。注意上次失败摘要里**没有**贴出两个失败用例各自的断言报错正文（只有 `FAILED` 行和 WARNING），所以同种子用例失败的确切断言位置目前属于未验证，这是本诊断明确的信息缺口。

### H4：CPU 冒烟规模过大导致校验超时/环境抖动

- 依据：2 个失败用例耗时 222.67s，已接近调度器单条命令 240s 上限。即使修好正确性，若回归测试在 240s 限制下跑整套文件仍有超时回滚风险。
- 最小修复必须同步把 CPU 冒烟规模压小（见第 5 节），不能只修断言不改耗时。

## 4. 最小修复方案（下一轮代码轮按此执行，本轮不改码）

### 4.1 先补 3 条只读诊断命令取证（在 D:\AmikaNG 下可跑）

以下命令本轮**未执行**，输出标「未验证·待执行」，供下一轮用 `[[shell:...]]` 取证：

```powershell
Test-Path D:\AmikaRepos\AmikaQinglong\amika_ng\selfmodel\train.py
Get-ChildItem D:\AmikaRepos\AmikaQinglong\amika_ng\selfmodel\*.py | Select-Object Name,Length
Select-String -Path D:\AmikaRepos\AmikaQinglong\amika_ng\selfmodel\train.py -Pattern 'def |seed|OPT_STATE_FILE|meta|save|load|resume|model_config' | Select-Object LineNumber,Line
Get-Content D:\AmikaRepos\AmikaQinglong\amika_ng\selfmodel\model.py | Select-Object -Skip 560 -First 60
