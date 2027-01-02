# 青龙 80M：2026-12-30 文献补查、实际训练与工具能力落地

> 口径：外部论文只登记思想与来源链接，不复制源码；所有实现按本项目自有结构重写（clean-room）。

## 1. 本轮新增文献与可复用思想

| 方向 | 文献/来源 | 可复用思想 | 本项目落地 |
|---|---|---|---|
| 模型生长保持 | [SCALE: Upscaled Continual Learning of LLMs](https://arxiv.org/html/2511.03270v1/) | 宽度扩展时冻结下层函数保持块，只让上层新增块协同训练，可在学习新域时抑制遗忘；遗忘随保持层数下降呈指数恶化 | 已有 10M→80M 近函数保持候选；本轮训练阶段 A 优先短序列、阶段 B 逐步放长，观察旧任务回放保持率 |
| 生长时机与操作 | [When and How to Grow? On Efficient Pre-training via Model Growth](https://proceedings.mlr.press/v260/wang25a.html) | 在模型接近收敛阶段做生长更省算力；宽度采用渐进维度增长、深度采用冗余层并保持函数 | 保持现有宽度+深度同时扩展的候选；训练按 WSD 两阶段，每 100 步记录验证损失与探针 |
| 增量持续学习 | [LOIRE: Lifelong Learning on Incremental Data via Pre-trained LM Growth](https://proceedings.iclr.cc/paper_files/paper/2025/file/03945380ca5af0dc80782d8e0b72a8d7-Paper-Conference.pdf) | 新增层通过残差恒等跳过，初始不破坏原模型函数；后续再逐步释放容量 | 插入层 4–9 的 `wo/w2` 零初始化已保持恒等；训练中允许其解冻学习 |
| 检查点回收 | [Recycling Pretrained Checkpoints: Orthogonal Growth of MoE](https://arxiv.org/html/2510.08008v1) | 已训练检查点是沉没成本，扩张后继续训练比同预算从头训练更划算 | 本轮从 10M v3 生长候选继续，而不是随机初始化 80M |
| 深度渐进训练 | [Deep Progressive Training](https://arxiv.org/html/2511.04981v1) | 渐进增加深度需要处理新层初始化与学习率迁移，不能只加零层不管梯度 | 使用已有恒等残差插入层；训练记录损失尖峰与最佳检查点回退 |
| 工具调用与实时事实 | [ToolGen: Unified Tool Retrieval and Calling via Generation](https://arxiv.org/pdf/2410.03439v3.pdf) | 把工具知识压进模型参数/词表可减少上下文检索；但实时事实仍应由工具返回 | 自研模型不背固定天气/时间；`realtime.py` 在推理前做只读 time/weather grounding |
| 天气智能体 | [ZEPHYRUS: An Agentic Framework for Weather Science](http://www.shturl.cc/61dd05feb54d8e3df2f43fc566572fb0) | 天气查询需要专门工具环境与可验证数据接口，不能靠纯文本记忆 | 接入 Open-Meteo 地理编码+当前天气；失败时明确返回失败，不编造 |
| 桌面 GUI Agent | [WorldGUI](https://arxiv.org/abs/2502.08047v3)、[OpenCUA](https://arxiv.org/html/2508.09123v3)、[GUI-360](https://arxiv.org/html/2511.04307v1) | 桌面操作需要状态观察、分步执行与错误反馈；动作空间应可审计、可拦截 | 复用 `frontier_agents.py` 的 0..1000 归一化鼠标/键盘动作；新增自然语言路由与 dry-run/approval 边界 |

## 2. 本轮 80M 实际训练

- 训练脚本：`data/supermodel_80m/kaggle_job/train_80m.py`
- 数据构建：`scripts/build_80m_dataset.py`
- 数据包：`terryzhangku/amika-80m-kit`（含 `candidate_model.npz`、`data.npz`、`tokenizer.py`、`（旧 PyTorch Transformer 实现，已清理）`）
- 内核：`terryzhangku/amika-80m-growth-gpu`
- 数据规模：18,100 对 / 9,200,365 tokens / max_len=1024；来源包括 10M 老任务回放、工程文档、代码、论文摘要、中文书与实时工具示例。
- 课程：A 阶段 600 步（max_seq=512，峰值 lr=2e-4），B 阶段 600 步（max_seq=1024，峰值 lr=1e-4）；T4 FP16 autocast + GradScaler；每 100 步验证并保存最佳检查点。
- 门禁口径不变：`trained=true && steps>=1200`、零输出层参数占比≤2%、数据泄露 0、验证集近重复率≤30%、`tokens>=1×params`、生成探针 Wilson 置信下界、旧任务保持率≥0.75、顺序无关报告、`val_loss<=0.86`、`token_acc>=0.75`。

**诚实边界**：本轮数据只有 9.2M tokens，约为 78.5M 参数的 0.117×，仍不足以通过数据量门禁；若训练后门禁未全部通过，不得把 80M 权重替换线上 10M，只能标记为“已训练候选/研究权重”。

## 3. 实时时间、天气与电脑操作

- `amika_ng/selfmodel/realtime.py`：时间查询使用 `zoneinfo`；天气走 Open-Meteo geocoding + forecast；失败明确返回“不会编造”；10 分钟缓存、带重试。
- `amika_ng/selfmodel/backend.py`：`answer()` / `chat()` 在生成前做实时 grounding；自然语言屏幕动作走 `frontier_agents`，`chat()` 默认执行非高风险动作，`open` 等高风险动作必须 `computer_approved=True`。
- `amika_ng/frontier_api.py`：新增 `computer_use(text, execute=False, approved=False)` 扁平工具入口。
- `amika_ng/selfmodel/corpus.py`：把“不能知道天气/看右下角时间”的旧静态回答改为“调用实时工具查询”。
- 写代码：`amika_ng/selfmodel/backend.py` 识别“写一个…函数/脚本/算法”等代码请求，走本工程 `selfcode.compose_code`（AST+compile 语法校验），新增冒泡排序、斐波那契、阶乘、质数、二分查找、字符串反转模板；输出 Markdown 代码块。工具能力边界：模板化合成，不是 80M 参数模型凭空生成；80M 代码能力仍需训练数据与门禁验证。
- 测试：`tests/test_realtime_computer_grounding.py`（含代码生成编译校验）。

## 4. 下一步缺口

1. 扩语料到 ≥78.5M tokens（推荐 20×=1.57B 规模前先到 1×）并重跑数据审计，重点降低 5-gram 近重复率。
2. 80M 训练完成后执行 `scripts/80m_gate.py --stage 80m`，逐项记录 pass/fail；任何失败项禁止替换线上。
3. 电脑操作后续补截图视觉闭环、窗口枚举与操作后状态校验；当前只覆盖坐标鼠标/键盘/滚动/启动类动作，高风险动作保持人工批准。
