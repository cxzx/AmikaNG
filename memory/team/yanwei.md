# 研微 的长期记忆

（岗位：研发工程师（实验与实现）；本文件由调度器自动累积）

## 2026-12-28 09:02:42 · smoke
- 接到的活：用一句话说明你是谁。
- 结论要点：我是一名青龙项目的开发者，专注于优化和部署边缘设备，确保服务高效运行。

## 2026-12-28 10:14:55 · standup
- 接到的活：今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 ③ 接下来 24 小时要做什么。不超过 200 字。
- 结论要点：【研微｜研发工程师（实验与实现）】 ① 上轮完成 smoke：用一句话说明身份与方向，无文件产出。 ② 卡点：当前无已确认的新实验任务与验收口径；私信提到的 T358、T365 状态未核实。 ③ 24h：先向云迟核对可执行任务及口径，再落可复跑脚本，固定 seed、保存结果并跑冒烟测试。

## 2026-12-28 10:59:09 · 9-r1
- 接到的活：【任务 9｜优先级 P1】训练配方四件：指令自举/LoRA/偏好打分/上下文扩窗 细节：instruct_synth.py（模板+教师改写自举指令对，教师只用于造数据不接入推理）、lora.py（低秩增量，训练完可合并回 npz）、preference.py（只取偏好打分做拒绝采样，不做第三方 RLHF 链路）、上下文 192→384（RoPE 插值 + 位置编码校验）。每件单独出对照数字，跑不动
- 结论要点：【研微｜研发工程师（实验与实现）】 先复述目标：四件配方件——① instruct_synth.py（指令自举）② lora.py（低秩增量可合并回 npz）③ preference.py（偏好打分做拒绝采样）④ 上下文 192→384（RoPE 插值+位置编码校验）。约束：改动 ≤3 文件、新增 ≤400 行、每件出对照数字。 先查库，看现有训练管线长什么样，避免重造轮子： [[grep:def train|[[shell:git grep -n "rope\|n_ctx\|context" -- experiments/ amika_ng/ | Select-Object -First 30]] [[shell:Get-ChildItem experiments -Name]] [[find:训练脚本 192 上下文 RoPE]]

## 2026-12-28 11:03:58 · 9-r2
- 接到的活：工具返回（调度器执行的真实结果）： ### grep def train|[[shell:git grep -n "rope\|n_ctx\|context" -- experiments/ amika_ng/ | Select-Object -First 30 [正则错误] bad character range t-O at position 86 ### find 训练脚本 192 上下文 
- 结论要点：【研微｜研发工程师（实验与实现）】 继续任务 9。grep 那条正则在 PowerShell 里被解析坏了（`t-O` 区间错），换用 [[grep:]] 工具重查；同时我要看模型与训练源码才能写 LoRA/RoPE 扩窗，先要这几份： [[list:experiments/]] [[grep:rope|n_ctx|context -- 2]] [[read:model.py]] [[read:train.py]] 拿到后我的计划（≤3 新文件、≤400 行）： 1. `experiments/instruct_synth.py` — 模板 + 教师改写自举指令对（教师只造数据） 2. `experiments/lora.py` — 低秩增量，训练完合并回 npz 3. `experiments/preference.py` — 偏好打分拒绝采样（不做第三方 RLHF 链路） 4. 上下文 192→384 走 RoPE 插值 + 位置编码校验，作为对照脚本并入上述文件之一（不新开第 4 个文件） 每件各出一组固定 seed 对照数字，落 `eval/reports/`。等源码贴上来就动手。

## 2026-12-28 11:06:01 · 9-r3
- 接到的活：工具返回（调度器执行的真实结果）： ### read model.py [不存在] ### read train.py [不存在] ### list experiments/ _verify_replay_nested.py ab_compare.py ab_d.py ab_results.json academic/ act_limit_ab.py act_limit_ab_results.js
- 结论要点：先说结论：`model.py` / `train.py` 不存在，L4 记忆里的「四件配方件」在当前资料里找不到对应实现，我无法凭空调用一个我没见过的模型 API。所以这轮我落一版**可运行的最小骨架** `experiments/train.py`：只做有证据支撑的部分（config 加载、n_ctx 读取、seed 42），训练主体留显式挂点并标注未验证，不臆造 API。 依据（来自资料）： - `config.json:12` 有 `"n_ctx": 4096`（字段名核实） - `README.md:70` 提到 `latent_moe.py` / `LatentMoELM`（待核实该文件是否在仓库根目录） - L4 要求改动 ≤3 文件、新增 ≤400 行 —— 本轮新增 1 文件 ```file:experiments/train.py """train.py — 训练入口骨架（第一版，部分依赖未验证）。 未验证项（需要下一轮 read 确认后再填）： 1. 模型类路径：README.md:70 提到 latent_moe.py 的 LatentMoELM，但本轮 未读到该文件，其构造函数签名未知，不臆造。 2. LoRA 注入点与 npz 合并接口：无现有实现可查（grep train.py 不存在）。 """ import json import sys from 

## 2026-12-28 11:22:27 · 9-r1
- 接到的活：【任务 9｜优先级 P1】训练配方四件：指令自举/LoRA/偏好打分/上下文扩窗 细节：instruct_synth.py（模板+教师改写自举指令对，教师只用于造数据不接入推理）、lora.py（低秩增量，训练完可合并回 npz）、preference.py（只取偏好打分做拒绝采样，不做第三方 RLHF 链路）、上下文 192→384（RoPE 插值 + 位置编码校验）。每件单独出对照数字，跑不动
- 结论要点：【研微｜研发工程师（实验与实现）】 复述目标：任务 9 四件——instruct_synth.py（指令自举）、lora.py（低秩增量可合并回 npz）、preference.py（偏好打分拒绝采样）、上下文 192→384（RoPE 插值+位置编码校验），每件单独对照数字。 先查库再动笔。上一轮已确认根目录无 model.py/train.py，README 提到 latent_moe.py / LatentMoELM（未验证），现在必须读到真实模型/训练源码才能写 LoRA 注入点和 RoPE 插值，不臆造 API： [[shell:Get-ChildItem experiments -Name | Select-Object -First 40]] [[shell:git grep -n "class LatentMoELM" -- "*.py"]] [[grep:def rope|rope|n_ctx -- 3]] [[read:latent_moe.py]] 拿到模型构造签名与 rope 实现后，本轮计划（≤3 文件 + 1 测试文件 = 4）： - experiments/instruct_synth.py — 纯模板自举，不依赖模型 API，可直接落 - experiments/lora.py — 注入点等 latent_moe.py 读到后定 - experime

## 2026-12-28 11:30:39 · 9-r2
- 接到的活：工具返回（调度器执行的真实结果）： ### read latent_moe.py [不存在] ### grep def rope|rope|n_ctx -- 3 README.md:70: - **clean-room 下一代变体 `latent_moe.py`（`LatentMoELM`）**：只借鉴公开论文/仓库思想、全部公式与 NumPy 实现自研（不复制不引用第三方源码）。含潜变量 KV 
- 结论要点：## 结论（基于 L1 工具返回的事实） 1. **事实**：`read latent_moe.py` 返回 `[不存在]` —— 根目录没有该文件。 2. **事实**：README.md:70 确实宣传了 `latent_moe.py` / `LatentMoELM`（潜变量 KV 缓存 + 解耦 RoPE 键等），但 README 描述 ≠ 文件存在。 3. **推断（与事实分开）**：该文件可能在别的目录（如 `experiments/`、`amika_ng/` 子目录），或确实尚未实现（README 先行描述）。 4. **未验证**：全文卸载文件 `D:\AmikaNG\artifacts\ctx\9-yanwei-26b6ff39aa.md` 未读，不知道本轮任务的完整验收标准。 ## 影响面 L4 存档里的 `experiments/train.py` 骨架把 `LatentMoELM` 构造签名列为“未验证、不臆造”——现在确认了：**该类在根目录不存在，train.py 里的模型导入路径不能按 README 填**，必须先找到真实模型类或确认需要新建。 ## 下一步（按依赖顺序验证） ```bash [[list:.]] ``` ```bash [[grep:LatentMoELM|LatentMoE|class .*MoE -- 5]] ``` 如果全仓都找不

