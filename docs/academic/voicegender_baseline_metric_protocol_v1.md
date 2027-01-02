# VoiceGender 基线验收指标与统计口径（v1.1）

- 版本：v1.1（2027-01-02，立准；v1→v1.1 为口径补充，见文末变更记录；再变更须 +0.1 并追加记录）
- 任务：T350（前身 T346/T348）
- 状态：口径已定义；**数据指纹（SHA-256、行数、manifest 计数）待核实**；口径冻结、封存审计完成前禁止落任何实测分数。

## 1. 主指标：准确率 + 95% 置信区间

| 项 | 口径 | 出处 |
|---|---|---|
| 点估计 | accuracy = 正确条数 / 验证集总条数（验证集 15% 分层切分） | 团队事实库：70/15/15 分层切分不变量 |
| 区间 | bootstrap 百分位 95% CI，**B=1000**，seed=340 | L1 任务说明（B=1000）；seed=340（团队事实库） |
| 两种比较场景 | ① 单次评测：对样本重采样取百分位；② 两版对比：**配对分层 bootstrap**——同一 seed 对两版预测做差值重采样，报差值 CI；差值 CI 不含 0 才称「有差异」 | v1.1 变更记录 §7 |
| 输出格式 | `acc=0.xxxx [0.xxxx, 0.xxxx] (B=1000, seed=340, n=<验证集条数>)`，n 必填 | 本文件新增（可复算要求） |

禁止：只报点估计不报 CI；不同 B/seed 的结果直接比较。

## 2. 冻结集判据

| 项 | 规则 |
|---|---|
| 比例 | 15% 冻结测试集，分层切分（分层依据以 manifest 实际计数为准；小类别偏离理论比例时以 manifest 为准——待核实 manifest 文件路径） |
| 封存 | 封存审计完成前：不得读取冻结测试标签或文件内容；不得用于切分、提示词优化、阈值调整、训练或最终评测 |
| 解封条件 | 封存审计完成（审计报告路径待核实）后才可运行一次最终评测；解封后评测结果不得用于任何调参，再调参需重新冻结 |
| 泄露判定 | 任一版本在封存期接触过冻结集 → 该版本所有分数作废，评测重做 |

## 3. 单变量规则

一次实验只改一个自变量：**只改提示词**（模型、seed、数据、切分固定）**或只改模型**（提示词版本及 SHA-256、seed、数据、切分固定）。提示词文本/模板变更必须同步更新 PROMPT_VERSION 与 PROMPT_TEMPLATE_SHA256，不得复用旧版本号（团队事实库既有口径）。违反单变量的对比一律不进台账。

## 4. 通过 / 失败阈值

| 判定 | 阈值 | 说明 |
|---|---|---|
| 通过 | 验证集 accuracy 点估计 ≥ 0.90 且 CI 下界 ≥ 0.85 | 阈值为本文件定义（L1 未给数值，属口径设定而非实测；如后续评审改阈值须 +0.1 版本） |
| 失败 | 点估计 < 0.85，或 CI 下界 < 0.80 | 失败即不发布、不进入冻结集评测 |
| 灰区 | 介于两者之间 | 补实验（增重复）后再判，不得直接放行 |
| 泄露 | 违反 §2 | 无条件失败 |

## 5. 可复现命令（命令原文；输出状态：**未验证·待执行**）

```text
# 1) 数据指纹（拿到原始文件路径后执行；当前路径待核实）
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -c "import hashlib,sys;p=sys.argv[1];print(hashlib.sha256(open(p,'rb').read()).hexdigest())" <voicegender数据文件路径>
# 2) 切分 manifest 实际计数核对
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -c "import json;m=json.load(open('<manifest路径>'));print({k:(len(v) if isinstance(v,list) else v) for k,v in m.items()})"
# 3) bootstrap CI（B=1000, seed=340），评测脚本落盘后执行
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe experiments/voicegender_eval.py --split valid --bootstrap 1000 --seed 340
