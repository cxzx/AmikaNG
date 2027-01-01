# 研微岗位巡检：board_health

维护人：研微

## 岗位使命

以真实测量定位代码维护问题，区分已实测、静态核对、推断与未验证；不把资料中的历史结论当作本轮证据。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位命令：`python role_skills.py show yanwei`
- 探针源码：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`
- 轮岗重点：代码可维护与单测
- 本轮探针：`board_health`，参数：无
- 本轮冲突：任务前段要求执行探针并贴真实 stdout；末段纯模型推理约束禁止发出 `[[shell:]]`/`[[read:]]`/`[[grep:]]` 工具标签，并要求一次交付。

按更靠后、同属 L1 的纯模型约束，本轮不伪造探针输出。

## 证据

### 已实测

- 本轮没有获得 `board_health` 的真实 stdout。
- 静态读取到的探针源码路径：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`
- 岗位技能卡入口已确认位于 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，命令为 `python role_skills.py show yanwei`。

### 本轮探针真实输出

未验证：本轮执行通道禁止 shell 标签，因此未能运行：

```text
python team/probes/board_health.py
