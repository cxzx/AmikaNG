# 龙女数字人表情/口型/动作事件协议 v0.1（T225）

状态：草案 v0.1，待与 AmikaAssistant 现有驱动层对齐后升 v0.2。
适用：D:\AmikaRepos\AmikaAssistant 呈现层 + 任意前端渲染端。
目标：把"文字人格描述"转成前端可执行的事件流，前端不再猜。

## 1. 总体结构

一次助手回复 = 一个 `expression_script`（JSON 数组），元素为按时间排序的 `event`。
时间轴以脚本开始播放为 t=0，单位毫秒。

```json
{
  "version": "0.1",
  "script_id": "exp-20261230-001",
  "duration_ms": 6000,
  "events": [ ... ]
}
