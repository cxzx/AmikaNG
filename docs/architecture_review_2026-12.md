# AmikaNG 架构质量审查与设计优化（2026-12-22）

范围：AI 助手程序全层（CLI / 桌宠助手 / agent / 设置 UI / WebUI / 编排层 superbody）+ 自研超模核心
（selfmodel：nn / model / 旧版MoE（已清理） / train / eval_harness）。方法：只读审查 + 体量统计 + 全量回归
（修复后 1271 passed / 14 skipped；失败 3 项均非本轮引入：2 存量 + 1 环境顺序 flaky；本轮发现的 2 处回归已修复）+ 配对 A/B 实测。

方向口径：开发方向对标华智冰项目的能力成长路线；产品实体仅为东方青龙（龙女）。
clean-room 约束：只研读开源旗舰公开思想/源码，绝不复制/引用第三方源码进仓库，全部自研 NumPy 实现并梯度校验。

## 1. 高层架构（现状）

```mermaid
graph TD
    CLI["cli.py 入口/命令路由"] --> SB["superbody 编排层"]
    PET["pet_assistant 桌宠助手"] --> SB
    AGENT["agent 工具编排"] --> SB
    SET["settings_ui 设置界面"] --> CFG["config 配置"]
    WEB["webui 网页界面"] --> SB
    CFG --> SB
    SB --> BRAIN["selfmodel 超模大脑"]
    SB --> SC["selfchat 拟人聊天器"]
    SB --> RQ["reply_quality 质量门纯函数"]
    SB --> ASR["interpret.asr 语音识别"]
    SB --> TTS["interpret.tts 语音合成"]
    SB --> CAP["capabilities 能力中枢/工具"]
    BRAIN --> NN["nn.py 算子库"]
    BRAIN --> LM["model.py SelfLM 主核"]
    BRAIN --> MOE["旧版MoE实现（已清理） 潜变量MoE变体"]
    LM --> TRAIN["train.py 训练/课程/回放"]
    MOE --> TRAIN
    TRAIN --> EVAL["eval_harness 评测/红线准出"]
```

## 2. 审查发现（证据）

| # | 发现 | 证据 | 处置 |
|---|---|---|---|
| F1 | god-module：cli.py 6497 行/109 函数、settings_ui 2107/74、pet_assistant 1993/59、superbody 1579/69、nn.py 2173 行/45 类 | 体量统计 | 登记分阶段拆分路线（ADR-001/006），本轮先抽离质量门纯函数 |
| F2 | 质量门纯函数与编排耦合在 superbody，单测须 mock 整模块 | 代码审查 | 已抽离 reply_quality.py，superbody re-export 保兼容（ADR-002） |
| F3 | 闲聊快路径绕过大脑 → 人格/情绪注入契约被破坏 | test_persona_anthropomorphism 回归失败 | 快路径仅在 anthropomorphic=False 生效（ADR-003） |
| F4 | 统计质量门误替换工具回注的事实性/数字回复 | test_features_027_supercaps 回归失败（"保本点 34 件"被替换成闲聊模板） | 工具结果非空时跳过统计门；数字回复豁免低覆盖信号（ADR-004） |
| F5 | 主核 FFN 无预激活限幅，大规模训练稳定性缺保护 | gpt-oss 源码研读（swiglu clamp） | 自研 act_limit 限幅落地+gradcheck；默认 0 关闭（ADR-005） |
| F6 | 存量失败 2 项（pet_app ctypes.WinDLL 依赖检查、numpy 预导入保持） | 干净 HEAD 复跑确认 | 登记为存量，非本轮引入 |

## 3. 架构决策记录（ADR）

### ADR-001：保持模块化单体，不做微服务
- 状态：Accepted
- 背景：本工程为单机/接力训练的桌面 AI 助手，非高并发在线服务。
- 决策：维持模块化单体（入口层→编排层→能力/模型层），按职责而非按进程拆分。
- 备选：微服务/多进程网关——引入部署与运维复杂度，与单机桌宠形态不符。
- 权衡：以进程内耦合换取零运维与低延迟；god-module 用模块内分层+纯函数抽离缓解，而非拆服务。

### ADR-002：质量门纯函数抽离为 reply_quality.py
- 状态：Accepted（已实施）
- 背景：_degenerate_text/_asr_text_usable/_load_fluency_model/_fluency_score/_bigram_coverage 与编排无关，却嵌在 superbody。
- 决策：抽离为独立纯函数模块；superbody 以 re-export 保持调用与测试 mock 接缝（mock.patch.object(sbm, ...) 仍生效）。
- 后果：+ 可单测/可复用/可替换；− 多一个模块与一层间接。门编排（阈值/相对回退/工具豁免）仍留在 superbody.chat。

### ADR-003：闲聊快路径让位于人格/情绪追踪契约
- 状态：Accepted（已实施）
- 背景：快路径直接走 selfchat 绕过大脑，导致 anthropomorphic=True 时人格系统提示注入与情绪追踪失效（回归失败）。
- 决策：快路径仅在 anthropomorphic=False 时启用；默认（True）走大脑+质量门兜底。
- 权衡：默认闲聊失去零延迟快路径，但保住人格契约与质量门兜底；残余开放聊天乱码风险登记，根治靠扩训练。

### ADR-004：质量门豁免工具回注与数字事实回复
- 状态：Accepted（已实施）
- 背景：字级二元组统计门把"保本点是 34 件，营业额 1700 元"判低覆盖并替换成闲聊模板，破坏事实性回答。
- 决策：tool_results 非空时跳过结构/统计门（仅保留退化硬门）；含 ≥2 数字的回复不触发低覆盖信号。
- 后果：+ 事实/工具回复不被误伤；− 工具回复若真退化仅靠退化硬门兜底（可接受，工具输出本身结构化）。

### ADR-005：FFN 预激活限幅（act_limit）作为大规模稳定性保护，默认关闭
- 状态：Accepted（已实施，诚实标注当前规模无差异）
- 背景：gpt-oss 公开源码 swiglu 对门控/线性支路限幅（limit=7.0）以稳定大规模训练。
- 决策：clean-room 自研适配到本工程 GELU FFN（SelfLM/旧版MoE（已清理））与 nn.SwiGLU（clamp_limit），配置 act_limit/swiglu_limit，默认 0/None 关闭；限幅区外梯度 0；有限差分梯度校验通过。
- 实测：当前 d64 规模预激活幅值实测 ≤0.77，limit=7.0 不触发 → 3 种子×200 步 A/B 与基线逐位一致（无差异，符合预期）；紧限幅 0.5 真实触发，val+0.067/eval+0.082/top1−0.016 配对 CI 显著变差（小规模容量受限），证明机制已接入训练路径。详见 experiments/act_limit_ab_results.json 与 act_limit_ab_tight_results.json。
- 权衡：该机制面向更大规模/更长训练的稳定性，当前规模不宣称收益；默认关闭保证零行为变化。

### ADR-006：god-module 分阶段拆分路线（第一、二阶段已实施，其余部分 Proposed）
- 状态：Proposed → 第一、二阶段 Accepted（已实施）
- 背景：cli/settings_ui/pet_assistant/nn 体量过大（cli.py 原 6497 行、84 个顶层函数）。
- 决策：按"命令组/面板/渲染/算子族"分阶段抽离子模块，每次抽离配回归；不在本轮一次性大改（控制风险）。
- **第一阶段（2026-12-22 已实施）**：用 AST 静态依赖分析筛出零内部依赖的创作命令组
  `cmd_image / cmd_voice / cmd_design / cmd_story / cmd_cad`（共 508 行，只依赖 stdlib + config.load_config），
  抽离到新模块 `amika_ng/cli_creative.py`（531 行）；`cli.py` 以 `from .cli_creative import ...` re-export，
  `build_parser`、`main` 分发与既有测试均无需改动；cli.py 6497 → 5984 行（−513）。
  同时修复拆出时发现的存量真 bug：`cmd_image` 使用 `resolve_config_path` 但 cli.py 未导入（传 `--out-dir` 时 NameError）。
  冒烟测试 `tests/test_cli_creative_split.py` 3 例：re-export 身份 + parser 子命令存在 + cli.py 不再双份定义 +
  `cmd_image --out-dir` 不再 NameError。
- **第二阶段（2026-12-23 已实施）**：继续按 AST 依赖图拆分 cli.py 的两个大命令组：
  - `cli_util.py`（18 行）：`_cli_router` 共享薄辅助（避免 cli_selfmodel ↔ cli_research 循环依赖）；
  - `cli_research.py`（657 行）：`cmd_research`（560 行）+ 5 个纯解析辅助 `_split_terms / _read_effect_table / _read_csv_columns / _parse_numbers / _existing_file`；
  - `cli_selfmodel.py`（411 行）：`cmd_selfmodel`（353 行）+ `cmd_think`；
  - cli.py 原位 re-export 全部名称（`cmd_frontier` 仍用 `_existing_file/_parse_numbers`，`build_parser`/`main`/测试无需改动）；cli.py 5984 → 4950 行（累计 6497 → 4950，−1547 行 / −23.8%），顶层函数 84 → 75。
  - 冒烟测试 `tests/test_cli_split_stage2.py` 4 例：re-export 身份 + parser 子命令存在 + 无双份定义 + think/selfmodel/research 的 status 冒烟 + 研究辅助纯函数。
  - 相关测试子集 174 passed（含第一阶段冒烟、selfmodel、research、copilot、superbody、supercaps、license 检查）；全量回归见 `regress_full_quality4.log`。
- **第三阶段（2026-12-23 已实施）**：live/tray 组抽离到 `amika_ng/cli_live.py`（362 行）：
  `_fmt_clock / _print_device_list / _print_live_result / cmd_live / _open_settings_window / cmd_tray`，
  只依赖 stdlib + `config.load_config` + `i18n.I18n` + `interpret.live`；cli.py 原位 `from .cli_live import ...` re-export，
  `build_parser`、`cmd_interpret/cmd_meetings`（引用 `_fmt_clock`）与 `_run_legacy` 均无需改动；cli.py 4950 → 4609 行（累计 6497 → 4609，−29.1%）。
  冒烟测试 `tests/test_cli_split_stage3.py`：re-export 身份 + parser 含 live/tray/portal + 无双份定义 + `_fmt_clock` 行为。
- 后续阶段（Proposed，未实施）：copilot/business 组、`build_parser`（932 行）按命令组切分到各子模块、
  settings_ui（2107）/ pet_assistant（1993）/ superbody（1482）/ nn 算子族拆分。
- 后果：+ 长期可维护、可独立单测；− 仍需多轮投入；拆出模块与原模块间需避免双份实现漂移（已由冒烟测试锁住）。

### ADR-007：第三方学术资源门户接入（自研 API）与"抗失效固化"
- 状态：Accepted（已实施：`amika_ng/academic_portal.py` + `amika portal` 子命令 + 10 例离线测试）
- 背景：用户自购第三方学术资源门户（卡密登录 + CNKI 风格检索），用于找论文 / 采集训练语料。商家口头称"账号永久有效"，
  但该承诺无任何技术/合约保障：第三方资源天然可能改版、换域名、限流、跑路、关站。因此**不信"永久"，只信"实测"**——
  能力必须"用得上但不依赖"。
- 决策：
  1. **纯标准库 API**：`AcademicPortal.login/enter/search`（urllib，无第三方依赖），结果解析 `parse_grid` 为纯函数；
     凭据只走本机（环境变量 `AMIKA_PORTAL_CARD/PWD` 或 `~/.amika/academic_portal.json`，权限 600），**绝不入仓库**。
  2. **多线路回退**：`BASE_CANDIDATES` = 直连 IP → 线路一域名 → 备用域名，登录逐条尝试；`enter()` 从 /dbItem/1 页面解析
     GO_URL，失败再轮询 setdomain 候选主机并重试。
  3. **本地缓存固化**：每次成功检索元数据落盘 `~/.amika/portal_cache/grid_<sha1>.json`；站点失效自动回退读缓存
     （`source=cache, stale=True`），`--offline` 可只读缓存。
  4. **公共开放源兜底**：`openalex_search()`（api.openalex.org，免卡密）返回同结构结果；`--source auto` 时门户失败自动切换。
  5. **语料永久化**：`to_corpus_jsonl()` 把题名/作者/来源/时间/链接追加进本地 JSONL（按 link/title 去重），
     站点关了语料仍在，不依赖站点存活。
  6. **诚实边界**：PDF 原文下载需要门户 /doDownload 的 ddata 签名（站点侧 md5）且由 CNKI 风控令牌（TrackRisk auc）触发；
     纯 HTTP 拿不到、也不伪造/绕过风控 —— 本模块只做检索与元数据，PDF 请在浏览器打开链接人工下载。
- **第二轮加固（2026-12-23，把"订死"再推一层）**：
  - 公共源兜底从单源变链式：`multi_source_search` 依次 OpenAlex → Crossref → arXiv（均免卡密，同结构结果），
    `--source auto` 门户失败自动走链，`--source openalex|crossref|arxiv` 可指定；全部失败时 `PortalError` 列出每个源的错误。
  - **本地语料成为第一公民**：`--save-jsonl/--corpus` 写入的 JSONL 可用 `--source corpus` **离线检索**
    （`search_corpus`：标题加权 3× + 作者/期刊匹配，断网/关站也能找）；`corpus_files()` 默认合并
    `~/.amika/portal_corpus/*.jsonl` 与仓库 `data/paper_corpus.jsonl`（环境变量 `AMIKA_PORTAL_CORPUS` 可追加）。
  - **批量采集**：`amika portal 深度学习 --pages 5 --size 20 --corpus data/paper_corpus.jsonl` 逐页抓取并去重入库（`harvest`），
    站点中途失效自动切公共源继续；单条/整页失败只记 `errors` 不丢已得数据。
  - 测试：`tests/test_academic_portal.py` 扩到 17 例（Crossref/arXiv 解析、链式回退顺序与全挂报错、语料离线检索、多页采集去重、corpus 源 CLI）。
- **第三轮：语料 → 自研模型训练问答桥接（自研消化，不依赖第三方训练平台）**：
  - `portal_to_qa(records)`：每条论文语料生成 1 条事实问答（标题→作者/期刊/日期/链接），同一检索词 ≥2 条时再生成 1 条"相关论文推荐"问答；
  - `export_training_jsonl(corpus, out)`：读本地论文语料 JSONL → 去重写出训练问答 JSONL（默认 `data/supermodel/paper_corpus/paper_pairs.jsonl`）；
  - `training_data.collect_text_pairs(..., include_papers=True)` 自动并入 `paper_pairs.jsonl`（文件不存在时为空，不影响既有语料）；`text_data_summary` 新增 `paper_pairs / paper_file`；
  - CLI：`amika portal 深度学习 --pages 3 --corpus data/paper_corpus.jsonl --qa-out <论文问答.jsonl>` 一步完成"检索→语料→训练问答"；`amika portal --export-qa [--corpus 文件]` 可把已有语料整体转问答；
  - 测试：`tests/test_portal_training_bridge.py` 4 例 + `tests/test_selfmodel_training_data.py` 6 passed（既有语料汇总不受影响）。
  - 诚实边界：论文元数据只能支撑"文献事实/推荐"类问答，不等于学会论文正文知识；正文级训练需先取得原文全文（受门户签名/CNKI 风控限制，未做）。
- **第四轮：论文问答真正接入训练主入口（`train_from_config`）**：
  - 发现衔接断点：`train_from_config` 自己拼 `种子 + 扩展 + 真实对话 + 额外传入`，并未读 `paper_pairs.jsonl`；
  - 修复：抽出 `train.collect_train_pairs(paths, conversations=, extra_pairs=, use_extended=)`，在末尾并入
    `<store>/paper_corpus/paper_pairs.jsonl`（文件不存在则为空，不影响既有训练；损坏行由加载器跳过），
    `train_from_config` 改用该函数；训练日志与 meta/summary 新增 `paper_pairs` 计数；
  - 测试：`tests/test_portal_training_bridge.py` 增至 4 例（含"空库不退化"与"train_from_config 必须调用 collect_train_pairs"源码回归断言），19 passed。
  - 后果：`amika portal … --export-qa` 产出的论文问答无需任何手工搬移，下一次自研训练自动消化。
- **第五轮：正文级训练（自研解决，只走公开开放获取，不碰风控）**：
  - 边界：门户 `/doDownload` 的 `ddata` 签名 + CNKI TrackRisk 令牌仍不伪造、不绕过；改为自研"OA 全文通道"——
    只抓 arXiv PDF、OpenAlex 给出的 OA `pdf_url`/`oa_url`、记录自带直链 `.pdf`，无 OA 的中文记录直接跳过记 `no_oa_fulltext`；
  - 新模块 `amika_ng/paper_fulltext.py`（纯 stdlib + 可选 pypdf）：
    `fulltext_candidates`（显式 pdf_url → arXiv abs→pdf → DOI→OpenAlex OA 解析）、`fetch_pdf`（仅 http/https、仅 `%PDF` 开头、限 30 MB）、
    `extract_pdf_text`（优先 pypdf；缺失/失败时退回自研最小 PDF 解析器：`FlateDecode` 解压 + `Tj/TJ/'/"` 文本串 + `Td/T*` 换行）、
    `chunk_text`（段落/句子切 160–700 字片段）、`fulltext_to_qa`（1 条摘要问答 + 段落续写对）、
    `harvest_fulltext`（txt 落 `~/.amika/portal_corpus/fulltext/`，问答落 `<store>/paper_corpus/fulltext_pairs.jsonl`，跨轮去重）；
  - CLI：`amika portal --fulltext [<检索词> | --corpus 语料.jsonl] [--max-papers N] [--fulltext-dir 目录] [--fulltext-out 文件]`；
  - 训练并入：`training_data.collect_text_pairs(include_papers=True)` 同时读 `fulltext_pairs.jsonl`，`text_data_summary` 加 `fulltext_pairs/fulltext_file`；
    `train.collect_train_pairs` 返回 5 元组（多出 `n_fulltext`），日志与 meta/summary 加 `fulltext_pairs`；
  - 测试：新增 `tests/test_paper_fulltext.py` 6 例（自造最小 FlateDecode PDF 测内置解析、pypdf/内置自动、转义、候选、HTML/超限/非 http 拒绝、摘要+续写问答、采集→训练并入与二次去重），
    与 `test_portal_training_bridge.py` 合计 10 passed；门户+训练数据回归 21 passed。
  - 诚实边界：正文级对=摘要问答+段落续写（续写对刻画论文行文，不等于"学会推理"）；无 OA 全文的中文论文仍只有元数据级问答；pypdf 缺失时内置解析器对 CID 中文字体不可靠（诚实降级，不假装成功）。
- 后果：+ 检索/语料能力可编程、可缓存、可兜底、可离线复现；− 仍受第三方站点可用性影响（已用缓存+OpenAlex 缓解），
  上游改版时 `parse_grid` 需同步更新（已有 fixture 测试锁住结构）。

### ADR-008：加入 GitHub topic `jimeng`（即梦生态）+ 研读登记
- 状态：Accepted（已执行：仓库 topics 已加 `jimeng / dreamina / ai-assistant / local-first / chinese-nlp / self-hosted-ai / llm / desktop-pet / voice-assistant`）
- 调研（GitHub topic:jimeng，103 个仓库，stars 排序）：`iptag/jimeng-api`（1041★，即梦/Dreamina 文生图/图生图接口逆向封装）、
  `A-cat-with-carrots/OnlyShot`（468★，短剧流水线：剧本→分镜→图→视频→剪辑，集成即梦/Seedance）、
  `op7418/guizang-audio-drama-skill`（76★，即梦出静态图 + 代码驱动运动）、`liyupi/ai-desktop-outfit-video`（58★）等。
- 借鉴（clean-room，只学思想不复制代码）：① 生成后端适配器接口（文生图/图生图/文生视频统一 `generate()` 契约，
  即梦只是其中一个 provider，可替换、可离线回退）；② 分镜→图→视频的"失败模式沉淀"（把 17 类失败模式做成校验表）；
  ③ 提示词模板化（题材模板 + 结构槽位）。AmikaNG 已有即梦相关能力（dreamina-canvas CLI / 即梦短剧 skill / 自研
  分镜与视频管线），下一步把"适配器接口 + 失败模式校验"并入 `maker.py` / 视频管线（Proposed，本轮未改代码）。
- **已落地（本轮）：`amika_ng/gen_backends.py` 统一生成后端适配器契约（clean-room 自写，未复制任何第三方代码）**：
  - 契约：`GenRequest(kind=image|image_edit|video, prompt, count, size, reference_images, duration, seed, template/template_slots, output_dir)` →
    `GenResult(ok, provider, kind, assets, meta, error, attempts, findings)`；
  - 后端：`JimengCliBackend`（即梦外部 CLI 适配器：`config.gen_backends.jimeng_cmd` 或 `AMIKA_JIMENG_CMD` 配命令，
    按 `<cmd…> --kind --prompt --size --count --out-dir [--ref]… [--duration] [--seed]` 调用，扫描本次新写入的图片/视频文件为产出；
    未配置即 `available()=False`，不绕过任何鉴权）、`ImageGenBackend`（复用现有 image_gen：OpenAI 兼容/Gemini/ComfyUI）、
    `OfflineMockBackend`（离线占位 PNG）；`resolve_chain` 默认 `jimeng → image_gen → mock`，`generate()` 逐个尝试直到产出通过校验；
  - 失败模式校验表（自研沉淀，非抄第三方）：`validate_request` 10 类（类型未知/空提示词/过长/过短 warn/数量越界/尺寸无效/宽高比极端/尺寸过小 warn/
    时长越界/参考图过多/缺失/空文件/改图无参考图），`validate_result` 9 类（无资产/资产缺失/0 字节/魔数不匹配/过小 warn/视频拿到图/图拿到视频/数量不足 warn/后端失败）；
  - 提示词模板：`PROMPT_TEMPLATES`（character_keyframe / scene_establishing / product_shot / storyboard_shot / image_edit）+ `render_prompt`（缺槽位报错）；
  - 测试：`tests/test_gen_backends.py` 8 例（请求与产出校验、模板渲染、离线 mock、假即梦脚本成功/二次覆盖仍算新产出、假脚本失败自动回退 mock 且 attempts 留痕、未配置即梦时 video 无后端诚实报错），8 passed。
  - 诚实边界：即梦无官方 SDK 直连、未内置任何密钥；视频只有配置了即梦 CLI 才可用（无在线视频后端）。

### ADR-009：自研模型核心引入 SiTU-GLU 与 Attention Residuals（默认关闭的架构选项）
- 状态：Accepted（已实施并通过数值梯度校验）；依据=cleanroom §9（Kimi K3 arXiv:2607.24653v2 §2.2/§2.3.2 公开方法，clean-room 手写，未复制源码）。
- 决策：在 `nn.py` 增加 `SiTUGLU` 与 `DepthAttention` 两个基础 Module；`TransformerBlock`/`TransformerLM` 增加 `ffn_type`（swiglu|situglu）
  与 `residual_mode`（standard|attnres）开关，默认值保持旧行为不变（不改变既有 state_dict 键、参数量与 RNG 消耗）；
  `NumpyBackend` 配置/检查点记录这两项。AttnRes 模式把残差从固定单位权重求和换成每层伪查询 w_l 对 `[embedding, f_1..f_{l-1}]`
  的 RMSNorm 深度 softmax 检索，末端 `depth_out` 再聚合一次后进入 `ln_f`（自研收口，论文未规定终点细节）。
- 备选：只作研究脚本不进主核（否决：难以被训练管线与检查点复用，也失去回归测试保护）；在 `旧版MoE模型（已清理）`（主训练用模型）里直接改
  （留待后续：旧版MoE模型（已清理） 是独立手写前向/反向，需要另做一套推导与 gradcheck，先在最标准的 `TransformerLM` 上验证原语）。
- 后果：+ 有界 FFN 与深度选择性残差原语可用、可 gradcheck、可对比实验；− 主力 `旧版MoE模型（已清理）` 尚未接入（待办）；
  AttnRes 额外持有全部层输出（O(L·d) 显存）与 (L+1)·d 参数，小模型可承受，大模型需 Block AttnRes 分块（未实现）。
- 证据：`tests/test_selfmodel_situ_attnres.py` 10 passed；原有 nn/hybrid/compat/blocks 回归 53 passed。

### ADR-010：自研模型核心引入 GDN token mixer 与 Engram 条件记忆（默认关闭的架构选项）
- 状态：Accepted（已实施并通过数值梯度校验）；依据=cleanroom §10（mHC arXiv:2512.24880、GDN arXiv:2412.06464、Engram arXiv:2601.07372 公开方法，harmony 为借鉴公开线格式思想的自研契约；clean-room 手写，未复制源码）。
- 决策：新增 `amika_ng/selfmodel/cleanroom_layers.py`（`ManifoldHyperConnection`、`GatedDeltaNet`、`EngramMemory`）与 `amika_ng/harmony_format.py`；`TransformerBlock`/`TransformerLM` 增 `mixer_type="attn"|"gdn"`，`TransformerLM` 增 `use_engram=False, engram_slots=97`；`NumpyBackend` 配置与检查点透传。默认值保持旧行为、state_dict 键与 RNG 消耗不变。GDN 复用 `self.attn` 槽位，Engram 置于 blocks 之后 `ln_f` 之前（standard 与 attnres 路径均接入）。
- 备选：直接把 mHC 多流残差改入 TransformerLM（否决本轮：需重写残差结构与所有反向路径，先以独立原语验证并保留待办）；harmony 立即替换现有聊天模板（否决：会破坏现有 CLI/会话测试与输出契约，先提供往返可测的独立模块，接线另立待办）。
- 后果：+ token mixer 可切换为线性注意力、可选条件记忆查表、结构化线格式可往返解析，均经数值梯度校验；− mHC 仅独立原语未接入主核；harmony 未接入 CLI/聊天渲染；主力 `旧版MoE模型（已清理）` 尚未接入任何新原语；GDN 递推反向为 Python 逐时刻 BPTT，长序列训练速度慢（小模型验证为主）。
- 证据：`tests/test_selfmodel_cleanroom_layers.py` 15 passed（含 4 例接线：GDN block gradcheck、GDN LM 训练、Engram LM 参数数值梯度与训练、非法 mixer）；合并 situ_attnres 25 passed；回归 87 passed；NumpyBackend gdn+engram+attnres 检查点往返 logits 差 0.0。

## ADR-011：自研超模部署引擎、安装器现代化与三模块并入主核

- 状态：Accepted（已实施）；依据=本轮 clean-room 部署研读（docs/cleanroom_deployment_learning_2026.md）。
- 决策 1（部署引擎）：新增 `amika_ng/deploy.py`（`amika-deploy/v1` 清单、`probe_host`/`choose_tier`/`plan_deployment`、`write_deployment`、`doctor_deployment`、`verify_deployment`、`pull_artifact`、`uninstall_deployment`）与 `amika_ng/cli_deploy.py`（`amika-ng deploy manifest|plan|apply|doctor|serve|pull|verify|status|uninstall`）；部署产物统一对接既有 `amika_ng serve` 网关的 OpenAI 兼容端点。纯标准库，不复制第三方推理引擎源码。
- 决策 2（安装器）：新增一行引导脚本 `installer/install.ps1` / `installer/install.sh`（venv + `amika-ng` shim + `deploy doctor`）、Inno Setup 脚本 `installer/AmikaNG.Setup.iss` 与 `build_inno.ps1`；`amika_installer.py` 增 `--dry-run` / `--uninstall`。统一品牌 logo 落于 `amika_ng/assets/branding/`，并同步 installer 图标、MSIX 磁贴、README、docs/site。
- 决策 3（三模块并入主核）：`humanize_toolbox.py`、`design_taste_toolbox.py`、`industry_experts.py` 移入 `amika_ng/selfmodel/` 成为主核文件（主核 60→63，均直接使用 NumPy）；旧 `amika_ng/*.py` 保留薄转发以兼容旧导入；能力调度器 handler 改为 `selfmodel.<module>:<fn>`。
- 后果：+ 部署/自检/启动/卸载闭环，安装可预览可卸载，三模块归口主核；− Inno Setup 需外部 `ISCC.exe` 才能产出 exe；旧路径 shim 保留为兼容层（toolbox 分类 writing_design_experts）待后续清理。
- 证据：`tests/test_deploy.py` 8 passed、`tests/test_installer_modern.py` 4 passed、`test_selfmodel_humanize_taste` 12 passed、`test_selfmodel_industry_experts` 4 passed、`test_architecture_audit` 2 passed、`scripts/verify_selfmodel_toolbox.py` 预检 OK。

## ADR-012：AmikaNG 龙女 AI 助手自研桌面界面（设置并入 + 龙女按需侧载）

- 状态：Accepted（已实施）。
- 决策：采用本机浏览器 `--app=<url>` 独立应用窗口 + 纯标准库 `webui` 本地 HTTP 服务，不引入 Electron/WebView2 或第三方桌面壳；界面源码自研于 `amika_ng/assets/desktop/index.html`，由 `amika_ng/desktop_ui.py` 注入版本并负责窗口启动。界面源码全部自研，不含任何第三方桌面助手代码、脚本、样式、图标或远程资源；浅色侧载布局仅作通用交互形态参考，品牌与文案始终为 AmikaNG / 东方青龙（龙女）。左侧导航含对话 / 智能家居 / 设置；原 Tk 设置中心通过 `/api/settings`（GET/POST，密钥脱敏、留空保持）与 `/api/settings/test` 并入主界面。东方青龙（龙女）形象位于右侧 `#sidecar`，默认 `translateX(105%)` 隐藏，首次打开才加载 `/api/avatar` 并启动 canvas；关闭时取消 RAF、停止口型与 TTS（懒加载 + 关闭停渲染）。
- 触发与配置：`ui.dragon_girl.mode=auto|always|off`、`auto_hide`、`open_on_voice`、`scale`；支持手动按钮、发送消息、语音输入、TTS 朗读、`/数字人` 命令。
- 后果：+ 零新增运行时依赖，PWA/移动端仍可使用同一入口；设置统一落盘 `config.json` 并在下次对话按新配置重建 assistant；− `--app` 窗口依赖本机 Chrome/Edge，无浏览器时回退系统默认浏览器；`dragon_girl` 仅在 webui 桌面界面生效，经典 Tk 桌宠不读取该项。
- 证据：新增 `tests/test_desktop_ui_043.py` 8 项通过；`tests.test_features_017` WebUI 11 项通过；回归 `017+018+043` 共 64 项仅 1 项存量 iOS 脚本执行位失败。

## ADR-013：成长闭环主核化（学期账本 / 能力门禁 / 自研训练计划）

- 状态：Accepted（已实施）；依据=架构检查与优化（2026-12-23），对齐华智冰项目公开能力目标（持续学习、按阶段成长、创作/推理/编程/情感交互），clean-room 自研，不复制任何第三方源码。
- 身份口径：产品身份与实体**只仅仅是东方青龙（龙女）**；不是华智冰、不称「虚拟学生」、不做「华智冰式虚拟学生 × 东方青龙化身」，只借用公开的成长能力路线作为架构目标。
- 需求摘要：
  - 功能：把散落在 `train.py`（课程+防遗忘回放）、`eval_harness.py --growth`（成长曲线+记忆保持红线）、`persona/pet_emotion`（情感）、`maker/generative_pipeline`（创作）、`agent/coding_skills`（推理/编程）的能力，统一收口为可查询、可晋级、可追踪的成长状态机。
  - 非功能：主核纯 NumPy+标准库、审计 0 外部 ML 依赖；状态原子写入（临时文件 + replace）；能力调度器可动态发现；不破坏既有 CLI/训练/评测契约。
- 架构图：

```mermaid
flowchart LR
  Cap["能力调度器 growth.status / record / plan"] --> Ledger["GrowthLedger（学期状态机 + 能力门禁 + 原子账本）"]
  Ledger --> Train["selfmodel/train.py\n课程 stages + replay_ratio + snapshot_steps"]
  Ledger --> Eval["experiments/eval_harness.py --growth\n成长曲线 + memory_retention≤1.15"]
  Ledger --> Skills["创作 maker / 推理 agent / 情感 persona\n各自固定评测集"]
  Eval --> Metrics["能力分 + retention_ratio"]
  Metrics --> Ledger
```

- 决策：新增 `amika_ng/selfmodel/growth.py`：6 个学期阶段（year1-fall→year4），每阶段带能力里程碑（creation/reasoning/coding/multimodal/knowledge/emotion 0–1）与 `retention_ratio ≤ 1.15` 红线；`GrowthLedger.evaluate/record/status/plan` 负责评测、晋级、持久化到 `data/growth/growth_ledger.json`、输出课程参数提示（stages/replay_ratio/snapshot_steps）；注册 `growth.status`、`growth.record`、`growth.plan` 三项低风险能力（模块归主核，自动进入 100% 覆盖率）。同时统一方向文档身份措辞。
- 备选与否决：把成长逻辑塞入 `capabilities.py`（否决：调度器会膨胀且难测试）；用数据库存账本（否决：引入运维复杂度，JSON 原子写足够）；直接把成长分数接入自动训练触发（否决：先只给计划与门禁，训练仍需显式发起并过评测红线，避免无人值守烧卡）。
- 权衡：+ 目标对齐有了可执行骨架，阶段推进有据可查，避免「成长」停留在口号；− 能力分当前需外部评测写入，尚未自动跑完所有固定题集；跨学期知识保持仍依赖 `eval_harness` checkpoint 序列；单机 JSON 账本不支持多机并发写入。
- 风险与缓解：能力分被虚高填报 → 固定评测集与样例级明细留档、门禁不替代红线；情感分主观 → 以情绪识别/映射一致性与长程记忆一致性代理指标；身份漂移 → 文档与单测均断言仅东方青龙（龙女）。
- 证据：`tests/test_selfmodel_growth.py` 8 passed（含学期晋级、回放红线阻断、持久化、毕业、能力调度器调用与身份文档断言）；`scripts/audit_architecture.py` 审计 214 模块（69 主核 + 145 工具箱），覆盖率 100%，外部 ML 违规 0、跨层违规 0。
- 补充（2026-12-23）：新增 CLI 命令组 `amika_ng/cli_growth.py` 并接入 `amika-ng growth status|plan|record`（支持 `--metrics` / `--metrics-file` / `--store-dir` / `--json`），账本从库接口贯通到用户可执行入口；`tests/test_selfmodel_growth.py` 增至 10 passed；架构审计 215 模块（69 主核 + 146 工具箱），覆盖率 100%，违规 0。

## ADR-014：提示词可靠性评测主核化（来自 Kaggle PRISM 思想，clean-room 自研）

- 状态：Accepted（已实施）；依据=2026-12-23 Kaggle 社区每日学习（`docs/kaggle_daily_learning.md`），思想来源：<https://www.kaggle.com/code/shinesword/prism-notebook/input>，只借鉴公开指标概念，未复制第三方源码。
- 决策：新增 `amika_ng/selfmodel/prompt_eval.py`（纯标准库 + NumPy）：`parse_choice` 从回复解析选项；`summarize_predictions` / `evaluate_responses` 输出 `recovery_rate`、`accuracy`、`agreement`（跨提示写法一致率）、`prompt_sensitivity = 1 - agreement`、`consistent_wrong_rate`、`variant_accuracy`。能力调度器注册 `eval.prompt_reliability`（低风险）。
- 权衡：+ 把「问法一换就翻车」从总分里分离出来，避免把提示敏感性误当能力不足或把偶然命中误当掌握；+ 无模型依赖、可离线单测；− 目前是纯评测汇总函数，尚未接入真实模型批量出题与成长账本，真实评测集待补。
- 身份与合规：产品实体仅东方青龙（龙女），不称虚拟学生、不做第三方人物/项目化身；评测指标仅借鉴公开概念，全部 Python 自研实现。
- 证据：`tests/test_selfmodel_prompt_eval.py` 5 passed，与 `tests/test_selfmodel_growth.py` 合计 15 passed；架构审计 216 模块（70 主核 + 146 工具箱），覆盖率 100%，外部 ML 违规 0、跨层违规 0。

## ADR-015：青龙 AI 助理 × 自研多模态超级大模型统一架构（身份仅东方青龙·龙女）

- 状态：Accepted（设计已实施为架构基线文档 `docs/architecture_qinglong_assistant_multimodal.md`；`multimodal_bridge`、成长账本自动回填、成长曲线矩阵入账、知识三态评测、SSD 研究工具、P1 curriculum/replay/snapshot、6 情绪档位、tokenizer 词表统一与多模态扩容脚本均已于 2026-12-23 落实，见架构文档 §5.3；未执行的大规模真实语料训练不宣称）
- 背景：青龙 AI 助理（桌面/桌宠/CLI/gateway 编排与能力）与自研多模态超级大模型（`selfmodel` 文本/视觉/音频/对齐/训练）需要组合成一条可检查的研发主线；同时必须防止方向叙事漂移为「虚拟学生」或第三方人物化身。
- 决策：确立 L0–L5 分层：L0 身份/安全（仅东方青龙·龙女、风险确认、质量门）→ L1 无状态交互入口 → L2 `SuperMultimodal` 助理编排（记忆/情绪/agent/能力/成长）→ L3 `selfmodel` 多模态模型核心（文本主干、`multimodal_io`、`multimodal_core`/`mm_lite`、`multimodal_alignment`、P1 检查点）→ L4 能力工具层 → L5 数据-训练-评测-成长飞轮。前端只经 `SuperMultimodal`/gateway 进入；模型只经 `resolve_brain()`/`ModelBackend` 接入；所有工具经 `CapabilityDispatcher` 风险分级；成长只接受固定评测证据。
- 身份口径：产品实体只仅仅是东方青龙（龙女）；不是华智冰、不称虚拟学生、不做「华智冰式虚拟学生 × 东方青龙化身」；仅以华智冰项目公开能力路线（持续学习/阶段成长/创作推理编程情感/数据知识双轮/多模态）作为方向参考，全部 clean-room 自研。
- 优化内容：新增统一架构文档与架构契约测试；显式固定多模态唯一链路；P1 云训练扩展语料/低学习率续训结果纳入模型资产登记证据；成长账本与审计门禁关联。
- 权衡：+ 助理与模型组合边界清晰、可审计、身份不漂移；+ 已提供 `multimodal_bridge` 挂点并完成小规模多模态联合训练烟测与条件生成验证；− 烟测不等同于大规模端到端多模态预训练，P1 文本检查点与多模态编码器尚未做大规模联合训练。
- 证据：2026-12-23 P1 扩展语料（7644 对，剔除固定门）从 step900 best 以 lr=6e-5 续训 3000 步：val_loss 1.7247、gate_loss 1.3444（前值 2.1221）；v3 权重已发布 Kaggle 权重集与 Model v2（58.5M）并归档 Drive `AmikaNG/p1/ckpt_v3`；本机 `amika_p1` 后端经 deploy 落盘后 HTTP 真实推理返回 `"你好！我是艾米卡，"`；成长账本自动回填真实 v3 meta（val_loss 1.7247 / gate_loss 1.3444，passed=false）；`eval_harness.py --growth --seeds 1 --steps 40` 三臂曲线转矩阵写入成长账本（3 条记录）；多模态扩容 `scale_medium` 467,328 参数/120 步 eval loss 4.9032→0.0331、token accuracy 1.0（合成数据）；P1 后端状态 `model_vocab=32000/tokenizer_vocab=4512/effective_vocab=4512/vocab_unified=true`；`scripts/audit_architecture.py` OK（221 模块=74 主核+147 工具箱，覆盖率 100%，外部 ML/跨层违规 0）；相关 8 个测试文件 50 passed。


## ADR-016：视频生成只走离线云产线，LongCat-Video 不进运行时

- 状态：Accepted（离线产线方向已定，云上试点未执行）
- 背景：美团 LongCat-Video（MIT，13.6B，T2V/I2V/视频续写）+ LongCat-Video-Avatar 1.6（音频驱动说话头，口型自然度与长视频误差累积有专门优化）质量明显高于本机可承载范围；本机为 GTX 1050 3GB 显存、16GB 内存，13.6B 权重即使用 4bit 量化也无法装入，硬跑只会得到不可用的低分辨率碎片。
- 决策：
  1. LongCat-Video 定位为**离线内容生产线**，只在云 GPU 上跑，产出成片/片段归档到内容库，**不作为运行时依赖**、不进网关、不进桌宠主循环。
  2. 实时交互仍走已定的三级推进：立绘 + TTS + 表情口型 → Live2D → 实时视频驱动；Avatar 只用于产出高质量离线演示素材与教学片，不替代实时链路。
  3. 所有产出统一标注「AI 生成」并登记模型名、版本、参数与来源（沿用内容溯源登记口径），不复制第三方角色与素材。
- 备选与否决理由：
  - 本机量化硬跑：显存不足，产物质量不可用，否决。
  - 直接接第三方 SaaS 视频接口：可控性与成本不可预期，且会把角色一致性交给外部，暂不采用。
- 后果与风险：
  - ＋ 拿到长视频一致性与音频驱动口型的质量上限，可用于对外演示与课程素材。
  - － 引入云 GPU 成本与离线排队时延；权重许可（MIT 代码 + 模型权重条款）与素材版权需逐次核对。
- 验收口径（未执行，待排期）：云上 480p / 10s 片段先跑通；再用同一段 TTS 音频跑 Avatar 口型，与自研实时驱动做同帧对比，记录延迟与口型吻合度，结论回写本节。

## ADR-017：自研原型核对外走 augment 模式，语言由遵守人格的通道生成

> **状态：已废止（2026-12-28 复核确认）**
> 本 ADR 的 `mode = pure | auto | augment` 三档开关、兜底链 `["deepseek-web-chat","gpt-6.2-sol","copilot"]`、
> `_scrub_identity` 身份改写**代码已全部删除，不留开关**。现行口径：自研超模是唯一模型本体（不出人格、不接第三方兜底、
> `serve_super` 只有 `self_only` 一条路），第三方通道只用于训练/教师蒸馏与研发线，见 `amika_ng/product_policy.py`、
> `docs/ROADMAP_PRODUCTION.md`。以下正文是 2026-12-23 的现场记录，仅作追溯，不得据此恢复实现。

- 状态：Accepted（已实施并实测）
- 背景（2026-12-23 现场故障）：DSH NEXT 选「Amika Super 1（自研本地核）」后回复是
  「我是阿米卡（Amika你的桌面伙个нов、好你今天…」这类碎片，界面还提示「已达到输出 token 上限」。
  取证：该核实测 `params=248928 / n_layers=2 / vocab_size=860 / max_seq=160`，
  经网关 `POST /v1/chat/completions` 直测输出即为上述乱码；同一时刻 `gpt-6.2-sol` 通道回答正常。
  即**接线没错，是能力不够**：24.9 万参数、860 词表的核不可能承担开放对话。
- 追加取证（同一轮）：
  1. `system` 人格提示对 Copilot 通道**无效**——直接注入后仍自报「我是 Microsoft 365 Copilot」；
     把角色设定写进 user 消息也只得到「如果你想玩角色扮演，我也可以用东方青龙的口吻」。
  2. DeepSeek 网页通道**遵守** system 人格提示，实测回答「我是 Amika，东方青龙，AmikaNG 的自研助手」。
- 决策：
  1. 网关新增 `supermode` 配置：`mode = pure | auto | augment`，默认 **augment**。
     augment = 自研核照常跑一次（保留人格/指标/成长账本用途），**正式回复的语言由兜底链生成**；
     auto = 质量门判坏才兜底；pure = 只有自研核原样输出（研究用途）。
  2. 兜底链 `["deepseek-web-chat", "gpt-6.2-sol", "copilot"]`：优先选**遵守人格**的通道，
     Copilot 仅作最后兜底，并对自报家门句做身份改写（`_scrub_identity`）。
  3. 质量门 `_super_text_bad()`：退化 / 混排（汉字+西里尔·假名·谚文）/ 替换符与控制字符 / 低二元组覆盖，
     命中即判坏。实测能拦住 `…伙个нов…` 这类真实乱码。
  4. 模型显示名改为「Amika Super 1（自研核 248K · 云端语言）」，不再暗示自研核独立对话。
- 备选与否决：靠提示词让云端模型扮演龙女（Copilot 拒绝，DeepSeek 可行 → 故选 DeepSeek 当主语言引擎）；
  继续用质量门 + Copilot 单通道（身份外泄，需后处理，降级为最后兜底）。
- 后果：＋ 对话立刻可用且人格一致；＋ 自研核仍在链路里可观测、不被假装修好。
  － 「自研」与「云端出语言」的边界必须显式标注，不能对外宣称 248K 核能对话；
  － DeepSeek 网页通道依赖登录态，token 过期会退化到下一档，需看护告警。
- 验收口径：`POST /v1/chat/completions` 传 `model=amika-super-1`（非流式与流式各一次）返回
  以「我是 Amika，东方青龙」开头的正常回复，响应头 `X-Amika-Fallback: deepseek-web-chat`。
## ADR-018：网关侧跨会话长期记忆 + 通道失效不再静默降级

> **部分废止（2026-12-28）**：第 2 条里「自研核 + 云端语言整链 128000 上下文」的声明口径已作废——
> 超模服务只声明自身真实窗口（ctx=192），不再借云端语言标称能力。记忆层（第 1 条）与网关显式报错（第 3 条）仍然有效。

- 状态：Accepted（已实施并实测）
- 背景（2026-12-23 用户诉求链）：
  1. 用户要求「需要有长期记忆」——DSH 会话一关，前文全丢；网关侧虽早有 `memory` 配置段
     （`db_path`、`embedding=hashing/256`）与 `selfmodel/memory_store.py`（SQLite+FTS5+NumPy 向量），
     但 `gateway.py` **一行都没调用**，即配置在、能力在、链路没接。
  2. 语音测试连续报错：先是 `pi-ai detected context overflow for model "amika-super-1"`，
     换模型后又出现 `MODEL_SWITCH_COMPACTION_FAILED: …reserves 8192 completion tokens and
     65536 headroom tokens of its 64000-token context window, leaving no pressure budget`。
  3. 期间 DeepSeek 网页通道 token 报 `INVALID_TOKEN`。路由器对「无人认领的模型」的处理是
     **静默退回默认后端**（自研核），于是界面表现为「回复不正确 / 空回复」，
     请求的模型名与实际回答的通道完全不符，且没有任何提示。
- 决策：
  1. **记忆落在网关层，而不是某个客户端**：新增 `amika_ng/chat_memory.py`，复用自研
     `MemoryStore`（按文件方式加载，绕开 `selfmodel/__init__` 的重量级依赖）。
     - 写：每轮对话落 `kind="turn"`，另用正则从用户话里挑出「我叫/我住/我喜欢/记住…」存 `kind="fact"`；
       内容按 `max_content_chars` 截断，`_looks_broken()` 拒收替换符/单字符刷屏/过短碎片，同内容去重。
     - 读：用最近一条 user 消息做混合召回；`0.65×字面二元组覆盖 + 0.35×向量余弦(归一化)` 打分，
       过 `min_score` 后取 top_k，压成一段 `【长期记忆·本地库自动召回】` 的 system 提示，
       明确要求模型「不要复述、不要说根据记忆」。
     - 作用面：`/v1/chat/completions`（流式/非流式/自研核 buffered 三条路径）与 `/api/chat`（Ollama）全部接入，
       因此 DSH、桌宠、CLI、任何 OpenAI 兼容客户端共享同一份记忆。
     - 管理面：`GET /v1/memory?q=&kind=&limit=`、`GET /v1/memory/stats`、`POST /v1/memory`、
       `POST /v1/memory/forget`；数据全在 `config.memory.db_path`，可查、可删、可备份。
  2. **客户端上下文声明按整条链路标，不按自研核标**：`/v1/models` 对 `amika-super-*` 输出
     `context_length=128000`；DSH 侧 `cordis.patch.yml` 把 `amika-super-1` 从 `4096/1024`
     提到 `128000/8192`，`deepseek-web-*` 从 `64000` 提到 `128000`（否则 8192+65536 的压实余量算不出正数）。
     事实层面要写清：**自研核自身 `max_seq=160`，128000 是「自研核 + 云端语言」整条链路的能力声明**。
  3. **通道失效必须显式兜底，不许静默换核**：
     - `router._candidates()` 遇到没有任何后端认领的模型直接 `RouterError`，不再退回默认顺序；
     - 网关新增 `_fallback_reply()`：请求的通道报错（令牌失效/网络错误/模型下线）时按
       `supermode.fallback_chain` 换通道重试，成功则用 `X-Amika-Fallback` 响应头与
       `amika.fallback_model` 字段标明真实出语言的通道；流式路径先取到完整回复再 `_stream_buffered` 吐出。
     - 无 system 的请求自动补一层人格 system：实测网页通道在无 system 时会退化成自研核碎片输出。
  4. 运行配置同步：`deepseek-web` 因 `INVALID_TOKEN` 置 `enabled=false`（备份 `config.json.bak-dsweb`），
     兜底链调整为 `["gpt-6.2-sol", "copilot", "deepseek-web-chat"]`；`memory.chat` 增加
     `top_k/max_chars/write_turns/min_user_chars/min_score/max_content_chars` 六个旋钮。
- 备选与否决：
  1. 装 DSH 市场的记忆插件（`dsh-memory-evolve`、`dsh-fish-memory` 等）——否决：记忆会锁在单个客户端里，
     桌宠与 CLI 拿不到，且与自研 `MemoryStore` 形成两套库。
  2. 调低 DSH 的 `maxTokens` 来绕开压实余量不足——否决：治标，且压缩真实回答长度。
  3. 让自研核硬扛长上下文——否决：`max_seq=160`，物理上不可能。
- 后果：＋ 跨会话记忆可用，且对所有接入网关的客户端一致；＋ 通道挂了会被指出并接管，不再出现
  「选了 A 却由 B 回答且答错」；＋ 上下文声明与实际链路一致，语音模式不再触发 overflow。
  － 记忆召回基于哈希向量 + 二元组覆盖，属于字面级近似，不做真语义（后续可换 bge-small-zh）；
  － DeepSeek 网页通道仍处失效状态，需要重新登录拿 token 才能恢复该档。
- 验收口径：
  1. `POST /v1/memory` 写入一条，`GET /v1/memory?q=` 能检索到；`/v1/memory/stats` 计数增长。
  2. 两个**互不相关**的会话：第一条说「我叫张还扣，在喀山读书」，第二条只问「我叫什么名字？在哪读书？」，
     回答必须命中姓名与城市（2026-12-23 实测返回「你叫张还扣，在喀山读书」）。
  3. 请求已下线的 `deepseek-web-reasoner`，返回正常中文并以 `X-Amika-Fallback: gpt-6.2-sol` 标头说明。
  4. 无关问句（如「今天莫斯科天气如何」）召回为空，不注入任何记忆。

## 4. 风险与未执行项（诚实登记）
- 自研 TTS 机器人声、开放聊天残余乱码 = 原型边界，需真实语料/更大训练根治（未执行）。
- GDN 线性注意力与 Engram 条件记忆已于本轮作为 `TransformerLM` 的可选开关 clean-room 落地（默认关闭，见 ADR-010 / cleanroom §10），SiTU-GLU 与 Attention Residuals 见 ADR-009 / cleanroom §9；mHC 已实现为独立原语 `ManifoldHyperConnection`（gradcheck 通过）但尚未接入主核多流残差；harmony 线格式已实现为独立模块 `harmony_format.py`（往返测试通过）但尚未接入 CLI/聊天渲染；主力 `旧版MoE模型（已清理）` 仍未接入任何新原语；MXFP4 块量化已于第三轮落地（旧版权重量化模块（已清理），默认关闭，见 cleanroom §6）。
- 存量测试失败 2 项（F6）非本轮引入。
- ADR-006 已完成第一、二、三阶段（cli.py 创作组 + 研究/自模型组 + live/tray 组，6497 → 4609 行）；settings_ui/pet_assistant/nn、build_parser 与 cli.py 其余命令组（copilot、business）拆分未实施。
- 学术门户 API（ADR-007）：检索/缓存/OpenAlex 兜底/语料 JSONL 已有离线单测（10 例）；真实网络端到端在 vm 上验证过登录→入口→检索（返回 20 条/页、总数形如 384,592），Windows 本机因 Clash TUN 拦截 :5888 入口主机暂不能直连端到端（需关闭 TUN 或走 vm）；PDF 原文下载受门户 ddata 签名 + CNKI 风控令牌限制，未实现（诚实登记，不绕过风控）；正文级训练改走公开开放获取全文通道（paper_fulltext.py，见 ADR-007 第五轮），无 OA 的中文论文仍只有元数据级问答。
- 即梦 topic（ADR-008）：已加 topics、已调研登记，适配器/失败模式校验并入 `maker.py`/视频管线为 Proposed（本轮未改代码）。

## 5. 本轮验证证据
- 修复后质量探针重跑（data/diag_voice/probe_after_fix.log）：ASR 5/5 whisper 回退可用；CHAT 8/8 通顺
  （anthropomorphic 默认 True → 全部经大脑+质量门兜底 fb=True，人格契约保住）；TTS ok。
- 受影响测试文件复跑 55 passed（supercaps/persona/voice_fallback/026）；新增限幅 gradcheck 6 例 + 核心回归 80 passed。
- 全量回归（修复+抽离后，regress_full_quality2.log）：1271 passed / 14 skipped；失败 3 项均非本轮引入——
  2 项存量（F6：030 win32 ctypes 依赖检查、program_deps numpy 预导入），1 项环境/顺序 flaky
  （test_service 用户自启动注册表读回，单独复跑 11/11 通过；service.py/selfwin.py 本轮未改动）。
  本轮发现的两处回归（027 工具回复被误替换、persona 注入被绕过）已修复并复跑通过。
