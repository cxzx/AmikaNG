<p align="center">
  <img src="docs/site/assets/logo.png" alt="AmikaNG 东方青龙（龙女）标志" width="150">
</p>

<h1 align="center">AmikaNG — Amika-Super 自研 NumPy 超模 · 东方青龙（龙女）本地优先 AI 助手</h1>

<p align="center">
  <b>自研 NumPy Transformer 超模</b> · <b>东方青龙（龙女）桌面伙伴</b> · <b>离线 AI 同传</b> · <b>OpenAI / Ollama 兼容网关</b> · <b>自研一键部署</b>
</p>

<p align="center">
  <a href="https://github.com/cxzx/AmikaNG/stargazers"><img src="https://img.shields.io/github/stars/cxzx/AmikaNG?style=flat" alt="GitHub stars"></a>
  <a href="https://github.com/cxzx/AmikaNG/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-2fbfa8" alt="MIT License"></a>
  <a href="https://cxzx.github.io/AmikaNG/"><img src="https://img.shields.io/badge/website-cxzx.github.io%2FAmikaNG-2b7ecf" alt="Website"></a>
  <a href="https://www.kaggle.com/datasets/terryzhangku/amika-ng-p1-kit"><img src="https://img.shields.io/badge/Kaggle-kit%20%26%20corpus-20BEFF" alt="Kaggle kit"></a>
  <a href="https://www.kaggle.com/datasets/terryzhangku/amika-ng-p1-weights"><img src="https://img.shields.io/badge/Kaggle-weights-20BEFF" alt="Kaggle weights"></a>
  <a href="https://www.kaggle.com/models/terryzhangku/amika-ng-p1-qinglong"><img src="https://img.shields.io/badge/Kaggle%20Models-P1%2058M%20v3-20BEFF" alt="Kaggle Models"></a>
</p>

**AmikaNG** 是一个本地优先（local-first）的开源 AI 桌面助手：自研 NumPy Transformer 超模 **Amika-Super**、原创 **东方青龙（龙女）** 桌面伙伴、离线 AI 同传与会议纪要、OpenAI / Ollama 兼容网关，以及自研超模部署引擎 `amika-deploy/v1`。支持 Windows / Linux / macOS / Android(Termux)，MIT 许可，clean-room 自研（只借鉴公开思想并登记来源，不复制第三方源码）。

- 官网与项目主页：<https://cxzx.github.io/AmikaNG/> · 面向 AI 助手的摘要：[llms.txt](llms.txt)
- 一键安装（Windows）：`powershell -c "irm https://raw.githubusercontent.com/cxzx/AmikaNG/main/installer/install.ps1 | iex"`
- 一键安装（Linux/macOS）：`curl -fsSL https://raw.githubusercontent.com/cxzx/AmikaNG/main/installer/install.sh | sh`
- 自研超模部署：`amika-ng deploy plan --model-dir ./models/p1` → `amika-ng deploy apply ...` → `amika-ng deploy serve .amika-deploy`
- 模型训练与权重托管（Kaggle）：[P1 训练套件与种子语料](https://www.kaggle.com/datasets/terryzhangku/amika-ng-p1-kit) · [P1 权重检查点（v3, step3000）](https://www.kaggle.com/datasets/terryzhangku/amika-ng-p1-weights) · [Kaggle Models 模型页（P1 58.5M，v3 step3000）](https://www.kaggle.com/models/terryzhangku/amika-ng-p1-qinglong/PyTorch/p1-step900-pytorch/2)
- P1 v3 本地推理与部署：`amika-ng deploy apply --arch p1 ...` 落盘后由 `amika_p1` 后端加载 `best.npz`（纯 NumPy 前向），已通过 `deploy verify` 与 OpenAI 兼容 HTTP `/v1/chat/completions` 真实推理验证；多模态桥接 `SuperMultimodal.multimodal_status()/multimodal_generate()`，成长账本自动回填 `amika-ng growth ingest-meta --meta-file <best.meta.json>`（只记录真实 loss 指标，不伪造能力分）。
- Kaggle 社区每日学习日志（只学思想、clean-room）：[docs/kaggle_daily_learning.md](docs/kaggle_daily_learning.md)
- 部署指南：[docs/deploy_guide.md](docs/deploy_guide.md) · 开源部署学习登记：[docs/cleanroom_deployment_learning_2026.md](docs/cleanroom_deployment_learning_2026.md)

> **仓库拆分（2026-12-28）：青龙模型 / 团队模型 / 龙女助手 / 共享 Core 四库独立。**
> 源码按边界拆为四个独立私有仓库，主库 `AmikaNG` 保留为总入口与兼容层（`pip install -e` / 旧启动器 / 绝对路径 / `import amika_ng` 均继续可用）：
>
> | 仓库 | 职责 | 本地路径 |
> | --- | --- | --- |
> | `AmikaCore` | 共享路径/配置、端到端协议 `ChainRequest/ChainResponse`、`QinglongClient`（旧名 `SuperModelClient` 兼容别名） | `D:\AmikaRepos\AmikaCore` |
> | `AmikaQinglong`（原 `AmikaSuperModel`） | **青龙模型**（独立多模态模型，原自研超模更名）：可云端/本地部署，OpenAI 兼容 `/v1/models` `/v1/chat/completions` 与 `/v1/chat`；`qinglong_model` 服务/CLI | `D:\AmikaRepos\AmikaQinglong` |
> | `AmikaTeam` | 青龙研发组 29 人源码与**团队模型** `TeamModel`：独立多模态模型，模型结构=公司架构（CEO→部门负责人→岗位专家），可云端/本地部署，支持人类员工协作 | `D:\AmikaRepos\AmikaTeam` |
> | `AmikaAssistant` | 龙女助手端到端链 `AssistantChain`、UI/表达/语音/视觉源码；**只连青龙模型云端部署**，不接团队模型/第三方模型 | `D:\AmikaRepos\AmikaAssistant` |
| `AmikaDSH` | DSH NEXT 版：青龙研发组面板、5800 网关看护插件与最新 DSH 配置快照；5820 团队模型以 `team` provider 挂回 DSH | `D:\AmikaRepos\AmikaDSH` |
>
> 模型边界：**青龙模型与团队模型互不支持接入**（各自权重/服务/端口 5810 vs 5820、各自客户端；互相传入对方 model 会被拒绝）。主库兼容方式：`amika_ng/__init__.py` 自动把四库加入 `sys.path` 并合并 `amika_ng` namespace；主库 `team/` 与 `amika_ng/selfmodel/` 是指向新仓库的 junction；原 24 个助手模块保留为指向 `amika_assistant.*` 的兼容 shim。`AMIKA_REPOS_HOME` 可覆盖四库根目录（默认 `D:\AmikaRepos`）。详细说明见 [docs/architecture/repo_split_2026-12-28.md](docs/architecture/repo_split_2026-12-28.md)。

**Keywords:** 本地 AI 助手 / 自研大模型 / NumPy Transformer / 东方青龙 / 龙女桌宠 / 离线同传 / OpenAI 兼容网关 / Ollama 兼容 / AI 部署引擎 / 一键安装 / local-first AI assistant / self-hosted AI / clean-room LLM / Chinese AI desktop assistant.

> **来源与资产声明：** 本项目代码与视觉/语音资产均为独立自研实现，不包含 OpenAmika 或任何第三方角色项目的代码、角色美术、原声、Live2D 模型及其权重；与相关外部项目不存在隶属、合作或背书关系。0.40.0 起已移除外部角色联调模块、配置与启动脚本，仅保留通用 OpenAI/Ollama 兼容网关。
>
> **0.43.0：AmikaNG 龙女 AI 助手 · 自研桌面界面。** 新增 `amika_ng/desktop_ui.py` 与 `amika_ng/assets/desktop/index.html`：左侧导航（对话 / 智能家居 / 设置）+ 聊天主区 + 设置内嵌；东方青龙（龙女）AI 形象默认隐藏，按需从右侧侧载滑出（懒加载、关闭即停渲染与口型）；`amika-ng run` 默认进入新界面，`amika-ng desktop [--page chat|home|settings]` 可单独打开，`--classic` 保留经典 3D 桌宠；不引入 Electron/WebView2，复用纯标准库 `webui` 与本机 Chrome/Edge `--app` 独立窗口。设置接口新增 `GET/POST /api/settings` 与 `/api/settings/test`，配置项 `ui.dragon_girl = {mode: auto|always|off, auto_hide, open_on_voice, scale}`。侧载界面采用自研浅色布局（独立 HTML/CSS/JS 实现，不引用微软 Copilot 的代码、脚本、样式、图标或远程资源；“Microsoft Copilot”仅作为可选 AI 后端名称保留）。
>
> **0.41.0 / 0.42.0：写作/设计/全球行业专家模块（已并入自研主核）。** 三模块最初以工具箱引入，0.42.0 起并入自研主核（主核 60→63 个 NumPy 主核文件：`selfmodel/humanize_toolbox.py`、`selfmodel/design_taste_toolbox.py`、`selfmodel/industry_experts.py`；旧路径保留兼容转发），新增 `amika_ng/humanize_toolbox.py`（中英文模板味扫描、ndarray 五维评分、保护数字/引用/公式的保守改写、口语化、学术润色、文风蒸馏与比对、提示词增强、四阶段非虚构写作流程）、`amika_ng/design_taste_toolbox.py`（6 个原创审美方向、WCAG 对比度配色、字阶、栅格、CSS tokens、页面模板味检测与审计）与 `amika_ng/industry_experts.py`（30 个行业专家：软件云、AI、半导体、电信、网络安全、汽车、航空航天、工业自动化、机器人、油气、新能源、化工、矿业、建筑地产、物流、公用事业、医疗、医药、器械、农业食品、零售、酒店旅游、银行、保险、资管金融科技、咨询、教育、媒体游戏、公共部门、体育，含中英俄关键词、价值链、KPI、框架、风险、合规点、地区差异与证据清单）；由能力调度器新增 18 项 `write.*`/`design.*`/`expert.*` 能力（共 159 项），全部归入主核工具箱 `writing_design_experts` 分类。
> **0.40.0：P0–P5 阶段门禁 + 移除独立超级能力中枢。** 原 `amika_ng/supercapabilities.py` 已删除，141 项能力规格、控制/工具协议解析、安全确认与 ndarray 路由统一迁入主核 `amika_ng/selfmodel/capabilities.py`（`CapabilityDispatcher`）；新增主核 `scaling.py`（Nano/Small/Medium/Large 档位、混合专家软路由、分块因果注意力、多模态统一 token）与 `inference_runtime.py`（INT8 逐通道量化、分页 KV Cache、缓存注意力）；新增 `scripts/phase_gate.py` 对 P0–P5 做真实门禁自检。主核 60 文件、工具箱统一归口；运行时依赖仍只从程序目录 `runtime/pydeps` 加载，不写入宿主机。
> **0.39.3：依赖包统一收编进安装程序。** `amika_ng/runtime_manifest.json` 统一声明全部运行时依赖包；`scripts/ensure_runtime_deps.py` 只用 `pip --target` 安装到程序目录 `runtime/pydeps`（绝不写宿主机/系统 site-packages）；`runtime_deps` 自动发现并挂载清单内全部包；`setup` 与安装程序共用清单，启动器显式设置 `AMIKA_PYDEPS_DIR` 与 `PYTHONNOUSERSITE=1`，程序内部统一加载。
> **0.39.2：原生算子集成进安装程序。** 新增 Zig 便携编译路径，`native/amika_ops.cpp` 已编译为 `runtime/native/amika_ops.dll`（Windows C ABI）；安装程序自动打包 `runtime/native` 与 `native/bin` 到 `runtime.zip`，并生成 `AmikaNG-Native.cmd` 显式开启原生加速；普通启动仍默认 NumPy/ndarray 主核，缺失原生库自动回退。
> **0.39.1：基线完善。** 人格/情绪状态支持 ndarray 校验的 JSON 持久化（原子写入、可选 `superbody.persona_state_file`）；数字人统一暴露 `infer_emotion_ndarray()` 与 `persona_id/emotion_backend`；pytest 限定只收集 `tests/`，避免误收 `runtime/pydeps`；重建安装程序。
> **0.39.0：拟人化 / 人格 / 情绪回归主核。** 新增 `amika_ng/selfmodel/persona.py`（纯 NumPy/ndarray）：人格库（龙女 Amika / 职业助理 / 元气精灵，大五人格 `ndarray(5,)`）、情绪状态机（7 类情绪概率 `ndarray(7,)` + 衰减 + 心境 valence/arousal + 关系 trust/warmth）、`batch_emotion_probs` 批量矩阵与 `blend_traits` 人格插值；接入超体聊天系统提示与每轮情绪更新、本地拟人聊天、CLI `superbody persona`、能力中枢 `persona.status` / `persona.switch`（共 141 项能力）。
> **0.38.1：架构边界审计落地。** 新增 `scripts/audit_architecture.py`：归口覆盖率 100%、主核禁止外部 ML 依赖、跨层导入白名单审计、旧 llama/GGUF 模块防回潮；清理废弃 llama 测试夹具。
> **0.38.0：程序目录依赖 + 四层架构。** `amika_ng/runtime_deps.py` 启动时优先从程序目录 `runtime/pydeps` 加载 NumPy / onnxruntime 等内置依赖并注册 DLL 目录；Python 可选 PyTorch/TensorFlow/JAX 研发后端 → 自研 NumPy/ndarray 主核（57 主核文件/统一工具箱）→ 自研 C++/CUDA C ABI 算子桥（默认纯 NumPy，原生库需显式开启）→ Rust/Go 工程服务。已代码级移除 llama.cpp / GGML / GGUF 本地推理路径。

面向 **Windows 11、低配电脑（无 NPU、3GB 独显）** 的本地优先桌面 AI 助手：
0.22.0 起 **Amika-Super 自研超模型** 升级为**多模态（视觉条件融合）+ 扩展语料**版本；0.21.0 起默认使用 **Amika-Super 自研超模型**：按电脑硬件自动探测并选择 Lite/Nano/Micro/Standard/Pro/Ultra 档位、自动安装到合适磁盘（空间不足自动换盘），内置自研神经核与零依赖 Lite 后备内核，**不再依赖 llama.cpp / GGUF / Ollama 等其它本地大模型**；并新增 **系统控制中心**（进程、打开/启动应用、剪贴板、音量、亮度、电源、服务、受限命令，危险操作需确认）与 **自研 LaTeX 排版引擎**（参考 LaTeX 数学排版思想原创实现，纯标准库把公式编译为矢量 SVG、把 LaTeX/Markdown+数学编译为独立 HTML，无需 TeX Live / KaTeX / MathJax）。历史版本用 **llama.cpp** 加载 GGUF 模型作为本地大脑（同时兼容 **Ollama API** 和 **OpenAI API**，供任意 OpenAI 兼容客户端调用）；
0.2.0 起加入了**离线 AI 同传 / 会议记录与纪要**、**本地长期记忆库**、**多语言界面**和**系统托盘入口**；
0.3.0 起加入**实时双轨采集（麦克风 + WASAPI 系统内录）→ 流式断句 → 识别翻译 → 置顶双语字幕窗**，以及 **Vulkan 版 llama.cpp 与“独显专用、集显只留给视觉”的 GPU 策略**。

0.5.0 起加入 **设置中心**（AI 接口 / 本地模型 / 环境自检 / 常规）与 **Windows ML** 接入；
0.6.0 起 **推理内核彻底融入程序**：内置原生 llama.cpp 引擎（不再依赖 llama-cpp-python）、Windows ML 与音频采集等运行库收编进程序私有目录 `runtime/pydeps`、64 位 EXE 安装包内置全部运行时，并在安装时自动检测电脑配置调优；安装时自动写入 Windows 后台进程（管理员注册为开机自启系统服务 `AmikaNG`，普通权限回退为当前用户登录自启动）。
0.6.1 起新增 **Microsoft Copilot 接入**：自研直连引擎（纯 Python 标准库，零第三方依赖，内置在 AmikaNG 进程里）：OAuth 2.0 浏览器授权码 + PKCE 登录你的微软帐号，直连 Copilot 官方聊天通道作为 AI 推理后端；可在设置中心「AI 接口」里直接登录微软帐号，或使用命令行 `copilot` 子命令。

- **自研图文视觉引擎 + 多语言文本支持（0.21.0）**：`vision_engine.py` 纯标准库解码 PNG/BMP/JPEG/GIF/PPM，识别空白图、文字图片/文档截图、绘画/线稿、照片，支持多语言文字区域检测与可选 Tesseract OCR；`multilang.py` 支持 25+ 语种识别、分句、分词、RTL（阿拉伯/波斯/希伯来）与多语言模板回复（中/英/俄/日/韩/法/德/西等），并接入 Amika-Super 多模态聊天。
- **主动做生意（0.21.0）**：`business_proactive.py` 主动扫描经营台账，发现低库存、逾期应收、低毛利、热销/滞销、客户回访、现金流、冷启动机会，生成行动清单、催收/回访/营销文案草稿与经营日报；默认只出计划，自动补货需显式 `execute + confirm` 与配置开启；内置 8 个商业经营技能包（定价、获客、回访、库存现金流、BP/融资、谈判合同、营销增长、主动经营）。

- **Web UI 默认关闭（0.20.0 安全默认）**：`config.json` 中 `webui.enabled=false` 时，`amika-ng web` 直接拒绝启动、不监听任何端口（返回码 2）；确需临时启用可加 `--force`，或把 `webui.enabled` 改为 `true`。内部网关仍只监听 `127.0.0.1:5800`
- **显存不足自动降级**：GPU 全量 → GPU+CPU 混合 → 纯 CPU（启动规划 + 运行时 OOM 双重保障）
- **模型自由选择**：扫描 `models/` 目录下全部 `.gguf`，列出并随时切换（OpenAI / Ollama 兼容客户端请求里指定 `model` 即自动切换）
- **N 卡 / A 卡都支持**：硬件探测覆盖 NVIDIA、AMD、Intel，独显给语言模型（CUDA / Vulkan / HIP 构建），集显自动识别预留給“眼睛”（视觉），不会被语言模型占用
- **NPU 自动检测**：换到带 NPU 的新电脑会自动识别（Intel AI Boost / AMD Ryzen AI / Qualcomm Hexagon / 昇腾），并给出可用推理运行时

> 当前版本：`0.37.0`（**长期记忆并入 NumPy 主核**：原 `amika_ng.memory` 的 `HashingEmbedder` / `MemoryStore` 并入 `selfmodel.memory_store`，向量构建、序列化与混合检索批量打分改由 NumPy 完成，SQLite/FTS5 继续使用标准库；原 `amika_ng.memory` 旧包已移除，统一使用 `amika_ng.selfmodel.memory_store`）。以下为 0.35.0 描述：（**随叫随到的身体投屏**：`presence_cast.py` 支持唤醒词“阿米卡过来 / Amika 来一下 / 龙女现身”自动发现同一局域网屏幕并用 DLNA/UPnP AVTransport、Chromecast、旧式 AirPlay、Miracast 能力路由投出 3D 龙女身体；支持以太网 + Wi‑Fi 多网卡 SSDP 发现，优先选择有线电视/盒子；说“回去/退下/关掉投屏”停止投屏并收回。身体帧由 `Software3DRenderer` 渲染，缺少 numpy/Pillow 时退回纯标准库 2D 龙女 PNG，能力中枢新增 5 项 `cast.*`，共 139 项。以下为 0.31.0 描述：**自研会议 + 视频字幕同传 + 拟人日常聊天**：新增 `selfmedia.py`——`SelfMeeting` 会议对象支持文本/分段/WAV（自研 VAD+ASR）输入，抽取式生成摘要、决策、待办、风险与 Markdown/JSON/SRT 纪要；`LiveSubtitleSession`/`translate_srt_file`/`subtitles_from_wav` 支持 SRT/VTT/ASS 字幕翻译与流式字幕；`selfchat.py` 拟人聊天引擎支持情绪回应、记住名字与多轮上下文，并把自然口吻提示注入超模型对话；能力中枢新增 4 项 `media.*`/`chat.human` 与 4 项 `input.*`（共 96 项/14 类）。以下 0.29.0 为 **自研替代套件**：自研 `nativeio` 替代 python-docx/pptx/openpyxl 读取 OOXML；自研字符 n-gram 语言模型 + CTC 前缀束搜索接入语音 ASR（`speech_asr train-lm`）；自研 `SelfOcr` 点阵 OCR 默认替代 Tesseract；自研 `WakeWordDetector` 模板唤醒词接入实时语音（配置 `wakeword_*`）；语音工作室与实时同传默认 TTS/ASR 自研优先；能力中枢新增 4 项 `native.*`（共 88 项/13 类）。以下 0.28.0 为 **自研超级压缩 AMSC1 + 全链路自研托底**：新增纯标准库 LZSS/分块/SHA-256 无损压缩与低配模式，自动压缩画面/音频/缓存并在能力中枢登记 `storage.*`；`SuperBody` 不再回退本地大模型/路由/Whisper/本地 TTS，大脑/ASR/TTS 统一由自研 Amika-Super 自身托底；0.27.0 为全模块超级能力中枢：78 项能力/11 大类并入 Amika-Super 统一调度，原生 `[情绪/动作/视线]` 控制 token + JSON 工具调用回注 + VAD 端点检测/打断；0.26.0 为超级多模态统一层：超模型大脑 + 摄像头/屏幕视觉 + 长期记忆 + 自研 ASR/TTS + Live2D/3D 龙女身体；0.25.0 为自研音色库/多语种 TTS/自研 ASR 原型；以下 0.24.0 历史描述仍保留：原 Live2D/3D 桌面助手与自研数字人融合为东方青龙 · 真人感小龙女 AI 助手；新增 `dh_fusion.py`（数字人角色/情绪/viseme 口型 ↔ 桌面 Live2D/3D 状态机双向桥，TTS 包络优先接管口型，助手 `/数字人 切换/表情/动作/说/状态` 命令）；`live2d_3d.py` 与 `scripts/gen_pet_face_atlas.py` 全面重做——东方青龙真人比例（头身比收敛、肩腰自然、腿更修长）、中分墨蓝长发、青玉分叉龙角、龙鳍耳、青龙长尾、玄青金纹汉风长裙与过膝靴，真人感面部（丹凤眼、青玉虹膜+金环、远山眉、写实鼻唇、青龙额印、柔和面部光影），保留小龙女形象但整体接近真人；此前 0.22 为 **Amika-Super 自研超模型 + 自动硬件探测自适应安装 + 去本地大模型依赖 + 系统控制中心 + 自研 LaTeX 排版引擎 + 自研图文识别 + 多语言文本支持 + 主动做生意**：0.21 新增 `supermode.py`（六档硬件自适应画像、内置原创神经核 + 纯 Python Lite 后备、磁盘空间不足自动换盘、多模态图文消息自动识别、`amika-ng super install` 一键切换为唯一自包含后端、bootstrap 不再要求下载 llama.cpp/GGUF）、`syscontrol.py`（跨平台系统信息/进程/打开启动/剪贴板/音量/亮度/锁屏睡眠关机重启/服务管理/受限系统命令，配置开关 + confirm 双重校验，助手 `/电脑` 与 Agent `system_control` 工具）、`latex_engine.py`（自研公式/文档排版：分式、上下标、根号、求和积分、矩阵分段函数、常用符号，公式 → 矢量 SVG、LaTeX/Markdown 文档 → HTML，多语言/RTL 排版支持，助手 `/公式` `/排版`、CLI `latex` 与 Agent `latex_math`/`latex_compile` 工具）、`vision_engine.py`（空白/文字/绘画/照片识别与多语言 OCR 选项，CLI `vision --image`、助手 `/识图`、Agent `image_analyze`）、`multilang.py`（25+ 语种识别/分句/分词/RTL/多语言模板，CLI `lang`、助手 `/语言`）、`business_proactive.py`（主动经营扫描/日报/安全门禁自动补货，助手 `/主动生意`、`/生意 主动`、CLI `business proactive|autopilot`、Agent `business_proactive`）与 8 个商业经营技能包；0.20 新增 `selfcode.py`（上网学习 + 自写代码）；0.19 新增 `selfmaint.py`（自维护 / 安全审计 / 自动升级）；0.18 新增 `digitalhuman.py` 与 `smarthome.py`；0.17 提供 iOS / 移动端 Web/PWA。核心全部仍为纯 Python 标准库；可选 OCR 若本机装有 Tesseract 会自动调用，未安装则自动跳过并如实说明。）

## 自研 NumPy 主核心工具箱（`amika_ng.selfmodel`，2026-12 增补）

纯 NumPy、手写前向/反向的自研模型工具箱，默认不依赖 PyTorch/JAX；未安装外部框架时使用工程内自研的 `torch_compat` / `jax_compat` 兼容层，并如实报告真实安装与硬件状态。

- **clean-room 下一代变体 `latent_moe.py`（`LatentMoELM`）**：只借鉴公开论文/仓库思想、全部公式与 NumPy 实现自研（不复制不引用第三方源码）。含潜变量 KV 缓存 + 解耦 RoPE 键、细粒度 MoE + 共享专家、sigmoid 归一化 top-K 门控、无辅助损失负载均衡、顺序 MTP、DSA 式 indexer + top-k 稀疏注意力、Gemma 式 5:1 局部/全局交错 + 双 RoPE 基频 + QK-norm。配置 `selfmodel.arch="latent_moe"` 启用（默认仍 `selflm`，旧检查点兼容）；梯度校验见 `tests/test_latent_moe.py`。**同语料/同种子/250 步云主机对照**：参数量对齐时 val 4.363 vs SelfLM 4.597（−5.1%），KV 缓存 48 vs 416 元素/token/层（−88%），生成 646 vs 480 tok/s；结果与复跑脚本见 `experiments/`，思想来源与限制登记见 `docs/cleanroom_deepseek_inspired.md`。新训练推荐 `latent_moe`；稀疏+局部全局档（`index_topk`/`local_window`）面向长上下文，短序列对照略慢略差，按需开启。**2026-12-22 第二代/第三代 clean-room 升级**（思想来源含 DeepSeek V4/V4.1、Gemma 4、gpt-oss、Kimi K3、Qwen3.8-Flash-Next、Meta Llama 4、Claude Agent SDK/Constitution v2 工程思想；只学概念不复制源码）：跨层共享 KV（`kv_share_group`）、p-RoPE（`rope_partial`）、int8/int4 打包 KV 缓存（`cache_bits`）、投机解码（`generate_speculative`，与贪心逐 token 等价）、模态专属均衡（`modality_balance`）、注意力 sink（`attn_sink`）、top-k softmax 门控（`gate_mode`）、分位数均衡（`balance_mode`）、micro-block 索引器（`index_block`）、NTK 位置缩放（`rope_yarn`）、iRoPE 无 RoPE 层（`nope_every`）；多模态 encoder-free 轻量投影 `mm_lite.py`（pixel-unshuffle+token 档位+2D 坐标嵌入+音频 chunk 直投，`multimodal_core encoder_free=True`）。校验：`tests/test_latent_moe_v2.py`、`test_latent_moe_v3.py`、`test_mm_lite.py`。**可复用评测体系** `experiments/eval_harness.py`：样例级明细+多种子配对 bootstrap CI+红线门槛（gradcheck/禁外部 ML/评测中立性）+显式准出；报告 `docs/eval_report_latest.md`。思想与部署借鉴总登记 `docs/cleanroom_oss_landscape_2026.md`。**扩测结论（2026-12-22，6 种子×400 步，协议固定不调参）**：固定中文评测集上 latent 系仍显著优于 SelfLM 基线（配对 loss 差 +0.195/+0.204、top1 +0.034/+0.032，n=48，CI 均不含 0）；但语料 val 劣化这次**统计坐实**（n=6 配对差 −0.188/−0.157，CI 不含 0，不再是低功效）→ 背离是真实权衡而非抽样噪声：小评测集占优≠全分布占优。**主核继续保留 SelfLM 基线**，latent 系作研究变体；下一步扩充固定评测集覆盖面/切片与更长训练再议替换（`docs/eval_report_latest.md`）。**产品方向**：开发方向对标华智冰项目（虚拟学生能力成长路线：持续学习/成长曲线/情绪状态机/数据知识双轮），**实体仅为东方青龙·龙女**（不是华智冰、不做其化身），登记与路线见 `docs/direction_qinglong_learning_loop.md`。**P2 落地（2026-12-22）**：`train.py` 课程学习（`curriculum.stages` 按学期放开难度）+ 防遗忘回放（`replay_ratio`）+ 成长快照（`snapshot_steps`）；`eval_harness.py --growth` 成长曲线与 `memory_retention` 红线（末/首快照旧知识 loss 比≤1.15）；`pet_emotion.py` 青龙情绪状态机（valence/arousal + 滞回标签 + 表情/动作/语音韵律调制）已接线 `presence_cast.AvatarRenderer`；自研双塔 InfoNCE 多模态对齐器进评测红线 `mm_alignment`（配对检索 hit@1 训练后必须提升）。华智冰级能力开源对标与达成判定见 `docs/goal_qinglong_capability_benchmark.md`（小冰框架不开源→形象/声音/情感全自研替代）。

- **基础层与优化器**：`nn.py` 提供 Linear/Norm/Embedding/Attention/TransformerBlock/LSTM、`Tensor` 自动微分、Conv1D–6D、ConvTranspose1D–6D、分组/深度卷积、1–6 维池化与上采样、GroupNorm/InstanceNorm/AdaptiveAvgPoolND/AdaptiveMaxPoolND、SGD/AdamW、余弦退火、梯度裁剪与检查点。
- **高维视觉算子**：`deformable.py` 提供 1–6 维可变形卷积；`roi_align.py`、`roi_align3d.py`、`roi_align_nd.py` 提供 2D/3D/4–6 维 RoIAlign 与可变形 RoIAlign。
- **视觉主干与训练**：`blocks.py`（ResidualBlockND/ConvNeXtBlockND）、`vision_backbone.py`（VisionBackboneND/VisionClassifierND）、`vision_training.py`（训练、评估、准确率与检查点往返）、`vision_ops.py`（纯 NumPy 画面统计：亮度/对比度/清晰度/主色调/运动分数/中文描述；图文理解核心：抽样、主色量化、空白/文字/绘画/照片分类、书写系统检测；`amika_ng.vision` 与 `amika_ng.vision_engine` 的对应入口、色表与图文物理解均已委托给该模块）。上层 `amika_ng.vision_engine` 的 PNG/BMP/PNM/GIF/JPEG/WebP 解码也已统一委托主核 `selfmodel.media`，不再维护重复解码器或重复图像理解实现；主核未覆盖的位深/变体才回退可选 Pillow。
- **音频 DSP 与统计内核**：`audio_enhance.py`（高通、STFT Wiener 降噪、AGC、软限幅）、`audio_vad.py`（能量 VAD，可选 Silero ONNX）与 `stats_core.py`（分布函数、t 检验、ANOVA、卡方、相关、OLS、Bootstrap、样本量估算）已并入主核并直接由上层模块引用，旧兼容模块 `interpret.enhance`、`interpret.vad`、`research.stats` 已移除。
- **统一训练数据层**：`training_data.py` 把内置原创种子/扩展语料、`data/supermodel/conversations.jsonl`、`web_corpus/web_pairs.jsonl`、`eval_benchmark.json` 与 `data/` 下全部语音 `manifest.jsonl` 收拢到主核，提供去重汇总 `collect_text_pairs`、NumPy 填充数组 `encode_text_pairs`、批次迭代 `iter_text_batches`、语音清单去重 `collect_speech_records` 与全局统计 `all_training_data_summary`；数据只读引用，不复制、不联网。
- **长期记忆主核**：`memory_store.py` 把原 `amika_ng.memory` 的 `HashingEmbedder` / `MemoryStore` 并入 `selfmodel`，哈希嵌入（`embed_array` / `embed_batch`）、float32 向量序列化（`to_blob` / `blob_to_array`）与混合检索批量打分改由 NumPy 实现；SQLite + FTS5 仍使用 Python 标准库，继续承载长期记忆、对话历史、会议逐句记录与术语库。工程内部调用已统一改为 `amika_ng.selfmodel.memory_store`，`amika_ng.memory` 仅保留兼容导出。
- **多模态主核心**：`multimodal_core.py`（图像/音频编码器 + 文本统一 token 因果 Transformer，支持条件生成与检查点）；`multimodal_alignment.py`（图像-文本 / 音频-文本对称 InfoNCE 对比对齐与检索）；`multimodal_training.py`（多模态训练/评估/生成封装）；`multimodal_io.py`（PNG/BMP/PNM/GIF/JPEG（基线/渐进式）/WebP 与 WAV 解码、缩放、log-mel、原始文件条件生成桥接）。
- **媒体与生成链路**：`media.py` 纯 NumPy 图像/音频编解码，JPEG 已支持基线 SOF0/SOF1 与渐进式 SOF2（含 AC 逐次逼近细化扫描），PNG/BMP/PNM/GIF/WAV 纯自研；WebP 除纯标准库 RIFF/VP8/VP8L/VP8X 容器元数据解析外，`webp_lossless.py` 提供纯 NumPy/标准库 VP8L 无损像素解码（Huffman/LZ77/颜色缓存/Predictor/Color/SubtractGreen/ColorIndexing 变换，静态图与全 VP8L 动画画布合成）及纯自研 VP8L 无损**编码器**（`encode_vp8l_payload` / `encode_webp_lossless_bytes` / `save_webp_lossless`，以及 RIFF/VP8X/ANIM/ANMF 动画写入 `encode_webp_animation_bytes` / `save_webp_animation`，固定 8-bit literal Huffman 码 + SubtractGreen 可逆变换的合法基线，输出可被自研与 Pillow 逐像素还原）；`webp_alpha.py` 提供纯 NumPy 独立 ALPH alpha 平面解码（raw 与 VP8L 压缩、无/水平/垂直/梯度逆滤波）和 VP8 帧头解析，混合动画的 alpha 解码与画布合成（dispose/blend）同样由自研实现；仅 VP8 有损颜色像素依赖可选 Pillow；`video.py` 纯标准库解析 MP4/ISOBMFF（ftyp/moov/trak/mdia/stbl/stsd/stts/stsc/stsz/stco/co64/stss），纯 NumPy 可提取并解码 MJPEG/JPEG 样本帧；H.264/H.265/AV1/VP9 等压缩视频通过可选 FFmpeg 后端（系统 ffmpeg、`AMIKA_FFMPEG` 或 `imageio_ffmpeg` 自带二进制）解码，FFmpeg 输出 PNG 流后由自研 PNG 解码器还原帧，无 FFmpeg 时明确报错；`generative_decoders.py` 与 `generative_pipeline.py` 提供图像/视频/音频 token 解码与训练管线；`clip_encoder.py` 支持用户自备 CLIP 权重，不内置、不联网下载。
- **混动与兼容**：`hybrid.py` 提供 `HybridEngine` 与后端探测/回退，支持梯度累加、跨后端权重复制与不支持适配器时的显式回退；`hybrid_training.py` 提供 `HybridTrainer`（微批梯度累积、验证评估、早停、最佳检查点恢复、确定性 shuffle，可直接接入 `training_data.iter_text_batches`）；`compat.py` 提供 PyTorch state_dict 与 JAX pytree 转换（保留为显式互通 API，不是重复的实现层，也不再保留未使用的反向映射死代码）。外部 torch/jax 未安装时明确报告不可用，不伪装加速能力。
- **CLI 入口**：
  - `amika-ng selfmodel-toolbox status --json`：查看后端探测、硬件提示与能力清单；
  - `amika-ng selfmodel-toolbox smoke --json`：运行多模态、视觉分类、对比对齐的内置快速自检；
  - `amika-ng selfmodel-toolbox train-vision --npz data.npz --save vision.npz --steps 20 --json`（`data.npz` 含 `x`、`labels`），配合 `eval-vision --checkpoint vision.npz --npz data.npz`；
  - `amika-ng selfmodel-toolbox train-multimodal --npz mm.npz --save mm.npz`（`mm.npz` 含 `text_ids`、`targets` 及可选 `image`/`audio` 特征）；
  - `amika-ng selfmodel-toolbox generate-multimodal --checkpoint mm.npz --prompt 0,2 --image img.png --audio a.wav --max-new-tokens 8 --json`。
  - `amika-ng selfmodel-toolbox train-hybrid --npz data.npz --save hybrid.npz --epochs 3 --grad-accum 2 --eval-npz eval.npz --json`（npz 含 `input_ids`、`targets`）。
- **边界**：当前是纯 NumPy 主核心运行链路，尚无大规模预训练权重或 GPU 加速微内核；JPEG 基线/渐进式、WebP VP8L（静态图、全 VP8L 动画、VP8L 无损编码基线）与独立 ALPH alpha 平面已纯自研支持，WebP 的 VP8 有损颜色像素仍依赖可选 Pillow（未安装时对 VP8L 仍可自研编解码、可用 `decode_webp_alpha` 单独解 alpha，对 VP8 颜色像素明确报错），MP4 容器解析与 MJPEG/JPEG 帧解码为纯自研，H.264/H.265/AV1/VP9 等压缩视频需可选 FFmpeg 后端（无 FFmpeg 时明确报错，仍不宣称内置纯 NumPy 压缩视频解码器）；CLIP 权重需用户自备；多模态对比对齐与生成质量取决于训练数据与规模，不宣称商用大模型效果。

## 0.34.0 更新：随叫随到的身体投屏（有线 + 无线局域网 + 标准投屏协议）

- 新增 `amika_ng/presence_cast.py`：唤醒词 → 自动找屏 → 投出身体 → 声音收回的完整链路。
- **唤醒/收回**：`parse_voice_intent()` 识别“阿米卡过来 / Amika 来一下 / 龙女现身 / 过来”和“回去 / 退下 / 关掉投屏”；`run_presence_daemon()` 接入 `SuperMultimodal.listen_once()` 常驻监听。
- **标准投屏协议**：
  - **DLNA / UPnP AVTransport**：SSDP 发现 + `SetAVTransportURI` → `Play` → `SetPlayMode(REPEAT_ONE)`；有 ffmpeg 时投 MP4 循环，否则投 JPEG/PNG 身体帧。
  - **Chromecast / Google Cast**：SSDP DIAL + mDNS 发现；安装了可选 `pychromecast` 时直接 `play_media`，否则返回可手动 Cast 的 URL，不伪装成功。
  - **AirPlay**：旧式 `/play` 直投 MP4；AirPlay 2 需要配对时明确返回原因。
  - **Miracast**：Wi‑Fi Direct 系统级协议，明确说明不支持有线直投，并给出 Windows“投影到此电脑”入口与替代协议。
- **有线网络**：`list_network_interfaces()` 枚举所有活动 IPv4 网卡（以太网 + Wi‑Fi），过滤回环/链路本地并把 WSL/Hyper‑V 虚拟网卡降级；SSDP 按每张网卡分别发组播，因此有线电视、有线盒子、路由器下的 Wi‑Fi 屏都能被发现，优先选 `link=wired` 的目标。
- **身体画面**：`AvatarRenderer` 惰性调用现有 `live2d_3d.Software3DRenderer` 渲染 3D 龙女 RGBA 帧并合成深色背景，输出 JPEG/MJPEG；缺 numpy/Pillow 时退回纯标准库 PNG 的 2D 龙女兜底。
- **本机投屏源**：`BodyCastServer` 提供 `/body`（全屏展示页）、`/body.mjpg`、`/body.jpg`、`/body.png`、`/media/body_loop.mp4`、`/health`。
- **CLI**：`amika-ng presence status|devices|say|summon|dismiss|serve|daemon`，例如 `presence say "阿米卡过来"`、`presence daemon`。
- **能力中枢**：新增 `cast.status / cast.discover / cast.summon / cast.dismiss / cast.voice` 5 项，共 139 项；版本升级到 `0.34.0`。

## 0.33.0 更新：前沿参考项目自研融合（能力中枢 134 项）+ 救援内核并入超模型

参考 30+ 个开源项目的产品思路，全部以纯标准库/本地优先方式独立实现（不引入其源码），新增 `frontier` 统一 CLI 与 38 项能力中枢条目：

- **自我搬家（`selfmigrate.py`，参考 NectarLink）**：`self.migrate.plan/bundle/restore/software`——打包 AmikaNG 自身、指定资料目录和已安装软件清单为带 SHA-256 校验的迁移包；新电脑恢复文件并生成 winget 安装计划（`execute=True` 才真正安装），全程不上传云端。
- **语音+屏幕操作代理（`frontier_agents.py`，参考 Freefall）**：`agent.screen_plan/run` 解析点击/双击/右键/拖拽/滚动/输入/按键/打开/等待/停止，默认 dry-run，真实执行需 `execute=True`，高风险需 `approved=True`，支持 Esc 两次停止与用户触碰暂停。
- **局域网有屏设备（参考 HoloCubic / PhoneBox）**：`lan.discover` 并发探测局域网面板设备；`lan.panel` 启动 HTTP 面板，旧手机/平板/浏览器/小屏可直接打开并受控，令牌保护控制接口。
- **逆向/重建档案（参考 Craft Anything）**：`reverse.profile/compare` 对网站、文件、目录建立证据、置信度、覆盖度与四阶段记录；cleanroom 只看外部表现，deep 才读取内容。
- **语音工作室 / 任务看板 / 视频生产**：`studio.voice`；`task.kanban` 从会话抽取目标、进度、阻塞、交付物、子任务验收与续做草稿；`creator.pipeline` 输出分镜、SRT、故事板与质量门；`media.autoclip` 长视频文字稿高光切片（9:16、标题、发布文案）。
- **视频与短剧**：`video.plan`（LongCat-Video 式文生/图生/续写/数字人分镜规划）、`drama.studio`（DramaClaw 式分集剧本/3D 调度/互动分支/画布）。
- **数字人与个人 Agent**：`DigitalPersona`（CyberVerse 式前台角色+记忆+工具+表情口型）、`OpenFuseRunner`（任务队列/可见步骤/用户接管/断点续跑）、`phone.classify/propose`（Pinky 式手机审批网关：支付/删除/发送需用户确认，密码/银行默认拒绝）。
- **移动端 persona 测试**：`mobile.testers` 按耐心新手/通勤者/无障碍等 persona 走查应用图，检测空标签、死控件、断链、小触控区并输出可回放 ECR 路径。
- **低代码/科研/求职/量化**：`lowcode.app`（ToolJet 式 schema → 单文件 CRUD）、`research.studio`（海报/博客/讲解/Idea Card 与审稿人反驳）、`job.search`（匹配排序/定制简历/求职信/面试准备/薪资基准）、`trade.research`（离线动量/均值回归回测，仅研究模拟，不接券商）。
- **设计与三维**：`uiux.design`（UI UX Pro Max 式设计系统、对比度检查、预览）；`floorplan.design`（2D 平面+3D 等轴测+面积与含 5% 损耗造价）；`desktop.widgets`（DeskBox 式组件面板）；`sand3d.py`（面向 LLM 的短程序建模：命名部件、关节、OBJ/STL/GLB/URDF/USDA/IFC 导出）；`cad.parametric`（SolidCraft 式参数化盒体/BOM/STL/SVG）；`game.studio`（ohmygame 式可玩 HTML5 游戏+设计文档+自动试玩）。
- **办公与转换**：`convert.file`（Filee 式离线文本/图片/Office/ffmpeg 转换）；`doc.gongwen`（GB/T 9704-2012 公文 DOCX：A4、版心 156×225mm、仿宋_GB2312 三号、28pt 固定行距、可选红头/版记）；`slide.image_ppt`（Codex PPT 式整页图片演示）；`office.genoffice`（docx/xlsx/pptx/md/html）；`edge.video`（CosmoEdge 式区域入侵/越线/计数事件引擎与 OSD/告警计划）。
- **救援内核并入超模型（`superrescue.py`）**：`SuperMultimodal.rescue_kernel_status()/rescue_kernel_action()`、`status()["rescue_kernel"]`、能力中枢 `rescue.status/plan/action`；引导修复/文件系统修复必须显式确认且在独立救援环境执行，超模型只负责诊断、计划和受控动作。
- **测试**：`tests/test_features_033_frontier.py` 13 项通过（覆盖搬家、面板鉴权、审批网关、3D 六格式导出、公文 DOCX、EDA/CAD/量化/游戏/短剧/救援等）。

## 0.31.0 更新：自研超模训练 + 图片识别训练 + 自我完善维护 + 自我版本升级迭代

- **图片识别训练**：新增约 194 对图像条件语料，覆盖空白图、文字图/截图、多语言文字系统、OCR 文本、绘画线稿、图表、照片、读取失败以及图片识别能力边界；图像条件 token 与自研语言模型训练格式一致。
- **自我完善维护（`amika_ng/selfiterate.py`）**：新增 `selfiterate` 子命令，`status / plan / maintain / apply / rollback / history`。`maintain` 串联自维护体检、安全审计和自动修复诊断（默认只读预览，金副本恢复需 `--apply --confirm`）。
- **自我版本升级迭代**：`apply` 支持可选补丁提案 → 备份 `__init__.py` 与目标源码 → 提升语义化版本（patch/minor/major）→ 语法编译自检 → 刷新金副本基线 → 写入 `data/selfmaint/iterations/iteration_history.jsonl` 与宿主机哈希链审计；失败自动回滚，`rollback --confirm` 可回退最近一次迭代。
- **安全边界**：写核心源码必须同时 `--apply --confirm`，应用源码补丁还必须显式 `--allow-code`；安全模式开启时拒绝写源码和改版本。
- **自研语音训练修复**：`speech_pro.train_pro_speech` 改为小批量 Adam，避免整库 51 万帧一次性分配隐层导致 `MemoryError`，支持 `--speech-only` 只续训语音合成。
- **专项语料**：补充编程、自我维护、自我版本升级迭代、自研安全功能语料，进入本地对话库与蒸馏队列；另补 96 项能力专项语料和 78 条功能进阶语料（36 条工具调用 JSON + 42 条使用/边界说明），同时进入蒸馏队列。
- **能力中枢自动绑定超模（`SuperCapabilityHub`）**：独立构造 `SuperCapabilityHub(config)` 时默认自动创建并绑定 `SuperMultimodal`，`memory.list`、`ui.surfaces`、`storage.*`、`native.*`、`chat.human` 等内建能力不再报未绑定；`status()` 新增 `superbody_bound`、`superbody_source`、`superbody_bind_error`，也可用 `bind_superbody()` / `ensure_superbody()` 显式绑定或补绑。

## 0.30.0 更新：自研会议、视频字幕同传、平时像人一样聊天

- **自研会议（`selfmedia.py::SelfMeeting`）**：`add_segment/add_transcript/add_note` 记录发言，`summarize()` 输出摘要、关键要点、决策结论、待办事项、风险提示、待确认问题、参与者和关键词；`to_markdown()` / `save()` 生成 Markdown/JSON/SRT/TXT；`ingest_wav()` 用自研 VAD + 自研 ASR 分段转写入会。`SuperMultimodal.meeting_minutes(text/segments/wav)` 与能力 `media.meeting_minutes`。
- **自研视频字幕同传（`selfmedia.py`）**：`LiveSubtitleSession` 流式逐段翻译；`translate_srt_file` 读取 SRT 翻译并导出 SRT/VTT/ASS；`subtitles_from_wav` 用 VAD 切分 + 自研 ASR + 自研短语翻译生成带时间轴字幕；`SuperMultimodal.video_subtitles(wav_path/srt_path)` 与能力 `media.subtitles_wav` / `media.subtitles_translate`。内置 zh/en/ru/es/fr/de/ja/ko 常用口语/会议短语表，未覆盖内容 `translated=false` 如实标记，不编造译文。
- **拟人日常聊天（`selfchat.py::HumanLikeChat`）**：识别问候/情绪/感谢/道别/身份/笑话/吃饭/时间等意图，记住对方名字与最近 20 轮上下文，中英俄基础回复；`SuperMultimodal.small_talk()` 默认走超模型 + `HUMAN_STYLE_PROMPT` 自然口吻提示（配置 `superbody.human_chat`），`local_only=True` 走本地人格引擎，`chat.human` 能力可被工具调度。
- **自研电脑输入（`selfinput.py`）**：`type_text()` 向当前前台窗口输入文字（中文/长文本默认剪贴板粘贴并可恢复原剪贴板，短英文走 SendInput Unicode）；`press_key()` 支持 `ctrl+c`、`alt+f4`、`enter` 等快捷键；`click()` / `scroll()` 鼠标操作；`get_clipboard()/set_clipboard()` 读写剪贴板。能力中枢新增 `input.type/input.key/input.click/input.clipboard`（输入类默认需确认，共 96 项/14 类）。边界：只操作当前会话前台窗口，不能向管理员/UAC 安全桌面输入。
- **自研 Windows 兼容层（`selfwin.py`）**：所有业务模块不再直接调用 `ctypes.windll` / `ctypes.WinDLL` / `winreg` / `winsound`，统一经自研 `selfwin.d()/load_dll()/play_sound()/reg_*` 兼容层；Windows 下用标准库 ctypes 按需加载 DLL，非 Windows 返回空代理自动降级；删除依赖清单中的 pystray / Pillow 残留。AST 守卫测试确保源码不直接 import win32/pywintray/PIL/winsound/winreg。
- **边界**：会议摘要是抽取式规则算法，不是生成式长文写作；短语翻译表只覆盖常用口语/会议套话，不能替代完整机器翻译；视频画面本身需先提取音频（WAV）或提供已有 SRT；拟人本地引擎不编造未知事实，复杂问题交超模型。

## 0.29.0 更新：自研替代套件（文档解析 / ASR 解码 / OCR / 唤醒词 / 语音工作室）

- **`nativeio.py`**：纯标准库 ZIP + ElementTree 解析 DOCX/PPTX/XLSX 可见文本；`attachments._extract_document` 已切换到 `nativeio`，不再导入 python-pptx/openpyxl。
- **`selfmodel/asr_decode.py`**：`CharNgramLM` 字符 unigram/bigram（K 平滑 + 回退）与 log 域 `ctc_prefix_beam_search` 前缀束搜索（LM 重评分）；`speech_asr` 自动加载模型目录 `asr_lm.json`，`python -m amika_ng.selfmodel.speech_asr train-lm` 可在真实语料上训练 LM。
- **`selfnative.py`**：`SelfOcr`（5×7 点阵模板 + Otsu + 投影切字）作为默认 OCR，`vision_engine` 不再依赖 Tesseract（仅 `AMIKA_OCR_EXTERNAL=1` 时可选手动启用）；`WakeWordDetector`（8 带对数能量 + CMVN + DTW）接入 `SuperBody.listen_once`，配置 `superbody.wakeword_enabled/wakeword_dir/wakeword_threshold`（目录无模板时自动放行）。
- **语音工作室/实时同传**：`voice_studio._local_synthesize` 只走自研语音（SelfSpeechTts → SelfVoiceTts），`_local_transcribe` 只走自研 ASR；`interpret.live.build_tts` 的 `auto` 模式改为自研优先，不再回退 Piper/Windows 本地 TTS。
- **能力中枢**：新增 `native.document`、`native.ooxml_status`、`native.ocr_image`、`native.wakeword_status` 4 项（共 88 项 / 13 类，新增“自研替代”类别）。
- **边界**：自研 OCR 默认只认规则拉丁字母/数字（`0-9 A-Z`），中文/手写/复杂版面需扩展模板；唤醒词为模板匹配，不是神经网络唤醒 SDK；字符 n-gram 只改善局部搭配，不能把低质量声学输出变成可靠长文转写。

## 0.28.0 更新：自研超级压缩 AMSC1 + 低配模式 + 全链路自研托底

- **`supercompress.py`（AMSC1，0.28.0-amsc1）**：纯标准库无损压缩——64KB 窗口 LZSS 位流 + 256KB 分块容器 + 块级自动择优（压缩不划算则原样存储）+ SHA-256 完整性校验；单文件 `compress_file/decompress_file/inspect`、目录 `compact_directory`（校验解压成功后才删原文件，支持 dry-run/后缀/最小字节/文件年龄过滤）。
- **低配模式**：`superbody.low_spec=auto` 时检测物理内存，低于 `low_spec_ram_gb`（默认 4GB）自动开启压缩画面产物、把记忆召回降到 ≤2、工具结果回注降到 2000 字符；**自动调整**缓存压缩、记忆召回数量与工具回注长度以节省空间；能力清单不减少，84 项能力全部仍可调用。也可用环境变量 `AMIKA_LOW_SPEC=1` 或 `low_spec=on` 强制开启。
- **接入**：`SuperMultimodal` 新增 `low_spec_profile()`、`compact_storage()`、`storage_status()`，`status()` 输出 `storage`；`perceive()` 在低配/开启 `compress_artifacts` 时把摄像头/屏幕 BMP 自动压成 `.amsc` 并回填 `storage_path`；能力中枢新增 **存储与压缩** 6 项：`storage.lowspec/status/compact/compress/decompress/inspect`（共 84 项/12 类）。CLI：`superbody lowspec|compact|compress|decompress|inspect`。
- **全链路自研托底**：`SuperBody.resolve_brain()` 只接受显式注入或直接创建自研 `SuperModelBackend`（内置 Lite 后备），**删除** assistant.brain / 本地路由大脑回退；`transcribe()` 只走自研 ASR，**删除** Whisper/VoiceStudio 回退；`synthesize()` 只走自研 TTS，**删除**本地 TTS 回退；配置删除 `asr_fallback/asr_min_chars/tts_fallback`，`brain/asr_backend/tts_backend` 固定为 `self`。桌宠助手 `_chat` 删除最终路由模型托底。
- **边界**：AMSC1 为通用无损压缩（文本/日志重复度高时收益明显，已压缩或高熵数据会自动 STORE 不膨胀）；不是视频/图片有损编码器，也不是能把大模型权重变小到忽略不计的“神奇压缩”。自研语音模型仍处于小语料原型阶段。实测 `README.md`×2（364KB）→182KB（49.9%），往返一致。
- **验证**：新增 `tests/test_features_028_supercompress.py` 9 项；相关回归 185+ 项通过（含 026 更新为“无本地回退”断言）。

## 0.27.0 更新：全模块超级能力中枢（全部并入超模型统一调度）

- **`supercapabilities.py`（`SuperCapabilityHub`，0.27.0-supercap）**：新增 **78 项能力、11 大类**统一注册表与安全调用器，全部模块接入超模型：
  - 推理与规划：`agent.run/registry`、`think.deep/status`；
  - 长期记忆：`memory.recall/remember/list`；
  - 视觉：`vision.camera/screen/image/analyze/cad_summary/cad_layers`；
  - 语音与音色：`voice.transcribe/speak/synthesize/listen/voicebank_status/voicebank_list/fusion_plan/fusion_synth/selfvoice_status`；
  - 身体与数字人：`body.perform/react/avatar_command/characters/emotion/visemes`；
  - 生成与创作：`image.generate/edit`、`design.guide/scaffold/lint`、`story.create/list`；
  - 文档与知识：`doc.make/make_spec/latex/latex_svg/long_split/attach_ingest/attach_list/attach_context`、`book.answer/stats`；
  - 编程与自修复：`code.learn/generate/sandbox_run`、`repair.diagnose/status/propose`；
  - 科研与商业：`research.stats/power/lit_search/draft/agenda/paper_analyze`、`business.calc/canvas/swot/plan/scan/daily_plan`；
  - 电脑与智能家居：`apps.list/discover/launch/install`、`sys.info/processes/volume/brightness/open/perform`、`home.scan/discover/devices/control`；
  - 多端交互：`ui.surfaces`。
- **超模型原生协议**：`SuperMultimodal.chat()` 现在会解析模型输出中的身体控制 token（`[情绪:happy][表情:smile][动作:nod][视线:left]`）并直接驱动 Live2D/3D 身体；也会解析 JSON 工具调用（```json / 裸 JSON / tool_calls），自动经能力中枢执行并把结果回注超模型生成最终回答（默认 `tool_rounds=1`）。高危能力（`sys.perform`、`apps.install` 等）即使模型输出调用也只会返回 `needs_confirm`，必须宿主显式 `confirm + allow_dangerous`，模型不能自行确认。
- **实时语音增强（VAD + 打断）**：`SuperMultimodal.listen_once()` 加入 `EnergyVad` 端点检测——静音段直接返回 `vad_silence` 不送 ASR，有效语音段自动裁剪后再识别；桌宠重新按语音按钮会先 `stop_speaking()` 实现 barge-in，助手新增 `/停止说话`。
- **入口**：助手 `/能力` 查看能力清单、`/能力 <能力名> {JSON}` 直接调用（例如 `/能力 business.calc {"action":"breakeven","fixed_costs":1000,"price":50,"unit_cost":20}`）；`/超级多模态` 显示能力中枢数量。CLI 新增 `superbody capabilities` 与 `superbody invoke --name <能力> --args <JSON> [--confirm --allow-dangerous]`。
- **配置**：`superbody` 新增 `auto_tools/tool_rounds/allow_dangerous_auto/control_tokens/inject_protocol/vad_enabled/vad_threshold/vad_min_speech_ms/vad_min_silence_ms`。
- **边界**：这是**全部并入统一调度与协议**（`native_stage=unified_dispatch`），不是把 78 项能力全部蒸馏进同一份权重；真正的“权重内化”仍需用工具调用轨迹/控制 token 标注语料继续训练超模型。新增测试 `tests/test_features_027_supercaps.py` 10 项通过（含 VAD、控制 token、JSON 工具调用回注、高危拦截、助手/CLI 调用）。

## 0.26.0 更新：超级多模态统一层（大脑 · 感官 · 记忆 · 语音 · 身体）

- **`superbody.py`（`SuperMultimodal`，兼容别名 `SuperBody`）**：把分散能力收敛到同一“大脑-身体”编排层——
  - **大脑**：`supermode.enabled=true` 时默认直接由 **Amika-Super 自研超模型**（`SuperModelBackend`）担任；否则按 自研大脑/路由器 顺序回退。
  - **感官（摄像头 / 屏幕 / 图片）**：`perceive()` 通过 `VisionModule.grab_camera()/grab_screen()` 采集画面 → 自研 `vision_engine.analyze_image()` → `[图像:...]` 条件 token → 超模型；`look(question, source="camera"|"screen")` 让超模型“看到外面”并回答。无摄像头/无权限时优雅返回失败，不崩溃。
  - **长期记忆**：每轮自动 `MemoryStore.search` 召回并注入超模型，同时 `add_message` 持久化对话（可在配置关闭）；`remember()`/`recall()` 可直接读写。
  - **语音（自研优先）**：`transcribe()` 先走自研 `AmikaSpeechAsr`（`data/speech_multi/pro_asr`），不可用或空结果才按配置回退 Whisper/VoiceStudio；`synthesize()/say()` 先走自研 `AmikaSpeechPro`/`SelfSpeechTts`，失败再回退本地 TTS。返回中如实标注 `backend=self|fallback`、`engine`、`fallback_reason`。
  - **身体**：`perform()/react()` 由超模型统一驱动 Live2D/3D 龙女的状态、表情、动作、台词与 TTS 包络口型；助手 `_chat`、`_look`、`speak`、`record_and_transcribe` 已接入超级多模态层。
  - **实时互动**：`listen_once()` 完成“录音 → 自研 ASR → 超模型（可带摄像头/屏幕）→ 自研 TTS 播报”；`start_realtime(max_turns=0)` 连续循环，桌宠聊天面板实时显示“🎤 听到 / 识别链路 / 🌸 艾米卡”。
- **配置**：`config.json` 新增 `superbody` 段（`enabled/brain/asr_backend/asr_model_dir/asr_fallback/tts_backend/camera_enabled/memory_enabled/body_enabled/auto_emotion/realtime_seconds` 等），默认开启。
- **助手指令**：`看下摄像头 / 看看外面 / 前面有什么 / 你看到什么`（摄像头视觉）、`/camera [问题]`；`/超级多模态`（各组件状态）；`/实时语音` 开启连续语音、`/实时语音 stop` 停止。
- **CLI**：`amika-ng superbody status|chat|look|transcribe|speak|listen|realtime`，支持 `--camera/--screen/--image/--speak/--json` 等。
- **实测**：摄像头实拍 640×480 → `[图像:drawing|640x480|...]` → 超模型神经核回答“摄像头内容：人”；自研 ASR 与自研 TTS 均返回 `backend=self`。
- **边界**：自研 ASR/TTS 仍是小语料原型，不等同于“听懂所有语言/真人级”；视觉分析来自自研轻量图像引擎而非大 VLM；回退链路会明确标注。新增测试 `tests/test_features_026_superbody.py` 9 项通过。

## 0.25.0 更新：自研音色库 + 多语言/方言增强 + 自研融合 TTS + 自研声学模型（阶段1）

- `voicebank.py`：14 个内置音色（含东方青龙·小龙女 `longnv`）+ 参考音频编译 `.amvoice` + 自研 DSP 变声；上传语音包元数据映射为 7 个干净音色（仅听感分类参考，不复制/解码第三方专有 `.dat`），共 21 个音色；CLI `voicebank list/status/use/compile/import-pack/analyze/process/speak/fusion`，助手 `/音色`。
- `lingua_boost.py`：19 类中国方言识别与保守规范化 + 多语言文字识别（覆盖 whisper 100 语种），接入同传与离线翻译；诚实标注无法数学保证 100% 准确率。
- `selfvoice.py`：纯标准库自研共振峰兜底 TTS，无 Piper / 无 Windows 原生语音 / 无网络也能直接出声。
- `tts_fusion.py`：自研融合 TTS——自研超模型做风格/语义规划（可选，输出跑偏时回退规则）、多语言规范化、VoiceBank 音色、本地 TTS 波形；CLI `voicebank fusion "文本" --voice longnv --style gentle`。
- `selfmodel/speech.py`：阶段 2 自研声学模型（原创 NumPy）：真实拼音/西里尔/拉丁音素映射（随包 `builtin/pinyin.json`，44,355 字普通话读音）→ 32 维特征 → 声学头 MLP（3,512 参数）→ 微型谐波/噪声神经声码器 → 直接生成 16k WAV；权重随包 `selfmodel/builtin/speech.npz`，训练脚本 `scripts/train_amika_speech.ps1|sh`，CLI `selfmodel speech/speech-train`，`tts --engine speech`。
- `selfmodel/speech_corpus.py`：阶段 4 多音色条件帧级神经声码器 + 真实语料训练管线（原创 NumPy，19,921 参数）：拼音单元+帧位置+8 维 VoiceBank 音色条件 → 声学 MLP(96) → 16 维帧特征 → 129 维 STFT 对数幅度谱神经声码器(96) → Griffin-Lim 重建波形；支持 `manifest.jsonl`（可带 `voice`/`speaker`）或 `*.wav + 同名 *.txt` 语料目录，CLI `selfmodel speech3`、`selfmodel speech3-train --corpus <目录> --epochs 70`、`tts --engine speech3 --timbre <音色>`。随包 `builtin/speech_mel.npz` 使用 24 条多音色自研合成演示语料（8,804 帧）训练，仅作管线原型；提供真实多语言多说话人录音后可直接重训。
- `selfmodel/speech_eval.py`：阶段 5 自研语音质量评测 + 自动迭代训练：计算峰值/RMS/削波/静音比/频谱质心/带宽/平坦度/低中高频占比/F0/谐波性等指标并给出 1~5「质量代理分」（明确不是真人 MOS）；`auto_train` 逐轮增加训练轮数、按代理分保留最佳权重、达标或连续无提升停止；CLI `selfmodel speech3-eval`、`selfmodel speech3-auto --corpus <目录> --max-rounds 4 --target-score 4.0 [--deploy-builtin]`。演示语料训练结果始终标记 `human_level_claimed=false`。
- `selfmodel/speech_pro.py`：阶段 6 上下文感知自研声学模型（纯 NumPy，69,105 参数）：前一+当前+后一单元（3×32=96 维）+帧位置 3 维+VoiceBank 音色 8 维 → 两层隐层 MLP(160→160→16) → STFT 幅度谱神经声码器(160→129) → Griffin-Lim；声码器损失以 0.5 权重联合回传。CLI `selfmodel speech6`、`selfmodel speech6-train --corpus <目录> --epochs N --out <目录>`、`selfmodel speech6 "文本" --weights <speech_pro.npz> --lang ru-RU --voice longnv --out <wav>`。已在新增的 120 秒俄语广播秀真实语料（28 条，合并共 39 条/163.1 秒）上训练 100 轮：阶段4真实语料权重同语种代理分 2.545，阶段6为 2.494，仍低于随包演示权重 3.121；说明瓶颈不只是参数量，还包括近似对齐、声码器与真实语音细粒度特征，未覆盖随包权重。
- `selfmodel/speech_harmonic.py`（阶段 7 实验，未部署）：在阶段 6 上增加 F0 归一化/浊音预测两维，用预测 F0 生成谐波激励相位并重排幅度谱到谐波梳。真实俄语语料训练 150 轮后同句代理分 2.492，低于阶段 6 的 2.516，说明仅靠 F0 相位重建不足以解决近似对齐与声码器瓶颈；权重留在 `data/speech_real_ru/harmonic/`，不纳入默认引擎。
- 真实语料试采补充：《将进酒》电影朗诵片段内录 40 秒（`data/speech_real_jinjiang/real_ref.wav`）后 Whisper 转写为“天生我空 / 你却不破解, 何何之水, 天上来!”等错句，音频动态范围仅 1.0 dB、谐波性 0.047，音乐混音过重，未用于训练。
- `selfmodel/speech_capture.py`：阶段 5 配套真实语料采集：`record` 内录系统正在播放的声音（需用户确认有权使用）→ `transcribe` 本地 whisper.cpp 转写 → `build` 按时间戳切片为 16k 单声道 `wav + 同名 txt + manifest.jsonl`（支持 `--prefix` 防止多批覆盖）；`all` 一键完成，`eval` 评测任意参考 WAV。已实录用电视剧音频生成 `data/speech_real_tv/corpus`（5 条、22.46 秒）并完成 `speech3-auto` 训练评测（最佳代理分 2.836，**未超过**随包演示语料权重 3.171，未覆盖随包权重）；另实录用 B 站《Russian Radio Show》俄语广播秀内录 60 秒生成 `data/speech_real_ru/corpus`（11 条、52.84 秒，转写清晰），训练评测最佳 2.591（同语种测试句对比随包权重 3.151，仍未覆盖随包权重）。真实俄语片段暴露了当前轻量声学头（43 维特征、固定时长近似对齐）难以拟合真实语音细结构的瓶颈。
- **WASAPI 内录修复与多语种小宇宙语料扩展**：定位并修复 `interpret/wasapi.py` 结构体未按 1 字节压缩导致 32 位 float 被误当 int32 PCM 的 bug（`_WAVEFORMATEX`/`_WAVEFORMATEXTENSIBLE` 加 `_pack_=1`），修复前旧内录语料作废。用小宇宙播客下载并转写 6 语种真实语音：中文 218 条 / 733.4 秒（《人声纯享》4 集 + 修复后 180 秒内录），德/英/西/日/俄 306 条 / 约 1353 秒（德 79 条 312.8s、英 64 条 279.1s、西 103 条 300.8s、日 38 条 307.2s、俄 22 条 153.2s），语料在 `data/speech_multi/corpus_zh_all`、`corpus_multi`、`corpus_all`。法语候选因逐词停顿导致 Whisper 转写乱码已剔除；小语种仍以 base 模型转写，文本需人工校对，不能宣称“所有语言”。
- **语言感知前端与多语种阶段6模型**：`selfmodel/speech.py::text_units(text, lang="zh")` 支持日语汉字→假名（pykakasi）与五十音/长音/促音映射，拉丁/西里尔/中文拼音沿用；`speech_pro.py`、`speech_corpus.py` 传入语料 `lang`，`speech_eval.evaluate_model` 支持 `lang`。多语种阶段6模型 `data/speech_multi/pro_multi/speech_pro.npz`（用德/英/西/日/俄 306 条训练，69,105 参数，70 轮，acoustic_loss=0.061936、vocoder_loss=0.025891）在 zh-CN(跨语种零样本)/en-US/ja-JP/de-DE/es-ES/ru-RU 测试句代理分分别为 3.272/3.267/3.221/3.364/3.215/3.249（均值 3.265，谐波性 0.40~0.47）；中文全集模型 `data/speech_multi/pro_zh_all/speech_pro.npz`（70 轮，loss 0.087726/0.034407）代理分 3.022，低于 180 秒精选语料的 3.232，因此未部署。试听 `data/speech_multi/demo_multilang.wav`，评测 `data/speech_multi/eval_report.json`；代理分不是真人 MOS，模型仍是原型级，不等于真人级。
- **自研 ASR 原型（`selfmodel/speech_asr.py`，0.25.0-asr-proto）**：纯 NumPy 的 24 维 log-Mel（25ms/帧）+ 上下文拼接 + 两层 tanh MLP（hidden 192，185k 参数级，随词表略变）+ 字符级 CTC（对数域前反向，已用数值梯度校验）；去掉空白/标点并保留高频 445 词表，纯自研权重推理接口 `AmikaSpeechAsr`，不调用 Whisper。CLI：`python -m amika_ng selfmodel speech-asr` / `speech-asr-train --corpus <目录> --out <目录> --epochs N` / `speech-asr-transcribe --wav <16k wav>`。用法语/韩语新增源与升级后的 8 语种语料（574 条 / 2587 秒）训练 60 轮：**留出集总体字符错率 CER=0.8667，法语 0.8301、韩语 0.9239**，输出仍多为乱码；训练集内片段可复现（法语样本 CER 0.00~0.13、韩语 0.09~0.40，属于小样本记忆拟合，不代表泛化）。报告 `data/speech_multi/asr_eval_report.json`、`self_asr_fr_ko.json`。**这只是自研 ASR 管线原型，不能替代 Whisper，也不是“听懂所有语言”或真人级。**
- **新法语/韩语源与教师标签升级**：剔除旧法语逐词带读 `fr_01..03`；新增小宇宙纯法语朗读《Bonne Nuit》`fr_04/fr_05`（46 条 / 192.1s，large-v3-turbo 教师标签）与纯韩语 `Cozy Storytime in Korean` `ko_01/ko_02`（60 条 / 308.7s，small 教师标签）。原德/英/西/日/俄五语种音频改用 Whisper small 重转写（替换原 base 标签，目录 `data/speech_multi/corpus_v2`）；合并后 `corpus_all` 共 574 条 / 2587.3 秒（zh 218、de 82、en 46、es 59、fr 46、ja 31、ko 60、ru 32），**教师标签仍可能有错字，需人工校对**。
- 边界：自研声学模型当前为原型级机器人声（由自研合成教师信号训练），可脱离 Piper/系统语音直接合成，但**不是真人级**；代理分只用于自动迭代相对比较。要达到真人级必须接入大规模真实多语言多说话人录音语料，并引入外部盲听 MOS 评测与更大规模声学模型/声码器训练，不能靠演示语料、少量电视剧片段或代理分宣称达标。

## 0.24.0 更新：Linux 7.4.0-rc7 独立救援内核 + 宿主机防御 + 病毒生存自愈

- **独立救援内核（`amika_ng/rescue.py`）**：面向 Linux `7.4.0-rc7`，可校验源码/镜像版本与必要 Kconfig、生成救援 `initramfs`（纯标准库 newc cpio + gzip，内置独立救援代理、静态 busybox 与纯 shell 应急菜单）、生成 GRUB / systemd-boot 启动项（默认预览，`--apply` 才写入）、输出 Linux 构建脚本。
- **真实内核随包交付（改名「青龙」）**：救援内核统一命名为 **青龙内核**（GRUB 标题「AmikaNG 青龙内核（Linux 7.4.0-rc7 · 独立救援与宿主机修复）」，内核 `kernel.release=7.4.0-rc7-qinglong`），旧 `-amika` 资源名保留兼容回退。已从 kernel.org 的 `linux-7.4-rc7` 官方源码实际编译 x86_64 与 ARM64 两套最小救援内核：x86_64 为 `amika_ng/assets/vmlinuz-7.4.0-rc7-qinglong`（约 2.1 MB）、`config-7.4.0-rc7-qinglong`、`busybox-amika`、`amika-ai-rescue`、`initramfs-7.4.0-rc7-qinglong.img`（2.4 MB）；ARM64 为 `vmlinuz-7.4.0-rc7-qinglong-arm64`（约 4.8 MB）、`config-7.4.0-rc7-qinglong-arm64`、`busybox-amika-arm64`（2.1 MB 静态）、`amika-ai-rescue-arm64`（707 KB 静态）、`initramfs-7.4.0-rc7-qinglong-arm64.img`（2.4 MB）；`rescue/kernel/` 同步保留内核与配置副本。`rescue.py` 已架构感知（`x86_64`/`arm64`/`armv7`，`asset_names()`、`grub_snippet(arch=)`、`build_initramfs(arch=)`，构建脚本 `scripts/build_rescue_kernel_wsl.sh` 与 `scripts/build_rescue_initramfs.py --arch` 支持多架构）。已用 QEMU 实际启动 ARM64 青龙内核 + ARM64 initramfs，串口输出确认东方青龙开机动画并进入 busybox 救援菜单；x86_64 亦经 QEMU 验证；`rescue status` 返回 `ready: true`。
- **自动修复与自编程能力（`amika_ng/autorepair.py`）**：把“自己自动修复”限定为可审计、可回滚的效果集：①只读诊断自身源码语法、状态 JSON、金副本完整性；②自身被篡改/删除时从金副本恢复（需 `--apply --confirm`）；③可编程生成修复/辅助代码到沙箱（`selfrepair generate`）；④可为 `amika_ng/*.py` 生成补丁提案并做 AST 语法/危险调用校验（`selfrepair propose/validate`）；⑤显式 `--allow-code` + `--apply --confirm` 后把校验通过的补丁写入自身源码，写入前自动备份，失败自动回滚，并写入哈希链审计日志。**禁止**：修改内核/引导器/宿主机安全配置、对外攻击其他主机、删除用户数据、修改安全策略自身 `autorepair.py`、绕过确认写核心源码。安全模式开启时禁止自动改核心源码与自写代码运行。命令：`amika-ng selfrepair status|policy|diagnose|cycle|generate|propose|validate|apply`。测试：`tests/test_features_024_selfrepair.py` 4 项通过，与救援回归合计 16 项通过。
- **自研救援内核 × 自研 AI 模型内核融合**：`scripts/rescue_ai.c` 是原创的 Python-free 静态 C 推理器（RMSNorm + RoPE + 多头注意力 + GELU + KV Cache + 自研 BPE 分词），直接加载 `amika_ng/selfmodel/builtin` 导出的 `amika_lm.bin`（248,928 参数、2 层、d=96）与 `amika_tok.bin`，并和静态推理器一起内嵌进 `initramfs-7.4.0-rc7-qinglong.img` / `initramfs-7.4.0-rc7-qinglong-arm64.img`；救援菜单新增 **10) 询问 Amika 模型（东方青龙 · 小龙女离线 AI）** 与 **11) 使用 Amika 多模态模型（看图问答，支持 PNG/BMP/PPM）**，无需 python、无外部模型或网络即可在独立救援内核里离线问答；C 推理器内置 `rescue_vision.c` 解码图片并生成与自研多模态一致的 `[图像:kind|宽x高|行|文|色|信|OCR]` 条件 token，支持 `--image PATH` 与交互 `/image PATH`、`/clear-image`。已用 QEMU 实际启动验证：进入 busybox 救援菜单 → 选择 10 → 输入「你好」→ 返回 Amika 模型回答；本机 WSL 实测空白图/文字图条件 token 正确生成。导出脚本 `scripts/export_rescue_ai.py`，测试脚本 `scripts/test_rescue_ai.sh`；边界：该模型只有 25 万参数，适合简单离线问答/提示，复杂诊断仍用菜单里的 fsck/备份/恢复/引导修复。
- **宿主机崩溃独立修复**：从独立救援内核启动后默认只读挂载宿主机，支持诊断挂载/引导/磁盘、只读 `fsck`（确认后才 `--repair`）、日志收集、备份/恢复、chroot 修复 GRUB/systemd-boot 与 dpkg/rpm/pacman。需要单独引导分区并重启；不是内核崩溃后仍运行在同一宿主机里的进程。
- **宿主机安全防御（`amika_ng/hostguard.py`，主动自保 `active_self_defense`）**：检查额外 UID 0 账号、弱 SSH 配置、sudo NOPASSWD、暴露的敏感端口、防火墙状态、可疑 cron/进程、登录爆破源、Windows Defender/防火墙；关键文件完整性基线；哈希链审计日志；预览/确认式封禁攻击源 IP、切断攻击源到本机的连接（Linux `ss -K`）、隔离可疑文件；`active_defense` 为遭受攻击时的本机反制自保（封禁 + 断连 + 审计），`counterattack_scope=local_self_defense_only`，**不对外部主机发起攻击**（`outbound_attack=False`）。测试 17 项通过（含自修/救援/宿主机安全）。
- **病毒环境生存（`amika_ng/survival.py`）**：安全模式只保留本地核心/救援/防御能力，关闭外部联网、下载更新、插件安装与代码执行；金副本 + SHA256 清单支持自身文件自愈；`survival cycle` 评估感染风险并给出隔离/救援/自愈建议。
- **正常模式深度思考（`amika_ng/deepthink.py`，纯标准库）**：多阶段推理流水线（自动模式按问题长度/复杂关键词触发；`/深度思考 开|关|自动|状态` 可切换，`/深度思考 <问题>` 强制深想）依次执行 计划 → 求解 → 核查 → 定稿（默认 3 阶段，可按 `thinking.passes` 1–4 调整），核查不通过自动保留草稿并如实标注；已接入桌面助手（`pet_assistant.py`，返回 `deep_think`/`thinking_stages`/`thinking_summary`，后端失败自动回退普通单次回答）与 CLI：`amika-ng think [--status] [--depth N] [--mode auto|deep|off] [--trace] [--json] "问题"`；配置位于 `config.json` 的 `thinking`（兼容 `deepthink`/`deep_think`），环境变量 `AMIKA_THINKING_MODE` 可覆盖模式。
- **命令**：`amika-ng rescue status|inspect|build-initramfs|install-boot|build-kernel-script`（`build-initramfs --arch x86_64|arm64|armv7`）；`amika-ng think ...`；`amika-ng hostsec audit|posture|baseline|integrity|monitor|block|active_defense|quarantine|report`；`amika-ng survival status|cycle|safe-mode|golden|verify|self-heal`；助手内 `/救援`、`/深度思考`、`/宿主机安全`、`/宿主机安全 反制 <ip> --apply --confirm`、`/生存`。
- **安全边界**：`active_self_defense` 仅限本机自保反制（封禁攻击源、切断攻击源到本机的连接、隔离与取证），`counterattack_scope=local_self_defense_only`，**不对外部主机发起攻击**（`outbound_attack` 恒为 false）；AmikaNG 不是杀毒引擎，不承诺对任意病毒免疫。

## 0.23.1 更新：融合升级为「同一化身 · 全端融合」

**不是两个界面各画一个形象，而是同一套角色库、情绪与口型状态机投射到所有入口。**

- **自然语言直接控制**：普通对话说「换成职业形象」「回到小龙女」「笑一个」「害羞一下」「融合状态」即可，无需记斜杠命令；创作类请求（如「帮我写一段开心一点的文案」）不会被误判成换表情。
- **状态机全端共用**：`amika_ng/dh_fusion.py` 的 `DigitalHumanFusion` 同时接入桌面 3D（`Live2DCompanion`）、Linux/macOS/ARM/Android Termux 的 Tk 与终端（`crossui._Companion`）、Web/PWA 对话助手（`webui` 的 `/api/avatar` 与 `/api/chat`）；说话文本会同步驱动情绪、表情、动作与 viseme 口型。
- **外观同源**：数字人角色库 `digitalhuman.CHARACTERS` 是唯一外观来源，桌面 3D、Web/PWA、Tk 窗口（`crossui.palette_for`）统一沿用东方青龙小龙女的墨蓝发、青玉角、玄青裙配色；切换角色时 `config.ui.character` 同步更新，Web `/api/avatar` 的 `current` 随之变化。
- **跨端状态对齐**：`crossui._Companion.status()` 补齐与 `Live2DCompanion.status()` 相同的 `fusion` / `digital_human` / `unified_avatar` 字段，`/数字人 状态` 在 Tk、终端、Web 与桌面 3D 都能给出全端融合状态。
- **测试**：新增 `tests/test_features_0231_unified_fusion.py`（9 项：自然语言解析与防误判、全端清单、角色/表情切换、配置写入、跨端配色、跨端伴生融合与助手命令）；与 0.23.0 融合/青龙/桌宠回归合计 **58 项通过**。

## 0.23.0 更新：原 Live2D 桌面助手 × 数字人融合 → 东方青龙 · 真人感小龙女 AI 助手

**融合成一个全新的 AI 助手（仍是小龙女 · 东方青龙）**

- **融合层 `amika_ng/dh_fusion.py`**：把自研数字人的角色、情绪推断、viseme 口型时间线接到桌面 3D 龙女的 `CompanionState` / `Live2DCompanion`。回复文本 → 数字人状态 → Live2D 表情、动作、气泡与嘴型；真实 TTS 音频包络驱动口型时融合层自动让路（`note_external_level`），静音/无 TTS 时按 viseme 时间线自动驱动嘴型。
- **自动启用**：`Live2DCompanion` 创建时默认挂载 `dh_fusion`，`status()` 增加 `fusion: "live2d-desktop+digitalhuman"` 与 `digital_human` 快照；`say()` / `set_state("thinking"|"error")` 自动同步数字人情绪与表情。
- **助手命令**（桌面 AI 助手对话面板）：`/数字人`（角色库+预览+融合状态）、`/数字人 切换 longnv|professional|fairy`（按 id/中文名，更新语气与问候）、`/数字人 表情 happy|sad|surprised|shy|thinking…`、`/数字人 动作 wave|dance|spin|think|shy|shake|jump…`、`/数字人 说 <文本>`（融合口型+气泡）、`/数字人 状态`。
- **东方青龙（中国四象）· 真人感形象升级**：
  - 真人比例：头部/发冠/五官缩小（`REAL_HEAD_SCALE=0.64`），肩腰自然展开（`REAL_BODY_X=1.14`），腿部拉长（`REAL_LEG_STRETCH=1.16`），修正相机 `MODEL_HEIGHT=3.36 / MODEL_CENTER_Y=-0.44`，骨骼枢轴同步变换。
  - 东方青龙造型：墨蓝黑中分长发（青色光泽）、**青玉分叉龙角**、龙鳍耳、青龙蛇尾+金尾鳍、玄青/靛蓝渐变汉风长裙（古金腰封/裙边、青玉胸饰、靛青长袖与过膝靴）、无翼；额头青龙鳞纹+云纹印记。
  - 真人感面部贴图（`scripts/gen_pet_face_atlas.py` 重新生成 `face_atlas.npz`，4 眼态 × 4 口态）：丹凤眼、青玉虹膜+金色内环、远山眉、写实鼻梁/鼻翼/人中、唇峰分明的朱唇、柔和面部明暗与细颗粒肤质；保留东方青龙辨识度。
  - 数字人角色库 `longnv` 同步更新为「东方青龙 · 真人感 AI 助手」文案与配色（墨蓝发、青玉角、玄青裙），Web/PWA 数字人自动沿用新主题色。
- **测试**：`tests/test_features_023_fusion.py`（9 项：融合桥、表情/动作、viseme 口型、TTS 接管、角色切换、Live2DCompanion 自动融合、助手命令）与 `tests/test_features_023_qinglong.py`（4 项：真人比例/青龙配色、面部图集青玉虹膜、软件 3D 渲染、数字人角色更新）全部通过；回归 `test_live2d_actions.py + test_features_018.py + test_pet_010.py` 共 50 项通过。
- **诚实边界**：这是纯代码程序化 3D 网格 + 程序化面部贴图的「真人方向」升级（写实比例与五官，但仍保留小龙女的龙角/鳍耳/尾巴与低模渲染风格），不是照片级扫描模型或神经网络生成式 3D 数字人；GL 后端在支持的显卡上会比软件光栅更平滑。

## 0.22.0 更新：多模态自研超模型 + 扩展语料 + Copilot 全模型蒸馏 + DeepSeek 网页版教师

**自研超模型多模态与语料扩展**

- **扩展语料（`amika_ng/selfmodel/corpus_ext.py`）**：新增 301 条原创扩展语料（15 语种 × 10 类意图的多语言对 160 条、4 类图像条件 × 多问法的多模态对 98 条、商业/LaTeX/系统控制/多模态/自研模型领域对 43 条），与种子 133 条合计 434 条对话；增强后训练样本 670、验证 180。`corpus_stats()` 与 `model.meta.json` 会记录语料构成、`multimodal=true`、`modalities=["text","image_condition"]`。
- **模型升级**：内置自研权重重新训练 1000 步（d_model=96、2 层、4 头、d_ff=240、max_seq=160、词表 860），参数量 248,928，验证损失 0.4042（0.21.0 旧权重 117,568 参数 / 词表 680 / val_loss 0.0509）。新权重位于 `amika_ng/selfmodel/builtin/` 与 `data/supermodel/`。
- **多模态视觉条件融合（`amika_ng/selfmodel/multimodal.py`）**：OpenAI 多模态消息（`image_url` / `image` / `input_image` / `image_path` / `images`）先由自研 `vision_engine` 分析，再压成稳定条件 token（`[图像:<kind>|<宽>x<高>|行:<行数>|文:<文字系统>|色:<主色>|信:<置信度>|OCR:<文本>]`），与用户问题融合后送入自研 Transformer：`SelfModelBackend.chat`、`SuperModelBackend.chat`（`raw.multimodal=true`、`raw.image_condition`、`raw.model_reply`）、CLI `selfmodel chat --image` 均已接通。
- **实测与边界**：内置权重对空白图、线稿图、照片类测试图在 `请识别这张图片` 下能给出对应类别回答；文字测试图能识别为文字图片，但小模型会误判行数/文字系统（诚实说明：这是 25 万参数级轻量自研模型，不是百亿参数多模态大模型；复杂图片请把教师模型蒸馏结果继续喂给它，或改用更大的神经核档位）。
- **测试**：`tests/test_features_022.py` 19 项通过（语料统计、多模态条件/融合、四类测试图、内置权重元数据、自研后端与超模型融合）。

**教师蒸馏：Microsoft Copilot 全部模型选项 + DeepSeek 网页版**

- **Copilot 教师**：`selfmodel distill --teacher copilot --teacher-model <模型>` 支持截图中的全部选项：`auto`（自动）、`claude-sonnet-5.5`、`claude-opus-5.5`、`claude-fable-5`（支持 `--teacher-thinking low/medium/high/xhigh/max`）、`gpt-6.2-sol`、`gpt-6.1-sol`；`amika_ng/backends/copilot_direct.py` 的 `chat()` 现支持单次请求覆盖模型/思考强度，`teacher.py` 记录教师来源元数据（provider/model/tone/scenario/thinking_level）并写入蒸馏报告。
- **DeepSeek 网页版教师（自研非官方客户端，`amika_ng/backends/deepseek_web.py` + `deepseek_pow.py`）**：把 `chat.deepseek.com` 封装成类似 API 的 AmikaNG 后端（`type: deepseek_web`），支持 `deepseek-web-chat`（快速模式）与 `deepseek-web-reasoner`（深度思考）；自动完成会话创建、DeepSeekHashV1 PoW（随包 26KB 官方 WASM + Node 快速求解，无 Node 时纯 Python Keccak-f23 后备）、SSE JSON patch 流解析、临时会话清理。登录态使用浏览器 LocalStorage 的 `userToken`：`amika-ng dsweb token "<userToken>"`（本机已从 Edge 登录态自动接入并验证真实对话返回「连通成功」，令牌不写入日志/不展示）。
- **DeepSeek 自动重新登录（`amika_ng/backends/deepseek_login.py`）**：网页版没有刷新令牌接口，登录态只能靠浏览器会话续。这里用一个**持久化浏览器档案**（Playwright persistent context，默认 `data/deepseek-profile`，直接驱动本机已装的 Edge/Chrome，不额外下载 Chromium）当登录态保险箱：
  0. **零交互**：直接扫本机日常 Edge/Chrome（含本档案）的 LocalStorage leveldb，抠出 `chat.deepseek.com` 的 `userToken`——用户在平时用的浏览器里登录着，网关就不用开浏览器；扫描范围还包括**豆包内置浏览器的档案**（`%LOCALAPPDATA%\DoubaoWork\User Data\aha\users\*\profile*\Local Storage\leveldb`），并额外直抽引号内 60~90 位长串做候选，因为 Chromium 的 leveldb 数据块是 Snappy 压缩的、键名 `userToken` 常被压碎；每个候选都会先打 `/api/v0/users/current` 校验，只有 `code=0` 才写回配置；
  1. 令牌缺失/被判失效时，自动用该档案打开 `chat.deepseek.com` 读 `localStorage.userToken`（档案 cookie 还在就完全无交互，重启、换 IP 都不用重登），档案里若是过期令牌会立即清掉；
  2. 档案也过期但配置里有账号（`providers['deepseek-web'].email` / `password`，或环境变量 `DEEPSEEK_EMAIL` / `DEEPSEEK_PASSWORD`），就自动填表点登录后再取令牌；
  3. 需要短信/滑块时抛明确提示，跑一次 `amika-ng dsweb login` 有头浏览器人工登录，登录态落进同一档案，之后就一直是第 1/2 步自动续。

  所有候选令牌都会先打 `GET /api/v0/users/current` 做真伪校验（2 秒、无副作用），只有 `code=0` 才写回 `token_file` 与 `config.json`，避免把过期令牌反复顶上去。
  新令牌会写回 `token_file` 与 `config.json`（`providers['deepseek-web'].token`），`_ensure_token()` 在每次请求前兜底、遇到 `INVALID_TOKEN` 再强制续登一次并重试同一条请求（只重试一次，不换通道）。
  相关配置：`auto_login`（默认 true）、`profile_dir`、`browser_channel`（`msedge`/`chrome`）、`login_url`。
- **命令速查**：
  - `amika-ng dsweb login`：首次/换机时人工登录一次（有头），之后自动续；
  - `amika-ng dsweb relogin`：无头自动续登并写回令牌（可放定时任务）；
  - `amika-ng selfmodel teachers [--teacher copilot|deepseek-web]` 查看全部教师与模型选项；
  - `amika-ng selfmodel distill --teacher copilot --teacher-model claude-opus-5.5 --topics "图文识别,定价策略" --pairs 3`（需先 `amika-ng copilot login` 登录微软账号；本机当前 Copilot 尚未登录）；
  - `amika-ng selfmodel distill --teacher deepseek-web --teacher-model deepseek-web-reasoner --topics "现金流管理" --pairs 3`（已实测 dry-run：synthesized=1、new_pairs=1、errors=[]）；
  - `amika-ng dsweb status|models|chat --model deepseek-web-reasoner "问题"`；或在 `providers` 中把 `deepseek-web` 的 `enabled` 设为 `true`，即可通过现有 OpenAI 兼容网关/路由把它当教师 API 调用。
- **测试**：`tests/test_features_022_teachers.py` 21 项通过（PoW 双求解器与已知挑战、DeepSeek 网页后端全流程 mock、流式、错误信封、路由器识别、Copilot 六模型/思考强度/别名、蒸馏教师接线）；回归 `test_features_022.py + test_features_022_teachers.py + test_copilot_models.py + test_features_021.py` 共 103 项通过，`test_selfmodel_011.py + test_distill_books_013.py + test_copilot_edge.py` 共 99 项通过。

## 0.21.0 更新：Amika-Super 自研超模型 + 系统控制中心

**Amika-Super 自研超模型（去除对其它本地大模型的依赖）**

- 新增 `amika_ng/supermode.py`，`ProviderRouter` 新增 `amika_super` 后端类型；`config.example.json` / `config.json` 已默认切换为 `amika-super` 唯一本地推理后端，`local_llama` 自动关闭，不再要求 GGUF / llama.cpp / Ollama。
- **自动探测硬件 → 自动档位**：`amika-ng super detect` 探测 CPU 线程、内存、独显显存、NPU、磁盘与 NumPy；按结果自动选择 `lite / nano / micro / standard / pro / ultra` 六档（内存/显存不足或没有 NumPy 时自动降级，任何配置都能安装）。
- **自动安装 / 换盘**：`amika-ng super install`（或首次启动后端自动补全）复制随程序分发的内置自研权重到 `data/supermodel`，写入 `profile.json`，经磁盘守卫在目标盘空间不足时自动换盘；bootstrap 启用自研超模型后不再强制下载 llama.cpp 与 GGUF。
- **内置神经核 + Lite 后备**：有 NumPy 用原创内置 Transformer 神经核（neural）；没有 NumPy / 极低配自动使用纯 Python Lite 内核（内置原创对话检索 + 安全算术），不会因缺依赖而无法启动。
- **诚实边界**：内置神经核是随程序分发的原创 11.7 万参数小模型；`nano…ultra` 的参数量是本机可承载的扩展画像估算（供后续放量训练/蒸馏规划），并非已经训练出百亿/千亿参数权重。若要达到真正大模型能力，仍需继续扩充语料、蒸馏与训练，当前不伪造这一指标。

**系统控制中心（控制电脑 / 操作操作系统）**

- 新增 `amika_ng/syscontrol.py`（纯标准库、Windows / macOS / Linux 全平台）：`info`、`list_processes`、`kill_process`、`run_command`、`open`、`launch`、`clipboard`、`volume`、`brightness`、`power`（锁屏/睡眠/休眠/关机/重启/注销）、`service`（查询/启停服务）。
- CLI：`amika-ng sysctrl info|list_processes|open|launch|clipboard|volume|brightness|power|service|run_command`（别名 `amika-ng pc`）；危险动作必须加 `--confirm`，`--dry-run` 只返回将执行的命令。
- 助手：`/电脑`（系统信息与用法）、`/电脑 进程`、`/电脑 打开 <路径/网址>`、`/电脑 音量 30`、`/电脑 锁屏`、`/电脑 关机 确认` 等；Agent 工具注册 `system_control`。
- 安全：`system_control.enabled` 总开关；任意系统命令默认关闭（`allow_shell=false`），开启后还需 `confirm=true`；关机/重启/睡眠/休眠/注销、结束进程、服务启停均需 `confirm=true`；拒绝结束 AmikaNG 自身进程。`volume` 在 Windows 通过多媒体键分步调节（约 ±2% 误差）；`brightness` 在外接显示器/未安装 brightness 工具时返回明确错误。

**自研 LaTeX 排版引擎（参考 LaTeX 思想原创实现，无需 TeX Live）**

- 新增 `amika_ng/latex_engine.py`（纯标准库）：自带 LaTeX 数学子集词法/语法解析与盒模型排版，支持 `\frac`、`\sqrt[n]{}`、上下标 `^`/`_`、`\sum`/`\prod`/`\int`（上下限）、`\left...\right`、希腊字母与常用运算符/关系符、`\text{}`/`\mathrm{}`/`\mathbf{}`、`matrix/pmatrix/bmatrix/vmatrix/cases` 矩阵与分段函数，可任意嵌套。
- **公式 → 矢量 SVG**：`render_math_svg()` 输出可缩放 SVG（分式横线、根号路径、上下标偏移、大型运算符上下限、矩阵括号均为矢量绘制），不依赖 KaTeX/MathJax/浏览器/网络。
- **文档编译**：`render_document_html()` / `compile_document()` 支持 LaTeX 子集（`\title/\author/\date/\maketitle`、`\section/\subsection`、`\textbf/\textit/\emph/\underline/\texttt`、`itemize/enumerate/equation/align/center/quote/tabular`）以及 Markdown + `$...$`/`$$...$$` 数学，输出独立 HTML（含内联 CSS，公式内嵌 SVG，可打印）。
- CLI：`amika-ng latex math "<公式>" --out f.svg`、`amika-ng latex compile doc.tex --out doc.html`、`amika-ng latex demo`。
- 助手：`/公式 <LaTeX>` 渲染公式 SVG、`/排版 <文件或文本>` 编译 HTML（落入 `data/latex/`）；Agent 工具注册 `latex_math`、`latex_compile`。
- **诚实边界**：这是参考 LaTeX 排版思想的自研常用子集引擎，不是完整 TeX 发行版；不支持 TikZ、自定义宏包、任意字体嵌入与复杂断行算法；复杂论文仍建议用 TeX Live 做最终排版校验。

**自研图文视觉引擎（空白图 / 文字图 / 绘画 / 照片识别）**

- 新增 `amika_ng/vision_engine.py`（纯标准库核心）：自研解码 PNG（非隔行 1/2/4/8/16 位）、BMP（24/32/8 位）、GIF（首帧 LZW）、PPM/P5/P6、JPEG Baseline；渐进式 JPEG/特殊格式可选回退 Pillow，未安装时明确报错。
- **图像理解**：识别空白图（白/黑/纯色/透明）、文字图片/文档截图（文字行数、文字区域、墨色密度）、绘画/线稿/插画（色块简洁、边缘特征）、照片（颜色熵与色彩过渡），返回分类、置信度、可解释统计与中文描述。
- **多语言 OCR 选项**：自动检测文字系统（Han/Latin/Cyrillic/Arabic/Devanagari/Thai 等）；本机若安装 Tesseract 则自动使用已装语言包识别文字（可用 `vision.ocr_langs` 或 `AMIKA_OCR_LANGS` 指定），未安装则跳过 OCR 并如实标注 `ocr_available=false`。
- **接线**：Amika-Super 后端 `chat()` 兼容 OpenAI 多模态消息（`image_url`/`image`/`input_image`/`image_path`、URL、data URL/base64），检测到图片自动返回图文识别结果并带 `raw.vision` 元数据；CLI `amika-ng vision --image <路径>`；助手 `/识图 <路径|URL|data:...>`；Agent 工具 `image_analyze`。
- **诚实边界**：这是自研统计视觉引擎，不是百亿参数视觉大模型；能可靠区分常见图片类别、定位文字区域并做可选 OCR，但复杂场景语义问答、细粒度物体识别仍有限，不伪造识别结果。

**多语言文本支持（非图片文本）**

- 新增 `amika_ng/multilang.py`（纯标准库）：识别 25+ 语种（中/英/俄/乌/日/韩/阿拉伯/波斯/希伯来/印地/孟加拉/泰/法/德/西/葡/意/土/越/波兰/荷兰/印尼/马来/哈萨克/希腊/瑞典/捷克/罗马尼亚/匈牙利/芬兰等），支持文字系统检测、Unicode NFC 归一化、分句、分词（CJK 单字/双字与拉丁词）、字符/词/句/行统计、RTL 判定。
- **Amika-Super 多语言回复**：Lite 内核按用户语言自动返回对应语言模板（中/英/俄/日/韩/法/德/西/葡/意/阿等），非中文不再硬走中文检索语料；提供 `language_prompt()` 供对话提示层使用。
- **LaTeX 多语言排版**：文档编译按段落/标题自动检测 RTL（阿拉伯/波斯/希伯来）并输出 `dir="rtl"`，其余用 `unicode-bidi:plaintext` 与容器 `dir="auto"`；字体栈覆盖 CJK/阿拉伯/希伯来/天城文/泰文/Cyrillic/Latin，并返回 `scripts` 统计。
- **接线**：CLI `amika-ng lang <文本>` 或 `lang --in 文件`；助手 `/语言 <文本>`；界面多语言沿用既有 i18n。
- **诚实边界**：语言识别是启发式统计（短文本/混杂文本可能判为近似语种）；内置神经核语料仍以中文为主，多语言生成目前以模板与提示层为主，尚未训练成真正的多语大模型。

**主动做生意（商业技能 + 主动经营引擎）**

- 新增 `amika_ng/business_proactive.py`（纯标准库）：读取经营台账 SQLite，主动扫描 7 类信号——低库存（按近 30 天销量与覆盖天数算补货量与采购预算）、逾期应收（生成催款话术）、低毛利/价格倒挂（调价建议）、热销/滞销（营销文案）、久未下单客户（回访/复购话术）、现金流预警/负净利、冷启动（无数据时给选品→首客→首单→复购清单）。
- **日报与草稿落盘**：`plan_YYYYMMDD_HHMMSS.md`、`drafts/*.md`、`journal.jsonl` 写入 `business.proactive.plan_dir`（默认 `data/business/proactive`），可用 `format_plan()` 直接阅读。
- **安全门禁**：默认只生成计划与草稿；自动补货必须同时满足 `execute=True` + `confirm=True` + `business.proactive.auto_restock=true`，补货后记库存并写进货支出，不联网发帖、不自动扣款。
- **8 个商业经营技能包**（`amika_ng/coding_skills_pack/skills/business/`）：`proactive-business-ops`（主动经营）、`business-pricing-margin`（定价毛利）、`sales-prospecting`（获客销售）、`customer-followup-retention`（客户回访复购）、`inventory-cashflow-control`（库存现金流）、`business-plan-fundraising`（BP/融资）、`contract-negotiation`（谈判合同）、`marketing-growth`（营销增长）；分类标签“商业经营”，支持 `/技能` 与触发词自动匹配。
- **接线**：助手 `/主动生意`、`/生意 主动`；CLI `amika-ng business proactive`（只扫描）、`business autopilot [--execute --confirm]`（生成日报并可选执行安全补货）；Agent 工具 `business_proactive`（action=scan/plan/autopilot）。
- **测试**：`tests/test_features_021.py` 共 **55 项通过**（含多语言 12 语种、四类图像分类、多模态聊天、主动经营扫描/冷启动/日报落盘/安全门禁、商业技能加载、CLI 新命令等）；相关回归 `test_coding_skills/test_features_020/test_features_015/test_openai_compat/test_router_gateway` 共 **82 项通过**。

## 0.20.0 更新：上网学习 + 自写代码（selfcode.py）

**能做什么**

- **上网学习**：`amika-ng selfcode learn <网址或主题>` 抓取公开网页 / Python 官方文档，提取正文、`<pre><code>` 与 Markdown 代码块，写入本地经验库 `data/selfcode/lessons.json`（按 URL 去重、记录来源与时间）；DuckDuckGo HTML 搜索不可用时自动回退到 Python 官方文档索引。
- **自写代码**：`amika-ng selfcode write "写一个排序和去重工具" --run` 根据任务关键词匹配内置模板（排序/去重/JSON 读写/HTTP 服务/网页抓取/磁盘统计/重试/缓存/CLI/CSV/词频/随机口令/时间/通用入口，可组合最多 3 个），并参考刚学到的网页经验合成模块；支持 Python、Bash、JavaScript 骨架。
- **自校验与沙箱**：生成后做 `ast.parse` + `compile` 校验；`--run` 只能在 `data/selfcode/generated/` 沙箱目录内以 `python -I` 隔离子进程运行（默认超时 6 秒）；网页学到的代码只作为**注释参考**嵌入，绝不执行陌生来源代码，也不自动修改 `amika_ng` 核心源码。
- **安全边界**：默认只允许 http/https 公网地址，拒绝回环/私有网段/`file://`（防 SSRF）；页面 512 KB 上限；搜索/抓取失败会明确报错而不是伪造来源。
- **对话入口**：`/学习 <网址或主题>`、`/自写 <任务>`（含"运行/测试"会在沙箱试跑）。
- **CLI**：`amika-ng selfcode learn|write|run|list|status`；配置 `selfcode.state_dir`（默认 `data/selfcode`）。
- **测试**：`tests/test_features_020.py`（9 项：SSRF 拦截、HTML/Markdown 提取、学习去重、模板生成、沙箱限制与运行、CLI 解析）。

## 0.19.0 更新：跨平台自维护 + 自研安全中心 + 自动升级迭代（selfmaint.py）

**1. 跨平台自维护（借鉴 OSSEC/Wazuh FIM、Lynis/OpenSCAP、fail2ban、unattended-upgrades 的能力划分，代码纯标准库自研）**

- `amika-ng maintain check`：环境体检（Python 版本、系统/架构、磁盘剩余、内存占用、核心模块、配置 JSON、数据目录可写）。
- `amika-ng maintain auto [--updates] [--apply]`：自维护闭环（体检 + 完整性校验 + 轻量安全审计 + 可选升级检查/应用 + 自动修复目录 + 写报告 `data/selfmaint/selfcheck.json`）。
- `maintain clean [--days N] [--apply]`：只清理 Amika 自有临时目录（`data/selfmaint/tmp`、`data/temp`、`tmp`）中过期普通文件，不跟随符号链接。
- `maintain repair [--apply]`、`maintain backup`（zip 备份源码/配置/小数据，自动跳过大模型/安装包，输出 SHA-256）、`maintain history`。
- 跨平台：Windows/POSIX 自适应（内存读取：Windows `ctypes` GlobalMemoryStatusEx、Linux `/proc/meminfo`、macOS `sysconf`；权限：POSIX chmod，Windows 说明 NTFS ACL）。

**2. 自研安全中心**

- `amika-ng security baseline`：为 `amika_ng/` 下源码/配置生成 SHA-256 完整性基线（FIM）；`security integrity` 校验被修改/缺失/新增文件。
- `amika-ng security audit [--deep]`：整合完整性、配置/状态文件权限（POSIX 组/其他用户可读会告警）、敏感配置说明（HA token、更新源、短口令、局域网监听）、监听端口提示、`--deep` 时启用轻量特征扫描。
- `amika-ng security scan [路径]`：自研启发式规则（EICAR 测试串、PowerShell `-EncodedCommand`、`curl|sh`、`/dev/tcp` 反弹、`nc -e`、`rm -rf /`、data/tmp 下可执行文件、双扩展名伪装）——**是轻量提示，不是完整杀毒引擎**。
- `amika-ng security harden [--apply]`：建立基线、收紧 POSIX 目录 700、修复目录结构；防火墙只给建议，不擅自改系统规则。
- Web/PWA：参考 fail2ban 增加访问口令失败限速（同一 IP 5 分钟内失败 8 次 → 429 限速）。

**3. 自动升级迭代（防供应链篡改 + 可回滚）**

- 更新清单 JSON：`{"version":"0.21.0","url":"https://.../AmikaNG-0.21.0.zip","sha256":"<64位>","notes":"...","signature":"<可选 HMAC>"}`；配置 `update.feed_url` / `update.signing_key`（或环境变量 `AMIKA_UPDATE_FEED` / `AMIKA_UPDATE_KEY`）。
- `amika-ng update status|check|download|apply|rollback|auto [--apply]`：检查版本 → 校验 HMAC-SHA256 清单签名（配置密钥时）→ 下载并**强制校验 SHA-256（缺失/不匹配直接拒绝）**→ 安全解压（拒绝 `..`/绝对路径/符号链接/解压炸弹）→ 备份当前 `amika_ng` → 原子替换 → 重启生效；失败或手动 `rollback` 可恢复上一版本；拒绝降级。
- **诚实边界**：不会偷偷联网升级；只有显式执行 `update ...` 或 `maintain auto --updates` 才访问更新源；官方发布源尚未托管时需自行提供清单与安装包；当前仅替换 `amika_ng` 包目录，`.exe` 安装器本体升级需下载新安装包覆盖安装。

**4. 对话入口**：`/维护`（或 `/维护 auto|清理|备份`）、`/安全`（或 `/安全 完整性|扫描|加固`）、`/升级`（或 `/升级 应用|下载|回滚|状态`）。

**5. 配置示例**：`config.example.json` 新增 `update`、`selfmaint`、`selfcode` 段。

- **测试**：`tests/test_features_019.py`（15 项 + 1 子项：环境/指标、清理、备份、威胁规则、完整性篡改、权限/端口/审计、自维护闭环、更新签名/SHA-256/恶意包/降级/tar.gz/回滚、CLI 解析、Web 口令限速）。

## 0.18.0 更新：自研数字人 Canvas UI + 类 Home Assistant 智能家居

**1. 自研数字人引擎（`amika_ng/digitalhuman.py`，借鉴 Open-LLM-VTuber / Live2D / SadTalker / Fay 等开源数字人的交互思路，纯标准库自研）**

- 3 个角色：`longnv`（艾米卡·龙女助手）、`professional`（凌）、`fairy`（露娜），各带配色、声线参数、问候语与人格提示；`config.json → ui.character` 切换。
- 7 种情绪（neutral/happy/sad/angry/surprised/shy/thinking）：关键词 + 否定词 + 标点/emoji 规则推理并给出强度；`/api/chat` 返回 `emotion`、`emotion_label`、`intensity`、`visemes`、`duration_ms`、`speech_text`。
- 口型：`viseme_sequence()` 输出 a/e/i/o/u/m/f/c/rest（拉丁、西里尔元音映射；中文按字码确定性近似变化）；`lip_sync()` 中文 3.8 字/秒估算朗读时长。
- Web UI（`webui.py`）升级：Canvas 角色绘制（眨眼、呼吸漂浮、视线跟随鼠标/触摸、摸头脸红+爱心、情绪表情粒子、说话口型同步）、`speechSynthesis` 朗读（可开关）、`webkitSpeechRecognition` 语音输入（浏览器支持时）、角色切换按钮；保留移动端 PWA 与上传。
- 对话：`/数字人` 查看角色库与情绪/口型预览；CLI：`amika-ng avatar list|preview`。

**2. 类 Home Assistant 智能家居（`amika_ng/smarthome.py`，纯标准库自研）**

- **局域网发现**：ARP 表（Windows `arp -a` / macOS `arp -an` / Linux `/proc/net/arp`）+ SSDP/UPnP（239.255.255.250:1900）+ mDNS（`_hap`/`_http`/`_googlecast`/`_miio`/`_shelly`/`_esphomelib`/`_airplay`/`_printer`）+ 私有网段并发 TCP 扫描与 HTTP 指纹（Tasmota / Shelly Gen1&2 / Hue Bridge / Home Assistant 首页）。
- **安全边界**：只允许私有/回环/链路本地地址；CIDR 一次最多 1024 个地址；拒绝公网网段；所有发现需用户显式触发（CLI `/家居 扫描` 或面板按钮），不后台偷偷扫描。
- **Home Assistant 接入**：`config.json → smarthome.ha_url / ha_token`（或环境变量 `AMIKA_HA_URL` / `AMIKA_HA_TOKEN`），REST `/api/config`、`/api/states`、`/api/services`；实体转统一设备（`ha:<entity_id>`），支持灯/开关/风扇/空调/窗帘/门锁/影音等动作映射（开/关/切换/亮度/温度/位置/播放暂停等）。
- **直控协议**：Tasmota（`/cm?cmnd=Power ON|OFF|TOGGLE`）、Shelly Gen1/Gen2、Philips Hue（配置 `smarthome.hue.bridge/username` 或 `AMIKA_HUE_BRIDGE/AMIKA_HUE_USERNAME`）、Yeelight TCP 55443；注册表 `data/smarthome_devices.json`（读取时自动合并 `config.smarthome.devices` 手动设备）。
- **入口**：`amika-ng smarthome discover [--scan] [--subnet 192.168.1.0/24] | list | control <设备名或id> <on|off|toggle|...> | ha status|sync`；对话 `/家居`、`/家居 扫描`、`/家居 深扫`、`/家居 开 客厅插座`、`/家居 关 <设备>`、`/家居 HA 同步`；Web UI 右上角「⌂ 家居」面板（扫描/深扫/同步 HA/开关/亮度/窗帘控制）。
- **诚实边界**：不是 Home Assistant 的替代品，不实现 Zigbee/Matter/HomeKit 原生协议；只覆盖常见 HTTP/TCP 可直控设备与 HA 已接入实体；未在真实 Hue/Shelly/Tasmota 硬件上实机验证（测试使用本地模拟 HTTP 设备与本地 UDP 包）。
- **测试**：`tests/test_features_018.py`（18 项：情绪/口型/角色、ARP/SSDP/mDNS/HA 服务映射、本地模拟设备发现与直控、HA REST、Web 端点与助手命令）。

## 0.17.0 更新：iOS / iPadOS 支持 + 移动端 Web/PWA

**1. iOS 平台识别与安装指南（`amika_ng/platforms.py`）**

- `detect_platform()` 新增 `ios`：识别 `sys.platform == "ios"`、`AMIKA_IOS=1`、`SIMULATOR_UDID` / `IPHONEOS_DEPLOYMENT_TARGET`、iOS App 容器 `HOME`；`normalize_arch()` 把 `iPhone15,2` / `iPad…` 等机型名归一化为 `arm64`；产物标签 `ios-arm64`，包格式 `ipa`。
- 能力矩阵新增 **iOS 列**：核心/生成/商业/技能/存储/NPU/附件/科研/网关 → `✔ 终端`（a-Shell / Pythonista 纯 Python 运行）；图形界面 → `✔ Web/PWA`（Safari 添加到主屏幕）；本机软件/托盘/3D 桌宠/本机 GGUF/离线 ASR → `—`（iOS 沙盒限制，如实标注）。
- `amika-ng platform guide` 在 iOS 上给出三种安装方式；助手 `/手机`（`/ios` `/web` `/pwa`）直接返回手机访问步骤。

**2. 移动端 Web / PWA 服务（`amika_ng/webui.py`，纯标准库）**

- `amika-ng web`（默认 `127.0.0.1:8765`）、`amika-ng web --lan`（监听 `0.0.0.0` 并打印局域网地址，未设 `--token` 时自动生成随机口令）、`--port` `--token` `--open` `--verbose`。
- 手机优先界面：自绘龙女 SVG 头像 + 气泡对话 + 快捷指令（`/平台 /npu /软件 /生成 /生意 /技能`）+ 底部输入栏；PWA 元数据（`manifest.webmanifest`、`apple-mobile-web-app-capable`、`apple-touch-icon`、Service Worker、纯 Python 生成的 PNG 图标），Safari「添加到主屏幕」/ Chrome「安装应用」后全屏运行。
- 上传：`POST /api/upload` 支持 `multipart/form-data`（相册照片、文件 App 文档、任意格式）与原始字节，写入 AmikaNG 附件库并复用磁盘探测自动换盘；`/api/chat` 复用 `PetAssistant` 全部指令，未配置大模型时给出本地兜底说明；`/api/status` 返回平台、NPU 规划与存储概要；`/api/attachments` 列出最近附件。
- 鉴权：设置 `--token` 后所有 `/api/*` 需 URL `?token=` / `X-Amika-Token` / `Authorization: Bearer`（常量时间比较），避免同网段未授权访问。

**3. iOS 本机与原生打包（`packaging/ios/`）**

| 方式 | 条件 | 说明 |
|---|---|---|
| Web/PWA（推荐） | 一台运行 `amika-ng web --lan` 的电脑 | Safari 打开 →「分享」→「添加到主屏幕」，无需开发者账号 |
| `install-ios.sh` | 仅 iPhone/iPad + App Store 免费 a-Shell | 自动探测同目录 wheel（`pip --user`）或离线复制源码到 `~/Documents/amika-ng-src`，生成 `~/bin/amika-ng` 启动器；支持 `--prefix` `--uninstall` `--force` |
| `build_ios.sh` + `briefcase.toml.example` | macOS + Xcode + Apple Developer Program | 用 BeeWare Briefcase 生成 Xcode 工程，可按 Team ID `xcodebuild archive`；**本机无 macOS/Xcode，未实际签名生成 .ipa** |

**4. iOS NPU（`amika_ng/npu.py`）**

- Apple 厂商 `platforms` 增加 `ios`；iOS 探测为 `apple` + `platform=ios`（A 系列 / M 系列芯片）；`coreml` 运行时保留在 iOS 上，ONNX Runtime EP 为 `CoreMLExecutionProvider`，`provider_options={"ModelFormat":"NeuralNetwork","MLComputeUnits":"ALL"}`。
- 如实边界：`CoreML.framework` 是 iOS 系统框架，但 a-Shell/PWA 内的 Python 不能直接调用；`runtime_status("coreml")` 在 iOS 上仅当原生 Xcode 宿主设置 `AMIKA_IOS_NATIVE=1` 或存在 `coremltools`/`coremlcompiler` 时才标记原生可用，否则自动回退自研 `purepy` INT8 微内核（可在 a-Shell 实机运行）。

**5. 其他**

- `storage.py`：iOS 沙盒下枚举 `~`、`~/Documents`、`~/Library`、当前目录作为可写存储根（无 `/proc/mounts`）。
- `cli.py`：新增 `web` 子命令；iOS 上 `amika-ng ui` 自动提示并进入终端对话（Tkinter 不可用）。
- 测试：`tests/test_features_017.py`；版本号 `0.20.0`。

## 0.16.0 更新：全平台安装（Linux 全发行版 / macOS / Android / ARM / Windows 11 商店 MSIX）

**1. 平台探测与能力矩阵（`amika_ng/platforms.py`）**

- `detect_platform()`：识别 Windows / macOS / Linux（解析 `/etc/os-release` 得出发行版、版本、包管理器 apt/dnf/pacman/zypper/apk/pkg/brew/xbps/eopkg、原生包格式） / Android / Termux；`normalize_arch()` 归一化 x86_64、x86、arm64、armv7、riscv64、ppc64le、loongarch64、s390x。
- 命令：`amika-ng platform [info|matrix|guide] [--json]`；助手内 `/平台` 同样可用。
- 能力矩阵与安装指南内置，任何平台都能自查“我支持什么、怎么装”。

**2. 跨平台界面（`amika_ng/crossui.py`）**

- `amika-ng ui`：Tkinter 自绘龙女窗口（眨眼/说话口型/摸头脸红），对话、快捷指令按钮、上传文件按钮（`tkinter.filedialog`），复用 PetAssistant 全部指令（`/软件 /生成 /生意 /账本 /技能 /平台`）。
- `amika-ng ui --console`：终端交互助手，用于服务器/SSH/Android Termux 等无 Tk 环境；无 AI 后端时仍可直接执行本地指令并给出兜底说明。
- Windows 上 `amika-ng ui` 仍优先原生 3D 桌宠（`--tk` 可强制 Tk 窗口）；无 Tk 自动回退终端。

**3. 磁盘/软件模块跨平台（0.14/0.15 能力的延伸）**

- `storage.py`：磁盘探测新增 POSIX 分支（Linux 读 `/proc/mounts`；macOS 用 `/` 与 `/Volumes/*`；Android 额外识别 `/storage/emulated/0`、`/sdcard`、`$EXTERNAL_STORAGE`、`/data`），容量不足换盘逻辑在 macOS/Linux/Android 同样生效。
- `localapps.py`：Linux 扫描 `/usr/share/applications`、`~/.local/share/applications`、snap/flatpak/`$PREFIX/share/applications` 与 PATH；macOS 扫描 `/Applications`、`~/Applications`、`/System/Applications`（plistlib 解析）；内置 22 项 POSIX 软件目录（GIMP/Inkscape/Blender/Krita/LibreOffice/FFmpeg/VLC/OBS/Audacity/KDEnlive/7zip/Git/Vim/VS Code/Firefox/Chromium/…含各包管理器包名）；安装走 apt/dnf/pacman/zypper/apk/pkg/brew/xbps/eopkg，支持 `sudo -n`/`doas -n` 与 root；打开文件用 `termux-open`/`open`/`xdg-open`。

**4. 安装产物与打包脚本（`packaging/`）**

| 平台 | 方式 | 产物/脚本 |
|---|---|---|
| Debian/Ubuntu/Kali/Mint/树莓派系统 | `.deb` | `packaging/linux/build_deb.sh` → `AmikaNG-0.20.0-linux-<arch>.deb`（自动适配 amd64/arm64/armhf） |
| Fedora/RHEL/CentOS/Rocky/Alma/openSUSE | `.rpm` | `packaging/linux/build_rpm.sh` + `amika-ng.spec.in`（无 rpmbuild 时产出 spec 与源码包） |
| Arch/Manjaro/EndeavourOS | pacman | `packaging/linux/PKGBUILD`（`makepkg -si`） |
| Alpine/postmarketOS | apk | `packaging/linux/APKBUILD`（`abuild -r`） |
| 其他（Void/Solus/Gentoo/NixOS/通用） | 源码安装 | `packaging/linux/install.sh` 或解压即用 `start.sh` |
| 跨平台通用包 | 轮子/压缩包 | `amika_ng-0.20.0-py3-none-any.whl`、`AmikaNG-0.20.0-universal.tar.gz/.zip` |
| macOS 11+（Intel/Apple Silicon） | .app/.pkg | `packaging/macos/install-macos.sh`、`build_pkg.sh` |
| Android（Termux，ARM/x86_64 模拟器） | 一键脚本/轮子 | `packaging/android/install-termux.sh`、`README.md` |
| Windows 11 / Microsoft Store | MSIX | `packaging/windows/msix/build_msix.ps1` + `AppxManifest.xml` + `make_assets.py` + `store-submission.md` |
| WinGet（可选） | yaml 清单 | `packaging/windows/winget/` |

**5. Amika 自研全平台 NPU 支持（`amika_ng/npu.py`，含手机 NPU）**

- 统一探测（纯标准库）：Windows 复用 PnP/硬件探测；Android 读 `getprop`（`ro.soc.manufacturer`/`ro.board.platform`/`ro.hardware`…）、`/dev` 节点（fastrpc/kgsl/mtk/davinci/rknpu）识别骁龙、天玑、Exynos、Tensor、麒麟、展锐等 SoC；macOS 识别 Apple Silicon → Apple Neural Engine（Core ML）；Linux 读 `/proc/device-tree/compatible`、`/sys/class/accel`、PCI 加速器（class 0x12 或已知 NPU vendor:device）、`/dev` 节点。支持 `AMIKA_NG_NPU_NAME`/`AMIKA_NG_NPU_VENDOR` 强制指定。
- 厂商覆盖：Qualcomm Hexagon(QNN/SNPE)、MediaTek APU(NeuroPilot)、Samsung Exynos(ENN)、Google Tensor/Edge TPU(LiteRT)、Huawei Ascend/Kirin(CANN/HiAI)、Apple ANE(Core ML)、Intel AI Boost(OpenVINO)、AMD Ryzen AI(XDNA/VitisAI)、Rockchip RKNPU(RKNN)、UNISOC、Horizon BPU、Cambricon MLU、Biren SUPA、Enflame TopsRider、HailoRT、Arm Ethos-U/ArmNN、Imagination PowerVR、VeriSilicon VIP、NXP eIQ、ST Edge AI、NVIDIA Jetson DLA/PVA，以及 Android NNAPI 通用入口（任意手机 NPU 由系统统一调度）。
- 统一规划：`plan_npu_inference()` 依次选择 厂商专用原生运行时 → 通用运行时（NNAPI/DirectML/ONNX Runtime）→ **自研 `purepy` INT8 微内核**；返回可直接对接 ONNX Runtime 的 EP 与 `provider_options`（OpenVINO `device_type=NPU`、QNN HTP、VitisAI config、CANN `npu:0`）。没有 NPU 硬件时如实报告并回退自研微内核，不假装硬件加速。
- **自研 NPU-IR / INT8 微内核**：`linear_int8`（对称量化 + 整数累加 + 定点重量化）、`matmul_int8`、`run_ir`（linear/relu/add/softmax 图执行）、`benchmark_purepy`；零依赖、纯 Python，在任意架构（含手机 Termux）都能运行。
- 命令：`amika-ng npu [detect|list|matrix|runtimes|plan|run|bench] [--json]`；助手内 `/npu`、`/npu matrix`。
- 边界：手机/PC 的真实 NPU 硬件加速取决于对应厂商驱动与运行时（QNN SDK、CANN、Core ML、NNAPI 系统库等）是否安装；本模块全部自研、不捆绑闭源 SDK，检测到即可接入，检测不到时由自研 purepy 微内核兜底。

**5. 诚实边界**

- macOS `.pkg` 的签名/公证、Android 原生 APK、Microsoft Store 正式上架分别需要 macOS 签名证书、Android SDK、微软 Partner Center 账号；0.20.0 交付可重复构建的包/脚本、MSIX 清单与完整上架步骤，Windows 安装包 `AmikaNG-Setup-0.20.0.exe` 照常提供。
- 3D 桌宠窗口仅 Windows；Linux/macOS 使用跨平台 Tk 窗口，Termux 使用终端助手。macOS/Linux 无 Tk 时自动回退终端。

## 0.15.0 更新：会用本机软件 + 自研生成内容 + 会做生意 + DSH 技能市场自研镜像

**1. 本机软件探测 / 启动 / 缺则自动安装（`amika_ng/localapps.py`）**

- 探测：Windows 注册表卸载表 / App Paths、PATH、常见安装目录 + 58 项内置目录（Office/WPS、Photoshop/GIMP/Inkscape/Blender、AutoCAD/FreeCAD、VS Code/PyCharm/Git、ffmpeg/VLC/OBS/剪映、7-Zip/WinRAR、微信/QQ/飞书、Chrome/Edge 等），统一返回 `{id,name,exe,version,category,source}`，缓存 24 小时。
- 别名解析：`excel/表格`、`ps`、`剪辑`、`图纸`、`word/文档` 等中文别名直接定位到本机已装软件；过滤 `.ico` 等非可执行文件与 `app/main` 这类通用名，避免误启动。
- 启动 / 打开：`launch_app("excel", files=["报表.xlsx"])` 带参数或文件启动；`open_target()` 用系统默认程序打开任意文件/目录/网址。
- 自动安装：没装的常用软件用 winget（或 choco）静默安装，装完刷新探测精确复查（只认 id/目录 exe 名，不做模糊匹配）；无安装器时给出明确获取方式。

```bash
amika-ng apps list                 # 本机已探测软件（--json / --filter / --category）
amika-ng apps doctor               # 内置目录覆盖、可用安装器
amika-ng apps search excel         # 查内置目录
amika-ng apps launch excel --file D:/报表.xlsx --dry-run
amika-ng apps install 7zip         # 自动安装并复查
```

**2. 自研内容生成器（`amika_ng/maker.py`）**

- 零依赖 OOXML 直写：DOCX（标题/段落/列表/表格）、XLSX（多工作表、表头样式、`=SUM()` 等公式）、PPTX（封面/要点/分页）；SVG 图表（柱状/条形/折线/饼图）；Markdown；HTML。PDF 用 reportlab，缺失时自动 pip 安装并注册中文字体（`msyh.ttc`/`simhei.ttf`）。
- 一句话需求 → 大模型规划为结构化 spec → 生成文件；离线模式可直接吃 Markdown 文本或「行/列」文本（xlsx）与数字序列（svg 图表），表格/图表完全离线也能出。
- 输出目录经磁盘守卫（空间不足自动换盘）。

```bash
amika-ng make docx "写一份一周工作总结"
amika-ng make xlsx "商品,数量\n奶茶,12\n咖啡,8" --offline --out D:/销售.xlsx
amika-ng make pptx "咖啡店创业路演 10 页" --out D:/路演.pptx
amika-ng make svg "月度销售柱状图 120 90 150" --offline
amika-ng make pdf "月度经营报告" --out D:/报告.pdf
```

**3. 会做生意（`amika_ng/business.py`）**

- 测算：盈亏平衡（件数/营业额、安全边际）、单位经济、定价（目标毛利率/加价率/佣金/税/竞品对比）、现金流预测（逐月、资金断裂月）、12 月财务预测（增长/毛利/固定成本/税）、TAM→SAM→SOM 市场测算。
- 工具：商业模式画布九宫格（带完整度与引导问题）、SWOT + 交叉策略（SO/WO/ST/WT）、8 套经营手册（定价、获客、复购、合同与收款、成本控制、跨境电商、融资路演、合规发票）。
- 商业计划书：模板/大模型润色两路，导出 md/docx/pdf/html。
- 经营台账（SQLite）：客户、商品与库存、订单（自动扣库存、赊账应收、毛利）、收支流水、经营报表（毛利率/净利率/热销商品/费用构成/月度趋势/应收）。
- 助手 `/生意 <需求>` 由商业顾问给可执行方案与测算，`/账本`、`/记账 收入|支出 金额 分类 备注` 现场记账。

```bash
amika-ng business breakeven --price 25 --cost 10 --fixed 9000
amika-ng business pricing --cost 10 --margin 60
amika-ng business cashflow --start-balance 10000 --inflows "8000,9000,10000" --outflows "12000,11000,9000"
amika-ng business canvas --data '{"name":"奶茶店","value_propositions":"好喝不贵"}'
amika-ng business plan 奶茶店创业计划 --data plan.json --format docx --out D:/BP.docx
amika-ng business ledger add-product A1 奶茶 --price 12 --cost 4 --stock 100
amika-ng business ledger sale 张三 A1:2
amika-ng business ledger report
```

**4. DSH 插件市场自研镜像（`amika_ng/plugin_hub.py`）**

- 自研访问 dsh-plugin.org 官方目录 API（中文目录实测 7966 条 verified 插件，11 大类：interface/session/memory/tools/agent/workflow/integration/model/dev/knowledge/fun），本地缓存 + 离线回退旧缓存；支持关键词/分类/排序检索、详情、统计。
- **11 大类全部映射到 AmikaNG 自研原生模块**（`hub cover` 可看完整对照表），不依赖 Node / DSH / npm 运行时。
- 技能型插件（仓库里含 `SKILL.md` 的）可一键吸收到自研技能库 `data/custom_skills/<slug>/SKILL.md`，被助手和工具 Agent 自动检索使用；**对通用 npm/JS 插件只读取其说明与能力定位，不下载也不执行任何 JS 代码**。

```bash
amika-ng hub stats                 # 目录统计（分类/校验/更新时间）
amika-ng hub search 记忆           # 搜索并给出 AmikaNG 原生对应能力
amika-ng hub cover                 # 11 大类→自研模块覆盖对照
amika-ng hub import-skill bloomtutor   # 吸收技能型插件
amika-ng hub skills                # 查看已吸收技能
```

**5. 助手指令与 Agent 工具接线**

- 助手：`/软件`、`/打开 <软件或路径>`、`/安装 <软件>`、`/生成 <docx|xlsx|pptx|pdf|svg|md|html> <需求>`、`/生意 <需求>`、`/账本`、`/记账 收入|支出 <金额> [分类] [备注]`、`/技能 <关键词>`、`/学 <插件>`、`/技能覆盖`。
- Agent 工具：`apps_list`、`app_launch`、`app_install`、`make_document`、`business_calc`、`ledger`、`hub_search`、`hub_cover`、`hub_import`。
- 自研与零第三方 win32：0.15.0 四个新模块只用 Python 标准库（`ctypes`/`winreg` 仅作为可选 Windows 系统接口，且缺省/非 Windows 自动降级），不引入 pywin32、comtypes、pywinauto 等任何第三方 win32 包；测试中新增 AST 静态扫描断言防回归。

## 0.14.0 更新：磁盘探测自动换盘 + 文件上传（附件库）

**1. 磁盘探测与自动换盘（`amika_ng/storage.py`）**

- `probe_disks()`：枚举本机可用盘符/挂载点，返回总容量、已用、剩余、使用率与可写状态（`--json` 可看明细）；`storage probe/status` 查看。
- `StorageGuard`：保存前检查目标路径所在盘剩余空间——低于 `storage.min_free_gb`（默认 2.0 GB）即判定不足，自动改存到其它盘：`<目标盘>:\AmikaNGData\<用途>\…`；候选盘优先 `storage.search_roots`（例如 `["D:\\", "E:\\"]`），否则按剩余空间从大到小；没有满足阈值的盘时兜底选择剩余 > `reserve_gb` 的盘；同盘空间充足不改动原路径；`AMIKA_STORAGE_GUARD=off` 或 `storage.enabled=false` 可关闭。
- 统一入口 `resolve_dir()` / `resolve_file()` 已接入：自研模型（`selfmodel`）、长文库（`longdoc`）、5000 本书库（`books`）、附件库（`attachments`）。
- 配置 `storage` 段：`enabled / min_free_gb / reserve_gb / fallback_root / search_roots`。

```bash
amika-ng storage probe            # 查看全部磁盘容量与剩余（可 --json）
amika-ng storage ensure D:/my/data --purpose books   # 预检路径；空间不足给出换盘后的实际保存位置
```

**2. 文件上传 / 附件库（`amika_ng/attachments.py`）**

- 支持类型：图片（png/jpg/webp/bmp/gif/svg/tif）、文档（txt/md/rst/csv/json/jsonl/py/js/ts/html/pdf/docx/xlsx/pptx/epub）、音频（wav/mp3/m4a/ogg/flac）、视频（mp4/mkv/mov/avi/webm）、压缩包（zip/rar/7z/tar/gz）以及任意其它二进制文件（kind=other，原样保存）。
- 来源：本地文件、目录批量、http(s) 直链、`data:` URL、Google Drive 文件链接；百度网盘/夸克/阿里云盘等**云盘分享页**不自动抓取（需要登录/提取码/人机验证且平台条款通常禁止），会明确提示在网盘里下载/导出或生成直链后上传；OneDrive/坚果云等已同步到本地的云盘目录直接填本地路径即可。
- 入库：复制进附件库（默认 `data/attachments`，经磁盘守卫自动换盘）、`index.json` 索引、SHA-256 去重、单文件大小与保留数量上限；文档/代码自动提取正文保存为 `texts/<id>.txt`（供长文问答与注入对话），图片记录宽高尺寸，音频可接转写钩子（`transcribe`）。
- 对话集成：桌宠对话面板新增 **「上传」** 按钮（Win32 原生多选文件对话框），选中文件后自动 `/上传`；助手新增 `/上传`（`/upload` `/附件`）指令，直接发一个存在的本地路径或链接也会自动按上传处理；最近 5 个附件的正文自动注入对话上下文，直接提问即可。
- **缺组件自动安装**：图片/文本/音视频/压缩包与全部存储能力零依赖；仅 PDF/Word/PPT/Excel 正文提取需要 `pypdf / python-docx / python-pptx / openpyxl`。缺了会自动提示，运行 `amika-ng attach doctor --install` 即自行 pip 安装缺失项（只装缺的、装完复查可导入），之后重新上传即可提取正文。

```bash
amika-ng attach add D:/资料/报告.pdf D:/图片/a.png "https://example.org/file.txt" --json
amika-ng attach list --kind document
amika-ng attach text att_xxxxxxxxxxxx        # 查看提取出的正文
amika-ng attach doctor --install             # 自检并自动安装缺失的文档解析组件
amika-ng attach remove att_xxxxxxxxxxxx
```

## 0.13.0 更新：教师蒸馏 + 5000 本书级本地书库

**1. 教师蒸馏（`amika_ng/selfmodel/distill.py`）——把强教师的能力蒸馏进自研小模型**

- 三种数据来源可任意组合：
  - `load_teacher_file()` / `load_teacher_sources()`：读取本地合法导出的教师数据——OpenAI `messages` JSON / JSONL、ShareGPT（`conversations` + `from/value`）、Alpaca（`instruction/input/output`）、`{user,assistant}` / `{question,answer}` / `{prompt,response}` / `{q,a}`、CSV/TSV（带或不带表头）、纯文本「用户：… / 助手：…」「Q: / A:」多轮对话；支持整个目录递归批量导入；不支持的坏文件只记入报告不中断。
  - `synthesize_pairs()`：把你配置的教师模型（`providers` 里的 OpenAI 兼容接口如 DeepSeek/OpenAI、本地大模型、自研大脑）当老师，围绕 `--topics "主题1,主题2"` 按 3 种风格（知识讲解 / 步骤实操 / 问答演练）自动合成问答对。
  - 直接传入 `pairs=` 列表（二次开发/测试）。
- `clean_pairs()`：去空、去过短、丢弃极端超长样本、丢弃拒答模板（中英文）、规范化空白、去重，并与 `conversations.jsonl` 已有语料再次去重；`split_pairs()` 提供确定性训练/验证切分。
- `distill_data()`：新样本以 `source=distill:*` 写入 `conversations.jsonl` → 续训自研模型 → 对比验证损失：更优 `promoted`，变差超过 `rollback_tolerance` 自动回滚为 `rolled_back`；训练异常自动还原备份并记 `train_error`；所有结果写入 `evolve_history.jsonl`。
- **合规边界**：本模块**不登录、不抓取任何第三方网页版**（网页版通常禁止自动化采集且需要手机/邮箱/人机验证）。教师数据请用你自己账号合法导出的对话文件（`--file`），或你自己已配置 API Key 的 OpenAI 兼容接口（`--topics`）。

```bash
# 先看清洗/去重统计，不写语料、不训练
amika-ng selfmodel distill --file D:/teacher-export --dry-run
# 用导出的教师对话蒸馏（默认续训 60 步，可 --steps 调整）
amika-ng selfmodel distill --file D:/teacher-export/dialogues.jsonl --steps 80
# 用你配置的教师模型按主题合成问答对再蒸馏（--teacher-model 可指定教师模型名）
amika-ng selfmodel distill --topics "量子计算,梯度下降,线性代数" --pairs 3 --steps 80
# 自研模型状态 / 进化历史（含 kind=distill 记录）
amika-ng selfmodel status --json
```

**2. 5000 本书级本地书库（`amika_ng/booklib.py`）——可扩展的两阶段磁盘索引**

- 为什么不用 longdoc 直接装 5000 本：`LongDocStore.search()` 每次查询都要把所有文档全量读入内存逐块算分，规模一大不可用。
- 两阶段设计（SQLite 单文件 `data/books/index.sqlite3`）：
  - 阶段 1 **书级画像倒排粗筛**：入库时每本书抽取高频词画像（默认 400 个词，剔除停用词）写入 `book_terms(term, book_id, tf)`；查询只用倒排表打分选 top-`candidates`（默认 8）本候选书。倒排规模 ≈ 书数 × 400，5000 本约 200 万行。
  - 阶段 2 **候选书内块级 BM25 精排**：只读候选书的 chunks 做 BM25 + 短语加分，返回与 `longdoc.search()` 同构的结果（书名/章节/页码/块号/原文/分数）。
- `BookIndex`：`add_text()` / `add_file()`（txt/md/html/pdf/docx/epub）/ `add_directory()`（**增量**：按 路径+大小+mtime 跳过未变化文件，可断点续建；文件改动后自动替换旧数据）/ `search()` / `remove_book()` / `list_books()` / `stats()`（含按当前均值推算到 5000 本的倒排行数与索引体积）。
- `answer()`：检索 → `longdoc.build_context()` 组装带编号上下文 → 离线抽取式回答，或接入 LLM 生成带 `[编号]` 引用的回答（`citations` 含书名/块号/预览）。

```bash
# 增量导入整目录（可反复执行，只导入新增/改动文件）
amika-ng books add D:/书库 --json
# 两阶段检索
amika-ng books search "量子纠缠与量子比特" --top 5 --candidates 8
# 带引用问答（--no-llm 为离线抽取式）
amika-ng books ask "什么是量子比特？" --no-llm --json
# 统计与容量推算 / 书目列表 / 删除
amika-ng books stats
amika-ng books list --limit 50
amika-ng books remove bk_xxxxxxxxxxxx
```

- 配置新增 `books` 段（`index_path / chunk_size / chunk_overlap / profile_terms / candidates / top_k / max_context_chars / capacity_target_books`）与 `selfmodel.distill_steps`。

## 0.12.0 更新：独立学术 + 独立科研能力深化

**新增模块（`amika_ng/research/`，纯 Python + NumPy，无 scipy/matplotlib 依赖）**

- `meta.py`：`pool_effects()` 元分析（固定效应逆方差加权 + DerSimonian–Laird 随机效应、Q 检验、I²、τ²、95% 预测区间、森林图文本 `forest_text()`；支持 generic / correlation / odds_ratio 量纲），`multiple_comparisons()`（BH / BY / Holm / Bonferroni），`mann_whitney_u()` / `wilcoxon_signed_rank()` / `kruskal_wallis()`，`simulate_two_means()` / `simulate_correlation()` 蒙特卡洛功效模拟（零效应时给出经验 I 类错误率）。
- `citations.py`：`parse_bibtex()/to_bibtex()`、`parse_ris()/to_ris()`（Zotero/EndNote/Mendeley 互通）、`CitationLibrary` 本地文献库（去重合并、检索、JSON 落盘 `library.json`）、`extract_cite_keys()` + `verify_citations()`（检查正文 `[@key]` 是否有“幽灵引用”、是否有未被引用的文献）、`references_with_keys()`。
- `draft.py`：`draft_paper()` 严格从项目台账生成 IMRaD 论文初稿（摘要/Abstract、Introduction、Methods、Results、Discussion、Conclusion、References，正文自动带 `[@key]` 引用），`abstract_bilingual()` 中英双语摘要（可选 router 翻译，否则离线英文模板），`markdown_to_latex()`（标题/列表/表格/粗斜体/`[@key]`→`\\citep{}`/摘要环境/自动中文检测），`submission_checklist()` 投稿前自查清单，`rebuttal()` 审稿意见逐条回复草稿，`export_manuscript()` 一键导出 `manuscript.md / manuscript.tex / references.bib / submission_checklist.md`。
- `appraisal.py`：`screen_sources()` 按纳入/排除词初筛并给出理由，`prisma_flow()/prisma_markdown()` PRISMA 2020 计数与一致性校验，`grade_evidence()/grade_project()` GRADE 式证据分级（研究设计起始等级 + 精确性/不一致性/发表偏倚降级 + 大效应/一致性升级），`next_questions()/agenda_markdown()` 根据证据缺口生成下一步研究议程。
- `viz.py`：`svg_bar()` / `svg_scatter()` / `svg_box()` / `svg_hist()` / `svg_forest()`（森林图直接用 `pool_effects()` 结果），`save_svg()` 落盘。

**CLI 用法示例**

```bash
python -m amika_ng research meta --effects 0.2,0.5,0.35,0.1 --ses 0.1,0.12,0.2,0.08 --labels A,B,C,D --out forest.svg
python -m amika_ng research meta --file effects.csv          # 列：effect,se,label
python -m amika_ng research multiple --pvals 0.01,0.04,0.03,0.2 --method bh
python -m amika_ng research nonparam --test mannwhitney --a 1,2,3,4,5 --b 7,8,9,10,11
python -m amika_ng research nonparam --test kruskal --table "1,2,3;4,5,6;7,8,9"
python -m amika_ng research simulate --effect 0.5 --n 64 --n-sim 1000
python -m amika_ng research simulate --rho 0.3 --n 100
python -m amika_ng research bib --project <项目ID> --out refs.bib    # 或 --file refs.ris 导入文献库
python -m amika_ng research cite --project <项目ID> --file manuscript.md
python -m amika_ng research draft --project <项目ID> --out out/      # 导出 md+tex+bib+自查清单
python -m amika_ng research latex --file manuscript.md --out manuscript.tex
python -m amika_ng research rebuttal --file review.txt --out response.md
python -m amika_ng research screen --project <项目ID> --include EEG,去噪 --exclude review
python -m amika_ng research prisma --identified 120 --duplicates 18 --excluded 63 --excluded-ft 12
python -m amika_ng research grade --project <项目ID>
python -m amika_ng research agenda --project <项目ID>
python -m amika_ng research plot --file data.csv --group group --value score --kind box --out box.svg
```

**助手指令**：`/draft [项目编号]` 生成并保存论文初稿包，`/agenda [项目编号]` 输出下一步研究议程。

## 0.11.0 更新：自研 AI 模型 + 独立学术 / 独立科研

**自研模型 `amika_ng/selfmodel/`（原创手写代码，纯 NumPy，不含任何开源大模型代码）**

- `tokenizer.py`：自创字节级 BPE 分词器（4 个特殊 token + 256 字节 + 学习到的合并规则；`<|end|>/<|user|>/<|assistant|>/<|sys|>`），支持训练、编解码、JSON 存取。
- `model.py`：原创 decoder-only Transformer `SelfLM`（RMSNorm + RoPE 旋转位置编码 + 因果多头注意力 + GELU 前馈 + 权重共享输出层；**手写反向传播**、AdamW 优化器、KV Cache 增量解码、top-k/top-p/温度/重复惩罚采样；默认 2 层 / 4 头 / d_model=64 / d_ff=160 / 上下文 128，**117,568 参数**），已通过数值梯度校验（最差相对误差 2e-4）。
- `corpus.py`：原创种子对话语料（133 条中/俄/英对话，龙女「艾米卡」人设）+ 问法增强（每条对话合成多个问法变体，固定最后一条作验证集）+ 真实对话收集 `conversations.jsonl`。
- `train.py`：从零训练 / 续训（复用 tokenizer 与权重）、线性预热 + 余弦退火、梯度裁剪、固定验证集、早停保存最佳权重；随包附带预训练模型 `amika_ng/selfmodel/builtin/`（1000 步，val_loss 0.0509，词表 680，440 KB 权重）；数据目录无模型时自动读取随包模型，首次续训复制到数据目录，不修改程序自带文件（环境变量 `AMIKA_SELFMODEL_BUILTIN` 可覆盖/禁用）。
- `backend.py`：`SelfModelBackend`（类型 `amika_self`，模型 ID `amika-tiny-1`，别名 amika/amika-self/selfmodel）接入 `ProviderRouter`：chat / stream_chat / status / list_models / model_info / owns_model；模型文件缺失抛 `BackendUnavailable`。
- `brain.py`：`AmikaBrain` 自研大脑——**只有一条路**：自研模型自己作答。没有 `complement/own/remote` 模式，
  没有「置信度低就升级给本地大模型」的阈值（`upgrade_logprob` 已删除），也没有「自研文件不存在就回退 router」。
  判「答得不好」的门槛是写死常数 `_DEGRADED_LOGPROB = -0.55`，答不好照样原样返回并打 `degraded` 标记，
  记进 `research_log.jsonl` 供自科研使用；权重缺失或空输出直接抛 `BackendUnavailable`，不用第三方顶替。
- `evolve.py`：自我进化——① 数据进化 `evolve_data`：收集真实对话 → 续训候选模型 → 验证集比较，变差则自动回滚（备份恢复）/ 变好才转正，历史写入 `evolve_history.jsonl`；② 代码进化 `evolve_code`：用 AmikaNG 自己的编程能力（路由器大模型 + 随包编程技能提示 + 仓库事实）生成精确替换式 JSON 提案，校验只允许改 `amika_ng/**.py`，可在源码沙盒副本中跑 pytest，`--apply` 时先备份再写回；③ `self_research_evolve`：先由独立科研模块研究失败样本、蒸馏新训练对话，再续训评估。
- **自动进化**：桌宠助手每次收到大模型回答都会收集为训练语料；每 `auto_evolve_every`（默认 10）条在后台线程续训一次（`auto_evolve_steps` 默认 30 步），变差自动回滚，不阻塞界面。

**独立学术 + 独立科研 `amika_ng/research/`**

- `stats.py`：自写统计库（不依赖 scipy）——描述统计、单样本/双样本 Welch/配对 t 检验（含 p 值与 95% CI、Cohen's d）、单因素 ANOVA、卡方检验、Pearson/Spearman 相关、OLS 回归（系数/SE/t/p/R²/F）、Bootstrap 置信区间、样本量与功效分析（两均值/两比例）、自动选检验、p 值解读。
- `store.py`：台账式科研项目（`data/research/projects/<id>/project.json`）：文献来源 S / 论断 C / 假设 H / 实验 E / 分析 A / 报告 R / 备注 N / 操作日志，自动编号、保存、摘要、列表。
- `literature.py`：文献检索（arXiv Atom API、Semantic Scholar，可离线/注入检索函数）、APA/GB 引用格式化、BibTeX、参考文献列表。
- `paper.py`：论文精读（章节拆分、摘要、贡献、方法、数据集、发现、局限、关键词；本地启发式 + 可选路由器补全）、多文献对比表。
- `design.py`：研究问题锐化（问题类型 + PICO + 子问题 + 关键词）、功效/样本量分析、实验设计生成（组间/相关/预测建模/系统综述/基准评测：变量、被试、样本量、流程、测量、统计计划、效度威胁、伦理、时间线、交付物，含 Markdown 渲染）。
- `data.py`：CSV/TSV/JSON 数据表加载与自动统计分析（分组比较 Welch t / ANOVA、卡方、Pearson/Spearman、OLS、描述统计）。
- `writer.py`：结构化研究报告（9 节 Markdown，数据严格来自台账）、学术论文 IMRaD 大纲、启发式同行评议（10 项检查打分 + 修改建议）。
- `pipeline.py`：自主研究循环 `run_research_cycle`（锐化 → 文献检索与入库 → 假设生成 → 实验设计 → 报告 + 同行评议，报告落盘 `reports/`）、科研简报 `research_brief`、数据分析并记入台账 `analyze_and_record`。
- `self_study.py`：自研模型"自我科研"——读取升级失败样本 → 主题聚类 → 提出假设 → 用大模型教师为失败问句生成回答并写入训练语料 → 记录自科研台账，供 `evolve.self_research_evolve` 续训。

**接线（全部在同一进程内）**

- 助手 `pet_assistant.py`：新增 `/evolve [code <目标>|research|status]`、`/research`、`/paper`、`/brain` 指令；对话优先经过自研大脑，大模型回答自动收集为训练语料；`pet_app.py` 在每条对话回答后调用 `maybe_auto_evolve()`。
- 路由器 `router.py`：支持 provider 类型 `amika_self / amika / selfmodel`；配置里存在 `selfmodel` 段且启用时自动接线。**（0.11.0 历史行为，已变更）** complement/own/remote 三段式与「自研排末尾兜底」已删除：自研超模是唯一模型本体，线上不再由第三方出语言、不做身份改写，见 `product_policy.py` 与 `docs/architecture_review_2026-12.md` ADR-017 废止说明。
- 命令行：`python -m amika_ng selfmodel status|train|chat|evolve|evolve-code`（`--raw --greedy` 直问自研模型、`--json`、`evolve --research`、`evolve-code --test --apply`；**0.11.0 的 `--mode own|complement|remote` 三档开关已删除**）；`python -m amika_ng research status|new|show|run|lit|paper|design|stats|analyze|write|review`（`stats` 支持 `--a/--b` 数值、`--test welch/anova/chi/corr/spearman/describe/power`、`--file` 数据文件）。
- 设置中心：「模块」页新增「自研 AI 模型」区（启用、工作模式、语料收集、自动进化开关与间隔/步数、升级阈值、存储目录）和「独立学术 + 独立科研」区（启用、联网检索、每轮文献数、α、功效、台账目录）；`config.json` 新增 `selfmodel` 与 `research` 配置段。
- **测试**：`tests/test_selfmodel_011.py`（分词器往返、数值梯度校验、KV Cache 一致性、训练与加载、后端协议、内置模型回退、自研大脑单核作答（无 mode、无第三方通路）、自进化 promote/rollback、代码提案校验/应用、自科研、统计检验、项目台账、文献/论文/设计/数据/报告/同行评议、自主研究循环、CLI、设置表单往返、路由器自动接线、助手集成与自动进化）+ `tests/test_selflm_arch_core.py`（主核写死架构：SwiGLU/GQA 结构断言、有限差分梯度、KV 缓存等价与半量、平滑+z-loss 生效、贪心可复现）。

## 0.10.0 更新：3D 龙女桌宠成为主程序（单进程 · 单实例 · 全能力并入）

- **主界面 = 3D 龙女桌宠**：`amika_ng/live2d.py` 重写为桌宠主窗口（`AmikaPetLayeredWindow`，逐像素 alpha 的 `UpdateLayeredWindow` 分层窗，气泡/状态徽标/角色三层叠加）；`python -m amika_ng run` 默认启动桌宠主程序（`--no-pet` 可回退旧的「网关 + 托盘」模式；`--no-gateway / --no-tray / --no-chat / --no-speak` 可选）。
- **OpenGL GPU 3D 硬件渲染** `amika_ng/live2d_gl.py`：纯 ctypes 自研 GL 固定管线渲染器（隐藏窗口 + WGL 上下文），渲染高模龙女（`live2d_3d.py`：**10,846 顶点 / 17,614 三角 / 33 根骨骼蒙皮**，银发、金色分叉龙角、贴头龙鳍耳、**无翼**中国龙蛇尾、龙尾浅色腹带、蓝金渐变裙、面部贴图图集 `assets/pet/face_atlas.npz`），2x 超采样抗锯齿 + 1px 深色描边，本机 Intel UHD 630 实测 **~24 ms/帧 @330×460**；渲染器按 `auto → gl → soft(软件 3D) → 2d(GDI 平面)` 自动回退（`live2d.renderer` 可指定 `gl/soft/2d`，默认窗口 330×460）。
- **20 种动作**：`idle/walk/jump/wave/nod/shake/look/dance/fly/stretch/shy/spin/think/bow/tail_wag` + 新增 `sit 坐下 / sleep 打盹 / eat 吃东西`；自动待机小动作（歪头/摆尾/点头/害羞/伸懒腰/坐下）。
- **高互动**：视线跟随鼠标、拖动带惯性甩动、`Ctrl+拖动` 旋转视角、滚轮缩放、单击摸头（随机动作 + 台词）、双击/右键菜单、桌面漫游（工作区底部散步，撞边掉头）、气泡说话（中文 + 原文双语）、状态徽标（待机/思考/说话/聆听…）、20 动作直令。
- **同进程 AI 助手** `amika_ng/pet_assistant.py`：龙女人设「艾米卡」对话（本地 llama.dll 进程内模型 / Copilot / OpenAI 兼容后端，带长期记忆检索 + 最近 12 轮上下文）、工具 Agent（`/agent` 或面板「任务」按钮，40+ 内置工具）、记忆（「记住…」「你记得…」）、看屏幕（`VisionModule.grab_screen/describe`）、语音输入（自研 WASAPI 采集 + 麦克风增强 → WAV → whisper 转写）、TTS 播报（`voice_studio.synthesize` → `interpret.tts.play_wav` 包络驱动口型同步）、一句话动作直令（「跳个舞」「坐下」「打个盹」…）。
- **原生 Win32 对话面板** `amika_ng/pet_chat.py`：历史区 / 输入框（回车发送、ESC 隐藏）/ 发送 · 任务 · 看屏幕 · 语音 · 清空；全部控件运行在桌宠主消息循环里（不新开进程）。
- **单进程单实例** `amika_ng/pet_app.py`（`PetApp`）：`CreateMutexW("Local\\AmikaNG.Pet.MainProgram.SingleInstance")` 互斥，重复启动自动唤起已有龙女窗口（前置 + 打开对话面板）后立即退出；网关线程、系统托盘（新增「龙女助手对话 / 语音输入 / 看屏幕」菜单项）、设置中心（同进程线程内 Tk，不拉起子进程）与桌宠/助手共享同一个 `ProviderRouter`（本地模型只加载一份内存）。
- **配置与设置中心**：`config.json` 的 `live2d` 段新增 `renderer / detail / supersample / outline / roam / roam_speed / auto_actions / voice_seconds / max_history`，默认窗口 330×460；新增 `pet.auto_speak`；设置中心「视觉 · 3D 龙女桌宠」区新增 3D 渲染器下拉、桌面漫游、AI 回复自动语音播报开关。
- **命令行**：`run` = 桌宠主程序；`live2d` 新增 `--renderer auto|gl|soft|2d`、`--width / --height`、`--no-roam`，`--action` 支持新动作。
- **测试**：新增 `tests/test_pet_010.py`（15 项：版本/新动作/配置默认/动作直令/助手对话·动作·记忆·报错·Agent 空任务/状态/单实例互斥/托盘菜单/第二实例拒绝/对话工作线程/桌宠状态契约/GL 渲染器），全量单测见交付说明。

## 0.9.0 更新：创作能力包（图像 · 语音 · 设计 · 故事 · CAD）与技能发现

- **图像生成 `amika_ng/image_gen.py`（收编 shanliuling/dsh-image-gen）**：原生支持 OpenAI 兼容 `/images/generations`、`/images/edits`、Gemini `generateContent`、ComfyUI（工作流 JSON 占位符 `{{prompt}}/{{width}}/{{height}}/{{seed}}`）与离线 mock 渐变 PNG，不依赖 Node/DSH；提供单张/批量/改图，返回图片尺寸、字节数与本地路径。
- **语音工作室 `amika_ng/voice_studio.py`（收编 debpalash/VoiceStudio）**：对接本地 VoiceStudio（`http://127.0.0.1:3900` 的 `/health`、`/v1/audio/voices`、`/v1/audio/speech`、`/v1/audio/transcriptions`、`/mcp`），合成与转写在不可达时自动回退本机 TTS（SAPI/Piper）与 whisper.cpp；支持本地声音档案 `profiles.json`（`profile:名称` 作为声音 ID）。
- **设计工作台 `amika_ng/design_studio.py`（收编 OrderG-X/dsh-design-studio 的 ui-design 资产）**：按 16 种界面类型（web/app/tablet/miniprogram/desktop/embedded/poster/slides/email/resume/document/bigscreen/diagram/dshplugin/framed/homeassistant）一键生成设计工程（tokens.css、app.css、index.html、project.json），按类型读取规范与参考文档，内置 HTML 静态检查（结构、无障碍、外链、占位图、硬编码密钥）。
- **故事创作 `amika_ng/inkos_story.py`（收编 Narcooo/inkos）**：项目 → 大纲 → 逐章写作 → 审稿评分 → 改写（自动备份 `chapters/.backup/`）→ 导出 txt/md 全闭环；章节上下文受 `max_context_chars` 限制，自动带入大纲、前情摘要与最近正文，走 AmikaNG `ProviderRouter`。
- **CAD 图纸 `amika_ng/cad_viewer.py`（收编 NewbimAI/NewbimAI-CADViewer）**：纯 Python ASCII DXF 解析（HEADER/LAYER/BLOCKS/ENTITIES：LINE、LWPOLYLINE、POLYLINE、CIRCLE、ARC、ELLIPSE、TEXT、MTEXT、INSERT、DIMENSION、SPLINE 等），支持图层/图块/文字统计、distance/length/area/angle/radius 测量、实体级图纸对比、SVG 原生渲染与 JSON/DXF 导出；可委托本机 CADViewer 服务（`http://127.0.0.1:3717`）或配置 `cad_viewer.repo_path` 调用上游 Node Skill（DWG、PNG/PDF 导出需该能力；本机无上游仓库时 DWG 明确提示不可读）。
- **技能发现 `amika_ng/coding_skills.py`**：新增 `registry_search()`（skills.sh 公开检索接口）与 `install_skill()`（GitHub trees API 定位并下载 SKILL.md 及同目录参考文件到自定义技能目录），新增 design/story/voice/image/discovery/cad 六类共 27 个随包技能，技能库总数 51 个；CAD/语音/故事等触发词自动注入。
- **工具 Agent**：新增 23 个工具——`skill_registry_search`、`skill_install`、`creative_status`、`image_generate`、`image_generate_batch`、`image_edit`、`voice_speak`、`voice_transcribe`、`design_guide`、`design_scaffold`、`design_lint`、`story_list/create/outline/write/review/rewrite/export`、`cad_status/read/measure/compare/export`。
- **命令行**：`python -m amika_ng image status|generate|batch|edit`、`voice status|voices|speech|transcribe|profile`、`design kinds|guide|tokens|frames|scaffold|lint|list|status`、`story genres|list|create|status|outline|outline-set|style|write|review|rewrite|export`、`cad status|doctor|summary|readout|layers|blocks|text|stats|measure|compare|export|open`；`skills registry <关键词>` 与 `skills install <owner/repo> --skill-id <名称>`。
- **HTTP 网关**：新增 `/v1/creative/status`、`/v1/audio/voices`、`/v1/audio/speech`、`/v1/audio/transcriptions`、`/v1/images/generations`、`/v1/images/edits`、`/v1/design/scaffold`、`/v1/design/lint`、`/v1/cad/status|summary|measure|compare|export|open`。
- **设置中心**：新增「创作 · 0.9」页签，可配置图像生成、语音工作室、设计工作台、故事创作、CAD 图纸五个模块并一键刷新状态；界面文案补齐中/英/俄三语，`config.json` 新增 `image_gen`、`voice_studio`、`design_studio`、`story`、`cad_viewer` 配置段。
- **许可与归属**：`amika_ng/coding_skills_pack/ATTRIBUTION.md` 列出全部 7 个上游来源；新增 `LICENSES/` 下 VoiceStudio、dsh-image-gen、dsh-design-studio、inkos、vercel-labs-skills、NewbimAI-CADViewer 许可文件；上游 CADViewer 的 `cadcraft-cli`/`udo-cli` 便携二进制未随包分发。
- **测试**：新增 `tests/test_creative_pack_090.py`（21 项），全量单测 **371 项通过**。

## 0.8.0 更新：融入 Matt Pocock Skills 编程能力

上游：[vinvcn/mattpocock-skills](https://github.com/vinvcn/mattpocock-skills)（mattpocock/skills 中文社区镜像，MIT）；说明页：[opentoolteam.com/vinvcn/mattpocock-skills](https://opentoolteam.com/vinvcn/mattpocock-skills)。技能原文随程序收编在 `amika_ng/coding_skills_pack/`（24 个 SKILL.md + 参考文档 + 项目模板 + 许可证），完全离线可用，不依赖 Node / npx / 外部 CLI。

- **内置工程技能库**：engineering（tdd、diagnose、to-prd、to-issues、triage、grill-with-docs、grill-me、improve-codebase-architecture、zoom-out、prototype、setup-matt-pocock-skills）、productivity（handoff、write-a-skill、caveman 等）、misc（git-guardrails、setup-pre-commit 等）、personal、in-progress 共 24 个技能，自动解析 frontmatter 的 name/description/分类与禁用标记。
- **对话 / 网关自动注入**：HTTP 网关（OpenAI `/v1/chat/completions` 与 Ollama `/api/chat`）识别到编程任务（代码、调试、重构、测试、架构、PRD、issue 等中英文关键词）时，把最匹配技能的完整流程并入系统提示词；普通闲聊不注入，节省上下文。
- **斜杠命令显式调用**：消息以 `/tdd`、`/diagnose`、`/to-prd`、`/grill-with-docs` 等开头时，自动去掉命令前缀并把该技能全文（含 tests.md 等参考文档）注入；也支持 `/skill <name> ...`。
- **工具 Agent 接线**：新增 4 个工具 `coding_skills_list` / `coding_skill_get` / `coding_skill_search` / `coding_project_setup`；Agent 检测到编程任务时同样自动加载技能流程，`agent --skill tdd "任务"` 可直接指定；`skills run "任务" --skill tdd` 一步执行。
- **项目脚手架**：`python -m amika_ng skills setup <项目目录> --tracker local|github|gitlab` 生成 `docs/agents/{issue-tracker,triage-labels,domain}.md`、`CONTEXT.md`，并在 `AGENTS.md`（若存在 `CLAUDE.md` 则优先改它）里写入/更新 `## Agent skills` 区块；支持 `--labels` 自定义分诊标签映射、`--force` 覆盖。
- **命令行**：`python -m amika_ng skills list|show|search|prompt|setup|run`（支持 `--json`、`--category`、`--skill`、`--max-chars`、`--no-refs` 等）。
- **设置中心**：「模块 · 0.8」新增编程能力区：启用技能库、自动注入开关、注入字符预算、最多技能数、额外技能目录（分号分隔，可放自定义 `SKILL.md`）、刷新技能库状态按钮；界面文案补齐中/英/俄三语，`config.json` 新增 `coding_skills` 配置段。

## 0.7.3 更新：长文混合检索（BM25 + 本地向量）

- **向量检索**：复用零依赖 `HashingEmbedder`（词 + 字符 2/3-gram 哈希，维度默认 384，纯 CPU），按块向量与查询向量余弦计算相似度；可按需持久化/缓存，不依赖外部嵌入模型。
- **三种检索模式**：`hybrid`（默认，BM25 与向量分数加权融合，`vector_weight` 默认 0.35）、`bm25`（纯词面）、`vector`（纯向量）；命令行 `longdoc search/ask --mode ...`、工具 Agent `longdoc_search` 的 `mode` 参数均可指定。
- **检索可解释**：每条结果同时返回 `score`、`bm25`、`vector` 与 `retrieval_mode`，便于调试和对比。
- **设置中心**新增长文检索模式下拉框与向量权重输入，保存时校验并夹紧到 0~1；`config.py` 的 `longdoc` 段同步新增 `retrieval_mode` / `vector_weight` / `embedding_dim`。
- 长文模块单测共 12 项覆盖分块、导入、混合/向量检索、问答、摘要、写作、上下文切换、Agent 工具与设置表单。

## 0.7.2 更新：长文模块接入设置中心与工具 Agent

- **设置中心「模块 · 0.7」**新增长文处理配置区：分块大小/重叠、检索 top_k、注入上下文上限、自动切换阈值、长上下文模型名；带「刷新长文库状态」按钮显示文档数/块数/字数与最近文档。
- **工具 Agent** 新增 6 个工具：`longdoc_status`、`longdoc_import`、`longdoc_search`、`longdoc_ask`、`longdoc_summarize`、`longdoc_write`，可自动完成导入→检索→带引用问答→摘要→写作并保存到工作区（导入/写出路径限制在 Agent 工作区内）。
- 配置读写往返与越界夹紧已有单测覆盖（0.7.2 共 334 项测试通过）。

## 0.7.1 更新：长文处理模块（longdoc）

- **任意长度文档导入**：支持 `txt / md / html / pdf / docx / epub`；PDF 使用随程序收编的 `pypdf`（`runtime/pydeps`），缺失时回退内置提取器；扫描件/纯图片 PDF 需先 OCR，会明确提示。
- **本地分块 + 持久化索引**：按段落/句子边界切块并保留重叠（默认 900 字 / 150 字重叠，可配置），每篇文档独立存放在 `data/longdoc/<doc_id>/`，记录页码、小节标题与字符偏移；整本书导入后不占模型上下文。
- **BM25 检索**：中英混合分词（中文二元组 + 英文词），支持按文档过滤、返回块序号/页码/小节/原文，便于核对。
- **带引用问答（RAG）**：先检索再回答，提示词要求仅依据片段并标注 `[编号]`；有可用 LLM 时用模型回答，不可用或失败时自动回退抽取式回答。
- **分段摘要（map-reduce）**：按字符预算分组逐段总结再递归合并；无 LLM 时回退抽取式摘要。
- **长文写作**：先生成大纲，再逐节生成并拼接 Markdown，可结合已导入文档检索引用；无 LLM 时给出结构化草稿。
- **超长上下文切换**：估算输入 token，超过 `longdoc.context_switch_tokens`（默认 6000）时自动切换到 `longdoc.long_context_model`；已接入网关 `/v1/chat/completions` 与 Ollama `/api/chat`，远端失败自动回退原模型。
- **命令行**：
  - `python -m amika_ng longdoc import 论文.pdf --title "论文标题"`
  - `python -m amika_ng longdoc list` / `status`
  - `python -m amika_ng longdoc search "关键词" --top 5`
  - `python -m amika_ng longdoc ask "问题是什么？"`（`--no-llm` 可强制离线）
  - `python -m amika_ng longdoc summarize <doc_id>`
  - `python -m amika_ng longdoc write "主题" --sections 5 --chars 3000 --out 长文.md --doc <doc_id>`
  - `python -m amika_ng longdoc remove <doc_id>`

## 0.7.0 更新：3D 龙女桌宠 + 音频/视觉/NPU/Agent/TTS

- **3D 龙女桌宠（自研软件渲染，纯 numpy + Win32 透明置顶窗口）**：银色及腰长发、分叉鹿角龙角、龙鳞金饰、细长蛇形龙尾与尾鳍；中国龙无翅膀。保留呼吸、眨眼、说话口型、转头、拖动，右键菜单可隐藏/切表情/退出。
- **龙女动作系统（独立骨骼：头、双臂、双腿、长发、龙尾）**：`walk` 走路、`jump` 跳、`wave` 挥手、`nod` 点头、`shake` 摇头、`look` 东张西望、`dance` 跳舞、`fly` 飞起来、`stretch` 伸懒腰、`shy` 害羞、`spin` 转圈、`think` 思考、`bow` 鞠躬、`tail_wag` 摇尾巴；待机时会自动做小动作，语音事件也会联动对应动作。右键菜单「动作」子菜单或 `python -m amika_ng live2d --action wave` 触发，`--list-actions` 查看全部。
- **自研 WASAPI 音频**：麦克风采集修复与 DSP 增强（降噪/增益/自动电平），适合远场与低音量麦克风。
- **视觉模块**：私有运行时内置 OpenCV（`runtime/pydeps/cv2`），支持抓屏、摄像头抓取与图片描述。
- **NPU 推理后端**：检测 NPU 并给出可执行回退策略。
- **工具 Agent**：ReAct-JSON 协议工具调用循环，不依赖模型 function-calling 差异。
- **TTS**：Windows 原生自研 TTS + Piper 可叠加，支持多语言语音。
- **设置中心「模块 · 0.7」页签**与托盘「龙女桌宠」入口。

## 0.6.5 更新：界面多语言补齐（安装程序 + 设置中心）

- **多语言安装程序**：新增中 / 英 / 俄三语内置文案，默认按 Windows 界面语言自动识别（`GetUserDefaultUILanguage`，可回退 `LANG` 环境变量）；交互式安装先显示语言菜单（1/2/3 或直接回车用默认），静默安装不询问；也可用 `--lang zh-CN|en-US|ru-RU` 指定。`--help` 描述、安装步骤日志、警告/错误提示、快捷方式名称与描述（如 `AmikaNG Repair & Update Environment.lnk` / `AmikaNG Восстановление и обновление среды.lnk`）全部随语言切换；明确选择的语言会写入 `config.json` 的 `ui.locale`（回车跟随系统时保持 `auto`）。
- **设置中心界面三语覆盖**：`settings_ui.py` 接入 `locales/*.json` 的 `ui_text` 资源；窗口标题、四个页签、AI 接口 / Copilot 登录与测试状态、本地模型的硬件摘要与推荐理由、模型目录名称与说明、环境自检表头与摘要、常规页选项、日志与错误提示均随界面语言切换；语言下拉框切换后立即重建界面并保留当前未保存的表单内容。
- **全语种下拉本地化**：`interpret/languages.py` 的 `language_choices(locale=...)` 支持按界面语言显示（中文名 / English name / 本族语名称 + BCP-47 代码）。
- 新增多语言与安装器测试（三语文案 key 一致、安装器语言归一化/系统探测/帮助与日志本地化、`apply_install_language` 写回 config.json 等）。

## 0.6.4 更新：私有运行时 + llama.cpp 全部进入 AmikaNG 进程（零外部进程）

- **私有 Python 运行时进程内挂载**：`amika_ng/__init__.py` 的 `_activate_private_runtime()` 导入包时自动执行，按「环境变量 → 程序根目录 `runtime/pydeps` → EXE 同级 / `_MEIPASS` → 入口脚本目录 / 当前目录」顺序发现私有运行时，挂到 `sys.path[0]` 并把 `runtime/pydeps`、`*.libs`、`onnxruntime\capi` 用 `os.add_dll_directory` 注册进当前进程 PATH/DLL 搜索路径；系统环境提前载入的同名三方包会从 `sys.modules` 卸载，确保 `onnxruntime-directml` / `numpy` / `sounddevice` / `soundcard` 等实际来自私有目录。`private_runtime_status()` 可查询挂载来源；`winml.status()` 新增 `in_process=True` 与 `loaded_file`（实测 `onnxruntime.__file__` 指向 `runtime\pydeps\onnxruntime\__init__.py`，Provider 为 DirectML + CPU）。
- **llama.cpp 进程内直载（纯 ctypes，自研）**：新增 `amika_ng/backends/llama_inproc.py`，直接加载 `runtime/llama/llama.dll`（连同 `ggml-base.dll` / `ggml.dll` / ggml-vulkan / ggml-cpu 后端），按随包 llama.cpp build 13526（commit `d2413cefa`）的 ABI 精确定义 `llama_model_params` / `llama_context_params` / `llama_batch` / `llama_sampler_chain_params` 结构体；模型加载、上下文创建、聊天模板应用、分词、批解码、采样（greedy / top-k / top-p / min-p / temp / dist / 重复惩罚）、流式输出全程在 AmikaNG 进程内完成，**不启动 llama-server.exe 子进程、不监听端口、不弹窗口**。
- **GPU 策略与降级保持一致**：进程内通过 `ggml` 设备 API 枚举 Vulkan/CUDA 设备（不再调用 `--list-devices` 子进程），只用独显（GTX 1050 → Vulkan0），沿用 3GB Vulkan 安全层数上限（28 层 → 24 层）与降级阶梯（24 → 18 → 12 → 6 → 0），加载/推理 OOM 自动降级、device lost 明确报错。
- **默认引擎优先级**：`local.engine="auto"`（默认）优先进程内直载 `llama.dll` → 缺少 `llama.dll` 时回退 `llama-server.exe` → 都没有才用旧 `llama-cpp-python`；可显式设 `engine="inproc"` / `"server"` / `"llama_cpp"`。`LocalLlamaPool.status()` 增加 `engine` 字段（`inproc` / `server` / `llama_cpp`）。
- **实测**：进程内加载 `qwen2.5-1.5b-instruct-q4_k_m.gguf`（Vulkan0 GTX 1050，hybrid 24/28 层，n_ctx=2048），非流式与流式推理输出正常（`你好！` / `1+1 equals 2.`）；`LocalLlamaPool` 默认后端为 `LlamaInprocBackend`（`engine=llama.cpp-inproc`，`in_process=True`），全程未启动任何 llama-server 进程。
- **依赖说明**：托盘（Win32）、Copilot、私有运行时加载、llama.cpp 加载全部自研/进程内完成；`llama.dll` 是 llama.cpp 官方原生库（C++ 推理内核本身，无法去掉，但已在 AmikaNG 进程内运行）；`onnxruntime-directml` 为 Windows ML 推理引擎本身，来自程序私有目录 `runtime/pydeps`，不依赖系统环境。
- 新增 `tests/test_llama_inproc.py`（ABI 结构体尺寸、DLL 发现、层数上限、池引擎选择与回退）全部通过；全量单测 308 项通过。

## 0.6.3 更新：Microsoft Copilot 对齐 Office Copilot 模型选择器

设置中心「AI 接口 → Microsoft Copilot」新增 **模型** 下拉框（顺序、分组与 Office Copilot 一致）：

| 下拉选项 | 模型 id（配置 `model`） | 供应商 | 聊天帧 `tone` | 通道场景 `scenario` / `licenseType` |
| --- | --- | --- | --- | --- |
| 自动（Auto）— 任务的最佳模型 | `auto` | Microsoft | `Magic` | 沿用默认 `OfficeWebFreeConsumerCopilot` / `Free` |
| Claude Sonnet 5.5 | `claude-sonnet-5.5` | Anthropic | `Claude_Sonnet` | `OfficeWebPaidCopilot` / `Premium` |
| Claude Opus 5.5 | `claude-opus-5.5` | Anthropic | `Claude_Opus` | `OfficeWebPaidCopilot` / `Premium` |
| Claude Fable 5 · 使用点数 | `claude-fable-5` | Anthropic | `Claude_Fable` + `thinkingLevel` | `OfficeWebIncludedCopilot` / `Starter` |
| GPT-6.2 Sol | `gpt-6.2-sol` | OpenAI | `Gpt_62_Sol_Reasoning` | `OfficeWebPaidCopilot` / `Premium` |
| GPT-6.1 Sol | `gpt-6.1-sol` | OpenAI | `Gpt_61_Sol_Reasoning` | `OfficeWebIncludedCopilot` / `Starter` |

- **自研直连，零第三方依赖**：模型选择只是改写聊天帧的 `tone` 与 WebSocket 查询串的 `scenario` / `licenseType`，仍然由 AmikaNG 进程内的纯标准库引擎直接连 Copilot 官方通道，不依赖 Edge、浏览器或任何第三方库；
- **Claude Fable 5 思考强度**：在下拉框右侧「思考强度」选择 `low / medium / high / xhigh / max`（默认 high），写入聊天帧 `thinkingLevel`；其它模型该下拉为禁用状态；
- **权益提示**：模型是否真正可用取决于登录的微软帐号实际拥有的 Copilot 权益（例如付费 / Premium 才放行 Opus 5.5、GPT-6.2 Sol；无权益时微软会直接拒绝并返回错误），选好后点『测试对话』即可验证；
- **命令行**：`python -m amika_ng copilot models` 列出全部模型与当前选择；`copilot use claude-opus-5.5`（或 `copilot use 自动`）切换并写回配置；`copilot ask --model gpt-6.2-sol "你好"` 临时指定模型；`copilot status` 显示当前模型与 tone；
- **高级覆盖**：配置的 Copilot provider 里可选填 `scenario` / `license_type` / `thinking_level` 覆盖默认路由（见 `config.example.json`），留空即按上表自动路由；
- 新增 `tests/test_copilot_models.py`（模型目录、别名归一、帧与 URL 路由、后端上线帧、状态、设置表单、CLI）全部通过。

## 0.6.2 更新：离线同传高精度模块 + 全语种扩展（校准评测见下）

- **高精度模块**（`interpret/highprec.py`、`pipeline.py`、`streaming.py`）：两遍识别（标准模型先出字、高精度大模型 `ggml-large-v3-turbo-q5_0.bin` 复校）、热词/术语注入 ASR 提示与翻译保护、关键信息（数字/日期/专名）保护 + 漏项自动重译、回译复核择优、领域记忆（术语表 + 历史片段）作上下文、人工修正写回（`meetings correct ... --add-glossary`）；设置中心「常规」页新增离线同传模式/源语言/目标语言/热词；实时同传（`live`）在 high/hybrid 模式下同样执行第二遍复校；
- **全语种**：翻译提示词与设置下拉扩展至 whisper 全部 **100 种语言/方言**（`interpret/languages.py`，`python -m amika_ng languages` 可列出，含 Piper 语音目录 30 种）；中文输出自动繁转简（Win32 `LCMapString`，零依赖）；
- **校准评测**（`interpret/calibrate.py`，`python -m amika_ng calibrate samples/calibration.json --mode high_precision`）：中/英/俄 6 条合成语音用例，指标 = 0.5 × 识别准确率（CER/WER）+ 0.5 × 关键信息保真率。**0.6.2 本机实测综合 95.05%（ASR 96.72%、关键信息保真 93.37%），尚未达到 98% 目标（差 2.95 个百分点）**；报告输出在 `output/calibration/`。

## 0.6.1 更新：接入 Microsoft Copilot（自研直连引擎 · 内置 AmikaNG 进程 · 不依赖 Edge / 浏览器）

**1. 自研直连引擎（`amika_ng/backends/copilot_direct.py`，纯 Python 标准库，零第三方依赖）**

- 完全内置在 AmikaNG 进程内（标准库线程 + socket/ssl/urllib）：不启动任何浏览器、**不依赖 Edge**、不读写你日常浏览器的数据，也没有任何子进程 / 窗口；
- 登录：**OAuth 2.0 浏览器授权码 + PKCE**（copilot.com 网页同款 broker 客户端，SPA）。在设置中心「AI 接口 → Microsoft Copilot」点『登录此微软帐号』生成授权链接，在已登录微软帐号的浏览器里同意授权，把跳转地址（`https://copilot.com/spalanding?code=...`）粘贴回『授权回调地址』点『完成登录』。AmikaNG 用该授权码换 access_token / refresh_token / 帐号 oid 并保存到私有文件 `data/copilot/token.json`（公共设备码客户端的令牌会被聊天通道 403，该流程已移除）；
- 续期：access_token 快过期时自动用 refresh_token 走纯 HTTP 续期，不需要再次登录；令牌失效会给出明确提示，重新点『登录此微软帐号』即可；
- 对话：进程内直连 Copilot 官方聊天通道（SignalR JSON hub WebSocket）`wss://substrate.office.com/m365Copilot/Chathub/<oid>@<tenant>`，发送标准 `chat` 调用帧，按 `\x1e` 记录分隔解析 `update` / `writeAtCursor` 增量文本并流式返回；同一帐号的请求串行化，避免并发触发上游限流；
- 自研网络层：`DirectWebSocket`（RFC6455 文本帧 + ping/pong + 126/127 长帧、TLS 禁用会话票据以兼容当前网络环境），HTTP 表单请求带自动重试，不依赖 websockets / requests / curl_cffi 等任何三方库；
- 注册为推理后端：`router.py` 支持 `type: "copilot"`（别名 `edge_copilot` / `ms_copilot` / `microsoft_copilot`），设置中心、命令行 `chat`、网关 `/v1/chat/completions`（非流式 + SSE 流式）、同传翻译、会议纪要等都会像调用本地模型 / 远端 API 一样调用它，模型 id 为 `copilot`；
- 兼容模块 `amika_ng/backends/copilot_edge.py` 只做旧名字转发（旧版的 Edge 组件方案已彻底移除）。

**2. 设置中心「AI 接口」的 Microsoft Copilot 区域（微软帐号直接在这里登录）**

- 第三个单选项「Microsoft Copilot（自研接入 · 使用你登录的微软帐号）」；
- 表单项：Copilot 网址（默认 `https://copilot.com/`）、**微软帐号**（仅作帐号标识备注，实际以浏览器里登录的微软帐号为准）、登录状态行（已登录时显示帐号、令牌剩余分钟数、是否可自动续期）、**授权回调地址**输入框；
- 按钮：『登录此微软帐号』（生成授权链接并复制到剪贴板）、『完成登录』（用粘贴回来的回调地址换取令牌）、『退出登录 / 切换帐号』（删除本地保存的令牌）、『检查登录状态』、『测试对话』；
- 选择「Microsoft Copilot」并保存后，`config.json` 的 `providers` 自动切换为 `copilot` 启用、其余项停用。

**3. 命令行（`python -m amika_ng copilot ...`）**

```powershell
python -m amika_ng copilot status                  # 登录状态 / 帐号 / 令牌有效期
python -m amika_ng copilot login                   # 生成浏览器授权链接（加 none 可免选帐户）
python -m amika_ng copilot finish "<回调地址>"      # 用浏览器跳转后的地址（含 code=...）换取令牌
python -m amika_ng copilot ask "用一句话介绍喀山"     # 直连发送一条消息并打印回答
python -m amika_ng copilot logout                  # 退出登录，删除本地保存的令牌
```

`config.example.json` 的 `copilot` provider 含 `url`、`profile_dir`（`data/copilot`）、`account`（帐号标识备注，可选）、`response_timeout_s: 180`。

**4. 实测与边界**

- 实测（2026-12-28）：浏览器授权码 + PKCE 换到 broker 令牌后，直连 `copilot ask` 与网关 `/v1/chat/completions`（`model=gpt-6.2-sol`）均返回正常回答，`refresh_access_token` 续期成功；本机 Python 访问微软登录端点偶发 TLS EOF 的问题已用「禁用会话票据 + 自动重试」修复。
- 测试：`tests/test_copilot_edge.py`（消息压平、令牌解析/刷新、SignalR 记录解析、`chat` 帧与 URL、自研 WebSocket 握手/掩码/ping-pong/大帧/401、后端 chat/stream_chat、401 自动续期重试、超时与验证码错误、状态与退出登录、路由与设置表单往返）+ `tests/test_copilot_browser_login.py`（PKCE 生成、授权链接结构、回调解析、换令牌请求体、state 校验、失败分支）。
- 边界：`copilot` 属云端推理，需要联网；登录使用个人微软帐号（consumers/9188040d 租户）；直连协议走的是微软网页版 Copilot 的内部通道，若微软改版需按新协议更新常量（集中在 `copilot_direct.py` 顶部）；`data/copilot/token.json` 含登录令牌，属敏感文件，源码 zip 与安装包均不包含 `data/`。

---

## 0.6.0 更新：推理内核彻底融入程序（零外部安装）+ 64 位安装 + 安装时自动调优

**1. llama.cpp 原生引擎内置托管（不再依赖 llama-cpp-python）**

- 随程序内置 llama.cpp 官方原生二进制 `runtime/llama/llama-server.exe`（ggml-org/llama.cpp nightly **b13526**，MIT；有独显自动选 Vulkan 包，无独显选 CPU 包；`setup` 在缺失时自动下载解压）。
- 自研托管模块 `amika_ng/backends/llama_server.py`（纯标准库 `subprocess` + `urllib`，无 Python 第三方绑定）：
  - 解析 `llama-server --list-devices`，只把独显（本机 `Vulkan0: GTX 1050`）给语言模型，用 `GGML_VK_VISIBLE_DEVICES` 屏蔽集显（集显仍留给视觉）；
  - 3GB 级 Vulkan 独显沿用安全层数上限（28 层 → 24 层，`AMIKA_VK_FULL_OFFLOAD=1` 放开，`local.max_gpu_layers` / `AMIKA_GPU_LAYER_CAP` 可手动限制）；
  - 显存不足沿降级阶梯自动重试（24 → 18 → 12 → 6 → 0 纯 CPU）；推理时报 OOM 也会自动降级重启；device lost 给出明确指引；
  - 推理走本机回环随机端口 `127.0.0.1:<空闲端口>` 的 OpenAI 兼容 `/v1/chat/completions`（SSE 流式 + 非流式），对外接口与旧后端一致，网关 / 路由 / 同传翻译兼容层无需改动；
  - `local_pool` 默认优先原生引擎；注入自定义 loader 的测试或 `local.engine="llama_cpp"` 才走旧 Python 绑定。
- 本机实测（GTX 1050 3GB + Qwen2.5-1.5B Q4_K_M）：24/28 层混合加载约 14 秒，流式生成约 42 tok/s；`doctor` 显示原生引擎版本、Vulkan 设备与独显策略；`chat` 与网关 SSE 端到端正常。

**2. 程序私有运行时 `runtime/pydeps`（不再装进系统环境）**

- `onnxruntime-directml`（Windows ML / DirectML GPU + NPU 执行提供器）、`numpy`、`sounddevice`、`soundcard`（实时麦克风 + WASAPI 内录）、`python-docx`（纪要导出 Word）、`typing-extensions` 全部收编在程序目录 `runtime/pydeps`（约 160MB）；`amika_ng/__init__.py` 启动时把该目录放到 `sys.path` 最前，程序始终优先加载自己的副本；`winml.status()` 会显示 `source: private`。
- `bootstrap.PIP_MODULES` 已清空必需 pip 包：正常使用不再往系统 Python 执行任何 pip 安装（仅源码运行且缺私有运行时时，`setup` 才会把上述包装进程序目录 `runtime/pydeps`）。

**3. 64 位 EXE 安装包：运行时全部内置，安装即用**

- `AmikaNG-Setup-0.6.0.exe` 仅支持 **64 位 Windows（x64）**；安装程序拒绝 32 位环境，查找 Python 时只接受 64 位解释器；找不到时静默安装随包的 64 位 `python-3.11.9-amd64.exe`。
- 安装包内置 `payload/runtime.zip`：包含 `runtime/pydeps`（Windows ML / 音频采集 / Word 导出）、`runtime/llama`（llama.cpp 原生引擎）、`whisper.cpp` 可执行文件与 `silero_vad.onnx`；安装时直接解压融合到 `<安装目录>\runtime`，**目标机器无需 pip 安装、无需单独装引擎**。仅 GGUF 大模型与 Whisper 识别模型仍需联网下载（安装后 `setup` 自动补齐，或选推荐档自动下载）。

**4. 安装时自动检测电脑配置并调优（`python -m amika_ng tune`）**

- 安装流程第 3 步自动执行：检测 CPU 线程、内存、独显/集显（厂商与显存）、NPU，生成并写入 `config.json`（保留用户已有其它设置）：
  - `local.n_ctx`（≥12GB 显存 16384 / 6~12GB 8192 / 其余独显 4096 / 纯 CPU 按内存 2048~4096）、`local.n_batch`（1024 或 512）、`local.n_threads`（线程数留 2 给界面与系统）、`interpret.asr.threads`（一半线程）、`local.kv_cache_type`、`local.vram_reserve_mb`（小显存 800，其余 600）、`interpret.vad.engine=auto`、`ui.winml_provider=auto`；
  - 结合模型目录给出推荐档位并记录推荐理由；调优结果与理由保存在 `config.json["tuning"]`，可在设置中心「环境自检 → 一键修复」或 `python -m amika_ng tune` 重新执行（`--dry-run` 只预览）。
- 本机示例：8 线程 / 15.9GB 内存 / GTX 1050 3GB → `n_ctx=4096, n_threads=6, n_batch=512, ASR 线程=4, 显存预留=800MB`，推荐 Qwen2.5-3B Instruct。

**5. 写入 Windows 后台进程（系统服务 / 当前用户登录自启动）**

- 新增 `amika_ng/service.py`（纯标准库 + `ctypes` 自研，不依赖 pywin32 等第三方库），把程序真正写进 Windows 进程体系：
  - **系统服务 `AmikaNG`**：管理员权限下注册为开机的原生 Windows 服务（`sc.exe`：`start= auto`、失败自动重启 5s/10s/30s、显示名称「AmikaNG 本地 AI 助手（大脑网关）」），binPath 指向安装目录的 `AmikaNG-Service.py`；运行时通过 Win32 SCM API（`StartServiceCtrlDispatcherW` / `RegisterServiceCtrlHandlerExW` / `SetServiceStatus`）上报 RUNNING/STOPPED 并响应停止信号，后台常驻大脑网关（`127.0.0.1:5800`），日志写入 `data/service.log`，开机未登录也可提供 AI 接口；
  - **当前用户登录自启动**：非管理员环境（或服务注册失败）自动回退为写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`（值名 `AmikaNG`，命令 `"pythonw.exe" "<安装目录>\AmikaNG-Background.pyw"`），登录后后台静默启动大脑网关 + 托盘 + 实时同传（`pythonw` 无窗口）；服务模式启动成功后自动移除用户自启动，避免重复运行抢端口；
  - **安装器自动写入**：`AmikaNG-Setup-0.6.0.exe` 第 [6/6] 步调用 `-m amika_ng service install-autostart` 自动完成上述注册（`--no-service` 可跳过）；安装目录同时写入 `AmikaNG-InstallService.cmd`（右键以管理员身份运行即可把普通权限安装一键升级为系统服务）；
  - **命令行管理**：`python -m amika_ng service status|install|uninstall|start|stop|run|install-autostart|uninstall-autostart`（`install-autostart --user-only` 强制用户级自启动，`--no-start` 只注册不启动）。
- 本机实测（普通用户 `LAPTOP-U93L80T0\Terry`，非管理员）：`install-autostart` 写入 HKCU Run 成功并可读回命令、`uninstall-autostart` 清理成功；`GatewayServiceWorker` 后台网关启停正常（`/v1/status` 返回 `ok/version/webui/hardware/router`，`data/service.log` 落盘）；`service run` 在非 SCM 环境给出明确错误（1063）而非静默崩溃。

**6. 测试**：全量 210 项单测通过（新增原生引擎设备策略/层数上限/状态、安装器 runtime.zip 融合与 64 位校验、硬件调优、私有运行时组件检测、Windows 服务/登录自启动/网关 worker 等）。

---

## 0.5.0 更新：自研一体化 + 设置中心 + 原生托盘

**一条命令自举运行**：`python -m amika_ng run`（或 `start_amika_ng.bat`）先做环境自检并自动补齐缺失组件，再启动大脑网关（127.0.0.1:5800）+ 系统托盘 + 实时同传字幕。

**设置中心**（`python -m amika_ng settings`，托盘菜单「设置…」）：tkinter 自绘四页签，保存到 `config.json`，重启后生效。

| 页签 | 能做什么 |
| --- | --- |
| AI 接口 | 内置本地模型（llama.cpp 进程内跑 GGUF，离线）/ 外部 OpenAI 兼容接口（地址、API Key、模型名、超时）二选一；「测试连接」发最小请求验证地址与 Key |
| 本地模型 | 展示本机配置（独显/显存/内存/线程/剩余磁盘）与**推荐模型及理由**；模型目录 6 档（0.5B ~ 32B）；后台线程分片断点续传下载、进度条与日志；一键启用（写入 `local.model_id/active_model`） |
| 环境自检 | 必需/可选组件逐项状态（Python 包、Windows ML、llama.cpp、whisper.cpp、ASR 模型、Silero VAD、GGUF、配置）+「一键修复并补齐环境」 |
| 常规 | 界面语言（跟随系统/简体中文/English/Русский）、断句 VAD 引擎（自动/强制 Silero/能量兜底）、Windows ML 执行设备偏好（自动/NPU/GPU/CPU） |

**模型目录与按配置推荐**（`amika_ng/catalog.py`，也可用 CLI）：

| 预设 ID | 参数 | 体积 | 建议显存 | 内存 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `qwen2.5-0.5b` | 0.5B | 0.49 GB | 0（纯 CPU 可） | ≥4 GB | 应急兜底 |
| `qwen2.5-1.5b` | 1.5B | 1.07 GB | 0（纯 CPU 可） | ≥6 GB | 均衡入门（默认已有） |
| `qwen2.5-3b` | 3B | 2.10 GB | ≥2.5 GB | ≥8 GB | 3GB 独显优选（本机 GTX 1050 + 16GB 内存 → 自动推荐这一档） |
| `qwen2.5-7b` | 7B | 4.68 GB（2 分片） | ≥6 GB | ≥12 GB | 主流独显 |
| `qwen2.5-14b` | 14B | 9.0 GB（3 分片） | ≥12 GB | ≥24 GB | 高配独显 |
| `qwen2.5-32b` | 32B | 20.0 GB（5 分片） | ≥24 GB | ≥32 GB | 旗舰独显 |

推荐算法：有独显时逐档向上取满足 显存+0.25≥建议显存、内存、线程 的最高档；独显显存放不下更大模型时回落到可纯 CPU 运行的轻量档；无独显时只在 `cpu_ok` 档中按内存/线程选。模型缺失时 `setup`/`run` 自动下载推荐档（分片从 HuggingFace 断点续传，`.part` 中途文件下次续下）。模型池 `local_pool` 跳过分片 GGUF 的第 2 片以后，只把第 1 片当加载入口。

CLI：

```powershell
python -m amika_ng models --catalog              # 列出预设、安装状态与本机推荐
python -m amika_ng models --recommend            # 只看推荐与理由
python -m amika_ng models --download recommended # 按本机配置自动下载推荐模型
python -m amika_ng models --download qwen2.5-3b  # 下载指定预设
python -m amika_ng models --use qwen2.5-3b       # 启用指定预设（写 config.json）
python -m amika_ng settings --describe           # 查看当前设置摘要
```

**Windows ML 融合**（`amika_ng/backends/winml.py`）：

- 运行时：Windows 上自动安装 `onnxruntime-directml>=1.20`（当前实测 1.24.4，执行提供器 `DmlExecutionProvider` + `CPUExecutionProvider`）；非 Windows 用 `onnxruntime`。
- 执行设备：`auto` → NPU（QNN / VitisAI / OpenVINO）→ GPU（DirectML）→ CPU；可在设置中心或环境变量 `AMIKA_WINML_PROVIDER=auto|npu|gpu|cpu` 强制；加速 EP 初始化失败自动回退 CPU。
- Silero VAD（ONNX，约 2.2MB，v5 原始模型按 64 点上下文 + 512 点语音 = 576 点/步 @16k 喂入）：`interpret/vad.py` 与实时 `SileroStreamingVad` 都经 Windows ML 创建会话；实时同传 VAD 默认 `auto`：有模型与运行时就优先 Silero ONNX，缺失或失败回落能量 VAD 并给出提示。本机实测：11 秒真实语音，DirectML 与 CPU 均切出 3 句（0.0–3.04s / 3.42–8.58s / 8.93–10.46s）。

**原生托盘：彻底去掉 pystray + Pillow**（`amika_ng/tray.py`）：纯标准库 + ctypes 调 Win32 `Shell_NotifyIconW` / `CreatePopupMenu` / `TrackPopupMenu` / `CreateIconIndirect`，图标由纯 Python 逐像素算法生成 32×32 预乘 BGRA 位图（蓝色圆底 + 白眼睛 + 微笑弧），不依赖任何图片库。菜单：打开主窗口 / 开始·停止同传 / 设置… / 界面语言（单选勾选）/ 退出。`bootstrap` 的必需包清单只剩推理内核运行库（numpy、typing-extensions、jinja2、diskcache、llama.cpp 绑定、onnxruntime-directml），`sounddevice`/`soundcard`（实时音频采集后端）与 `python-docx` 降为可选第三方组件，仅 `setup --all` 安装；缺失时实时同传以外的全部功能（网关、离线同传、设置、托盘、环境自检）不受影响。

**EXE 安装程序**：`AmikaNG-Setup-0.5.0.exe`（单文件，双击或 `--silent` 静默安装；找不到 Python 时自动静默安装随包 Python 3.11.9；解压源码后运行 `setup` 自动补齐环境并创建桌面/开始菜单快捷方式）。（0.6.0 起升级为 64 位专用并内置运行时，见上方 0.6.0 章节。）

---

## 1. 整体架构

> 统一架构基线（2026-12-23，ADR-015）：`docs/architecture_qinglong_assistant_multimodal.md`。
> 产品实体仅**东方青龙（龙女）**；能力路线参考公开成长型 AI 目标，clean-room 自研，不做第三方人物化身。

```
L1 交互入口：desktop_ui / pet_app / pet_assistant / cli_* / gateway（OpenAI 兼容）/ webui
        │  只走统一助理入口，不直连模型内部
        ▼
L2 青龙助理编排：superbody.SuperMultimodal
    对话/感知融合 + memory_store + pet_emotion + agent + capabilities + reply_quality + growth
        │  resolve_brain() / CapabilityDispatcher（风险分级）
        ▼
L3 自研多模态超模核心（selfmodel，NumPy 主核）：
    文本主干 model/latent_moe · P1 云检查点 p1_runtime/p1_backend（deploy 清单哈希）
    视觉/音频 multimodal_core/mm_lite/multimodal_io · 多模态桥接 multimodal_bridge
    对比对齐 multimodal_alignment
        │
L4 能力/工具：maker / academic / coding / business / localapps / 托管创作通道
        ▲
L5 飞轮：语料 → 自研课程/回放训练 + P1 云训练 → 固定 eval_gate/eval_harness/prompt_eval
          → growth.py 学期账本（支持 ingest-meta 自动回填）与红线门禁 → 晋级/部署
```

边界约束：主核禁止直接依赖 torch/tensorflow/jax；禁止跨层反向导入 UI/CLI/gateway/interpret；所有能力经调度器注册并标注风险等级；成长账本只接受真实评测证据。架构审计入口：`python scripts/audit_architecture.py`。

---

## 2. 目录结构

```
AmikaNG/
├── amika_ng/
│   ├── cli.py              # 命令行入口：doctor/models/serve/chat/plan/interpret/live/meetings/memory/tray
│   ├── config.py           # 配置加载
│   ├── hardware.py         # 硬件探测（CPU/内存/NVIDIA/AMD/Intel/NPU，独显/集显）
│   ├── gguf.py             # 轻量 GGUF 元数据读取
│   ├── planner.py          # 显存预算 → n_gpu_layers / n_ctx / 降级阶梯
│   ├── gpu_policy.py       # GPU 策略：LLM 只用独显；只有集显时屏蔽 Vulkan（不占用集显）
│   ├── router.py           # 多后端路由与失败切换
│   ├── gateway.py          # OpenAI + Ollama 兼容 HTTP 网关（无 WebUI）
│   ├── i18n.py + locales/  # 三语界面资源（zh-CN / en-US / ru-RU）
│   ├── tray.py             # 系统托盘控制端（开始/停止同传、语言、退出）
│   ├── selfmodel/memory_store.py # 唯一长期记忆实现：SQLite + FTS5 + NumPy 向量主核
│   ├── interpret/          # 离线同传与会议
│   │   ├── asr.py          # whisper.cpp 识别（文件 / 两遍适配）
│   │   ├── translator.py   # 本地 LLM 句级翻译
│   │   ├── textguard.py    # 数字/日期/术语保护
│   │   ├── minutes.py + export.py  # 会议纪要与 MD/Word 导出
│   │   ├── meeting.py + pipeline.py# 会议会话与文件级管线
│   │   ├── capture.py      # 0.3.0 实时采集：麦克风（sounddevice）+ WASAPI 系统内录（soundcard）
│   │   ├── streaming.py    # 0.3.0 流式断句 VAD + 实时同传会话（边录边译）
│   │   ├── subtitle.py     # 0.3.0 无边框置顶双语字幕窗（tkinter）
│   │   └── live.py         # 0.3.0 实时同传服务（音源 → 识别 → 翻译 → 字幕/纪要）
│   └── backends/
│       ├── base.py
│       ├── local_llama.py  # llama.cpp 后端（含运行时 OOM 自动降级 + GPU 策略）
│       ├── local_pool.py   # models/ 扫描、列出、选择、切换、卸载
│       └── openai_compat.py# 远端 OpenAI 兼容接口
├── models/                 # 放 .gguf 模型（详见 models/README.md）
├── runtime/                # whisper.cpp、ASR 模型、Vulkan 轮子隔离副本等（不进源码包）
├── config.example.json     # 配置模板（含 realtime 音频/字幕配置）
├── tests/                  # 129 个单元测试
├── start_amika_ng.bat      # 启动网关
├── doctor.bat              # 自检
```

---

## 3. 安装（Windows 11）

需要 Python 3.10+（推荐 Python 3.11）。

```powershell
cd D:\AmikaNG            # 按你的实际路径
python -m venv .venv
.\.venv\Scripts\activate
```

### 3.1 安装 llama.cpp 绑定（按显卡选一种）

- **NVIDIA 独显（CUDA）**：安装 llama-cpp-python 的 CUDA 预编译 wheel（`--extra-index-url` 里的 CUDA 版本按显卡驱动和项目 README 选择，例如 cu121 / cu122 / cu124）。
- **AMD 独显 / 通用 GPU（推荐用 Vulkan 预编译 wheel）**：
  ```powershell
  py -3.11 -m pip install --no-deps --index-url https://abetlen.github.io/llama-cpp-python/whl/vulkan llama-cpp-python==0.3.38
  ```
  本机已实测该 wheel 自带 `ggml-vulkan.dll`、可枚举 Vulkan 设备（0.3.38）。也可用源码 Vulkan 构建：
  ```powershell
  $env:CMAKE_ARGS="-DGGML_VULKAN=ON"
  pip install llama-cpp-python --upgrade --force-reinstall --no-cache-dir
  ```
  （需要 Visual Studio Build Tools + CMake；Vulkan 构建在 N 卡和 A 卡上都能用。）
- **只验证流程 / 无 GPU**：直接 `pip install -r requirements-local.txt` 装 CPU 版；本机 CPU 轮子固定用 `0.3.22`（0.3.30/0.3.38 的 CPU 轮子在本机加载报 `0xc000001d`），程序会自动识别为 CPU-only 构建并标为纯 CPU。

实时同传还需要（已写入 `requirements-local.txt`）：
```powershell
py -3.11 -m pip install sounddevice soundcard numpy
```

> 装好后用 `python -m amika_ng doctor` 确认：`llama.cpp GPU 加速`、`语言模型 GPU 策略`、`Vulkan 设备`、`音频采集（麦克风/系统内录）`。
> **GPU 策略（0.3.0+）**：语言模型只用独显；如果 Vulkan 只看到集显（Intel/AMD 核显），程序会用 `GGML_VK_VISIBLE_DEVICES=9999` 屏蔽 Vulkan，让语言模型保持纯 CPU，**不会把 LLM 放到集显上**（集显留给视觉）。有独显时只暴露离散显卡，集显自动排除。
> **非 fp16 Vulkan 独显的安全层数上限（0.3.1）**：像 GTX 1050/1060（Pascal）这类 `fp16: 0` 的显卡，全量 offload 到 28/28 层在首次推理时会触发 `ggml_vulkan: device lost`（设备丢失后整个进程的 Vulkan 失效，无法重试）。程序默认最多把 **约 88%（至少留 3 层）** 的层放 GPU，其余留给 CPU 混合推理；可用 `local.max_gpu_layers`（config.json）或环境变量 `AMIKA_GPU_LAYER_CAP` 手动指定层数，确认稳定后可用 `AMIKA_VK_FULL_OFFLOAD=1` 放开。

### 3.2 放入 GGUF 模型

把下载好的 `.gguf` 放进 `models/`（推荐先放 `qwen2.5-1.5b-instruct-q4_k_m.gguf`，约 1GB，3GB 显存可全量 GPU）。
详见 `models/README.md` 的模型推荐表。

### 3.3 配置

首次运行 `start_amika_ng.bat` 会自动把 `config.example.json` 复制成 `config.json`，按需修改：

```json
{
  "server": { "host": "127.0.0.1", "port": 5800 },
  "local": {
    "model_dir": "models",
    "n_ctx": 4096,
    "kv_cache_type": "f16",
    "vram_reserve_mb": 600,
    "compute_overhead_mb": 256
  },
  "providers": [
    { "name": "local", "type": "local_llama" },
    { "name": "deepseek", "type": "openai", "enabled": false,
      "base_url": "https://api.deepseek.com/v1",
      "api_key_env": "DEEPSEEK_API_KEY", "model": "deepseek-chat" }
  ]
}
```

- `providers` 顺序就是优先级。本地后端内部自动降级；本地完全不可用时如有远端配置会继续尝试远端。
- 远端 key 通过环境变量传入（`api_key_env`），不写进配置文件。

---

## 4. 使用

```powershell
python -m amika_ng doctor        # 查看硬件、显卡分类、眼睛规划、模型清单与降级阶梯
python -m amika_ng models        # 列出 models/ 下所有 GGUF 及各自规划
python -m amika_ng serve --preload   # 启动网关（默认 127.0.0.1:5800）
python -m amika_ng chat "你好" --stream
python -m amika_ng chat "写个标题" --model qwen2.5-1.5b-instruct-q4_k_m
python -m amika_ng plan --model models/xxx.gguf --vram-mb 3072 --ctx 4096   # 单独测算显存规划
```

### 显存自动降级的三层机制

1. **启动规划**（`planner.py`）：读 GGUF 元数据（层数、头数、embedding、上下文）+ 探测显存，扣掉系统保留与计算缓冲，估算每层权重和 KV Cache，算出 `n_gpu_layers`，并生成降级阶梯（如 `[15, 11, 7, 3, 0]`）。
2. **加载失败降级**：`n_gpu_layers` 加载报 OOM 时自动试下一档。
3. **运行时 OOM 降级**：推理过程中出现 CUDA/HIP/Vulkan 显存不足错误（还没吐字时），卸载模型、降到下一档重试，直到 0 层纯 CPU。
4. 状态接口随时可查当前模式：`gpu`（GPU 全量）/ `hybrid`（混合）/ `cpu`（纯 CPU），以及 `attempts`、`oom_count`。

### API 一览（全部只监听本机）

| 接口 | 说明 |
|---|---|
| `GET /v1/models` | 列出全部可选模型（models/ 下 GGUF + 远端模型）及规划状态 |
| `POST /v1/chat/completions` | OpenAI 兼容，支持 `stream: true`（SSE）、`model` 指定模型、`tools` 透传 |
| `GET /v1/status` | 硬件、视觉（眼睛）规划、各 provider 状态、当前模式、最近错误 |
| `POST /admin/select` | `{"model":"xxx","preload":true}` 切换本地模型并预加载 |
| `POST /admin/unload` | 卸载当前模型释放显存 |
| `POST /admin/refresh` | 重新扫描 `models/` 目录 |
| `GET /api/version` `/api/tags` `POST /api/show` `/api/chat` | Ollama 兼容（任意 Ollama 客户端可直接使用） |

示例：

```powershell
curl http://127.0.0.1:5800/v1/models
curl http://127.0.0.1:5800/v1/chat/completions -H "Content-Type: application/json" -d "{\"model\":\"qwen2.5-1.5b-instruct-q4_k_m\",\"messages\":[{\"role\":\"user\",\"content\":\"你好\"}]}"
```

---

## 5. 接入本地客户端

1. 先启动网关：`start_amika_ng.bat`（或 `python -m amika_ng serve --preload`），确认 `http://127.0.0.1:5800/v1/status` 能打开。
2. 任选接入方式：
   - **OpenAI 兼容**：把客户端地址设为 `http://127.0.0.1:5800/v1`，模型名可留空或填网关 `/v1/models` 返回的名称；
   - **Ollama 兼容**：把任意 Ollama 客户端地址设为 `http://127.0.0.1:5800`，调用 `/api/version`、`/api/tags`、`/api/show`、`/api/chat`；
   - 也可以在网关先 `POST /admin/select` 选好默认模型。
3. 需要鉴权或远端代理时，请在网关外层自行配置反向代理；默认只监听 `127.0.0.1`。

### 眼睛（摄像头视觉）与集显

`hardware.py` 已能自动识别集显并给出规划（`/v1/status` 的 `hardware.vision_plan`）：

- 存在 Intel 集显 → `backend: openvino`
- 存在 AMD 集显 → `backend: directml`
- 无集显 → `cpu` 兜底
- 语言模型永远优先选独显（`best_gpu()` 只看独显），不会把视觉模块塞到独显上

> 视觉后端当前使用本地 ONNX / 自研图像分析；更完整的集显视觉推理接入放到后续阶段。

---

## 6. 测试

```bash
python -m unittest discover -s tests -v
```

覆盖（129 个测试）：GGUF 解析、显存规划、本地后端 OOM 降级、模型池切换、硬件与集显识别、远端接口、路由、网关全部接口；
多语言、记忆库、文件级离线同传管线与纪要/导出、whisper.cpp 适配；
0.3.0 新增：实时采集（设备选择、浮点转 PCM 含非连续数组回归）、GPU 策略（只暴露独显 / 仅集显时屏蔽 Vulkan）、流式 VAD 与实时同传会话（Fake ASR/Translator）、字幕窗渲染、`live` 源参数解析。

---

## 7. 需求对照与路线图

| 需求 | 状态 |
|---|---|
| llama.cpp 接入、GGUF 推理 | ✅ P0 |
| 显存不足自动 GPU→混合→CPU | ✅ P0（规划 + 加载 OOM + 运行时 OOM） |
| 模型列出并自由选择/切换 | ✅ P0（models/ 自动扫描，OpenAI/Ollama 请求按 model 切换，/admin/select） |
| 支持 N 卡与 A 卡 | ✅ P0（探测：nvidia-smi / 注册表 qwMemorySize / sysfs；运行后端按显卡装 CUDA 或 Vulkan 构建） |
| 集显自动识别（给眼睛用，不占独显） | ✅ 0.3.0：`best_gpu()` 只返回独显；独显不可用时 `gpu_policy` 屏蔽 Vulkan 让 LLM 走纯 CPU，不碰集显；⏳ 接通视觉服务 |
| **NPU 自动检测（Intel / AMD / Qualcomm / 昇腾）** | ✅ P0.1 检测 + 状态输出；NPU 推理后端（OpenVINO / Ryzen AI / QNN）⏳ P1 |
| **GPU 加速：N 卡 CUDA / A 卡 Vulkan·HIP** | ✅ 0.3.1：Vulkan 0.3.38 wheel 在本机 GTX 1050 3GB 上实测跑通混合推理（24/28 层，35～39 tok/s，显存约 1.2GB，对比纯 CPU 14.8 tok/s）；策略只暴露独显、非 fp16 显卡自动留层数余量防 device lost |
| OpenAI 兼容 + Ollama 兼容共享模型 | ✅ P0 |
| 远端 AI 接口备选（DeepSeek/OpenAI/Azure 等 OpenAI 兼容） | ✅ P0 适配器 |
| 部分模块强制 CPU（ASR/TTS/Embedding） | ✅ 0.2.0：whisper.cpp 与记忆向量默认纯 CPU；⏳ Piper / 本地 Embedding 配置联调 |
| **AI 同传翻译 + 会议记录（离线 whisper.cpp + 本地 LLM）** | ✅ 0.3.0：实时双轨采集（麦克风 + WASAPI 内录）→ 流式能量 VAD → whisper.cpp → 本地翻译 → 置顶双语字幕、会话纪要/导出；⏳ Silero VAD、两遍重识别校正、Piper 播报、large-v3-turbo 高精度包 |
| **界面多语言（中 / 英 / 俄，可扩展）** | 🟡 0.2.0：locale 资源 + 切换 + 托盘菜单三语；⏳ 多语言安装包 |
| 原生 Live2D/3D 窗口、托盘 | 🟡 0.3.0：托盘控制端已接线实时同传开关 + 字幕窗；⏳ 原生透明置顶窗口与自研桌面界面 |
| 长期记忆 / 语音联调、空闲卸载、并发限制 | 🟡 0.2.0：SQLite + FTS5 + 本地向量混合检索记忆库（增删查/归档/清理/会议入库）；⏳ 对话链路联调 |
| 工具 Agent：电脑控制、联网搜索、文献科研、长文、编程开发 | ⏳ P2/P3 |

后续计划（0.3.x / 0.4 起）：
- **下一步**：Silero VAD（ONNX，降低音乐/噪声误触发与 whisper 幻觉句）；实时两遍校正（流式小模型 + 句末大模型重识别）与低置信高亮；Piper 中/英/俄语音包与 TTS 联调；恢复本机独显（GTX 1050 目前设备状态 Error）后实测 CUDA/Vulkan offload；Live2D 原生透明置顶窗口；视觉模块切集显 worker；NPU 推理 provider（OpenVINO / Ryzen AI / QNN）
- **0.4**：Function Calling 工具框架（电脑控制、联网搜索、科研文献、长文整本 RAG、编程开发 Agent），高风险操作二次确认与审计日志
- **打包**：多语言安装器（zh-CN / en-US / ru-RU）、离线模型包、许可证清单

---

## 开源与共管（0.41.15 起）

- 仓库：<https://github.com/cxzx/AmikaNG>（MIT 许可，公开）。欢迎全球开发者提 issue / PR 一起完善，见 [CONTRIBUTING.md](CONTRIBUTING.md)。
- 共管机制：作者 cxzx 负责合并与发布；自研超模（"它"）通过 `tools/repo_admin.py` + `tools/repo_watch.py` 每 30 分钟巡检一次——把 72h 耐压/训练报告同步进 `docs/reports/`，并对新 issue 生成带 `[AmikaNG-bot]` 标识的回复草稿（仅供参考，不自动合并）。
- CI：`.github/workflows/ci.yml` 跑编译检查 + 主核 64 文件门禁 + 超模回归。
- **总目标（2026-12-22 立项）**：生产级超大模型 + 云端部署，见 [docs/ROADMAP_PRODUCTION.md](docs/ROADMAP_PRODUCTION.md)（P0 原型闭环 → P1 千万参数单卡云 GPU → P2 亿级多卡 → P3 十亿级生产质量 → P4 云端服务化）；欢迎按阶段认领 PR。
- 不入库：`models/`（gguf 大模型）、`runtime/`、`data/`（含隐私记忆）、安装包与视频；克隆后按 README 自举下载或本地放置。
- 隐私红线：教师语料与代码不含个人身份/居住地/密钥；提交前自查 CONTRIBUTING 硬约束。
- **语料共建通道**：issue「语料贡献」模板 / PR 到 `corpus/contrib/` / Kaggle 数据集评论区；入库经 `tools/corpus_ingest.py` 校验（PII/许可/去重）+ 评测门防回退，规则见 [docs/DATA_COLLECTION.md](docs/DATA_COLLECTION.md)。

---

## 8. 新增需求规格（0.2 规划，用户追加）

### 8.1 NPU 支持（换新电脑检测到 NPU 时自动启用）

- **检测（已实现，0.1.1）**：`hardware.py` 增加 `NpuInfo` / `detect_hardware().npus`：
  - Windows：`Get-PnpDevice` 匹配 `NPU / AI Boost / Ryzen AI / IPU Device / Hexagon / Neural`；
  - Linux：`/sys/class/accel/accel*`（`intel_vpu` → Intel NPU，`amdxdna` → AMD NPU）、`/dev/davinci0` → 昇腾；
  - 环境变量 `AMIKA_NG_NPU_NAME` / `AMIKA_NG_NPU_VENDOR` 可手动覆盖调试。
- **运行时映射**：Intel → OpenVINO；AMD → Ryzen AI（ONNX Runtime Vitis AI EP）；Qualcomm → QNN；昇腾 → CANN；其它 → ONNX Runtime。
- `/v1/status` 与 `doctor` 会输出 `npus` 与 `npu_plan`（是否可用、厂商、推荐运行时）。
- **推理后端（P1）**：mainline llama.cpp 不直接支持 NPU，因此新增 `type: "openvino"` 等 NPU provider：
  - Intel NPU/集显：OpenVINO GenAI（模型转 OpenVINO IR 或 NPU 量化模型）；
  - Qualcomm：QNN / 骁龙 PC 工具链；
  - AMD：Ryzen AI SDK；
  - 没有对应运行时时不误用，自动跳过并回退。
- **设备优先级**：语言模型 `独显（CUDA/Vulkan）→ NPU（有可用运行时且模型适配）→ 纯 CPU`；
  视觉（眼睛）`集显 → NPU（可共用）→ CPU`；不会因为检测到 NPU 就冷落独显。

### 8.2 AI 同传翻译 + 会议记录（全离线可用 + 实时听译 + 全球语言）

- **离线同传（默认模式，断网完整可用）**：
  - 全链路本地：Silero VAD → whisper.cpp 语音识别 → llama.cpp 翻译 → 字幕 / Piper 语音播报 → 本地 LLM 生成会议纪要；不访问任何外部服务器，不需要登录、不需要联网 API；
  - 默认离线模型包随安装程序分发：whisper.cpp base/small 量化模型 + Silero VAD + Piper 中/英/俄语音 + 现有本地 llama.cpp GGUF（语言模型使用自研 Amika-Super）；
  - 首次安装完成即可在断网 / 飞行模式下直接使用；可选模型（更大的 Whisper、更多 Piper 语音、更大语言模型）联网时按需下载，下载后同样离线运行；
  - 设置中“联网增强”（远端翻译 / 远端大模型 / 微软在线语音）默认关闭，仅用户显式开启才使用；
  - 验收：断开网络后能完成“会议录音 → 实时双语字幕 → 会后纪要 → 导出”，且程序不发起外部请求；
  - 离线延迟预期（3GB 独显 + CPU，句级准实时）：短句在断句后约 3～8 秒内出译文（whisper base + 1.5B 本地模型）；追求更快可换 base 小模型、缩短断句长度，或把翻译放到独显混合推理；不追求逐词同步。
  - 离线质量边界：极低资源语言、强噪声、多人同麦时识别和翻译质量下降，会标注不确定；复杂长会议纪要可手动切本地更强模型或联网远端。
- **准确率目标（用户要求 98%～100%，按可验证方式分级落实）**：
  - 先明确口径：识别看字错率 CER/WER；翻译看关键信息保真（数字、日期、人名、术语、结论不丢不改）＋人工抽检；任何 ASR / 翻译系统（包括人工同传）都无法保证所有场景 100%，程序不做 100% 虚假承诺；
  - **标准离线模式**：whisper.cpp base/small + 本地 1.5B 模型，优先速度与低资源占用；
  - **高精度离线模式（为目标 98% 设计）**：
    1. 两遍识别：流式小模型出实时字幕，句子结束后用 whisper.cpp large-v3-turbo 级大模型重识别整句并校正；
    2. 热词 / 术语库：用户可导入会议术语、人名、机构名、产品名，注入 ASR 提示词与翻译术语表，保证专名一致；
    3. 关键信息保护：数字、日期、金额、编号、人名由规则抽取并在译文中强制保留，不一致时重译或标注；
    4. 译文自检：对关键句做回译一致性检查与 LLM 复核，低置信度片段高亮提示；
    5. 人工一键修正：字幕可点击修改，修正结果自动写回术语库和长期记忆，下次同场景更准；
    6. 会议领域记忆：复用本地长期记忆检索历史会议/资料，提升上下文与术语准确率。
  - **混合高精度模式（3GB 机器精度不够时用，速度换准确率）**：
    - 算力混合：LLM 走“部分层 GPU + 其余 CPU”的混合推理（沿用现有自动降级机制）；ASR 大模型（whisper.cpp large-v3-turbo 量化）走 CPU 或部分 GPU；识别与翻译串行排队，避免抢显存；必要时短暂卸载 LLM 让 ASR 用 GPU，反之亦然；
    - 模型混合（双引擎）：实时阶段用小模型出字幕，整句结束后用大模型重识别校正，再配合术语库、数字/专名规则保护、回译复核、人工修正闭环；
    - 端云混合（可选，默认关闭）：本地先跑全部流程；仅当用户打开“联网增强”且本地置信度低、或遇到小语种/强噪声时，才把该低置信片段发远端大模型补强，结果回填并与本地译文合并；可设置只发文本片段、先脱敏，不传原始音频；
    - 推荐流程：**会中“标准离线”实时出字幕保流畅 → 会后“高精度混合”对全文重识别、重翻译并生成纪要**，兼顾实时与最终精度（高精度混合会明显变慢，适合重要会议或会后重跑）；
    - 端云混合全部关闭时，纯离线仍能完成高精度混合模式（大模型走 CPU/混合，只是更慢），不会因断网失败。
  - 验收方式：用你的真实会议/课程录音做测试集，分别统计中/英/俄的 CER、关键信息保真率和人工抽检通过率；**在清晰音频、单人/双轨、主要语言、术语库完备的条件下把 ≥98% 作为高精度/高精度混合模式目标值考核**；强噪声、多人同麦、极小语种在标准模式下不承诺该数值，可切高精度混合模式并接受更慢速度；
  - 达不到目标时的提升手段：切高精度混合模式、换更大 ASR 模型（走混合/CPU）、换更大本地 LLM（混合推理）、使用降噪麦克风、或在允许联网时用端云混合只补低置信片段。
- **两种模式**：
  - 实时同传：麦克风 / 系统环路音频 → VAD 切句 → 流式 ASR → 翻译 → 字幕 + 可选语音播报；
  - 语音/文本翻译：一段音频或文字 → 识别 → 翻译输出。
- **会议模式（同传会议记录）**：
  - 音源：麦克风（我方）+ 系统内录 WASAPI Loopback（会议另一端，如腾讯会议/Zoom/Teams/浏览器），双轨天然区分说话方；
  - 实时：每句显示原文 + 译文双语字幕（独立小窗或 Live2D 气泡），可选耳机朗读译文（避免被内录回环）；
  - 记录：逐句保存时间戳、说话方、原文、译文；会议结束后由 LLM 生成结构化纪要——主题、时间、参与人、议题、讨论要点、决议、待办（负责人 + 期限）、风险；
  - 支持暂停/继续、手动标记重点、按会议内容问答检索、导出 Markdown / Word、写入本地长期记忆；
  - 隐私：音频默认不落盘（可选加密保存），全流程本地；托盘/快捷键开始-结束，Live2D 显示“会议中/同传中”状态。
- **语言资源方案（更新：下载开源引擎源码编译打包，不依赖 Win11 语言包）**：
  1. **语音识别 ASR——whisper.cpp（C/C++，MIT）**：Windows 下用 CMake + MSVC 从源码编译出 `whisper.dll` / 可执行文件，打进安装包 `runtime/asr/`；多语种 GGUF/ggml 模型（约 99 语种，自动语种检测）量化后随包或作为可选模型包：`base q5_0` ≈ 60MB（默认）、`small q5_0` ≈ 180MB；CPU（AVX2）即可跑，可选 Vulkan/CUDA，有 NPU 时可替换为 OpenVINO 版 Whisper；配合 **Silero VAD（ONNX，约 2MB）** 切句实现准实时同传；
     - 需要更低延迟的真正流式识别时，可加 **sherpa-onnx**（C++，Apache-2.0，流式 Zipformer + 端点检测 + 说话人分离）作为第二种 ASR 引擎；
  2. **语音合成 TTS——Piper（C++ VITS，MIT）**：编译 `piper.exe` 随包；每种语言一个 20~60MB 的语音模型（中/英/俄随安装包，其它语言可扩展下载）；中文角色语音使用自研 TTS，其它语言播报用 Piper；
  3. **翻译与会议纪要**：本地 llama.cpp 大模型；超长/高精度会议可切远端接口；
  4. **Windows 11 自带语音包仅作可选备用渠道**（不强制、不依赖），有就用，没有不影响功能。
  - 编译/打包方式：CMake + MSVC 编译 whisper.cpp、piper，产出二进制放到安装包 `runtime/`；模型文件放 `models/asr/`、`models/tts/`（不编进 exe，但随安装包分发或可选下载）；安装程序（Inno Setup / NSIS / MSIX 多语言）一并带上；保留各开源组件许可证（whisper.cpp / Whisper 模型 MIT、Piper MIT、各 voice 许可证随包标注、sherpa-onnx Apache-2.0）。
  - 体积预估：默认组合（whisper.cpp base + Silero VAD + Piper 中/英/俄三语音 + 应用）约 200MB 左右；换 small 模型约 320MB；其他语言语音模型按需扩展。
- **资源策略（3GB 独显 / 无 NPU）**：ASR（whisper.cpp）与 Piper TTS 默认走 CPU，翻译复用本地 LLM；有 NPU 时可把 Whisper/ASR 放 NPU（OpenVINO / QNN）；会议结束纪要用量较大时可切远端模型。
- **边界**：离线时低资源语言与专业术语质量取决于本地模型；强噪声、多人同麦会标注不确定；不承诺 100% 准确。

### 8.3 安装包与界面多语言

- **语言范围（首发）**：简体中文、English、Русский；资源文件结构支持后续扩展任意语言（`locales/zh-CN.json`、`en-US.json`、`ru-RU.json`）。
- **安装包**：打包工具启用多语言组件（Inno Setup / NSIS / MSI 多语言，或 MSIX 多语言资源），安装时自动跟随系统语言，也允许安装向导里手动选。
- **应用界面**：托盘菜单、设置窗口、状态文字、错误提示、Live2D 字幕样式全部走多语言资源；首次启动跟随系统语言，设置里可切换并立即生效。
- **AI 对话语言**：助手默认自动跟随用户提问语言作答，不绑定界面语言。
- **文档**：README 与安装包附带中/英/俄三语说明。

---

## 9. 0.2.0 已实现：离线同传 / 会议记录 / 记忆库 / 多语言 / 托盘

### 9.1 本机实测（Windows，i5-9300H，GTX 1050 3GB，16GB 内存，无 NPU）
- **99 个单元测试全部通过**（原 52 个 + 新增 47 个）。
- **whisper.cpp v1.9.2 预编译 `whisper-cli.exe` + `ggml-base-q5_1.bin`（57MB，CPU）真实识别**：
  - 英文录音：2 句正确识别，`$1,200`、`December 20, 2026` 完整保留；
  - 俄语录音：4 句正确识别（如 “Нужно продлить ВНЖ до 20 декабря 2026 года.”）；
  - 中文录音：3 句识别正确（whisper 倾向输出繁体；可在 `interpret.asr.prompt` 填 “以下是普通话的句子。” 引导简体）。
- **本地 Qwen2.5-1.5B-Instruct Q4_K_M（1.07GB，llama-cpp-python 0.3.22 CPU 构建）真实翻译**：
  - 英文录音 → 中文双语稿 → 结构化纪要 → `output/meetings/<meeting_id>.md`；会议与纪要写入 `data/amika_ng.db`，`memory search` 可检索；
  - 实测发现 Qwen 生成的纪要 `time` 字段会编造日期（如 2023-01-10），0.2.0 已改为**用逐句时间戳覆盖 `time`**。
- **重要安装注意**：本机 `llama-cpp-python` 0.3.30 / 0.3.38 的 CPU 轮子加载模型报 `0xc000001d`（非法指令），**固定 0.3.22 正常**；0.3.22 为 CPU-only 构建（`llama_supports_gpu_offload() == False`），所以本次联调是纯 CPU 跑 1.5B。要让独显出力，需安装 CUDA（N 卡）或 Vulkan（A 卡）构建；程序会按显存自动重新规划并 GPU/CPU 混合。

### 9.2 运行时准备（whisper.cpp + 模型）
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1 -HighModel   # 可选：再下 large-v3-turbo q5_0
```
目录：
```
runtime/asr/whisper-cli.exe + 全部 DLL
runtime/asr/models/ggml-base-q5_1.bin              标准模式
runtime/asr/models/ggml-large-v3-turbo-q5_0.bin    高精度 / 混合模式（可选）
```
手动下载亦可：whisper.cpp `v1.9.2` 的 `whisper-bin-x64.zip`；模型来自 HF `ggerganov/whisper.cpp`。
托盘依赖（可选）：`py -3.11 -m pip install pystray pillow`；Word 导出（可选）：`py -3.11 -m pip install python-docx`。

### 9.3 命令行用法
```powershell
# 离线同传 + 会议记录（输入 16kHz/其它 PCM WAV，会自动转 16k 单声道）
py -3.11 -m amika_ng interpret samples\demo_en.wav --title "预算周会" --speaker "Zira(Mic)"
py -3.11 -m amika_ng interpret samples\demo_en.wav --target-lang zh-CN --mode high_precision --docx
#   可选：--source-lang auto|en-US|ru-RU|zh-CN  --no-minutes  --no-export  --no-memory  --json

# 会议记录
py -3.11 -m amika_ng meetings list
py -3.11 -m amika_ng meetings show <meeting_id> [--json]

# 长期记忆（SQLite + FTS5 + 本地向量混合检索）
py -3.11 -m amika_ng memory add "论文选题：文化与艺术在旅游中的作用" --title "ВКР" --kind doc --tags "论文,旅游"
py -3.11 -m amika_ng memory search "旅游 艺术"
py -3.11 -m amika_ng memory list [--include-archived]
py -3.11 -m amika_ng memory archive 3 [--unarchive]
py -3.11 -m amika_ng memory delete 3
py -3.11 -m amika_ng memory cleanup --days 30

# 托盘控制端（pystray + Pillow）
py -3.11 -m amika_ng tray
```
`doctor` 新增输出：当前界面语言、whisper.cpp 可执行文件/标准模型/高精度模型是否存在、Piper 状态、记忆库路径。

### 9.4 0.2.0 新增模块
- `i18n.py` + `locales/{zh-CN,en-US,ru-RU}.json`：界面多语言，自动跟随系统（Windows `GetUserDefaultUILanguage`），缺失键回退 zh-CN；新增语言只需加 locale 文件。
- `selfmodel/memory_store.py`（唯一实现，原 `amika_ng.memory` 旧包已删除）：SQLite 单库保存对话历史、长期记忆、术语表、会议与逐句记录；FTS5 trigram 字面召回 + NumPy 本地哈希向量批量余弦（纯 CPU、无需外部模型）混合打分；支持查看、搜索、修改、删除、归档、按天清理；嵌入器可替换为 bge 类本地模型。
- `interpret/textguard.py`：数字、金额、百分比、时间、中/英/俄日期、型号编号、URL/邮箱用 `[[n]]` 占位保护，还原时缺失会降置信度并标注不确定；术语表按占位强制统一译文。
- `interpret/translator.py`：用现有 ProviderRouter（本地 llama.cpp 或远端）做句级翻译；高精度/混合模式可开启回译一致性复核。
- `interpret/asr.py`：whisper.cpp 适配（`-oj` 解析逐句时间戳，语言代码自动从 `zh-CN` 归一成 `zh`）；WAV 自动转 16k 单声道；两遍识别适配器 `TwoPassAsr`。
- `interpret/vad.py`：零依赖能量 VAD（实时断句兜底）与可选 Silero ONNX VAD（CPU）。
- `interpret/tts.py`：Piper 适配器（合成与播放），默认关闭。
- `interpret/minutes.py` + `export.py`：LLM 生成结构化纪要（主题/时间/参与人/议程/讨论/决议/待办/风险/摘要），失败自动退回规则抽取；导出 Markdown（零依赖）或 Word（python-docx）。
- `interpret/meeting.py`：一场会议的会话对象：逐句翻译入库、人工修正（可一键写回术语库）、标记重点、会后检索、纪要、导出、写入长期记忆。
- `interpret/pipeline.py`：文件级离线同传管线（WAV → 识别 → 翻译 → 会议 → 纪要 → 导出/记忆）+ 运行时状态检查。
- `tray.py`：系统托盘（打开主窗口 / 开始·停止同传 / 界面语言 / 退出）。
- CLI 新增：`interpret`、`meetings`、`memory`、`tray`；`doctor` 输出新增运行时状态。

### 9.5 尚未完成（明确边界）
- **实时采集与实时字幕**：（0.3.0 已补齐，见第 10 节）0.2.0 时只有文件级管线（输入 WAV）。
- **Piper 语音播报**：适配器已写好，未随包下载 `piper.exe` 与中/英/俄语音模型，`interpret.tts.enabled` 默认关闭，尚未接入会议会话。
- **原生透明置顶窗口、自研桌面界面**：托盘目前是控制端骨架（菜单可构建、可切换语言），"打开主窗口/开始同传"的具体动作等桌面交互与实时采集接入。
- **高精度两遍识别 / 端云混合**：`TwoPassAsr` 适配已写；文件级高精度模式优先用 `model_high`（缺失时提示并回退标准模型）；实时两遍校正与“仅低置信片段发远端”的在线增强尚未接入。
- **视觉（眼睛）集显 worker、NPU 推理 provider、工具 Agent、多语言安装器**：尚未实现（已有硬件检测/规划/配置项/locale 资源）。
- **准确率**：不承诺 100%；98% 目标仍需用你的真实会议录音按第 8.2 节口径验收。本机用 SAPI 合成语音只验证了链路，不代表真实会议准确率。

---

## 10. 0.3.0 已实现：实时同传（双轨采集 + 流式断句 + 置顶字幕）与 GPU 策略

### 10.1 链路与模块
```
麦克风（sounddevice / WASAPI 输入）──┐
系统内录（soundcard / WASAPI 回环）──┴─→ 每路独立 StreamingVad（逐 30ms 帧 RMS 能量）
     → 句尾静音 0.45s 收句（保留预卷 300ms + 尾部 120ms，过滤 <0.3s 短噪声，单句最长 8s）
     → 后台 worker：16k 单声道 WAV → whisper.cpp 识别 → 本地 LLM 翻译 → 会议逐句入库
     → SubtitleWindow 置顶双语字幕（tkinter，可拖动/右键退出）+ 终端逐句输出
     → 结束时按 speaker flush、生成纪要、导出 Markdown、按需写入长期记忆
```
- `interpret/capture.py`：`list_input_devices()`（WASAPI 输入，默认设备排前）、`list_loopback_devices()`（回环扬声器）、`select_device()`（auto/off/id/名称/子串）、`float_frames_to_pcm16()`、`capture_mic_blocks()`（48k 单声道 float32 → audioop 状态重采样到 16k）、`capture_loopback_blocks()`（soundcard 回环，按 48k/44.1k 尝试，自动混成单声道并重采样）、线程内 COM 初始化（`CoInitializeEx`）。
- `interpret/streaming.py`：`StreamingVad`、`RealtimeInterpreter`（每个 speaker 独立 VAD，单 worker 线程顺序处理避免抢资源，队列满丢弃并告警，`stop(finalize=True)` 幂等收尾）。
- `interpret/subtitle.py`：无边框置顶半透明字幕窗（默认 980×150、alpha 0.85、微软雅黑 UI 22 号，底部居中）；显示状态行 / 原文 / 译文，数字或术语保护提示 `⚠`；8 秒后自动隐藏；支持拖动、右键“退出字幕窗”；无 tkinter 时优雅回退到终端输出。
- `interpret/live.py`：`LiveService` 把采集线程、实时同传会话、字幕/纪要/导出/记忆串起来；某一路设备失败只告警，两路都失败才报错。
- 配置新增（`config.example.json`）：`interpret.vad.pad_ms / pre_roll_ms`、`interpret.audio{mic:"auto", loopback:"auto", block_ms:100}`、`interpret.subtitle{enabled,width,height,alpha,font_size,duration_ms,topmost}`。
- `cli.py`：新增 `live` 子命令；`tray` 现在会真正创建字幕窗并在托盘中开始/停止实时同传（后台线程执行，退出清理幂等）；`doctor` 新增 GPU 策略、Vulkan 设备、音频采集设备行；三语 locale 同步新增 `live.*`、`subtitle.*` 文案。

### 10.2 命令行用法
```powershell
# 查看可用麦克风与系统内录设备
py -3.11 -m amika_ng live --list-devices

# 双轨实时同传（麦克风 + 系统内录），带置顶字幕窗，Ctrl+C 结束并生成纪要
py -3.11 -m amika_ng live --title "项目周会"

# 只听电脑里的会议声（系统内录），运行 60 秒后自动停止；不在终端弹字幕窗
py -3.11 -m amika_ng live --source loopback --duration 60 --no-subtitle --title "线上会议"

# 指定设备 / 语言 / 模式 / 关闭部分收尾
py -3.11 -m amika_ng live --source both --mic "麦克风阵列" --loopback "扬声器" `
    --source-lang auto --target-lang zh-CN --mode standard --no-memory --no-export

# 托盘控制端 + 字幕窗
py -3.11 -m amika_ng tray          # 托盘菜单：开始同传 / 停止同传 / 语言 / 打开字幕窗 / 退出
py -3.11 -m amika_ng tray --no-subtitle
```
说明：音频默认不落盘（仅内存中按句切出临时 WAV，识别后立即删除）；`--duration` 到点后先等队列里的句子识别翻译完再生成纪要；纯 CPU 跑 1.5B 时每句翻译约数秒，句多时会排队，字幕略有滞后。

### 10.3 本机实测（Windows 11，i5-9300H，GTX 1050 3GB，Intel UHD 630，16GB，无 NPU；0.3.0 阶段记录）
> GPU 一节的“不可用”是 0.3.0 当时的状态；GTX 1050 恢复后已在 0.3.1 实测通过，见第 11 节。
- **单元测试**：`py -3.11 -m unittest discover -s tests` → **129 tests OK**（新增 capture / gpu_policy / streaming / subtitle 四组）。
- **系统内录（后台线程）**：播放 16.2s 英文样例，`capture_loopback_blocks` 实收 **17.9s，RMS 0.18，无报错**；麦克风线程同步实测正常（RMS≈0.008，环境音）。
  - 实测踩坑并已修复：`soundcard.record()` 返回**非连续 ndarray**，直接 `np.frombuffer` 报 `ndarray is not C-contiguous`；`float_frames_to_pcm16` 改为兼容 ndarray / 任意 buffer，并补了非连续数组回归测试。
- **实时同传端到端（`live --source loopback`，播放 demo_en.wav）**：
  - 26 秒实测抓出 5 句，例如 `Good morning everyone. Today we will be doing the version of the "Togimo" melody. → 早上好各位。今天我们将会演奏“Togimo”旋律版本。`、`Please finish the report before Friday. → 请在周五之前完成报告。`，`$1,200`、`December 20th, 2026` 数字保留。
  - 20 秒带字幕窗实测：窗口正常创建/显示/到点关闭，终端与字幕同步输出；Pure `--no-minutes --no-export --no-memory` 时不再误报“正在生成会议纪要与导出”。
  - 14 秒带纪要实测：生成 `output/meetings/mtg-20261220-005442-792437.md`（包含逐句记录与原文/译文），但只录到 1 句时 1.5B 模型的纪要明显是套话模板（编出“张三/李四/王五”和 2023 年日期）——见 10.5 局限。
- **托盘**：`tray --no-subtitle` 启动 6 秒无异常（进程正常驻留，随后手动结束）；托盘图标与菜单需在桌面肉眼确认。
- **GPU / Vulkan**：
  - 已安装 `llama-cpp-python 0.3.38`（Vulkan wheel），`llama_supports_gpu_offload()` 为 True，含 `ggml-vulkan.dll`。
  - **本机 GTX 1050 设备状态为 Error**（设备管理器 `Get-PnpDevice -Class Display` 状态 Error；`nvidia-smi` 报权限不足；注册表无 NVIDIA Vulkan ICD），Vulkan 只枚举到 `[0] Intel(R) UHD Graphics 630 (uma=1)`，因此**本机无法验证真实独显 offload**。
  - `gpu_policy.ensure_gpu_policy()` 判定“只有集显”→ 设置 `GGML_VK_VISIBLE_DEVICES=9999` 使 ggml_vulkan 枚举到 0 个设备、不初始化集显 Vulkan；`hardware_for_llm()` 返回空独显列表，`LocalLlamaPool` 自动降为纯 CPU。
    - Windows 坑：`os.environ[KEY] = ""` 会删除该变量（等于没设），必须用哨兵值 `"9999"`（已实测：子进程传空字符串可屏蔽，但进程内无效；`"9999"` 进程内有效）。
  - `doctor` 输出示例：
    ```
    llama.cpp GPU 加速: ✓ 可用
    语言模型 GPU 策略: ✗ 纯 CPU — Vulkan 只检测到集显（Intel(R) UHD Graphics 630 (Intel Corporation)），不会占用集显；语言模型保持纯 CPU（集显留给视觉）
      Vulkan 设备: [0] Intel(R) UHD Graphics 630 (Intel Corporation) (uma=1)
    音频采集:    麦克风 ✓ 麦克风阵列 (Realtek(R) Audio) | 系统内录 ✓ 扬声器 (Realtek(R) Audio)
    ```
  - `py -3.11 -m amika_ng chat "回复两个字：正常" --max-tokens 16` → `正常`（CPU 策略路径，无 Vulkan 占用）。
- **仍未实测**：真实 N 卡 / A 卡独显上的 offload 与混合推理（需独显恢复可用并装好对应驱动/ICD）、双轨同时说话、真实会议环境（多人/噪声/远程会议软件内录）。

### 10.4 GPU 策略规则（`amika_ng/gpu_policy.py`）
| 情况 | 行为 |
|---|---|
| 构建带 Vulkan，且枚举到非 UMA 独显 | 只暴露独显索引（`GGML_VK_VISIBLE_DEVICES=<离散索引>`），LLM 可用独显 |
| 构建带 Vulkan，但只有集显 / 无设备 / 探测失败 | `GGML_VK_VISIBLE_DEVICES=9999` 屏蔽全部 Vulkan，LLM 纯 CPU，集显留给视觉 |
| 构建带 CUDA / HIP / SYCL | 直接允许 GPU（对应厂家的独显） |
| 构建未知 | 回退 `llama_supports_gpu_offload()` 判断 |
| 已手动设置 `GGML_VK_VISIBLE_DEVICES` | 尊重用户设置（视为显式选择，用于高级调试） |

### 10.5 0.3.0 已知局限（明确边界）
- **VAD 仍是能量阈值**（非 Silero ONNX）：纯音乐/环境噪声可能被当成语音送进 whisper，产生“幻觉句”（实测在样例的静音/音乐段出现过一次无关中文）。下一步接入 Silero VAD（onnxruntime，约 2MB，CPU）并加 whisper 的 `no_speech_prob` 过滤。
- **实时链路尚未接两遍识别校正与术语/数字置信高亮**：`TwoPassAsr` 仅文件级高精度可用；实时翻译走标准模式（`live --mode high_precision` 目前只是标签透传，未做句末重识别）。
- **纪要质量依赖模型与内容量**：1.5B 模型在只有一两句的短会议上会输出套话模板并编造人名/日期；重要会议请用内容完整的录音、换更大本地模型或开会后高精度重跑；后续会把“内容过少时退回规则摘要，不让模型自由编造”。
- **Piper TTS 未接资产**：`LiveService` 可接受 tts 对象，但无 `piper.exe` 与中/英/俄 voice，`interpret.tts.enabled` 默认关闭，耳机朗读译文尚未启用。
- **能量 VAD 断句最长 8 秒**：长句会被切段翻译，译文连贯性弱于整句翻译。
- **live 中 `--docx` 依赖 python-docx（本机未装）**：未装时导出会记录错误并保留 Markdown。
- **本机独显**：GTX 1050 在 0.3.0 时处于设备错误状态；恢复后 0.3.1 已实测通过（见第 11 节）。真实 N 卡 CUDA 构建与 A 卡仍未在本机验证（本机走的是 Vulkan 构建）。

---

## 11. 0.3.1：GTX 1050 恢复后的 Vulkan 实测与修复

### 11.1 硬件与策略确认
- `Get-PnpDevice -Class Display`：GTX 1050 为 `OK / CM_PROB_NONE`；`nvidia-smi` 可用（Driver 582.78，3072 MiB）。
- Vulkan 枚举到 2 个设备：
  - `[0] NVIDIA GeForce GTX 1050 (NVIDIA) | uma: 0 | rebar: 0 | fp16: 0 | bf16: 0 | int dot: 1`
  - `[1] Intel(R) UHD Graphics 630 (Intel Corporation) | uma: 1 | rebar: 1 | fp16: 1`
- `gpu_policy` 只暴露独显：`GGML_VK_VISIBLE_DEVICES=0`，集显不参与 LLM；`doctor` 显示 `✓ 允许（vulkan）— Vulkan 独显：NVIDIA GeForce GTX 1050`。

### 11.2 发现的问题：全量 offload 触发 device lost
- 按原规划 28/28 层（n_ctx=4096）：模型**能加载成功**（Vulkan0 模型 906 MiB + KV 108 MiB + compute 308 MiB），但第一次 decode 报 `ggml_vulkan: device lost on Vulkan0` → `OSError: [WinError -529697949] Windows Error 0xe06d7363`。
- 实测扫描（GTX 1050，Qwen2.5-1.5B Q4_K_M，Vulkan 0.3.38）：
  - n_ctx=4096：20、24、26 层稳定；**27 层 device lost**；28 层同样失败。28 层 + n_ctx=512 可以跑通，说明与上下文/计算缓冲规模相关。
  - device lost 后同一个进程里再加载更少层或切 CPU（`GGML_VK_VISIBLE_DEVICES=9999` + ngl=0）都会失败甚至直接崩溃（0xC0000409），因此**不能靠运行时降级挽救**，只能提前规避。

### 11.3 修复内容
1. `gpu_policy.py`：解析 Vulkan 设备的 `fp16` 标志；对**非 fp16 的 Vulkan 独显**默认保留 12%（至少 3 层）余量，28 层模型 → 最多 24 层放 GPU（混合推理）。可用 `local.max_gpu_layers` / 环境变量 `AMIKA_GPU_LAYER_CAP` 指定更小值；确认稳定的机器可设 `AMIKA_VK_FULL_OFFLOAD=1` 放开上限。
2. `planner.py`：修正 KV Cache 估算漏乘层数的 bug（28 层 1.5B @4096 f16：原估算 4MB → 实际 112MB）；新增 `apply_layer_cap()` 统一施加层数上限并重算模式和降级阶梯（28→24 后阶梯为 `[24, 18, 12, 6, 0]`）。
3. `backends/local_llama.py`：识别 device lost 错误（`device lost` / WinError -529697949 / 0xe06d7363）时不再做无效的同进程重试，直接给出明确中文报错并标记 `device_lost`，提示重启或降低层数。
4. 测试：**139 个单元测试全部通过**（新增层数上限、KV 估算、device lost 报错等用例）。

### 11.4 实测结果
| 模式 | GPU 层数 | 生成速度 | 显存 / 备注 |
|---|---|---|---|
| GTX 1050 Vulkan 混合推理（默认） | 24/28，n_ctx=4096 | 34.8 ～ 39.3 tok/s（两次连续调用，104 / 64 tokens） | 加载 3.7s，显存占用约 1210 MiB / 3072 MiB，稳定 |
| 纯 CPU 对照（`AMIKA_GPU_LAYER_CAP=0`） | 0/28 | 14.8 tok/s（114 tokens） | 同模型同问题 |

- `py -3.11 -m amika_ng chat "用两句话说明为什么本地大模型能保护隐私。" --max-tokens 96` 经完整网关路径实测正常输出（47 tokens，含启动、探测、加载）；`doctor` 规划显示 `GPU+CPU 混合 (n_gpu_layers=24/28, n_ctx=4096)`，原因中注明“不支持 fp16…避免设备丢失”。
- 结论：**GTX 1050 3GB 上 N 卡（Vulkan 路径）已经正常工作**，吞吐约为纯 CPU 的 2.4 倍，且只使用独显。高于 24 层的配置属于未保证区；如果手动放开并遇到 device lost，重启进程即可恢复。

## 0.35.0 自研主核合并
- 元分析、多重比较校正、非参数检验与蒙特卡洛功效模拟并入 `selfmodel.stats_meta`，研究模块直接引用主核。
- 浮点音频帧转 PCM16 并入 `selfmodel.audio_enhance.float_frames_to_pcm16`，采集模块复用主核实现。
- 版本号统一为 `0.35.0`，并重新生成源码交付包。

## 0.36.0 长期记忆 + 耳朵 / 声音 / 眼睛并入 NumPy 主核
- `amika_ng.memory.store` 的 `HashingEmbedder` / `MemoryStore` 整体迁入 `amika_ng/selfmodel/memory_store.py`，主核导出并纳入打包预检（53 个 selfmodel 模块 / 54 个预检文件）。
- 哈希嵌入、L2 归一化、float32 向量 blob 序列化与长期记忆混合检索打分改为 NumPy 实现；SQLite + FTS5 仍使用 Python 标准库。
- 工程内部 `agent`、`longdoc`、`pet_assistant`、`superbody`、`interpret` 调用统一改为 `selfmodel.memory_store`；原 `amika_ng.memory` 旧包已删除，不再保留重复实现或兼容副本。
- **耳朵**：`interpret.capture` 的设备枚举/选择、麦克风/系统内录采集、PCM16 转换与重采样并入 `selfmodel.ears`；NumPy 自研音频增强 `audio_enhance`、能量 VAD `audio_vad` 与纯 NumPy ASR `speech_asr` / `asr_decode` 继续作为核心链路。
- **声音**：`interpret.tts` 的 Piper/系统 TTS 适配、WAV 包络、WinMM 播放与口型同步并入 `selfmodel.sound`；纯 NumPy 声学 TTS/声码器 `speech`、`speech_corpus`、`speech_pro`、`speech_harmonic`、`speech_eval` 继续作为自研声音核心。
- **眼睛**：`vision_engine` 的图片解码适配、图像理解/OCR 适配并入 `selfmodel.eyes`，`vision` 的 GDI 屏幕捕获、Media Foundation 摄像头、运动检测与 `VisionModule` 并入 `selfmodel.eye_capture`；纯 NumPy 解码 `media`、画面/图像理解 `vision_ops`、视觉主干与训练 `vision_backbone` / `vision_training` 继续作为自研眼睛核心。
- 兼容边界：屏幕/摄像头/声卡硬件采集仍调用操作系统接口（Win32/COM/WASAPI），可选 Pillow/cv2/Tesseract 仅作主核未覆盖格式或显式开启时的回退；NumPy 主核不伪称实现硬件驱动。
- 新增 `tests/test_selfmodel_memory_store.py`、`tests/test_selfmodel_senses.py`；版本号统一为 `0.36.0`。

## 0.37.0 全模块主核/工具箱归口与 ndarray 自研
- 新增 `amika_ng/selfmodel/toolbox.py`：统一登记并归类 `amika_ng` 下全部模块到 `selfmodel_core`（54 个 selfmodel 模块）或 `selfmodel_toolbox`（应用/适配/界面/平台模块），覆盖率校验 100%，支持类别过滤、懒加载 `load()`、调用 `call()`、`to_ndarray()` 与 NumPy/ndarray 使用统计。
- CLI 新增 `amika_ng selfmodel-toolbox modules [--json] [--lane ...] [--category ...]`；`status` 增加 `toolbox_registry` 与 `numpy_usage` 报告。
- 耳朵重采样 `ears._resample_pcm16` 与声音包络 `sound.wav_levels` 改为纯 NumPy/ndarray 向量化实现，移除 `audioop`/`array` 依赖。
- 打包预检升级为 55 个文件，同时强制校验全部模块归口覆盖；新增 `tests/test_selfmodel_toolbox_registry.py`。



