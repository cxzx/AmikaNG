# T41 / S0：LongCat-Video 上云可行性（取证版）

> 取证时间：2026-12-24 14:50（本机直连 GitHub，无代理变量）
> 结论：**通道已恢复，许可已确认 MIT（代码与权重都是），可以进 S1；但显存下限没有任何官方数字，必须实测，不许拍脑袋。**

## 一、卡点解除的证据

T41 当时停在 `HTTP 407`（代理要认证），推断是镜像站 `opentoolteam.com` 那条链路的问题，不是仓库本身。

| 检查 | 命令 | 结果 |
|---|---|---|
| 仓库可达 | `git ls-remote https://github.com/meituan-longcat/LongCat-Video.git` | 成功：`HEAD 58eb336`，另有 `refs/heads/avatar`、`refs/heads/dev/lcavatar_v1d6` |
| 页面可达 | `HEAD https://github.com/meituan-longcat/LongCat-Video` | HTTP 200 |
| 许可 | `raw.githubusercontent.com/.../LICENSE` | **MIT License, Copyright (c) 2025 Meituan** |
| 权重许可 | README「License Agreement」 | **model weights 也是 MIT** |

## 二、可用的东西（官方 README 实测抓到，非推测）

| 模型 | 用途 | 备注 |
|---|---|---|
| LongCat-Video | 文生视频 / 图生视频 / 视频续写 / 长视频 / 交互生成 | 720p、30fps，粗到细生成 + Block Sparse Attention |
| LongCat-Video-Avatar | 单/多角色音频驱动说话头（wav2vec2 音频编码） | 口型驱动基线 |
| LongCat-Video-Avatar-1.5 | 换 Whisper-large-v3 音频编码 + 蒸馏加速 | 出片更快 |
| LongCat-Video-Avatar-1.6 | 口型自然度更好、长视频误差累积更少 | 含两个 LoRA（DMD / OPSD）+ 可选 INT8 DiT |

关键开关（直接决定显存与速度）：

- `--use_fp8`：需装 Transformer Engine（PyTorch/CUDA 版）；**不能与 INT8 同用**。
- `--use_int8`：权重级 INT8 DiT（Avatar-1.6 的 `base_model_int8`）。
- `--resolution`：480P / 720P 可切；480P 是我们要的验证档。
- 多卡：`--nproc_per_node=2 --context_parallel_size=2`（README 只给了 1 卡和 2 卡两档）；>2 卡要开 All-to-All workspace。
- Hopper 卡（H20/H100/H200/H800）建议装 FlashAttention 3。

## 三、还没核实的（不许当已知）

1. **480p 单卡最低显存**：README 全文没有 GB 数字，13.6B 参数只是社区口径，未核实。只能实测。
2. 单条 480p 片段的实际耗时与单条成本。
3. Avatar 能否吃我们的 2.5D 立绘（非真人照）——口型对齐是否退化。
4. 中文音频驱动效果（README 未给语种结论）。
5. 权重总体积（4 个 checkpoint，含 LoRA 与 int8 备份），决定租机磁盘与下载时长。

## 四、下一阶段怎么走（带止损）

| 阶段 | 谁 | 做什么 | 产物 | 止损线 |
|---|---|---|---|---|
| S1 规格核算 | 玄圃 | 拉 `model_index.json`/config 算权重体积；按 fp8 与 int8 各推一个显存下限区间 | `docs/plans/t41-vram-estimate.md` | 推算不出上下界 → 直接进 S2 实测，不再空转 |
| S2 Colab Pro 试跑 | 长庚（环境）+ 玄圃（跑实验） | **已定口径：用 Colab Pro（$9.99/月）跑，不按小时租机**。在 Colab 里装依赖、拉权重（优先 fp8/int8 压到 L4 24G 能装）、跑**一条** 480p 文生视频 | notebook 可复跑 + 一条样片 + 实际耗时/显存峰值/运行时型 | 单月订阅额 $9.99 是硬上限，不叠加按小时租机；跑不动就调分辨率或换 int8，不许临时加买算力 |
| S3 口型验证 | 玄圃 | Avatar-1.6 + 我们的立绘 + 一段中文 TTS 音频，跑一条说话头 | 样片 + 口型主观评分 + 失败模式 | 立绘输入明显崩坏 → 停，回退到 2.5D 参数化口型 |
| S4 结论 | 墨岩 | 给「值不值得纳入离线素材生产」的结论与成本表 | `docs/plans/t41-decision.md` | 无 |

口径不变：**LongCat 只做离线素材生产（角色参考视频、教学素材），不进运行时链路**；产出必须标注 AI 生成与来源，不复制第三方角色/素材。

## 五、与既有通道的关系

- 本机（GTX 1050 3G）跑不动，这条线只能上云。
- Kaggle / Colab 那条线是**训练**通道（P1 千万参数自查模型），不解决 13.6B 视频推理；两者不要混。
- 云主机 `vm` 环境是 Linux 计算节点，但**没有 GPU**（本机与 vm 都不带卡），视频推理必须在租的 GPU 机上做。

