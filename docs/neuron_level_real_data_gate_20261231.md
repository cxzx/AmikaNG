# 青龙神经元级多模态真实公开数据门禁报告（2026-12-31）

本轮用 $9.99/月 Colab Pro 固定档（Tesla T4 15GB，未叠加按小时租机）把原先的 11 类模态受控合成数据门禁，升级为**真实公开数据**上的连续教师 → 脉冲 LIF 学生（直接训练 + 蒸馏）门禁。

## 结果

- 总门禁：`gate_pass = true`，**11 / 11 模态通过**
- 运行环境：`cuda` / `Tesla T4`，总耗时 `621.1s`
- 权重：`output/neuron_level_real.pt`（5.20 MB；本地仓库与 Google Drive `/MyDrive/amika/neuron_real/neuron_level_real.pt` 已落盘）
- 报告：`output/neuron_real_gate.json`
- 配置：`epochs=150, hidden=160, steps=16`（image 150/160/16；video 与 physio 250/192/16），`LIF threshold=0.80, decay=0.85, KD alpha=0.10, KD temp=2.0, firing target=0.30, firing beta=4.0, seed=20261231`
- 门禁标准：`acc_gap_vs_teacher >= -0.05`，`0.02 <= firing_rate <= 0.60`，`distill_retention_vs_teacher >= 0.85`

| 模态 | 真实公开数据集（加载方式） | 训练/测试 | 教师准确率 | LIF 蒸馏学生准确率 | 准确率差 | 蒸馏保留率 | 发放率 | 通过 |
|---|---|---|---:|---:|---:|---:|---:|---|
| text | `fancyzhx/ag_news` 前 4 类，词袋/哈希 64 维 | 480 / 476 | 0.6597 | 0.6597 | 0.0000 | 1.0000 | 0.3718 | ✅ |
| image | `torchvision CIFAR10` 0..3 类，8×8 灰度 + 水平翻转增强 | 1200 / 400 | 0.5675 | 0.5225 | -0.0450 | 0.9207 | 0.4281 | ✅ |
| audio | `ashraq/esc50` targets `[0,10,20,40]`（dog/rain/crying_baby/helicopter），波形/谱特征 64 维 | 83 / 32 | 0.6875 | 0.6562 | -0.0312 | 0.9545 | 0.3713 | ✅ |
| video | `sayakpaul/ucf101-subset` 4 类（Basketball/BaseballPitch/BenchPress/BabyCrawling），按视频划分 + 3 时间片段增强，每片段 64 维 | 266 / 104 | 0.8077 | 0.7981 | -0.0096 | 0.9881 | 0.3937 | ✅ |
| event | `Blackrose900/N-MNIST` `Train/{0..3}` 事件帧计数特征 64 维 | 124 / 50 | 0.7800 | 0.8200 | +0.0400 | 1.0513 | 0.3846 | ✅ |
| depth | `wyrx/NYUDepthv2_seg` top4 标签，深度统计特征 64 维 | 220 / 113 | 0.5487 | 0.5487 | 0.0000 | 1.0000 | 0.4652 | ✅ |
| thermal | `reyrg/thermal-camera` mask 覆盖量四分位分桶（本次有效 3 类，JSON `classes=3`；class_names 为 4 个候选桶名），红外统计特征 64 维 | 141 / 56 | 0.4286 | 0.4107 | -0.0179 | 0.9583 | 0.2981 | ✅ |
| imu | UCI HAR zip（含嵌套 zip 自动剥离），TruncatedSVD 64 维，4 类 walk/walk_up/walk_down/sit | 480 / 480 | 0.9479 | 0.9063 | -0.0417 | 0.9560 | 0.3260 | ✅ |
| tactile | `GeorgiaTech/Tactilesensing-push` zarr 全量 action 三分类（-1/0/1），state 触觉通道 64 维 | 360 / 158 | 1.0000 | 0.9937 | -0.0063 | 0.9937 | 0.3043 | ✅ |
| env | UCI Air Quality zip，CO(GT) 四分位 4 类，环境特征 64 维 | 480 / 480 | 0.5646 | 0.5479 | -0.0167 | 0.9705 | 0.3806 | ✅ |
| physio | `AlexeyK421/ECG_Arrhythmia_Classification_Dataset` MIT-BIH CSV `type` top4（N/VEB/SVEB/F） | 480 / 480 | 0.8813 | 0.8417 | -0.0396 | 0.9551 | 0.3802 | ✅ |

所有模态 `layer1_firing_rate / layer2_firing_rate` 均为非全稠密稀疏发放；平均核验结果来自最终 `output/neuron_real_gate.json`。

## 实现要点（`scripts/neuron_real_gate.py`）

1. **真实数据加载器**：11 类模态分别读取公开数据集（HF datasets / torchvision / UCI / zarr），修复了音频几何频谱边界、UCF 下载缓存与损坏 tar、事件/深度/热成像 repo_type、UCI 嵌套 zip、环境 CSV 缺失值、触觉标签全零切片（改为全量三动作分层）等踩坑。
2. **教师 → 脉冲学生**：连续 2 层 ReLU MLP 教师；脉冲学生用多步 LIF（`SurrogateSpike` 替代梯度，`decay=0.85`，阈值 `0.80`，`steps=16`），同时训练 direct CE 学生与教师软标签 KD 学生，报告二者对照。
3. **稀疏发放率约束**：给 CE/KD 学生加入 `FIRING_BETA=4.0 * (rate - 0.30)^2` 正则，把各模态发放率稳定压到 0.30–0.47 区间，避免“脉冲退化全 1 稠密”。
4. **防泄漏/公平划分**：视频先按视频划分 train/test 再展开时间片段；图像采用官方 train/test 切分并仅对训练集做水平翻转增强；其余模态分层抽样切分。
5. **可复现**：固定种子 `20261231`；CLI 支持 `--epochs --hidden --steps --kd-alpha --firing-beta --firing-target --seed --modalities`；每模态训练预算记录在 JSON 行内。

## 复现命令（Colab Pro T4）

```bash
pip install datasets==3.6.0 zarr==2.18.3 numcodecs==0.13.1 soundfile librosa opencv-python-headless scikit-learn pandas
python /content/drive/MyDrive/neuron_real_gate.py \
  --out "$OUT/neuron_real_gate.json" --weights "$OUT/neuron_level_real.pt" \
  --epochs 150 --hidden 160 --steps 16
```

## 诚实边界（必须保留）

- 这是**真实公开数据 + 手工 64 维特征 + 小规模脉冲 LIF 分类器**的受控门禁，不是完整 V4/80M Transformer 替换训练，也不是生物神经元级智能或人类级感官/感情/性格。
- 通过的是“神经元级分支可接入 11 类真实模态数据并保持稀疏脉冲”的工程门禁；真实图像/语音/传感器端到端大规模训练、真实能耗实测与线上权重替换仍需后续 GPU 训练与门槛验证。
- 未替换任何线上模型权重；门禁通过不等于线上能力宣称。
