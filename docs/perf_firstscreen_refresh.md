# 面板首屏与自动刷新耗时测量方案（T230）

负责人：停云（前端工程）　日期：2026-12-30　状态：方案交付，数据待实测

## 1. 为什么做
触发原因「刷新卡顿没人量化」。先量化，再谈优化。没有数据前的任何「优化」都是猜。

## 2. 口径定义（全员统一，避免主观「卡顿」）

| 指标 | 定义 | 测量方法 | 预算 |
|---|---|---|---|
| first_screen_ms | 首屏可用：导航开始到核心内容可交互 | Performance API `first-contentful-paint`，或 navigation `domContentLoadedEventEnd` | ≤ 1500 ms |
| refresh_ms | 单次自动刷新：触发 → DOM 更新并绘制 | 触发刷新按钮 click / `amika:refresh` 事件，等 2 帧 rAF，计时差 | ≤ 100 ms |

判定：超预算的指标，用 DevTools Performance 面板录一帧，定位到具体函数/渲染点再改，不许凭感觉改代码。

## 3. 测量步骤（可复跑）

1. **浏览器 console 模式（最快拿第一批数据）**
