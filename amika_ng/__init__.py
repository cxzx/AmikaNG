"""AmikaNG —— 自研 NumPy 主核本地优先桌面 AI 助手。

0.2.0：离线 AI 同传 / 会议记录与纪要、长期记忆库、多语言界面、系统托盘入口。
0.3.0：实时双轨采集（麦克风 + WASAPI 系统内录）、流式断句、置顶双语字幕窗、`live`、GPU 策略。
0.3.1：GTX 1050（Vulkan）实测修复 device lost（非 fp16 安全层数上限）、KV 估算修正。
0.4.0：环境自举（setup：检测 + 自动安装全部依赖/运行时/模型）、一体化启动（run：网关+托盘+同传）、
       EXE 安装程序（AmikaNG-Setup.exe）。
0.5.0：设置中心（AI 接口 / 本地模型目录与按配置推荐下载 / 环境自检修复 / 常规）、
       Windows ML（onnxruntime-directml：Silero VAD 经 DirectML/NPU/CPU 自动选择）、分片 GGUF、烧录式 EXE。
0.6.0：推理内核彻底融入程序——llama.cpp 改为内置托管官方原生 llama-server.exe（自研 GPU 策略 /
       显存阶梯 / SSE 流式，不再依赖 llama-cpp-python）；Windows ML 运行时（onnxruntime-directml）
       收编到程序私有目录 runtime/pydeps；原生 Win32 托盘（0.5.0 起无 pystray / Pillow）；
       写入 Windows 后台进程（系统服务 / 当前用户登录自启动）。
0.6.1：接入 Microsoft Copilot（自研直连引擎 copilot_direct：OAuth 2.0 浏览器授权码 + PKCE 登录微软帐号 + 直连
       Copilot 官方 SignalR WebSocket 聊天通道；完整内置在 AmikaNG 进程里，不依赖 Edge / 子进程，
       零第三方依赖；设置中心 AI 接口可直接登录微软帐号并作为 AI 推理后端使用）。
0.6.2：离线同传高精度模块落地（highprec.py：两遍识别 + 热词/术语注入 ASR/翻译 + 关键信息保护自动重译
       + 回译复核重试 + 领域记忆上下文 + 人工修正写回术语表）；全语种扩展（whisper 全部 100 种语言/方言，
       翻译提示词与设置下拉全覆盖，Piper 语音目录 30 种）；中文繁→简归一（Win32 LCMapString，零依赖）；
       新增校准评测 `calibrate`（CER/WER + 关键信息保真率，默认 98% 目标）与 `languages` 命令。
0.6.3：Microsoft Copilot 接入 Office Copilot 模型选择器：自动（Auto）/ Claude Sonnet 5.5 / Claude Opus 5.5 /
       Claude Fable 5（使用点数，可调思考强度 low…max）/ GPT-6.2 Sol / GPT-6.1 Sol；设置中心『AI 接口』
       与 `copilot models` / `copilot use` / `copilot ask --model` 均可选择；帧内 tone 与 URL 的
       scenario / licenseType 按模型自动路由（免费默认场景 / 随订阅包含 Starter / 付费 Premium）。
0.6.4：私有 Python 运行时（runtime/pydeps：onnxruntime-directml / numpy / sounddevice / soundcard 等）
       真正挂载进 AmikaNG 进程（sys.path[0] + os.add_dll_directory，onnxruntime 等直接来自私有目录，
       状态里标记 in_process / loaded_file）；llama.cpp 改为进程内直载 runtime/llama/llama.dll（纯 ctypes，
       零子进程 / 零端口 / 零窗口），模型加载、分词、解码、采样、流式输出都在 AmikaNG 进程内完成，
       llama-server.exe 仅作为缺少 llama.dll 时的回退。
0.6.5：界面多语言补齐——安装程序支持中/英/俄三语（系统语言自动识别、交互式语言选择、--lang 指定、
       帮助/日志/错误/快捷方式与说明全部本地化，所选语言写入 config.json 的 ui.locale；设置中心界面
       接入多语言资源并支持切换后即时刷新（静态控件、选项下拉、Copilot 状态与测试、模型/环境/同传说明）。
0.10.0：3D 龙女桌宠升级为 AmikaNG 主程序（单进程 · 单实例）——逐像素透明 OpenGL GPU 硬件渲染 3D 龙女
        （银发、金色分叉龙角、龙鳍耳、无翼中国龙蛇尾，10800+ 顶点 / 33 根骨骼蒙皮 / 2x 超采样 + 描边，
        软件 3D 与 2D 自动兜底），20 种动作（含坐下/打盹/吃东西）+ 视线跟随 + 拖动惯性 + Ctrl+拖动旋转 +
        滚轮缩放 + 单击摸头 + 桌面漫游 + 右键菜单；AI 助手全部能力并入同一进程：Win32 原生 AI 对话面板
        （聊天 / 工具 Agent / 看屏幕 / 语音输入 / 清空）、长期记忆、视觉看屏幕、自研 WASAPI 麦克风采集 +
        增强 + 转写、自研 TTS 播报与口型同步、一句话动作直令；网关 / 托盘 / 设置中心同进程运行，
        CreateMutexW 单实例互斥（重复启动唤起已有龙女窗口），`run` 即桌宠主程序。

0.11.0：自研 AI 模型 + 独立学术 / 独立科研能力并入同一进程——原创手写 NumPy 微型 Transformer
       （amika_ng.selfmodel：自创字节级 BPE 分词器、RMSNorm+RoPE+GQA 因果注意力 + SwiGLU、手写反向传播
       与 AdamW、KV cache 采样、进程内训练/续训/存取），单核作答的 AmikaBrain（无模式切换、无第三方
       兜底，答不好就如实记 degraded），自我进化（对话语料自动收集、验证集比较 promote/rollback、自科研
       蒸馏失败样本、代码进化提案+沙盒测试+备份回滚）；独立科研包（amika_ng.research：自写统计检验
       t/ANOVA/卡方/相关/回归/功效/CI、台账式项目 store、文献检索、论文精读、实验设计、数据分析、
       报告撰写、同行评议、自主研究循环、自科研）；CLI 新增 `selfmodel` 与 `research` 子命令，
       助手新增 /evolve /research /paper /brain 指令，设置中心新增两套配置区。

0.12.0：独立学术 + 独立科研深化——research 包新增 meta（元分析固定/随机效应 + 异质性 Q/I²/τ²/预测区间、
       DerSimonian–Laird、多重比较校正 BH/BY/Holm/Bonferroni、Mann–Whitney/Wilcoxon/Kruskal–Wallis 非参数检验、
       蒙特卡洛功效模拟）、citations（BibTeX/RIS 解析导出、本地文献库、[@key] 引用核查防幽灵引用）、
       draft（IMRaD 论文初稿、中英双语摘要、Markdown→LaTeX(ctexart)+BibTeX 导出、投稿前自查清单、
       审稿意见逐条回复）、appraisal（PRISMA 筛选流程、GRADE 式证据分级、下一步研究议程）、viz（零依赖 SVG：
       柱状/散点/箱线/直方/元分析森林图）；CLI 的 research 新增 meta/multiple/nonparam/simulate/bib/cite/draft/
       latex/rebuttal/screen/prisma/grade/agenda/plot；助手新增 /draft /agenda 指令。

0.13.0：教师蒸馏 + 5000 本书级本地书库——selfmodel.distill：把更强教师模型（OpenAI 兼容接口 / 本地大模型 /
       自研大脑）的输出或用户合法导出的教师对话（OpenAI messages JSON/JSONL、ShareGPT、Alpaca、
       {user,assistant}、CSV、纯文本「用户：/助手：」对话、目录批量）解析 → 清洗（空/过短/过长/拒答/去重，
       并与已有语料去重）→ 写入 conversations.jsonl → 续训自研模型（备份权重，验证损失变差自动回滚，结果
       记入 evolve_history.jsonl）；也支持按主题自动向教师模型合成问答对（synthesize_pairs）。
       booklib：面向 5000 本书规模的 SQLite 磁盘书库——书级高频词画像倒排粗筛（默认每本 400 词，规模≈书数×400）
       + 候选书内块级 BM25 精排，返回与 longdoc 同构结果，可带引用离线/大模型问答；目录增量导入（按
       路径+大小+mtime 跳过未变化文件，可断点续建），支持 txt/md/html/pdf/docx/epub。
       CLI 新增 `selfmodel distill` 与 `books add/search/ask/stats/list/remove`；设置中心/配置新增 books 段。
       （合规说明：不登录、不抓取第三方网页版；教师数据仅来自用户自己导出的文件或自己配置的 API。）

0.14.0：磁盘探测自动换盘 + 文件上传（附件库）——storage：probe_disks 枚举本机磁盘容量/剩余/可写；
       StorageGuard 在目标盘剩余低于 storage.min_free_gb（默认 2GB）时自动改存到其它空间充足的盘
       （<目标盘>:\\AmikaNGData\\<用途>，候选盘优先 search_roots 再按剩余空间最大，不足时兜底选 > reserve_gb 的盘）；
       自研模型/长文库/5000 本书库/附件库等数据目录统一经 storage.resolve_dir / resolve_file 守卫，
       AMIKA_STORAGE_GUARD=off 可关闭；CLI `storage probe|status|ensure`。
       attachments：文件上传（本地文件/目录批量/图片/文档/音视频/压缩包/任意二进制、http(s) 直链、
       data URL；云盘分享页明确提示先下载或生成直链，不自动抓取登录页）→ 附件库 data/attachments
       （经磁盘守卫），索引 index.json，文档/代码自动提取正文存 texts/<id>.txt，图片记录尺寸，音频可接转写钩子；
       SHA-256 去重、大小上限、保留数上限；CLI `attach add|list|text|remove|doctor [--install]`。
       缺少 PDF/Word/PPT/Excel 解析组件（pypdf/python-docx/python-pptx/openpyxl）时 `attach doctor --install`
       自动 pip 安装（只装缺的）后即可提取正文，其余格式零依赖。
       桌宠对话面板新增「上传」按钮（Win32 多选文件对话框），助手新增 /上传（/upload /附件）指令并自动识别
       直接发来的本地路径/链接；最近 5 个附件的正文自动注入对话上下文。

0.15.0：真正会用本机软件 + 自研内容生成 + 会做生意 + DSH 技能市场自研镜像（全部纯标准库自研，零第三方 win32）：
       localapps：探测本机已安装软件（注册表卸载表/App Paths/PATH/常见目录 + 58 项内置目录，缓存 24h），
       按别名解析（excel/ps/剪辑/图纸…），带参数/文件启动软件，打开任意文件/目录/网址；没装的常用软件
       用 winget/choco 自动安装并复查；`apps list/catalog/search/launch/open/install/doctor`。
       maker：自研零依赖 OOXML 直写 DOCX / XLSX(含公式) / PPTX、SVG 图表（柱/条/线/饼）、Markdown、HTML，
       PDF 走 reportlab（缺则自动装并注册中文字体）；一句话需求→大模型规划→生成文件；`make <kind> <需求>`。
       business：盈亏平衡、单位经济、定价、现金流预测、12 月财务预测、TAM/SAM/SOM；商业模式画布九宫格、
       SWOT 交叉策略、8 套经营手册（定价/获客/复购/合同收款/成本/跨境/融资/合规）；商业计划书导出
       md/docx/pdf/html；SQLite 经营台账（客户/商品/库存/订单/收支，自动扣库存、赊账应收、经营报表与热销/费用构成）。
       plugin_hub：dsh-plugin-hub（dsh-plugin.org 目录，中文目录 7966 条）自研镜像——检索/详情/统计/11 大类
       原生覆盖对照（interface/session/memory/tools/agent/workflow/integration/model/dev/knowledge/fun 均映射到
       AmikaNG 自研模块）、离线缓存回退；技能型插件（含 SKILL.md）一键吸收进自研技能库，不执行任何 JS/npm。
       接线：CLI 新增 apps/make/business/hub；助手新增 /软件 /打开 /安装 /生成 /生意 /账本 /记账 /技能 /学 /技能覆盖；
       Agent 新增 apps_list/app_launch/app_install/make_document/business_calc/ledger/hub_search/hub_cover/hub_import。
       修正 localapps：安装器路径缓存、过滤非 exe 图标、模糊匹配过滤 app/main 等通用名、装后精确复查。

"""
from __future__ import annotations

import importlib as _importlib
import os as _os
import sys as _sys
from pathlib import Path as _Path

# ---- 四库拆分后的兼容入口（2026-12-28）---------------------------------------
# 主库保留为总入口：把 AmikaCore / AmikaQinglong（青龙模型，原超模）/ AmikaTeam / AmikaAssistant
# 四个独立源码库加入 sys.path；各库内的 amika_ng.* namespace 通过 extend_path 合并。
# 两个模型互不支持接入：青龙模型与团队模型各自独立部署（云端/本地），龙女助手只连青龙云端。
# 可用 AMIKA_REPOS_HOME 覆盖根目录（默认 D:\AmikaRepos）；旧目录 AmikaSuperModel 仅作回退兼容。
_REPO_NAMES = ("AmikaCore", "AmikaQinglong", "AmikaTeam", "AmikaAssistant")
_LEGACY_REPO_NAMES = {"AmikaQinglong": ("AmikaSuperModel",)}
_REPOS_HOME = _Path(_os.environ.get("AMIKA_REPOS_HOME") or r"D:\AmikaRepos")
for _repo_name in _REPO_NAMES:
    _repo_root = _REPOS_HOME / _repo_name
    if not _repo_root.is_dir():
        for _legacy in _LEGACY_REPO_NAMES.get(_repo_name, ()):
            _alt = _REPOS_HOME / _legacy
            if _alt.is_dir():
                _repo_root = _alt
                break
    if _repo_root.is_dir() and str(_repo_root) not in _sys.path:
        _sys.path.insert(0, str(_repo_root))
try:
    from pkgutil import extend_path as _extend_path
    __path__ = _extend_path(__path__, __name__)
except Exception:
    pass

# 随程序收编并直接加载进 AmikaNG 进程的全部私有 Python 依赖（清单见 runtime_manifest.json：
# numpy / onnxruntime / 音频 / 文档 / PDF / PPTX / 图像 / 系统监控等）。导入 amika_ng 时由
# _activate_private_runtime() 委托 runtime_deps.mount() 统一挂载：
#   * 私有目录 runtime/pydeps 插入 sys.path[0]，优先于系统 site-packages 被 import；
#   * 原生 DLL 目录通过 os.add_dll_directory 注册进本进程（onnxruntime\capi、numpy.libs、cv2 等）；
#   * 若同名三方包已被系统环境提前载入，则保留现有模块，避免子模块与 C 扩展新旧混用。
_PRIVATE_RUNTIME: dict = {"active": False, "pydeps": "", "source": "none", "candidates": [], "dll_dirs": []}
_PRIVATE_DLL_HANDLES: list = []   # 保持 add_dll_directory 句柄存活（句柄关闭会注销 DLL 搜索目录）


def _private_runtime_candidates() -> list:
    """私有运行时目录候选（按优先级）：显式指定 → 程序根目录 → 冻结 EXE 同目录/_MEIPASS → 入口脚本/当前目录。"""
    roots: list = []
    env = str(_os.environ.get("AMIKA_PYDEPS_DIR") or _os.environ.get("AMIKA_NG_PYDEPS") or "").strip()
    if env:
        roots.append(_Path(env))
    try:
        roots.append(_Path(__file__).resolve().parents[1] / "runtime" / "pydeps")
    except Exception:
        pass
    try:
        exe_dir = _Path(_sys.executable).resolve().parent if _sys.executable else None
    except Exception:
        exe_dir = None
    if exe_dir is not None:
        roots.append(exe_dir / "runtime" / "pydeps")
        roots.append(exe_dir / "pydeps")
        meipass = getattr(_sys, "_MEIPASS", None)
        if meipass:
            roots.append(_Path(meipass) / "runtime" / "pydeps")
            roots.append(_Path(meipass) / "pydeps")
    try:
        if _sys.argv and _sys.argv[0]:
            roots.append(_Path(_sys.argv[0]).resolve().parent / "runtime" / "pydeps")
    except Exception:
        pass
    try:
        roots.append(_Path.cwd() / "runtime" / "pydeps")
    except Exception:
        pass
    out, seen = [], set()
    for r in roots:
        try:
            key = str(r).lower()
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def _register_private_dll_dirs(pydeps: _Path) -> list:
    """把私有运行时里的原生 DLL 目录注册进当前进程（Windows：add_dll_directory + PATH 兜底）。"""
    dirs: list = []
    if _os.name != "nt":
        return dirs
    candidates = [pydeps]
    try:
        for child in pydeps.iterdir():
            if not child.is_dir():
                continue
            if child.name.endswith(".libs"):
                candidates.append(child)
            elif child.name == "onnxruntime" and (child / "capi").is_dir():
                candidates.append(child / "capi")
    except Exception:
        pass
    for d in candidates:
        try:
            if not d.is_dir():
                continue
            ds = str(d)
            if ds not in dirs:
                dirs.append(ds)
            add = getattr(_os, "add_dll_directory", None)
            if callable(add):
                try:
                    _PRIVATE_DLL_HANDLES.append(add(ds))
                except OSError:
                    pass
            cur = _os.environ.get("PATH", "")
            if ds.lower() not in cur.lower():
                _os.environ["PATH"] = ds + _os.pathsep + cur
        except Exception:
            continue
    return dirs


def _activate_private_runtime(search=None) -> dict:
    """自研程序目录依赖挂载入口（委托 runtime_deps）。"""
    global _PRIVATE_RUNTIME, _PRIVATE_DLL_HANDLES
    try:
        from . import runtime_deps
        info = runtime_deps.mount(search=search)
        _PRIVATE_DLL_HANDLES = list(runtime_deps._DLL_HANDLES)
        _PRIVATE_RUNTIME = {
            "active": bool(info.get("mounted")),
            "pydeps": str(info.get("dir") or ""),
            "source": "private" if info.get("mounted") else "none",
            "candidates": list(info.get("candidates") or []),
            "dll_dirs": list(info.get("dll_handles") or []),
            "using_program_packages": list(info.get("using_program_packages") or []),
            "system_overrides": list(info.get("system_overrides") or []),
        }
        return dict(_PRIVATE_RUNTIME)
    except Exception as exc:
        _PRIVATE_RUNTIME = {"active": False, "pydeps": "", "source": "none",
                            "candidates": [], "dll_dirs": [], "error": str(exc)}
        return dict(_PRIVATE_RUNTIME)


def private_runtime_status() -> dict:
    """当前进程挂载的私有运行时状态：{active, pydeps, source, candidates, dll_dirs}。"""
    return dict(_PRIVATE_RUNTIME)


_activate_private_runtime()
try:
    from .local_deps import mount_local_runtime as _mount_local_runtime
    _mount_local_runtime()
except Exception:
    pass

# 0.23.0：原 Live2D/3D 桌面助手与自研数字人融合为东方青龙 · 真人感小龙女 AI 助手
#   - amika_ng/dh_fusion.py：数字人角色/情绪/viseme 口型 ↔ CompanionState/Live2DCompanion 桥
#   - live2d_3d.py：东方青龙真人比例（头身比、青玉龙角、墨蓝长发、玄青汉风长裙）+ 真人感面部贴图
#   - 助手 /数字人 切换|表情|动作|说|状态

# 0.24.0：Linux 7.4.0-rc7 独立救援内核 + 宿主机安全防御 + 病毒环境生存自愈
#   - rescue.py：内核校验/救援 initramfs/GRUB 与 systemd-boot/独立修复代理
#   - hostguard.py：宿主机姿态、风险审计、哈希链防篡改日志、封禁 IP/隔离文件（仅防御）
#   - survival.py：安全模式、金副本与自身恢复、感染评估
# 0.27.0：超级能力中枢（supercapabilities.py）——把推理/规划、记忆、视觉、语音、身体、生图/设计/故事、
#   文档/书库/附件、编程/自修复、科研/商业、电脑/智能家居、多端交互全部并入超模型统一调度；
#   支持模型原生输出 [情绪/表情/动作/视线] 控制 token 与 JSON 工具调用（高危需宿主确认）、VAD 端点过滤与打断。
# 0.40.0：P0–P5 阶段门禁；移除独立超级能力中枢，141 项能力迁入 selfmodel/capabilities.py（NumPy 主核调度 + ndarray 路由/编码）；新增 selfmodel/scaling.py 与 selfmodel/inference_runtime.py；主核 60 文件。
# 0.42.0：写作/设计/全球行业专家 3 模块（humanize_toolbox.py / design_taste_toolbox.py / industry_experts.py）并入自研主核（主核 60→63 个 NumPy 主核文件，旧路径保留兼容转发），提供去模板写作、文风蒸馏、设计审美与反模板、全球 30+ 行业专家路由/任务书；能力增至 159 项；清除外部角色项目集成与 Live2D 资产关联。
# 0.39.3：全部运行时依赖包统一收编进安装程序：amika_ng/runtime_manifest.json 为唯一清单；scripts/ensure_runtime_deps.py 仅用 pip --target 把全部包安装到程序目录 runtime/pydeps（不写宿主机）；runtime_deps 自动发现并挂载清单内全部包；bootstrap/setup 与安装程序共用该清单。
# 0.28.0：自研超级压缩 AMSC1（supercompress.py：纯标准库 LZSS 64KB 窗口 + 位流 + 分块容器 + SHA-256 校验，
#   无损压缩画面/音频/缓存/日志，低配模式自动压缩产物、减少召回与回注占用，全部能力仍可调用）。
# 0.41.1：修复 3D 龙女桌宠不显示——WS_EX_LAYERED 分层窗口（UpdateLayeredWindow 逐像素透明）不产生 WM_PAINT，改为 WM_TIMER 直接驱动逐帧合成。
# 0.41.2：修复 run 完整模式下桌宠仍空白——tray.py 与 live2d.py 共享 selfwin.d("gdi32") 缓存对象，CreateDIBSection 的 argtypes 被互相覆盖（POINTER(BITMAPINFO) vs c_char_Array）导致 DIB 创建 ArgumentError；统一为 c_void_p + ctypes.cast 收口，并对 DIB 创建/映射/overlay 逐帧降级容错。
# 0.41.3：桌宠可见性经 DPI 感知 + CAPTUREBLT 整屏截图实测确认正常（此前"ULW 失效"为 DPI 非感知截图伪影）；龙女默认始终面向用户（修复漫游/暂停时背对屏幕）；移除 _update_layered 临时诊断日志。
# 0.41.4：找回并接入此前丢失的自研训练产物（data/supermodel 冠军权重 val≈1.70/7520 步、语音真实语料与 ASR 权重），运行时不再回退旧 builtin 原型；修复"大脑胡言乱语"——自研小模型（约25万参数字符级）安全采样区间钳制（temperature≤0.45 / top_k≤20 / top_p≤0.9 / 重复惩罚≥1.0），各调用方高温统一收口，身份/多语/工具/俄国生活等训练域回答恢复连贯；TTS Griffin-Lim 迭代 24→80 降低相位重建噪声（实测浊音强度 +8%）。
# 0.41.5：找回"东方青龙真人版"形象并彻底解决桌宠"看不到"——新增真人感 billboard 渲染模式（assets/pet/longnv_real.png 写实立绘：墨蓝长发/青玉分叉龙角/龙鳍耳/青龙长尾/玄青金纹汉风长裙/真人比例），等比缩放+青金柔光晕+呼吸浮动；默认尺寸 430x640、固定不漫游、自动定位工作区右侧中部，深色壁纸上清晰可见；style/renderer="real" 启用，GL/软件 3D 仍保留可切换。
# 0.41.6：整条龙"活起来"——自研 Live2D 式网格 warp 全身动画（龙尾摆动/发丝裙摆飘动/呼吸起伏/眨眼/口型），口型与眨眼复用 TTS 状态机音画同步；立绘升级照片级真人质感（真实皮肤/发丝/光影），保持固定可见+青金光晕。
# 0.41.13：真实感运动模型——头部刚性旋转+平移（不拉伸脸）、躯干呼吸刚性缩放+微起伏、发/裙/尾/手低幅二级弹簧波动、去整体大幅剪切，消除橡皮感；保留 viseme 口型/眨眼/手势/情绪。
# 0.41.14：新全身立绘（黑底抠像 RGBA）+ 自研 2.5D 深度视差引擎 dh_depth（深度分层+虚拟相机 yaw/pitch 重投影：侧转脸透视变窄、近层位移大远层补色；下颌刚性开合不拉脸；眼球扫视/跟随滞后/时间平滑），live2d 优先走深度视差、warp 仅作回退且锚点对齐新立绘；工具箱登记 dh_depth。
# 0.41.15：超模训练 MemoryError 根因修复——evaluate 原一次性整批（样本×seq×hidden，1477×159×240≈215MiB）改为分块小批+有效token加权+MemoryError自动减半；doctor 补 --json 自检报告；新增 tools/soak72.py 72小时耐压+supertrain持续训练守护（心跳/阶段摘要/崩溃停机告警）；桌宠视频运动源抠像 GrabCut 窄带精修。
__version__ = "0.43.0"
