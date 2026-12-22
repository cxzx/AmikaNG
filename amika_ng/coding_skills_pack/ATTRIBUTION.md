# AmikaNG 随包技能库来源与许可（0.9.0）

本目录（`amika_ng/coding_skills_pack/`）随 AmikaNG 安装包分发，包含从以下上游项目收编的 Agent 技能文档与设计资产。
各上游许可全文见 `LICENSES/`。AmikaNG 仅做文档收编与原生 Python 模块适配，未修改上游许可声明。

## 1. Matt Pocock Skills（编程能力基础库）

- 上游项目：https://github.com/vinvcn/mattpocock-skills （mattpocock/skills 的中文社区镜像）
- 介绍页：https://opentoolteam.com/vinvcn/mattpocock-skills
- 上游作者：Matt Pocock（https://www.aihero.dev/）
- 同步提交：9f2e0bd0ea776eb6372eb81fa8a4a47814a8404a（2026-05-11）
- 许可：MIT（见 `LICENSES/` 与 `LICENSE`）
- 收编范围：engineering / productivity / misc / personal / in-progress 分类下的全部 SKILL.md 及其附带文档；deprecated 未收录。
- 模板：`templates/` 下为 setup-matt-pocock-skills 的项目脚手架模板。

## 2. VoiceStudio（语音工作室）

- 上游项目：https://github.com/debpalash/VoiceStudio （介绍页 https://opentoolteam.com/debpalash/VoiceStudio）
- 同步提交：9a4bdeb
- 许可：AGPL-3.0（见 `LICENSES/VoiceStudio-AGPL-3.0.txt`）
- 收编范围：`skills/voicestudio/SKILL.md`（分类 voice）。
- 原生适配：`amika_ng/voice_studio.py` —— 通过 OpenAI 兼容接口（/v1/audio/speech、/v1/audio/transcriptions、/v1/audio/voices、/health、/openapi.json、/mcp）对接本地 VoiceStudio，并在不可达时回退 AmikaNG 自研 TTS / whisper.cpp。

## 3. dsh-image-gen（图像生成）

- 上游项目：https://github.com/shanliuling/dsh-image-gen （介绍页 https://opentoolteam.com/shanliuling/dsh-image-gen）
- 同步提交：1386e95（npm `dsh-image-gen` 0.13.0）
- 许可：Apache-2.0（见 `LICENSES/dsh-image-gen-Apache-2.0.txt`）
- 收编范围：`skills/image/dsh-image-gen/SKILL.md`（frontmatter name 为 `install-dsh-image-gen`）。
- 原生适配：`amika_ng/image_gen.py` —— 原生实现 OpenAI 兼容、Gemini、ComfyUI、mock 多提供商文生图/批量/改图，无需 Node 与 DSH。

## 4. dsh-design-studio（设计工作台 / ui-design）

- 上游项目：https://github.com/OrderG-X/dsh-design-studio （介绍页 https://opentoolteam.com/OrderG-X/dsh-design-studio）
- 同步提交：9150cdf（v2.10.2）
- 许可：MIT（见 `LICENSES/dsh-design-studio-MIT.txt`）
- 收编范围：`skills/design/ui-design/`（SKILL.md、references/*.md、tokens.css、tokens-ha.css、diagram.css、frames/dsh/*）。
- 原生适配：`amika_ng/design_studio.py` —— 设计工程脚手架、按类型读取规范、HTML 静态检查，不依赖 DSH 工作台进程。

## 5. Narcooo/inkos（故事创作）

- 上游项目：https://github.com/Narcooo/inkos （介绍页 https://opentoolteam.com/Narcooo/inkos）
- 许可：AGPL-3.0（见 `LICENSES/inkos-AGPL-3.0.txt`）
- 收编范围：`skills/story/inkos/` 与 `skills/story/inkos-*/` 共 21 个 SKILL.md（故事创作、长篇/短篇/剧本/分镜/互动影游/世界/翻译/审稿/去AI味/封面等）。
- 原生适配：`amika_ng/inkos_story.py` —— 项目/大纲/逐章写作/审稿/改写/导出闭环，走 AmikaNG ProviderRouter。

## 6. vercel-labs/skills 的 find-skills（技能发现与安装）

- 上游项目：https://github.com/vercel-labs/skills （`skills/find-skills`）
- 许可：随上游仓库（`LICENSES/vercel-labs-skills.txt`）
- 收编范围：`skills/discovery/find-skills/SKILL.md`。
- 原生适配：`amika_ng/coding_skills.py` 的 `registry_search()`（skills.sh 公开搜索接口）与 `install_skill()`（从 GitHub 下载 SKILL.md 到自定义技能目录）。

## 7. NewbimAI/NewbimAI-CADViewer（CAD 图纸）

- 上游项目：https://github.com/NewbimAI/NewbimAI-CADViewer （介绍页 https://opentoolteam.com/NewbimAI/NewbimAI-CADViewer）
- 同步提交：c6ec882e8d342dc63d61a8f8948baf25c200e0c0（Copyright 2026 NewbimAI）
- 许可：AGPL-3.0-only（见 `LICENSES/NewbimAI-CADViewer-AGPL-3.0.txt`；第三方组件见 `LICENSES/NewbimAI-CADViewer-THIRD-PARTY.md`）
- 收编范围：`skills/cad/NewbimAI-CADViewer-Skill/`（SKILL.md、skill.json、references/*.md、scripts/cad.mjs）与 `skills/cad/README.md`。上游 `bin/cadcraft`（CAD 格式转换便携二进制）与 `bin/udo-cli` 未随包分发，DWG 需通过上游仓库 Node Skill 或本机 CADViewer 服务处理。
- 原生适配：`amika_ng/cad_viewer.py` —— 纯 Python ASCII DXF 解析（图层/图块/文字统计、测量、图纸对比、SVG/JSON/DXF 导出），并可委托本机 CADViewer 服务（默认 http://127.0.0.1:3717）或上游 Node Skill；CLI `amika_ng cad`、网关 `/v1/cad/*`、Agent `cad_*` 工具。

AmikaNG 通过 `amika_ng/coding_skills.py` 读取本目录：解析 SKILL.md 的 YAML frontmatter，
在设置中心 / 工具 Agent / HTTP 网关 / 命令行（`amika_ng skills`）中按任务自动匹配并注入技能流程。