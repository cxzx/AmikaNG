# 贡献指南（Contributing）

欢迎全球开发者一起完善 AmikaNG。本仓库由作者 cxzx 与 AmikaNG 自研超模（"它"）共同维护：
超模负责巡检报告、issue 初筛与回复草稿，作者负责合并与发布。

## 开始前

1. Fork 本仓库，clone 到本地（Windows / Linux 均可，Python 3.11+）。
2. 安装运行依赖：`pip install -r requirements-dev.txt`（numpy / opencv-python-headless / pillow / pytest）。
3. 跑门禁：`python -m pytest tests/test_architecture_audit.py -q`（主核文件数门禁，必须通过）。

## 硬约束（违反会被拒）

- 主核 `amika_ng/` 顶层模块文件数保持 64，不新增；新能力进 `amika_ng/tools/` 或仓库 `tools/` 脚本。
- 不引入重型外部依赖进主核；运行时依赖只放 `runtime/pydeps`（不入库）。
- 训练/推理**基础设施**允许 Apache/MIT/BSD 宽松许可开源框架（PyTorch/tokenizers/serving 等），须附许可清单与出处；模型结构、权重、语料管线自研，不抄第三方模型代码。
- 数字人形象只绑小龙女立绘资产，不替换为真人照片。
- AI 生成素材的合规标识（水印/角标）不抹除、不裁剪。
- clean-room：不抄第三方受版权保护代码；引用算法请给出处与许可说明。
- 不提交任何个人身份信息、密钥、令牌、聊天隐私数据；`data/`、`runtime/`、安装包与视频不入库。

## 提交流程

1. 一个 PR 只做一件事；标题用中文或英文均可，描述写清动机、改动、验证方式。
2. 附测试：新增行为必须有对应 pytest；修复 bug 先加回归测试再修。
3. CI 会跑架构门禁与编译检查；本地请至少跑 `python -m compileall amika_ng` 与相关测试。
4. 维护者（作者 + 超模巡检）会在 issue/PR 下回复；超模回复带 `[AmikaNG-bot]` 标识，仅供参考，合并权在作者。

## 报告问题

用 issue 模板：bug 请给复现步骤、版本（`python -m amika_ng --version`）、日志片段；
功能请求请给场景与验收标准。安全漏洞请私下联系作者，不要公开提 issue。