# DUTY-20270101-ninghui-r2｜凝辉岗位探针巡检（board_health）

## 0. 指令冲突声明（L0 规则 3）
- L1 前段：「必须执行本轮探针（board_health，参数：无）并贴真实输出」。
- L1 末段：「纯模型推理服务……不要写 [[read:]]/[[shell:]]/[[grep:]] 等工具标签，直接一次给出最终交付」。
- 处理：按团队事实库既定口径——探针命令原文照贴、输出标「未验证·待执行」，不编造输出，不引用历史 DUTY/standup 报告充当本轮证据。

## 1. 岗位使命
让每个视觉资产有来源、有规范、有版本、有一致性、有评测：表情/口型按事件标签与帧序列组织并与文本/语音时间轴对齐；标签统一、时序对齐、极端情绪不穿帮。

## 2. 检查范围
- 本轮重点技能：表情口型资产规范（来源：多模态大模型、Transformer详解）。
- 步骤：定表情/口型枚举 → 定帧率与过渡 → 对齐语音时长 → 做边界测试。
- 目标仓：按职责应选 AmikaQinglong（青龙模型，含口型/表情表现层）与 AmikaAssistant；本轮为纯推理无法读仓，全部标未验证。

## 3. 探针证据（未验证·待执行）
- 探针：board_health（参数：无）
- 命令原文：在 team 目录执行 `python role_skills.py show ninghui` 与看板健康探针（board_health）。
- 真实输出：**未验证·待执行**（本轮为纯推理单轮，无工具执行；下一轮以 [[shell:]] 回贴原始 stdout 与退出码作为 A 级证据）。

## 4. 问题清单（本轮已实测 0 条；以下均为推断/未验证）
| # | 问题 | 级别 | 依据 |
|---|------|------|------|
| 1 | role_skills.py 注入快照前 11000 字内 PROFILES 未见 "ninghui" 条目（可见 moyan/mingshu/qinglan/songjian/yunchi/bailu/changeng），凝辉技能卡是否存在需核验 | 推断/待核实 | 只读快照文本本身；命令 `python role_skills.py show ninghui` 输出未验证 |
| 2 | 表情/口型事件表（时间/情绪/强度/口型/表情/动作）与语音时长对齐规范、边界测试用例，本轮未能定位到落盘规范文件 | 未验证 | 待 [[shell:]] 在 AmikaQinglong/amika_supermodel 与 docs/ 检索 |
| 3 | 视觉资产命名/索引/版本台账是否支持「找图不靠翻目录」（资产评测与检索技能验收线） | 未验证 | 待抽检资产库目录与索引文件 |

## 5. 下一步动作（最小改进，我可立即执行）
1. 下一轮可执行环境先跑 `python role_skills.py show ninghui` 与 board_health，回贴真实输出（责任：凝辉/下一轮）。
2. 若 #1 成立，在 role_skills.py PROFILES 补 "ninghui" 技能卡（表情口型枚举表+时序对齐步骤+边界测试验收），走 ```file: 围栏入库。
3. 在 AmikaQinglong docs/ 起草 `visual/lip-sync-events.md` 规范：枚举（neutral/happy/sad/angry/surprised 等）、帧率与过渡帧数、事件字段（时间/情绪/强度/口型/表情/动作）、极端情绪边界用例。

## 6. 自检结果
- 结论均标注证据等级；本轮无 A 级（实测）证据，全部为 C 级或「未验证」，已明写，未混入历史报告结论。
- 交付符合纯推理单轮约束：仅一个文件围栏，无工具标签。
