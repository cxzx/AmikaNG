# 团队用量与成本台账

给「青龙研发组」按人、按天记 token 与花费，防止第三方按量通道在没人注意时把余额烧光。

## 数据在哪

| 文件 | 内容 |
|---|---|
| `logs/usage.jsonl` | 每次成功调用一行：时间、成员、模型、prompt/completion/total token、折算花费、任务标签 |
| `board.json` 的 `usage` 字段 | 今日汇总 + 近 7 日汇总 + 当前计费口径（团队面板直接读） |
| `logs/journal.jsonl` | 超预算时写 `budget_alert` 事件 |
| `daily/YYYY-MM-DD-站会.md` 末尾 | 日报自动附「用量与成本」小节 + 按成员花费表 |

## 怎么看

```powershell
cd C:\Users\Terry\DoubaoWork\AmikaTest\team
python orchestrator.py usage            # 今日
python orchestrator.py usage --days 7   # 今日 + 近 7 天按日汇总
```

## 计费口径怎么改

编辑 `team/usage_config.json`（没有就用默认值）：

```json
{
  "official_in_per_m": 2.0,   // 上游官方价：输入 元/百万 token
  "official_out_per_m": 8.0,  // 上游官方价：输出 元/百万 token
  "discount": 0.10,           // 稳定档折扣（DS-稳定版 = 0.10）
  "discount_batch": 0.05,     // 特惠档折扣（DS-特惠版 = 0.05）
  "daily_alert_yuan": 5.0,    // 当日成本达到该值即报警；0 表示关闭
  "batch_models": ["batch-deepseek-v4.1-flash", "batch-deepseek-flash", "batch-deepseek-v4-pro"]
}
```

## 双档通道

| 通道 | 模型 id | 折扣 | 谁在用 |
|---|---|---|---|
| 稳定档 `deepseekmc` | `deepseek-v4.1-flash-1214`、`deepseek-v4-pro`、`deepseek-flash`、`deepseek-v4.1-flash`（上游原名） | ×0.10 | 在线交互：`ask`、站会、日常派活 |
| 特惠档 `deepseekmc-batch` | `batch-deepseek-v4.1-flash`、`batch-deepseek-flash`、`batch-deepseek-v4-pro` | ×0.05 | 批量/离线：`learn`、`long`，以及一切允许重跑的活 |

两条通道 Base URL 相同、Key 不同；`batch-` 前缀的 id 通过 `model_map` 映射回上游真名，避免和稳定档的模型 id 冲突。

- 只有模型名以 `deepseek-v4`、`deepseek-flash`、`batch-deepseek` 开头的（走按量中转）才折算花费；
  `deepseek-web-*`（网页版）、`copilot`、`claude-*`、`gpt-*`（订阅制）单次成本记 0，但 token 仍然记录。
- 花费 = (输入token/1e6 × 官方输入价 + 输出token/1e6 × 官方输出价) × 折扣，属于估算，不等同于账单。

## 设计取舍

- **只在编排器记账**：成员的实际调用都经过 `call_model()`，一处挂钩即可覆盖全部成员；
  网关侧的直连调用（DSH 等）不计入，避免把非团队流量算到成员头上。
- **失败不记账**：只有拿到非空回答才写一行，重试与兜底失败不产生虚假成本。
- **阈值报警写进 journal**：`budget_alert` 可以事后审计“哪一天开始失控”。