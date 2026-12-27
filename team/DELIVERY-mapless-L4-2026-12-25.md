# 无图 L4 自动驾驶：决策、任务与团队方案汇总

生成时间：2026-12-25 00:23　|　对应 ADR-008　|　任务 AD-13 ~ AD-20

## 一、结论先说

**AutoDrive OS 现在不具备任何一层无图 L4 能力，这是要新建一条主干，不是加开关。**

| 层 | 无图 L4 要求 | 现状 |
|---|---|---|
| 感知 | 相机/激光原始输入 → BEV + 3D 占据 | **无**。`l2/data.py` 的 BEV 是手工画出来的 |
| 在线建图 | BEV 语义 → 矢量化车道/拓扑，跨帧融合 | **无** |
| 定位 | SLAM + GNSS/IMU 融合，不靠地图匹配 | **无** |
| 规划 | 在线 lane graph 上的行为决策 | **只有轨迹回归**，`route` 是外部给的 13 维向量 |
| 安全 | ODD 监测 + MRM | **无**（只有 PC 侧动作闸门） |

现有 `l2/` 模型（84K 参数、8×16×16 手工 BEV、ADE 1.365 m 且仅合成数据）只能当**接口占位与回归基线**，不能作为 L4 能力对外表述。

## 二、已落的决策与任务

- `AutoDriveOS/docs/ADR-008-mapless-l4.md`（147 行）：无图优先决策、五层架构、P0–P4 路线、ODD 边界、四域含义、风险。
- `AutoDriveOS/TASKS.md` 新增 P0-新段：AD-13 ~ AD-20 共 8 条，每条带可测量的验收口径。
- `AutoDriveOS/ARCHITECTURE.md` 增 AD-8 行，指向 ADR-008，避免文档落后于决策。
- 提交：`9edf553`（ADR-008 + TASKS + ARCHITECTURE 口径同步）

## 三、团队方案（8 条，逐条）

### T202　AD-13 无图五层接口契约（AD-14~18 的前置）

负责人：长庚　状态：done

# T202｜AD-13 无图五层接口契约

**结论：AD-13 建议采用统一消息信封 + 五层独立 Payload + adipc Topic 规范。**

本任务只冻结接口，不实现感知、定位、规划算法。优先保证 AD-14～18 可以并行开发，并避免破坏现有 `l2/` 的 BEV 输入。

以下是基于主控提供的仓库清单形成的**待落库设计方案**，不是已执行的仓库修改。

## 1）定位

### 文件变更

| 文件 | 操作 | 职责 |
|---|---|---|
| `docs/IFACE-mapless.md` | 新建 | 五层接口契约唯一规范 |
| `src/perceive/iface.py` | 新建 | 公共消息数据类及默认值 |
| `src/perceive/__init__.py` | 新建 | Python 包初始化 |
| `src/online_map/` | 后续 AD | 在线局部地图 |
| `src/locate/` | 后续 AD | 定位 |
| `src/plan/` | 后续 AD | 规划 |
| `src/safety/` | 后续 AD | 安全监督 |

### 现有证据

主控提供：

`src/l2/test_l2_jsonl.py`

已确认测试使用：

```python
from l2.data import JsonlL2Dataset, synthesize_sample
```

其数据契约包含：

- `bev`
- `ego_hist`
- `route`
- `trajectory`
- `controls`
- `mode_label`
- `v0`

已知形状：

```text
bev     (8, 16, 16)
trajectory (3, 12, 2)
controls  (64, 2)
```

**设计决定：不修改这些字段和形状。**

新五层通过适配器与 L2 连接，不让 L2 直接依赖新的感知消息类型。

需要主控提供：

1. `docs/ADR-008-mapless-l4.md` 完整内容。
2. `TASKS.md` 中 AD-13～18 原文。
3. adipc 当前 Topic 注册和序列化接口。
4. `l2/bridge` 实际目录及消息接口。

这些材料用于最终核对，不阻碍先定义契约。

---

## 2）方案

### 2.1 五层数据流

建议采用：

```text
Sensors
  |
  v
perceive
  |
  v
online_map <---- locate
  |
  v
plan
  |
  v
safety
  |
  v
Control / Bridge
```

其中 `locate` 还需要接收传感器或里程计输入。

`safety` 不应只依赖 `plan`，还应独立订阅定位、感知和系统健康状态。

### 2.2 Topic 契约

建议命名空间：

`/ad/mapless/v1/`

| Topic | 发布者 | 消费者 | 消息 |
|---|---|---|---|
| `/ad/mapless/v1/perception/objects` | perceive | online_map, safety | PerceptionFrame |
| `/ad/mapless/v1/local_map` | online_map | plan, safety | LocalMap |
| `/ad/mapless/v1/localization/pose` | locate | online_map, plan, safety | Localization |
| `/ad/mapless/v1/planning/trajectory` | plan | safety | PlannedTrajectory |
| `/ad/mapless/v1/safety/decision` | safety | bridge | SafetyDecision |

建议禁止模块直接发布到其他模块的私有 Topic。

### 2.3 统一消息信封

所有消息携带：

| 字段 | 类型 | 语义 |
|---|---|---|
| `schema_version` | str | 接口版本 |
| `seq` | int | 发布者单调递增序号 |
| `source` | str | 发布模块 |
| `frame_id` | str | 数据坐标系 |
| `stamp_capture_ns` | int | 数据采集时间 |
| `stamp_publish_ns` | int | 消息发布时间 |
| `latency_ns` | int | 采集到发布延迟 |
| `health` | Health | 模块健康度 |

时间约定：

- 时间戳统一使用纳秒。
- 同一消息的采集与发布时间必须属于同一时钟域。
- `latency_ns = stamp_publish_ns - stamp_capture_ns`。
- 多传感器融合消息的采集时间建议取融合参考时刻。
- 未知时间戳用 `0`，但不得作为有效实时消息使用。
- 禁止混用 Unix 时间与单调时钟直接计算延迟。

### 2.4 健康度

统一定义：

```text
UNKNOWN
OK
DEGRADED
FAILED
```

健康字段：

```text
status
confidence
reason
last_update_ns
```

约束：

- `confidence` 范围 `[0, 1]`。
- `UNKNOWN` 不等于 `OK`。
- 超时消息不得仅凭历史健康状态继续视为有效。
- `FAILED` 必须触发下游安全策略评估。

### 2.5 坐标系

建议遵循：

```text
map
 |
 v
odom
 |
 v
base_link
 |
 v
sensor frames
```

定义：

- `map`：局部一致的参考坐标系，允许定位校正。
- `odom`：连续局部里程计坐标系。
- `base_link`：车体坐标系。
- 车体坐标采用右手系，X 向前，Y 向左，Z 向上。
- 位置单位米，角度单位弧度。
- TF 变换必须携带时间戳。
- 轨迹和局部地图必须明确 `frame_id`。
- `map -> odom` 由定位模块负责。
- `odom -> base_link` 由里程计或定位融合模块负责。

**禁止将 map 和 odom 当作可互换坐标系。**

### 2.6 五层 Payload

#### perceive

```text
PerceptionFrame
 objects[]
 lanes[]
 free_space
 occupancy
 confidence
```

目标对象：

```text
id
class_id
position_xyz
velocity_xyz
size_xyz
heading_rad
confidence
```

#### online_map

```text
LocalMap
 origin_xyz
 resolution_m
 width
 height
 occupancy[]
 drivable_area
 obstacles[]
 valid_until_ns
```

#### locate

```text
Localization
 position_xyz
 orientation_xyzw
 linear_velocity_xyz
 covariance[]
 tracking_status
```

#### plan

```text
PlannedTrajectory
 trajectory_id
 points[]
 horizon_s
 valid_until_ns
 planning_status
```

轨迹点：

```text
t_s
x_m
y_m
yaw_rad
velocity_mps
acceleration_mps2
curvature_inv_m
```

#### safety

```text
SafetyDecision
 mode
 allowed
 reason
 max_speed_mps
 emergency_stop
 valid_until_ns
```

建议安全模式：

```text
NORMAL
DEGRADED
MINIMAL_RISK
EMERGENCY_STOP
```

### 2.7 Python 骨架关键片段

目标文件：`src/perceive/iface.py`

```file:src/perceive/iface.py
from dataclasses import dataclass, field
from enum import Enum


SCHEMA_VERSION = "1.0"


class HealthStatus(str, Enum):
  UNKNOWN = "UNKNOWN"
  OK = "OK"
  DEGRADED = "DEGRADED"
  FAILED = "FAILED"


@dataclass
class Health:
  status: HealthSt

### T203　AD-14 感知最小闭环：相机 → BEV → 占据

负责人：玄圃　状态：done

【玄圃｜算法研究负责人】

结论先行：要新建 `src/perception/`，把「多相机图像 → 视锥投影 → 可变形注意力聚合 → 3D 占据/8 通道 BEV」做成可训练闭环，输出 8 通道 BEV 直接替换 l2 的手工 BEV 输入；不改 l2 内部结构。训练数据必须用真实多相机图像 + LiDAR 占据标签，禁用合成数据。以下四段按「定位→方案→验收→风险」给出。

---

## 1) 定位

- **证据**：`src/l2/data.py:synthesize_sample()` 中 8 通道 BEV 由 `bev[0]` 可行驶区、`bev[1]` 车道线、`bev[2]` 路线走廊、`bev[3]` 前车、`bev[4]` 曲率标量、`bev[5]` 速度标量、`bev[6]` 制动标量、`bev[7]` 噪声等手工画线/赋值生成；`src/l2/model.py:AmikaL2Student.forward` 输入固定为 `bev [B,8,16,16]`。**这说明 l2 的感知输入不是从图像算出来的。**
- **依据**：任务引用 `ADR-008-mapless-l4.md` 第 3、4 节（具体正文未在只读索引返回，待主控补料确认是否要求「无高精地图」与「多相机」）。
- **要新建/改**：
  - 新建 `src/perception/model.py`：LSS 视锥投影 + 简化可变形注意力 + 占据/语义头。
  - 新建 `src/perception/data.py`：真实多相机图像 → 标定 → LiDAR 占据标签的数据集（禁止合成）。
  - 新建 `src/perception/train.py`、`src/perception/export.py`、`src/perception/config.py`。
  - **不改** `l2/` 现有结构，只在集成点增加输入源切换标记（见风险段）。

---

## 2) 方案

### 网络结构（LSS + Deformable Attention + Occupancy Head）

```
多相机图像 (N 相机, each [3,H,W])
        │ 共享骨干 ResNet18 (输出 stride8 特征)
        ▼
每相机特征 + 深度分布估计 (DepthNet)
        │ LSS 视锥投影（像素→相机坐标→世界坐标→BEV 网格累加）
        ▼
多相机 BEV 特征 [C, H_bev, W_bev]
        │ 可变形注意力聚合（2-3 层 SpatialCrossAttention / DeformableSelfAttention）
        ▼
增强 BEV 特征 [C', H_bev, W_bev]
        │
        ├─ 占据头（OccupancyHead）→ 8 通道语义 BEV，直接作为 l2 输入 [8,16,16]
        └─ 辅助 3D 高度头（可选）→ height_logits [D, H_bev, W_bev]（训练时辅助，推理丢弃）
```

关键函数签名（后续落盘到 `src/perception/model.py`）：

```file:src/perception/model.py
class LSSProjector(nn.Module):
    def __init__(self, D: int, C_in: int, C_out: int): ...
    def forward(self, feat: torch.Tensor, depth_prob: torch.Tensor,
                calib: Dict[str, torch.Tensor],
                bev_grid: Dict[str, torch.Tensor]) -> torch.Tensor:
        """把每相机特征按深度分布散射到 BEV 网格。"""

class DeformableBEVEncoder(nn.Module):
    def __init__(self, d_model: int, num_layers: int = 2, num_heads: int = 4): ...
    def forward(self, bev_feat: torch.Tensor, bev_pos: torch.Tensor) -> torch.Tensor:
        """跨视角/时序可变形注意力，输出增强 BEV 特征。"""

class OccupancyHead(nn.Module):
    def __init__(self, C_in: int, C_out: int = 8): ...
    def forward(self, feat: torch.Tensor) -> torch.Tensor:
        """输出 [B,8,H_bev,W_bev]，通道语义对齐 l2 的 8 通道 BEV。"""

class PerceptionModel(nn.Module):
    def __init__(self, config: PerceptionConfig): ...
    def forward(self, imgs: Dict[str, torch.Tensor],
                calib: Dict[str, torch.Tensor]) -> Dict[str, torch.Tensor]:
        """返回 {"bev": [B,8,16,16], "occ": [B,8,16,16],
                "height_logits": [B,D,16,16]}，其中 bev 与 occ 相同（最终输出）。"""
```

**通道语义对齐**（继承 l2 手工 BEV 的 8 个通道）：

| 通道 | 语义 |
|------|------|
| 0 | 可行驶区域（像素概率/软标签） |
| 1 | 车道线边缘 |
| 2 | 路线走廊（无高精地图时可由导航/航向近似） |
| 3 | 前车/动态障碍物 |
| 4 | 曲率标量（由占据头的隐式回归得到，或由轨迹/地图先验提供） |
| 5 | 速度标量（自车速度） |
| 6 | 制动强度标量 |
| 7 | 不确定性/噪声（保留） |

通道 4/5/6 并非纯从视觉直接估计，建议通过额外轻量回归头或由 `ego_hist` 提供先验（同步输入），以保证 l2 输入不因缺失而崩坏。

### 训练数据来源

- **首选**：公开真实数据集 **nuScenes**（多相机 + LiDAR + 标定 + 语义）；非商用授权为 CC BY-NC-SA 4.0，商用需替换或购买授权（法务执衡审核）。
- **替代/自有**：自有车辆采集数据（需保证多相机同步、标定准确、LiDAR 点云配准）。
- **标签生成**：LiDAR 点云体素化得到 3D 占据；可行驶区/车道线可由 HD map 或人工标注；前车由 3D 标注框栅格化。**禁止使用 `l2/data.py:synthesize_sample` 生成的合成 BEV 作为感知训练标签。**
- 数据接口 `src/perception/data.py`：

```file:src/perception/data.py
class PerceptionDataset(Dataset):
    def __init__(self, root: str, split: str = "train",
                 cameras: Sequence[str] = ("CAM_FRONT", "CAM_FRONT_LEFT", "CAM_FRONT_RIGHT",
                                           "CAM_BACK", "CAM_BACK_LEFT", "CAM_BACK_RIGHT")): ...
    def __getitem__(self, idx: int) -> Dict[str, torch.Tensor]:
        """返回 imgs, calib（内外参矩阵）, occ_label [8,16,16],
           height_label [D,16,16], 以及其他辅助标签。"""
```

### x86 先跑通（最小烟雾测试）

- 缩小输入：图像 `224×448`，BEV `16×16`，深度离散 bins `D=16`，`C=64` 隐藏维度。
- 先单相机验证 LSS 投影正确性，再扩多相机。
- CPU 训练：`batch_size=1`，`AdamW(lr=1e-3)`，`max_steps=5`，损失用 `BCE + focal`（占据）+ `smooth_l1`（标量通道）确认下降即可。
- 数据样例：从真实数据集抽取 64 帧（`data/perception_mini/`），用于跑通数据加载和训练步骤。

### int8 量化算力预算

| 模块 | 参数量（约） | 单帧 FLOPs（约，输入 3×224×448） |
|--

### T204　AD-15 在线建图：BEV 语义 → 矢量化车道 → 跨帧融合

负责人：砚舟　状态：done

【砚舟｜数据与训练管线负责人】

**结论先行**

1. AD-15 在线建图我按「BEV 语义栅格 → 骨架 → 折线 → lane graph → 跨帧融合 → lanelet2-lite 导出」六段拆，落在 `os/AutoDriveOS/src/online_map/`（**新建目录**，本轮只给设计与签名骨架，不落实现）。
2. 指标只认三个可算的数：**lane 精确率/召回率（τ=0.5m 横向 + 0.1rad 航向）**、**100m 拓扑连通率**、**回环横向误差**。没有这三个数的"建图效果好"一律不认。
3. 有一处必须先钉死才能开工：**BEV 语义栅格到底谁产出、什么 topic、什么分辨率/帧率**——我在本机清单里只看到 `bridge/e2e_bridge_node.py` 消费 `map_context (1,14,450,300)`，那是 e2e 模型的输入张量，**不是**语义栅格。这条标「待核实」，见第 5 节。

---

## 1) 定位

| 动作 | 路径 / 接口 | 为什么 |
|---|---|---|
| 新建目录 | `os/AutoDriveOS/src/online_map/` | 现有 `src/bridge/` 全是**适配与桥接**（`adapter.py`/`autodrive_adapter.py`/`usv_adapter.py`/`e2e_bridge_node.py`），职责是「转换 + 门禁」，塞建图进去会把 bridge 变成杂物间，且违反 ADR-008 的分层 |
| 新建 | `online_map/api.py` | 纯数据契约（dataclass + 函数签名），零 ROS 依赖，可被单测直接 import——对齐 `bridge/` 现有测试风格（`test_e2e_bridge_node.py` 就是「纯逻辑单测 + `--selftest` CLI」） |
| 新建 | `online_map/bev_decode.py`、`skeleton.py`、`polyline_fit.py`、`lane_graph.py`、`map_cache.py`、`lanelet2_lite.py` | 六段各一文件，边界清晰，每段可独立测 |
| 新建 | `online_map/node.py` | 唯一带 IO 的壳：订阅 BEV 语义 + 位姿，发布 `LaneGraph`。**只走 `adipc` 总线**（`bridge/adbridge.py` 已有 `odometry_to_ego()` 可直接复用），不碰 ROS 直连、不碰控制 |
| 新建 | `online_map/eval_lane_metrics.py` | 指标独立成 CLI，离线可跑，不依赖在线节点 |
| **不改** | `bridge/*` 任何文件 | 本轮零侵入。若后续要接，只在 `adbridge` 加一条 route，不动既有 11 个文件 |
| **待核实** | `src/online_map/` 是否已存在 | 本机清单只给了 `bridge/` 目录，`src/` 下其他目录未展开。若已有旧版，我按主控贴的原文做 before→after 合并，不覆盖 |

**关键边界（写进模块 docstring）**：`online_map` 只产出**地图**，不产出控制量，`direct_control` 恒为 `False`——与 `bridge/` 现有 `safety_gate` / `direct_control` 口径保持一致。

---

## 2) 方案

### 2.1 数据流

```
[感知] BEV 语义栅格 (C,H,W) + 位姿 (map帧)
   │
   ├─ bev_decode    阈值/连通域/类别过滤 → 二值可行驶掩膜 + 实例 id
   ├─ skeleton      形态学细化 → 单像素骨架 + 端点/交叉点分类
   ├─ polyline_fit  骨架追踪 → 分段 → 最小二乘/三次样条 → 折线（含曲率）
   ├─ lane_graph    端点关联（距离+航向+曲率）→ 有向图（节点=采样点，边=车道段）
   ├─ map_cache     位姿变换到 map 帧 → 与历史局部图做 ICP-lite 对齐 → 融合/去重
   │                 └─ 回环：候选检索（位姿距离<5m 且 时间差>10s）→ 匹配 → 闭环优化
   └─ lanelet2_lite 导出 JSON（node/way/relation 三元组）→ 回退有图模式可直接读
```

### 2.2 模块划分

| 模块 | 职责 | 依赖 | 可单测 |
|---|---|---|---|
| `api.py` | 数据结构 + 抽象签名 | 无 | — |
| `bev_decode.py` | 栅格 → 掩膜/实例 | numpy | ✅ |
| `skeleton.py` | 掩膜 → 骨架 + 拓扑点 | numpy/scipy | ✅ |
| `polyline_fit.py` | 骨架 → 折线 | numpy | ✅ |
| `lane_graph.py` | 折线 → 有向图 | 纯 python | ✅ |
| `map_cache.py` | 跨帧融合 + 回环 | numpy | ✅（注入位姿序列） |
| `lanelet2_lite.py` | 图 ↔ JSON | 纯 python | ✅ |
| `node.py` | 订阅/发布壳 | adipc | ❌（只做 `--selftest`） |
| `eval_lane_metrics.py` | 指标 CLI | numpy | ✅ |

### 2.3 关键数据结构

```
BevSemantic   : grid(np.uint8 C,H,W), classes(list[str]), resolution_m, origin_xy, frame_id, stamp
Skeleton      : pixels(N,2 int), endpoints(K,2), junctions(M,2), mask
Polyline      : pts(N,2 float map帧), curvature(N,), confidence(float), source_frame
LaneGraph     : nodes{id: (x,y,heading)}, edges[(u,v,length,curv_mean,conf)], 
                components(int), stamp, frame_id="map"
Lanelet2Lite  : {"format":"lanelet2-lite/1","nodes":[...],"ways":[...],"relations":[...]}
```

### 2.4 关键函数签名（骨架，非实现）

```file:os/AutoDriveOS/src/online_map/api.py
"""AD-15 在线建图数据契约。纯逻辑，无 ROS/adipc 依赖。
红线：本模块及其下游只产出地图，不产出控制量；direct_control 恒 False。
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

Point = Tuple[float, float]

@dataclass
class BevSemantic:
    grid: "object"                 # np.uint8 (C,H,W)，C=类别数
    classes: List[str]             # 例 ["drivable","lane_mark","curb"]
    resolution_m: float            # 每像素米数，待核实实际值
    origin_xy: Point               # 栅格左下角在 map 帧的坐标
    frame_id: str = "map"
    stamp: float = 0.0

@dataclass
class Polyline:
    pts: List[Point]
    curvature: List[float] = field(default_factory=list)
    confidence: float = 1.0
    source_frame: str = "map"

@dataclass
class LaneGraph:
    nodes: Dict[int, Tuple[float, float, float]]      # id -> (x, y, heading_rad)
    edges: List[Tuple[int, int, float, float, float]] # (u, v, length_m, curv_mean, conf)
    stamp: float = 0.0
    frame_id: str = "map"

#

### T205　AD-16 无图定位：VIO + ESKF 融合

负责人：长庚　状态：done

# T205｜AD-16 无图定位：VIO + ESKF 融合工程方案

**结论：建议采用“VIO/SLAM 局部连续定位 + ESKF 多传感器融合 + GNSS 全局锚定 + 道路结构横向约束”的架构。**

- 无图模式下，VIO/SLAM 是局部位姿主来源。
- ESKF 融合 IMU、轮速、GNSS 和视觉里程计。
- GNSS 丢星 30s 内维持局部定位，但必须持续传播协方差。
- 定位健康度由协方差、创新一致性、数据新鲜度共同决定。
- 定位失效时输出明确降级请求，不允许继续宣称正常定位。

以下是**待落地工程设计，不代表已经修改或验证代码**。

---

## 1）定位：文件与接口

### 建议文件

| 文件 | 操作 | 职责 |
|---|---|---|
| `src/locate/vio.py` | 新建 | VIO 前端与视觉里程计输出 |
| `src/locate/eskf.py` | 新建 | ESKF 状态传播与观测更新 |
| `src/locate/fusion.py` | 新建 | 传感器融合调度、时间同步 |
| `src/locate/road_constraint.py` | 新建 | 道路结构横向约束 |
| `src/locate/health.py` | 新建 | 协方差评估、定位健康度、降级请求 |
| `src/locate/tests/test_fusion.py` | 新建 | 融合行为测试 |
| `src/locate/tests/test_degradation.py` | 新建 | GNSS 丢星与故障注入测试 |

路径为建议，不代表仓库中已经存在这些目录。

### 与现有 adipc 的连接

已知证据：

`src/adipc/test_adipc_autoware.py`

现有测试使用：

```python
self.pub = self.create_publisher(
  Odometry,
  "/localization/kinematic_state",
  10
)
```

说明当前测试涉及定位里程计发布接口。

建议保留：

`/localization/kinematic_state`

作为融合定位对下游的兼容输出。

同时增加逻辑接口：

- `LocalizationEstimate`
- `LocalizationHealth`
- `LocalizationDegradationRequest`

**关键原则：定位层不直接控制车辆，只发布定位结果、质量信息和降级请求。**

需要主控提供：

1. `ADR-008` 第 3、4 节原文。
2. `TASKS.md` 中 AD-16 完整验收条件。
3. 现有 `locate`、`l2`、`bridge` 目录及接口定义。
4. 四域之间的消息所有权与控制权限约定。

---

## 2）方案：状态量、观测模型与关键接口

### 2.1 ESKF 状态定义

采用 18 维误差状态：

\[
\delta x =
[\delta p,\delta v,\delta\theta,
\delta b_a,\delta b_g,\delta s_w]
\]

其中：

| 状态 | 维度 | 含义 |
|---|---:|---|
| \(p\) | 3 | ENU 位置 |
| \(v\) | 3 | ENU 速度 |
| \(q\) | 4 | 姿态四元数 |
| \(b_a\) | 3 | 加速度计零偏 |
| \(b_g\) | 3 | 陀螺仪零偏 |
| \(s_w\) | 3 | 轮速尺度/滑移相关误差状态 |

建议首版简化为 **16 维误差状态**：位置、速度、姿态误差、IMU 零偏共 15 维，加一个轮速尺度误差。

这样更容易保证状态可观测性。

### 2.2 IMU 状态传播

名义状态：

\[
\dot p=v
\]

\[
\dot v=R(q)(a_m-b_a)+g
\]

\[
\dot q=\frac12 q\otimes
(\omega_m-b_g)
\]

协方差：

\[
P_{k+1}=F_kP_kF_k^T+G_kQ_kG_k^T
\]

其中 \(F_k,G_k\) 为离散化误差状态传播矩阵，\(Q_k\) 为离散过程噪声协方差。

实际实现必须统一：

- 坐标系
- 时间戳
- 重力方向
- 四元数乘法约定
- 误差状态注入方式

### 2.3 观测模型

**GNSS：全局位置锚点**

\[
z_g=p+n_g
\]

使用 GNSS 天线位置时，需要补偿 IMU 到天线的杆臂。

**轮速：车体纵向速度**

\[
z_w=e_x^TR(q)^Tv+n_w
\]

考虑轮速尺度误差和轮胎滑移。

**VIO：相对位姿约束**

\[
z_{vio}=
T_{k-1}^{-1}T_k+n_{vio}
\]

建议 VIO 前端保留独立局部坐标系，融合层维护局部坐标到全局坐标的变换。

VIO 的相对位姿约束应使用支持跨时刻状态的更新方式，避免把相关测量当成独立绝对位姿。

**道路结构：横向约束**

\[
z_r=d_{\text{lateral}}+n_r
\]

仅在道路边界、车道方向或可行驶区域具有足够置信度时启用。

无图不等于道路约束始终可用。

### 2.4 关键函数签名

建议实现片段：

```file:src/locate/fusion.py
from dataclasses import dataclass
from enum import Enum
import numpy as np

class LocateMode(Enum):
  NORMAL = "normal"
  GNSS_DENIED = "gnss_denied"
  DEGRADED = "degraded"
  INVALID = "invalid"

@dataclass
class LocalizationEstimate:
  timestamp_ns: int
  position_enu: np.ndarray
  velocity_enu: np.ndarray
  orientation_xyzw: np.ndarray
  covariance: np.ndarray
  mode: LocateMode

class LocalizationFusion:
  def predict_imu(self, imu, timestamp_ns: int) -> None: ...
  def update_gnss(self, fix) -> bool: ...
  def update_wheel(self, wheel) -> bool: ...
  def update_vio(self, odometry) -> bool: ...
  def update_road(self, constraint) -> bool: ...
  def estimate(self) -> LocalizationEstimate: ...
  def health(self) -> dict: ...
```

`covariance` 建议定义为完整误差状态协方差，并在对外发布时显式提取位置、姿态对应的协方差。

### 2.5 GNSS 丢星 30s

建议状态机：

| 状态 | 条件 | 动作 |
|---|---|---|
| NORMAL | GNSS/VIO/IMU 正常 | 全量融合 |
| GNSS_DENIED | GNSS 不可用 | VIO + IMU + 轮速 |
| DEGRADED | 协方差或创新异常 | 请求限制运行能力 |
| INVALID | 定位可信度不足 | 请求安全停车或进入安全状态 |

30s 是必须覆盖的测试场景，**不是允许无条件运行 30s 的安全保证**。

GNSS 丢失后：

1. 停止 GNSS 观测更新。
2. IMU 持续传播状态和协方差。
3. VIO 提供局部相对运动约束。
4. 轮速辅助纵向运动估计。
5. 道路结构有效时增加横向约束。
6. 协方差越界立即请求降级。
7. GNSS 恢复后先做创新门限检验，禁止直接跳变到新位置。

### 2.6 协方差驱动健康度

建议从位置协方差提取：

\[
\sigma_{xy}=
\sqrt{\lambda_{\max}(P_{xy})}
\]

其中 \(P_{xy}\) 是二维水平位置协方差。

健康度同时考虑：

- 水平位置不确定度
- 航向不确定度
- VIO 跟踪状态
- GNSS 创新检验结果
- IMU/轮速数据新鲜度
- 连续异常观测数量

建议接口：

```file:src/locate/health.py
from dataclasses import dataclass

@dataclass
class LocalizationHealth:
  healthy: bool
  position_sigma_m: float
  heading_sigma_rad: float
  gnss_outage_s: float
  vio_tracking_ok: bool
  degradation_required: bool
  reason: str

def e

### T206　AD-17 规划层：在线 lane graph 上的行为决策与轨迹优化

负责人：墨岩　状态：done

# T206｜AD-17 规划层实施方案
**优先级：P1｜结论：建议新增独立规划层，保留现有 l2 作为候选轨迹生成器，不让其直接决定最终执行轨迹。**

以下是基于任务描述和已提供文件清单制定的**待实施方案**，不是已完成的代码变更。具体目录和函数为建议设计，尚未验证仓库内是否已有同名实现。

## 1）定位：文件与接口

### 1.1 建议新增文件

| 文件 | 职责 |
|---|---|
| `src/planning/__init__.py` | 规划模块入口 |
| `src/planning/types.py` | 规划数据结构与状态定义 |
| `src/planning/router.py` | 导航路网与在线 lane graph 融合 |
| `src/planning/behavior.py` | 行为状态机 |
| `src/planning/corridor.py` | 安全走廊生成 |
| `src/planning/optimizer.py` | 动力学约束轨迹优化 |
| `src/planning/selector.py` | 候选轨迹仲裁 |
| `src/planning/planner.py` | 规划流水线入口 |
| `tests/planning/test_planner.py` | 端到端行为验收测试 |

### 1.2 需要检查的现有文件

| 位置 | 建议处理 |
|---|---|
| `src/l2/` | 保留轨迹回归能力，输出候选轨迹 |
| `src/bridge/` | 对接规划输入输出，不承担行为决策 |
| `TASKS.md` | 更新 AD-17 状态与验收证据 |
| `ADR-008` | 核对第 3 节的规划层约束 |
| `ADR-006` | 核对端到端候选轨迹边界 |

**已知证据：**

- 任务描述指出：l2 当前直接回归轨迹。
- route 当前为外部提供的 13 维向量。
- 当前缺少独立行为层。
- 提供的 `src/bridge/test_adapter.py` 展示了 Autoware/Apollo 检测对象转换测试。

这些证据不足以确定真实规划入口、13 维 route 字段语义及执行控制接口。

**需要主控提供：**
1. ADR-006、ADR-008 第 3 节和 TASKS.md AD-17 原文。
2. `src/l2/` 文件清单及轨迹输出接口。
3. bridge 中调用 l2 的实际文件及接口。
4. 13 维 route 的字段定义。
5. 四域边界与控制执行接口定义。

不等待上述材料即可先冻结规划层接口草案和验收场景。

---

## 2）方案：状态机、接口与数据结构

### 2.1 总体流水线

建议采用：

```text
导航路网
  ↓
在线 lane graph 修正
  ↓
RoutePlan
  ↓
BehaviorPlanner
  ↓
SafeCorridor
  ↓
TrajectoryOptimizer
  ↓
PlannerCandidate ──────┐
            │
l2 → E2ECandidate ─────┤
            ↓
        SafetyValidator
            ↓
          Selector
            ↓
       SelectedTrajectory
            ↓
         bridge / 控制
```

核心约束：

1. 导航路网提供全局路线意图。
2. 在线 lane graph 提供局部车道拓扑与可通行性修正。
3. 在线观测不能无条件覆盖全局导航语义。
4. 行为层明确决策，不交给轨迹优化器隐式决定。
5. 安全走廊限制轨迹可行空间。
6. l2 输出候选，不直接获得控制权限。
7. 两条候选轨迹发生不可接受的冲突时，默认均不采用。
8. 无有效轨迹时返回显式失败状态，由独立安全机制处理，不能默认执行零轨迹或旧轨迹。

### 2.2 核心数据结构

建议文件：

```file:src/planning/types.py
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence

class Behavior(Enum):
  FOLLOW = "follow"
  LANE_CHANGE = "lane_change"
  INTERSECTION = "intersection"
  YIELD = "yield"
  MINIMAL_RISK = "minimal_risk"

class SelectionStatus(Enum):
  SELECTED = "selected"
  REJECTED_CONFLICT = "rejected_conflict"
  NO_SAFE_CANDIDATE = "no_safe_candidate"
  INVALID_INPUT = "invalid_input"

@dataclass(frozen=True)
class PlannerInput:
  timestamp_ns: int
  ego_state: object
  navigation_route: object
  lane_graph: object
  obstacles: Sequence[object]
  predictions: Sequence[object]

@dataclass(frozen=True)
class PlannerResult:
  behavior: Behavior
  trajectory: Optional[object]
  status: SelectionStatus
  reason: str
```

这里的 `object` 是尚待适配真实仓库契约的占位类型，不是最终接口定义。

最终需要将时间戳、坐标系、轨迹点、障碍物预测及有效期统一为强类型结构。

### 2.3 关键函数签名

建议文件：

```file:src/planning/planner.py
class PlanningPipeline:
  def plan(
    self,
    planning_input: PlannerInput,
    e2e_candidate: object | None = None,
  ) -> PlannerResult:
    ...
```

内部模块接口：

```python
def update_route(navigation_route, lane_graph, ego_state):
  ...

def decide_behavior(route, ego_state, obstacles, predictions):
  ...

def generate_corridor(route, behavior, obstacles, predictions):
  ...

def optimize_trajectory(corridor, ego_state, constraints):
  ...

def validate_trajectory(candidate, scene, constraints):
  ...

def select_trajectory(
  planner_candidate,
  e2e_candidate,
  validation_context,
):
  ...
```

所有函数均为新接口提案，不代表现有代码已实现。

### 2.4 行为状态机

建议初版支持五种状态。

| 状态 | 触发条件 | 退出条件 |
|---|---|---|
| FOLLOW | 前方存在同车道有效目标，或需要维持车道行驶 | 变道需求出现、进入路口决策区、必须让行 |
| LANE_CHANGE | 导航要求变道或前方障碍需要绕行，且目标车道安全可达 | 完成变道，或安全条件撤销 |
| INTERSECTION | 接近路口，且拓扑与交通规则有效 | 完成路口通行或进入让行状态 |
| YIELD | 存在有效让行义务或预测冲突 | 冲突解除且通行条件满足 |
| MINIMAL_RISK | 规划输入失效、无安全候选或关键安全约束无法满足 | 独立安全恢复条件满足 |

**状态转换优先级建议：**

`安全失效 > 必须让行 > 路口规则 > 变道 > 跟车`

重要限制：

- 变道不能只依据导航需求。
- 让行状态不能仅由目标距离触发。
- 路口决策必须考虑交通规则、优先权及预测冲突。
- 临界条件需要滞回机制，避免状态频繁切换。
- MINIMAL_RISK 是请求安全机制接管的规划状态，不表示规划层自行控制制动。

### 2.5 安全走廊

输入：

- 参考路线
- 行为决策
- 在线车道边界
- 动静态障碍物
- 动态障碍预测
- 车辆尺寸和安全裕量

输出：

```python
@dataclass(frozen=True)
class Corridor:
  frame_id: str
  timestamp_ns: int
  time

### T207　AD-18 ODD 监测与 MRM（安全底线）

负责人：白露　状态：done

# T207｜AD-18 ODD 监测与 MRM 安全底线

**结论：建议新增独立 ODD 安全监督模块，由 safety 层统一仲裁，不直接修改 L2 或 bridge 的控制逻辑。**

核心约束：

1. ODD 越界必须 100% 触发安全状态转换。
2. 输入缺失、过期或不可信时，默认进入安全降级，不允许继续按正常 ODD 执行。
3. L2 降级、请求接管、MRM 构成受监督的安全流程。
4. MRM 靠边停车必须经过安全可行性判断，不能盲目转向路肩。
5. 禁止使用未经验证的阈值作为量产安全参数。

**实施状态：方案与测试骨架已定义；未修改本机文件，未执行真实项目测试。**

---

## 1）定位：文件与接口

项目根目录：

`C:/Users/Terry/DoubaoWork/AmikaTest/os-src/AutoDriveOS/`

建议文件：

| 文件 | 操作 | 职责 |
|---|---|---|
| `src/safety/odd_monitor.py` | 新建 | ODD 输入判定 |
| `src/safety/odd_fsm.py` | 新建 | ODD 状态机与转移 |
| `src/safety/mrm_supervisor.py` | 新建 | MRM 安全动作仲裁 |
| `src/safety/test_odd_fsm.py` | 新建 | 状态转换单元测试 |
| `src/safety/test_mrm_supervisor.py` | 新建 | 降级与超时测试 |
| `src/bridge/adapter.py` | 暂不修改 | 感知数据转换边界 |
| `src/bridge/test_adapter.py` | 后续扩展 | 协方差、置信度边界验证 |

### 已有证据

用户提供的真实文件：

`src/bridge/test_adapter.py`

可确认：

- 使用 Python `unittest`。
- 使用 `adapter.autoware_to_apollo_detection()`。
- 使用 `adapter.apollo_to_autoware_detection()`。
- 测试包含 `existence_probability`。
- 测试输入包含 `pose_with_covariance`。
- 当前展示的断言尚未覆盖 ODD 安全判定。

不能据此确认现有 adapter 是否完整保留协方差矩阵。

**需要主控提供：**

1. `ADR-008` 第 3、5 节原文。
2. `TASKS.md` AD-18 条目。
3. 现有 `src/safety/` 文件清单。
4. 现有 L2 控制接口及 bridge 控制出口。

这些信息用于最终对齐接口，不阻塞独立模块设计。

---

## 2）方案：状态机、转移条件与接口

### 2.1 状态机

建议将 ODD 判定状态与 MRM 执行状态分离，避免把环境状态误认为车辆控制状态。

**ODD 监测状态：**

```text
       全部满足
       有效且稳定
          │
          ▼
       ┌────────┐
    ┌──────│  IN  │
    │   └────────┘
    │      │
  接近边界   接近边界
    │      ▼
    │   ┌────────┐
    └─────▶│ EDGE │
       └────────┘
          │
      越界 / 输入不可信
          ▼
       ┌────────┐
       │ OUT  │
       └────────┘
```

**安全动作状态：**

```text
NORMAL
  │
  │ ODD 边缘
  ▼
DEGRADED_L2
  │
  │ ODD 越界 / 无法确认安全
  ▼
TAKEOVER_REQUESTED
  │
  ├── 有效接管 ──▶ HANDOVER_COMPLETE
  │
  └── 超时 / 无法安全维持
          │
          ▼
        MRM_ACTIVE
          │
      安全停车条件满足
          ▼
        STOPPED
```

关键规则：

**OUT 状态不能直接恢复 NORMAL。**

必须重新满足 ODD 条件、数据新鲜度条件及明确的恢复授权。

### 2.2 输入结构

```file:src/safety/odd_monitor.py
from dataclasses import dataclass
from enum import Enum


class ODDState(Enum):
  IN = "in"
  EDGE = "edge"
  OUT = "out"


@dataclass(frozen=True)
class ODDInput:
  perception_confidence: float | None
  localization_covariance: tuple[float, ...] | None
  map_age_ms: int | None
  weather: str | None
  time_period: str | None
  timestamp_ms: int
```

建议公共接口：

```python
def evaluate_odd(
  observation: ODDInput,
  policy: ODDPolicy,
) -> ODDState:
  ...
```

判定优先级：

1. 输入缺失或非法：OUT。
2. 数据超时：OUT。
3. 任一安全硬边界越界：OUT。
4. 接近已验证边界：EDGE。
5. 全部满足：IN。

所有阈值由配置注入，不在源码中写死。

定位协方差需要明确坐标系、矩阵维度、单位及有效性检查。

### 2.3 状态转换条件

| 当前状态 | 触发条件 | 下一状态 | 期望动作 |
|---|---|---|---|
| IN | 全部指标有效且满足 ODD | IN | 保持正常控制 |
| IN | 任一指标进入预警区 | EDGE | 请求 L2 降级 |
| IN | 任一硬边界越界 | OUT | 请求接管 |
| EDGE | 任一硬边界越界 | OUT | 请求接管 |
| EDGE | 指标持续恢复且通过恢复校验 | IN | 允许受控恢复 |
| EDGE | 持续处于边缘 | EDGE | 维持降级 |
| OUT | 接管请求发出 | OUT | 持续监测接管状态 |
| OUT | 有效驾驶员接管 | OUT | 完成交接 |
| OUT | 接管超时 | OUT | 启动 MRM |
| OUT | MRM 已完成安全停车 | OUT | 保持安全停止 |

**特别约束：**

ODD OUT 不等于立即靠边转向。

当路肩不可确认、障碍物信息不足或定位不可靠时，应选择经过安全论证的保守停车策略。

### 2.4 MRM 接口

```file:src/safety/mrm_supervisor.py
from dataclasses import dataclass
from enum import Enum


class SafetyAction(Enum):
  NORMAL = "normal"
  DEGRADE_L2 = "degrade_l2"
  REQUEST_TAKEOVER = "request_takeover"
  START_MRM = "start_mrm"
  HOLD_STOPPED = "hold_stopped"


@dataclass(frozen=True)
class SafetyDecision:
  action: SafetyAction
  reason: str
  timestamp_ms: int
```

建议核心接口：

```python
def update_safety(
  odd_state: ODDState,
  takeover_confirmed: bool,
  takeover_deadline_ms: int | None,
  now_ms: int,
  mrm_completed: bool,
) -> SafetyDecision:
  ...
```

安全执行器必须独立验证动作可行性。

不得仅凭 `SafetyAction.START_MRM` 就直接下发转向和制动指令。

---

## 3）验收：用例表与单元测试

### 3.1 必测用例

| ID | 触发条件 | 期望动作 |
|---|---|---|
| ODD-01 | 全部输入有效且满足边界 | NORMAL |
| ODD-02 | 感知置信度进入预警区 | DEGRADE_L2 |
| ODD-03 | 感知置信度低于硬边界 | REQUEST_TAKEOVER |
| ODD-04 | 定位协方差超过允许范围 | REQUEST_TAKEOVER |
| ODD-05 | 地图数据超过有效期限 | REQUEST_TAKEOVER |

### T208　AD-19 真实数据集与许可证台账

负责人：砚舟　状态：done

【砚舟｜数据与训练管线负责人】

**结论先行**

1. AD-19 我按「**双文件台账 + 离线校验器**」交付：`docs/DATASETS.md`（人读）+ `docs/datasets.yaml`（机读，CI 唯一事实源）+ `tools/check_datasets_ledger.py`（纯标准库、不联网、不下载）。**不碰 `src/`、不碰 `bridge/`、不碰 lanelet2_lite**，零运行时侵入。
2. 四个主力数据集（nuScenes / Argoverse 2 / Waymo Open / KITTI）**全部判「不可商用」**，理由不是"感觉"，是许可证原文类型：三个 CC BY-NC-SA、一个 Waymo 自定义非商用协议。纪律执行方式写进校验器：`license: UNKNOWN` 或 `commercial_ok` 缺失 → 校验直接 fail，不允许"含糊"。
3. 可商用替代我给了 8 条能落地的（comma2k19 MIT、Udacity MIT、CARLA MIT、OSM ODbL、Overture CDLA-Permissive-2.0、Mapillary CC BY-SA 4.0、NOAA ENC 公有领域、Open Images CC BY 4.0），**每条都带"署名/同源共享"义务**，不是白拿。
4. 一条必须先钉死的红线：**我有 kaggle 与 github 权限，但禁止把上述任何非商用数据集的切片/衍生上传 Kaggle Dataset 或 GitHub**。Waymo 条款明确禁止再分发，CC BY-NC-SA 的 SA 条款会把我们的衍生也拖成 NC。这条我写进台账头部与校验器注释。

---

## 1) 定位

仓库根以任务单为准：`C:\Users\Terry\DoubaoWork\AmikaTest\os-src\AutoDriveOS`（我上一轮 T204 记忆里写的是 `os/AutoDriveOS`，**两处路径不一致，待主控核实哪个是真实根**，本轮按任务单的 `os-src/` 写）。

```
os-src/AutoDriveOS/
├── docs/
│   ├── ADR-008-mapless-l4.md        ← 改：第 7 节风险第 1 条加一行指针（只加链接，不改结论）
│   ├── DATASETS.md                  ← 新建：人读台账（本任务主交付）
│   └── datasets.yaml                ← 新建：机读台账，CI 校验源
└── tools/
    └── check_datasets_ledger.py     ← 新建：离线校验器（stdlib only）
```

| 动作 | 路径 | 为什么 |
|---|---|---|
| 新建 | `docs/DATASETS.md` | ADR-008 §7 风险 1 说"数据许可未清"，需要一个可被引用的单一事实源 |
| 新建 | `docs/datasets.yaml` | 人读的 md 无法被 CI 卡住；许可这种事必须机器可校验，否则半年后又变成"待核实" |
| 新建 | `tools/check_datasets_ledger.py` | 校验器，`--strict` 下任何 `UNKNOWN`/缺字段即非零退出 |
| 改 | `docs/ADR-008-mapless-l4.md` §7 风险 1 | 加一行 `> 台账见 docs/DATASETS.md`，不动原文结论（ADR 是墨岩的裁决物，我只加指针） |
| **不动** | `src/online_map/`、`src/bridge/`、`lanelet2_lite.py` | 本任务是数据合规，不是代码；在线建图（AD-15）的输入契约问题与本任务正交 |

**与 T170 的关系（重要）**：我 12-24 已交过 `docs/projects/autodrive-os/datasets.md`（四载体各 3 条，许可列大量"待核实"）。本任务的 `docs/DATASETS.md` 是**同一件事的第二版**，两份并存会打架。我的处理：`docs/DATASETS.md` 为唯一事实源，T170 那份改为一行指针。**需要 @松间 执行合并**（他是文档与知识库负责人，我无权改他的目录结构）。

---

## 2) 方案

### 2.1 数据结构（`docs/datasets.yaml` 每条记录的字段）

```yaml
- id: nuscenes                      # 唯一键，小写下划线
  name: nuScenes
  publisher: Motional (原 nuTonomy/Aptiv)
  carrier: road                     # road | inland_water | coastal | field | indoor_humanoid
  license: CC-BY-NC-SA-4.0          # SPDX 风格；不明写 UNKNOWN
  license_url: https://www.nuscenes.org/terms-of-use
  commercial_ok: false              # 布尔，必填，不许 null
  needs_application: true           # 是否需注册/签条款
  redistribution_ok: false          # 能否再分发（决定能否进 Kaggle/GitHub）
  size_gb: 300                      # 约值，整数
  size_note: "trainval 全量；mini 约 4GB"
  use: [perception, mapping, localization, planning]
  sample_cmd: "pip install nuscenes-devkit  # 数据需登录生成 signed URL"
  retrieved_at: 2026-12-25          # 台账核验日期
  verified_by: 砚舟
  note: "NC 条款；SA 会传染衍生作品"
```

### 2.2 台账正文（`docs/DATASETS.md` 的核心表，节选 —— 这是片段不是整文件）

**A. 道路 · 主力四件（全部不可商用）**

| 数据集 | 发布方 | 许可证 | 体积(约) | 用途 | 需申请 | 可商用 | 再分发 |
|---|---|---|---|---|---|---|---|
| nuScenes | Motional | CC BY-NC-SA 4.0 | 300 GB（mini 4 GB） | 感知/建图/定位/规划 | 是（注册） | **否** | 否 |
| Argoverse 2 | Argo AI → 现 Argoverse 团队托管 | CC BY-NC-SA 4.0 | Sensor ~1.0 TB / Motion ~100 GB | 感知/建图/规划 | 是（接受条款） | **否** | 否 |
| Waymo Open Dataset | Waymo LLC | Waymo Dataset License（自定义，非商用） | Perception ~1.1 TB / Motion ~100 GB | 感知/建图/规划 | 是（注册+同意） | **否** | **明确禁止** |
| KITTI | KIT Karlsruhe + TTI Chicago | CC BY-NC-SA 3.0 | object 12 GB / raw ~200 GB | 感知/定位 | 是（填表取密码） | **否** | 否 |

**B. 道路 · 可商用替代（8 条，全部带义务）**

| 数据集 | 发布方 | 许可证 | 体积(约) | 用途 | 需申请 | 可商用 | 义务 |
|---|---|---|---|---|---|---|---|
| comma2k19 | comma.ai | MIT | ~100 GB | 感知/规划 | 否 | **是** | 保留版权声明 |
| Udacity SDC | Udacity | MIT | ~5.5 GB | 感知 | 否 | **是** | 保留版权声明 |
| CARLA 仿真 | CARLA Team | MIT（代码） | 按需生成 | 感知/规划/闭环 | 否 | **是** | 资产库另核，见风险 R4 |
| OpenStreetMap | OSMF | ODbL 1.0 | planet ~80 GB | 建图/定位 | 否 | **是** | 署名 + 衍生数据同 ODbL |
| Overture Maps | Overture Maps Foundation | CDLA-Permissive 2.0 | 按区域拉 | 建图/定位 | 否 | **是** | 署名 |
| Mapillary 街景 | Meta/Mapillary | CC BY-SA 4.0 | 按区域拉 | 建图/定位 | 是（API token） | **是** | 署

== 自治动作执行结果 ==
建任务 T210→松间：合并两份数据集台账为单一事实源
建任务 T211→执衡：数据集许可逐条法务核验
私信→执衡：数据集台账 34 条里有 4 条 UNKNOWN 和 4 条主力非商用，需要你按

### T209　AD-20 无图能力对外口径

负责人：松间　状态：done

# T209｜AD-20 无图 L4 对外口径

**结论：建议修改现有 `README.md` 与 `ARCHITECTURE.md`，分别增加「无图 L4」章节，不新增实现接口、不修改 `l2/bridge`。**

当前对外口径统一为：

> **无图 L4 处于技术路线与能力验证规划阶段，尚未达到 P0 验收门槛。现有 `l2/` 仅定位为合成数据基线，不代表真实道路验证结果，也不构成 L4 自动驾驶能力证明。**

以下内容依据任务描述及已提供的只读快照拟定。由于 ADR-008 全文、TASKS.md AD-20 原文及 ARCHITECTURE.md 未完整提供，具体能力清单与四域正式名称均待核实。

## 1. 定位

| 项目 | 处理方式 | 原因 |
|---|---|---|
| `README.md` | 修改，新增「无图 L4：能力边界与路线」 | 明确公开能力声明，防止误读 |
| `ARCHITECTURE.md` | 修改，新增「无图 L4：架构边界」 | 明确四域责任及验证状态 |
| `docs/ADR-008-mapless-l4.md` | 只读依据 | 架构决策的权威来源 |
| `TASKS.md` AD-20 | 只读依据 | 核实任务范围与验收条件 |
| `l2/` | 不修改 | 保持合成数据基线定位 |
| `bridge` | 不修改 | 避免文档任务引入运行时行为变化 |

### README.md 可粘贴内容

```file:README.md
## 无图 L4：能力边界与技术路线

> 状态声明：无图 L4 目前属于技术路线与能力验证规划，
> 尚未达到 P0 验收门槛。
> 本项目不声明已具备可部署的无图 L4 自动驾驶能力。

### 什么是无图 L4

本项目中的「无图」是指探索不以预先制作的高精地图
作为自动驾驶运行必要前提的技术路线。

这不意味着车辆无需定位、道路理解、交通规则判断，
也不意味着车辆可以在任意道路和天气条件下运行。

L4 能力必须受到明确的运行设计域（ODD）约束，
并通过系统级安全验证。

### 当前能力分层

| 层级 | 能力范围 | 当前公开状态 |
|---|---|---|
| 合成数据基线 | 使用合成数据开展算法及接口实验 | l2/ 定位为该层；具体测试结果待核实 |
| P0 基础验证 | 满足 ADR-008 定义的基础验收条件 | 尚未达到 |
| 无图环境理解 | 在不依赖预制高精地图的前提下理解道路环境 | 尚无可公开确认的系统级验证证据 |
| 无图规划决策 | 根据实时环境信息进行安全行为决策 | 尚无可公开确认的系统级验证证据 |
| 无图控制执行 | 在明确约束下完成规划轨迹执行 | 尚无可公开确认的系统级验证证据 |
| 无图 L4 系统能力 | 在限定 ODD 内实现系统级自主驾驶及必要的安全降级 | 未验证，不声明具备 |

### l2/ 的定位

`l2/` 是合成数据实验基线，不是无图 L4 能力实现声明。

其存在不代表：

- 已通过真实道路测试；
- 已完成无图 L4 系统级验证；
- 已具备无人驾驶运营能力；
- 已覆盖 L4 所需的异常处理与安全降级能力。

具体已验证算法、测试场景、指标与日志，
应以项目实际测试记录为准。

### 四域无图路线

| 领域 | 无图技术路线的含义 |
|---|---|
| 感知域 | 通过实时传感器信息理解道路、交通参与者及可行驶区域，不将预制高精地图作为必要输入 |
| 定位域 | 探索不依赖预制高精地图的定位与状态估计，同时明确误差、不确定性及失效边界 |
| 规划决策域 | 根据实时环境理解、交通规则与安全约束产生驾驶决策，不依赖预存完整车道拓扑作为唯一决策依据 |
| 控制执行域 | 执行满足车辆动力学与安全约束的轨迹，并在输入不可信或能力不足时进入定义明确的安全处置流程 |

以上为四域技术目标，不代表对应能力已经完成实现或验证。
四域正式边界以 ADR-008 为准。

### 验证与发布原则

1. 区分技术路线、代码实现、合成数据实验与实际系统能力。
2. 未达到 P0 验收条件前，不升级能力声明。
3. 合成数据结果不得等同于真实道路安全验证。
4. 未完成限定 ODD 内的系统级验证前，不声明具备无图 L4 能力。
5. 后续能力升级必须提供测试条件、验证指标、执行记录与可追溯证据。

详细架构见 ARCHITECTURE.md。
```

### ARCHITECTURE.md 可粘贴内容

```file:ARCHITECTURE.md
## 无图 L4：架构边界与验证路线

### 1. 架构状态

无图 L4 是规划中的系统级能力目标，而不是当前已完成的功能。

当前尚未达到 P0 验收门槛。

本章节描述目标架构、能力边界和验证要求，
不应作为功能已经实现、集成或通过安全认证的证据。

### 2. 能力分层

| 层级 | 架构目标 | 验证边界 |
|---|---|---|
| L0：实验基线 | 算法、数据与接口实验 | l2/ 为合成数据基线，不证明 L4 能力 |
| P0：基础门槛 | 建立 ADR-008 要求的基础能力与验收证据 | 当前尚未达到 |
| P1：域内验证 | 分别验证感知、定位、规划决策与控制能力 | 具体目标和完成状态待 ADR-008 核实 |
| P2：跨域验证 | 验证输入输出契约、异常传播和安全约束 | 尚无可确认的完成证据 |
| P3：系统级验证 | 在限定 ODD 内验证完整驾驶任务和安全处置 | 尚无可确认的完成证据 |

说明：L0、P1、P2、P3 为本章节建议的文档分层标签，
不代表 ADR-008 已采用这些等级名称。

### 3. 四域职责

#### 3.1 感知域

无图含义：

- 以实时传感器信息为主要环境理解依据。
- 探索道路边界、可行驶区域和交通参与者识别。
- 不将预制高精地图作为理解道路环境的必要前提。
- 对低可见度、遮挡和传感器异常建立明确的能力边界。

验证要求：

- 定义输入数据、输出语义和置信度表达。
- 验证复杂场景下的环境理解能力。
- 明确错误检测与异常输出行为。

当前状态：目标要求，实际实现及测试覆盖待核实。

#### 3.2 定位域

无图含义：

- 探索不依赖预制高精地图的车辆定位与状态估计。
- 使用适当的实时观测信息约束位置和运动状态。
- 对定位不确定性进行显式表达。

验证要求：

- 明确定位误差与稳定性指标。
- 验证定位退化和失效检测。
- 定义定位不可用时的系统响应。

当前状态：目标要求，实际实现及测试覆盖待核实。

#### 3.3 规划决策域

无图含义：

- 基于实时环境理解形成驾驶决策。
- 不以预制高精地图中的完整车道拓扑作为唯一依据。
- 将交通规则、风险约束和系统运行边界纳入决策。

验证要求：

- 验证常规道路行为及异常场景。
- 验证输入不确定性对决策的影响。
- 明确规划失败时的安全处置接口。

当前状态：目标要求，实际实现及测试覆盖待核实。

#### 3.4 控制执行域

无图含义：

- 控制域不直接承担高精地图重建工作。
- 根据规划输出和车辆实时状态实施闭环控制。
- 对轨迹不可执行、状态异常和上游输入失效进行约束处理。

验证要求：

- 定义轨迹和车辆状态输入契约。
- 验证跟踪误差、稳定性和控制约束。
- 验证异常情况下的安全处置行为。

当前状态：目标要求，实际实现及测试覆盖待核实。

### 4. l2/ 与 bridge 的边界

`l2/` 明确定位为合成数据基线、非 L4 能力。

不得仅依据 `l2/` 中的模块、接口、测试通过记录，
推断系统具备无图 L4 能力。

`bridge` 的具体职责和实现状态需要依据现有源码核实。

在完成核实前：

- 不声明 bridge 已提供四域完整集成。
- 不声明 bridge 已实现系统级安全保证。
- 不声明 bridge 已完成真实车辆端到端验证。
- 不将消息传递或接口连通等同于驾驶能力验证。

### 5. 系统级能力升级条件

能力声明的升级必须建立在可追溯证据上。

至少需要确认：

1. ADR-008 定义的 P0 验收条件已经满足。
2. 四域输入输出契约经过验证。
3. 关键异常和失效场景具有明确的处置结果。
4. 系统运行设计域（ODD）已经定义。
5. 系统级测试具有可复现的执行记录。
6. 对外声明与实际验证范围一致。

未满足上述条件前，维持当前能力声明：

无图 L4 尚处于技术路线与能力验证规划阶段，
尚未达到 P0 验收门槛。
```

## 2. 方案

本任务属于文档口径治理，不涉及新增函数。

| 项目 | 方案 |
|---|---|
| 新增运行时接口 | 无 |
| 修改函数签名 | 无 |
| 新增数据结构 | 无 |
| 修改 `l2/` | 否 |
| 修改 `bridge` | 否 |
| 文档结构 | 能力声明、分层表、四域定义、验证边界 |
| 核心原则 | 将目标能力与实测能力严格区分 |

**需要主控提供：**

1. `docs/ADR-008-mapless-l4.md` 全文。
2. `TASKS.md` 中 AD-20 的完整条目。
3. `ARCHITECTURE.md` 的章节目录或全文。
4. `l2/` 与 `bridge

## 四、执行顺序（按依赖，不按任务号）

```
AD-19（数据集与许可）──┐
                      ├─→ AD-13（接口契约）─→ AD-14（感知）─→ AD-15（在线建图）─┐
AD-20（对外口径）──────┘                    └─→ AD-16（定位）──────────────────┴─→ AD-17（规划）─→ AD-18（ODD/MRM）
```

**先做 AD-13 与 AD-19**：前者不定，AD-14~18 五个人并行必然打不通；后者不定，训练数据来源不合法。

## 五、纪律（写进流程，不靠自觉）

1. 每条感知/建图/定位任务必须同时给出「用了什么数据、什么硬件、什么时延」，缺一项按未完成处理。
2. 禁止用合成数据的结果宣称感知或建图能力；所有精度指标必须标注数据来源。
3. 任何情况下「不确定就停」优先于「猜着走」，这条要落在代码 default 分支里。
4. 对外不得出现「已支持无图 L4」，只能写路线与已验证边界。