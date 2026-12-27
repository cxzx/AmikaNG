#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · 全员自主找活引擎（member_duty）

解决的问题：以前只有 HR 有履职引擎，其余的人（含 CTO）只在被派单时动，
不派就闲着。老板要求「CTO 也要自主找活、每个人都要把职权用起来」。

机制：
1. 每人一份岗位职责池（按 post 关键词匹配），池里每条都是可验收的真实缺口；
2. 触发条件：本人 doing=0（闲置）立刻推 1 条；否则每 12 小时轮换推 1 条；
   CTO 每 6 小时一次，且只要看板上有 blocked 超过 24 小时未解封，强制推「裁决解封」；
3. 题目前缀「职能｜」，与 ideas.json/board.json 去重，同一人同题不重复派；
4. 落 team/ideas.json（origin=member_duty），由 orchestrator 正常取单派发。

用法：
  python member_duty.py once                 # 全员推一轮
  python member_duty.py once --member moyan  # 只推某人
  python member_duty.py watch --interval 1800
"""
from __future__ import annotations

import json
import sys
import time
import socket
from datetime import datetime, timedelta
from pathlib import Path

TEAM = Path(__file__).resolve().parent
ROSTER = TEAM / "roster.json"
BOARD = TEAM / "board.json"
IDEAS = TEAM / "ideas.json"
STATE = TEAM / "member_duty_state.json"
LOGS = TEAM / "logs"
LOG = LOGS / "member_duty.log"
JOURNAL = LOGS / "journal.jsonl"
LOCK_PORT = 5893

IDLE_PUSH = True          # 闲置立刻推
PERIOD_HOURS = 12         # 非闲置者的轮换周期
CTO_PERIOD_HOURS = 6
BLOCKED_STALE_HOURS = 24


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save(p: Path, data) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


# --------------------------------------------------------------- 职责池
# 每条：(标题, 详情要点, 验收, 为何现在做)
POOLS: dict[str, list[tuple[str, str, str, str]]] = {
    "cto": [
        ("裁决 blocked 积压并逐条解封",
         "看板里的 blocked 任务逐条判因（缺权限/缺数据/方案不明/被驳回/等人），每条给解封动作与责任人，能当场解封的直接改回 pending 并写理由。",
         "产物：docs/cto 下解封裁决表 + 已改状态的任务号清单（含改前改后状态）",
         "blocked 长期堆着没人裁决，等于团队产能被锁"),
        ("抽检已完成任务的产物真实性",
         "从最近 20 条 done 里随机抽 5 条，按各自 accept 复跑命令或核对产物路径与 sha256，凡对不上的打回并追责。",
         "产物：docs/cto 下抽检记录（任务号/命令/实际输出/判定）",
         "只有抽检才能发现「写了但没跑通」的假交付"),
        ("重排优先级：按产品线缺口定本周前三",
         "对照 amika 与 longnv 两条产品线的真实缺口（训练/推理数字、互动 demo 指标），把 pending 队列重排，明确本周必须交付的三件事与弃做的事。",
         "产物：docs/cto 下本周作战顺序（含被降级任务的编号与理由）",
         "队列现在是先进先出，不是按价值排序"),
        ("终审代码入库并把关发版",
         "对本周进入 review 的补丁逐条终审（能否回滚/有无测试/有无越界改动），通过的给 release draft，不通过的写明缺什么。",
         "产物：review 记录 + release draft 清单（含被拒补丁的缺口说明）",
         "发版闸门此前只有 draft，没有终审记录"),
        ("给闲置成员直接派活并跟进到交付",
         "按 HR 台账的闲置名单，给每人派一条与其岗位匹配的具体任务，24 小时内跟进一次进度，仍未动的升级处理。",
         "产物：派单记录（成员/任务号/跟进时间/结果）",
         "闲置即产能浪费，CTO 必须自己动手派"),
    ],
    "visual": [
        ("角色视觉一致性：出 6 张不同角度/表情的立绘并锁定设定表",
         "按龙女设定（东方青龙）产出正面/侧面/背面/微笑/生气/说话中六张，同一发型、服饰、纹样、配色必须一致；附设定表（色值、纹样、比例），"
         "产出必须标注为 AI 生成并登记来源，禁止抄第三方角色。",
         "产物：docs/visual/design_sheet.md + 6 张立绘文件路径与提示词记录",
         "立绘各次生成不一致，数字人一换角度就变脸"),
        ("口型与表情的视觉规范：给出可直接实现的参数表",
         "按表达事件协议给出每个表情的可实现参数（眉/眼/口/头倾角度、过渡时长、可叠加/互斥关系），用一张表对齐前端与美术。",
         "产物：docs/visual/expression_spec.md（事件→参数→时长）",
         "表情只有形容词，前端实现全靠猜"),
        ("视觉资产库：把现有素材按用途归档并去重",
         "把立绘、表情、图标、背景、宣传图按「角色/界面/宣传/教学」四类归档，标出重复与低质，给出命名规范。",
         "产物：docs/visual/assets.md 索引 + 目录整理结果",
         "素材散在多个目录，找图靠翻聊天记录"),
        ("配色与品牌视觉：定一套可用的色板与用法",
         "定主色/辅色/强调色与禁用组合，给出深色/浅色两套用法示例，确认与现有 UI 主题不冲突。",
         "产物：docs/visual/palette.md（色值 + 用法 + 反例）",
         "各处配色随手取，品牌感不统一"),
        ("视觉验收：对本周新增界面/立绘做一次逐项打分",
         "按「一致性/清晰度/时代感/可读性/是否需要授权素材」五项打分，不合格的列修正项并指派。",
         "产物：docs/visual/review_YYYY-MM-DD.md",
         "视觉质量没人验收，交付全靠自觉"),
    ],
    "design": [
        ("把龙女表情动作协议补成可执行规格",
         "现有人格表达只有文字描述，缺事件协议。给出表情/口型/动作的事件字段、触发条件、时序与降级策略，并附一份可播放的示例序列。",
         "产物：docs/design 下表达事件协议 + 示例序列 JSON（可被前端直接读取）",
         "数字人呈现缺协议，前端只能猜"),
        ("交互走查：把最近 20 次真实对话按体验问题分类",
         "取最近真实对话记录，按「答非所问/过慢/情绪不搭/打断丢失」分类计数，给出 top3 问题的设计改法。",
         "产物：docs/design 下走查表（分类计数 + top3 改法）",
         "体验问题没有量化，改版靠感觉"),
    ],
    "doc": [
        ("文档与代码一致性巡检",
         "抽查 README/ADR/接口文档里写的命令与路径，逐条实跑或核对是否存在，不一致的列出修正清单并直接改。",
         "产物：docs 下巡检表（条目/原文/实际/修正）+ 已修正文件清单",
         "文档漂移会让新人和外部用户直接踩坑"),
        ("把散落术语收敛成一份团队术语表",
         "从 roster、看板、文档里抽取岗位术语与产品术语，给出定义、别称、禁用说法，统一到一份表。",
         "产物：docs 下术语表（术语/定义/别称/禁用写法）",
         "同一概念多个叫法，跨文档对接成本高"),
    ],
    "pmo": [
        ("队列健康度体检：找出卡点与假并行",
         "统计每人的 doing/pending、平均在跑时长、被驳回率，找出「占着槽位不产出」和「长期 pending 没人领」的两类问题并给调度改法。",
         "产物：docs/pmo 下队列体检表（指标 + 问题 + 调度参数建议）",
         "并发提上来了但产出没同比涨，需要定位"),
        ("给每个在跑任务设 deadline 与超时升级规则",
         "按任务类型给默认时限，超时自动升级给 CTO；把规则写进调度器配置并实测一次超时升级。",
         "产物：时限规则配置 + 一次真实超时升级的日志证据",
         "现在任务可以无限期挂着，没有超时机制"),
    ],
    "qa": [
        ("回归集补强：把最近两次驳回做成用例",
         "把最近被驳回的任务按驳回理由各写一条回归用例（能复现当时的问题），并入测试集跑通。",
         "产物：新增测试文件 + pytest 全绿输出",
         "同类问题反复出现，缺回归兜底"),
        ("缺陷追因：给本周所有失败调用归因",
         "从日志里取失败/重试记录，按通道、超时、空回复、鉴权分类计数，给出处置动作。",
         "产物：docs/qa 下失败归因表（分类计数 + 处置）",
         "失败只重试不追因，问题会反复烧时间"),
    ],
    "backend": [
        ("给关键接口补超时与降级",
         "梳理后端对外调用点，给每个加超时、重试上限与降级返回值，避免一个慢调用拖死整条链路。",
         "产物：改动补丁 + 超时注入测试（人为拖慢上游仍能返回降级值）",
         "现在慢上游会把请求吊死"),
        ("服务健康探针与自愈脚本",
         "给网关与团队守护进程加健康探针（端口/最近成功时间），异常自动重启并留日志。",
         "产物：探针脚本 + 一次真实自愈日志",
         "进程挂了没人知道，只能等人发现"),
    ],
    "train": [
        ("语料清单与 manifest 归因",
         "把训练语料按来源、去重率、长度分布统计成 manifest，标注每条来源与许可，缺许可的剔除。",
         "产物：corpus_manifest.json + 统计报告（来源/条数/去重率）",
         "语料来源不清，训练结果无法归因"),
        ("断点续训与显存峰值实测",
         "跑一次可中断的训练，验证 ckpt 续训 loss 连续、显存峰值不超预算，记录实测数字。",
         "产物：续训日志 + 显存峰值数字 + 复跑命令",
         "没有续训验证，长训练一断就白跑"),
    ],
    "algo": [
        ("给现有模型做一次消融，找出真起作用的模块",
         "固定种子与数据，逐模块关闭跑对照，给出每个模块对指标的真实贡献与置信区间。",
         "产物：消融表（模块/指标/Δ/置信区间）+ 复跑命令",
         "模块越加越多，没人验证哪些真有用"),
        ("把最新一篇相关论文的关键思想本土化实现",
         "选一篇与记忆/路由/量化相关的论文，只借鉴思想自行实现，做梯度校验并登记来源。",
         "产物：自研实现文件 + gradcheck 通过 + docs 思想来源登记",
         "闭门造车，缺外部前沿输入"),
    ],
    "frontend": [
        ("把面板改成能反映真实状态的三段式",
         "主用/免费备用/付费兜底分组、通道健康色、任务轨道标签，数据全部来自本地文件，不引入外链。",
         "产物：前端改动 + 截图或 DOM 断言证明分组正确",
         "面板显示与真实状态不一致，会误导判断"),
        ("交互性能实测：首屏与刷新耗时",
         "测量面板首屏渲染与自动刷新耗时，超过预算的定位到具体渲染点并优化。",
         "产物：性能数字（首屏 ms / 刷新 ms）+ 优化前后对比",
         "刷新卡顿没人量化"),
    ],
    "hr": [
        ("把闲置名单变成派单闭环",
         "按闲置名单逐人确认原因（没活/不会/被卡），能派的当场派，不会的安排带教，被卡的升级 CTO。",
         "产物：docs/hr 闲置归因表 + 派单记录",
         "闲置盘点有了，闭环还没形成"),
        ("试用期与转正节点跟踪",
         "列出所有成员的入职时间、试用节点、当前产出，给出转正/延长/淘汰建议与依据。",
         "产物：docs/hr 试用跟踪表（节点/产出/建议）",
         "没有转正机制，人员质量无人把关"),
    ],
    "admin": [
        ("资源盘存：磁盘、进程、常驻服务清单",
         "盘点本机磁盘占用 top10、常驻进程、开机自启项，标出可清理与需保留，给出清理动作。",
         "产物：docs/admin 资源盘存表 + 实际清理记录（释放空间数字）",
         "磁盘与进程无人盘点，容易拖垮机器"),
        ("值守与交接编排",
         "排出每日值守人、备份人、交接清单（在做什么/卡在哪/下一班注意），标出无人覆盖时段。",
         "产物：docs/admin 值守表 + 交接模板",
         "没有值守编排，夜间出问题无人接"),
    ],
    "legal": [
        ("依赖许可证扫描与合规清单",
         "扫描依赖树里的许可证类型，标出 copyleft 与商用限制项，给替代方案或使用约束。",
         "产物：docs/legal 许可证清单（包名/许可证/风险/处置）",
         "依赖许可证没扫过，商用有风险"),
        ("对外交付物的合规检查",
         "检查对外发布的文档/安装包/素材是否含第三方商标、未授权素材、个人隐私信息。",
         "产物：docs/legal 合规检查表（对象/问题/处置）",
         "对外物料缺合规检查"),
    ],
    "client": [
        ("安装包端到端验收：从零安装到跑通",
         "在干净环境装一遍，记录每一步命令与结果，跑通核心功能，再卸载验证残留。",
         "产物：安装日志 + 验收清单 + 卸载残留检查结果",
         "安装包只有构建，没有端到端验收"),
        ("客户端崩溃率与日志回收",
         "统计客户端崩溃/异常退出次数，回收日志定位 top 原因并修。",
         "产物：崩溃统计 + 修复补丁 + 复测结果",
         "崩溃没人统计，用户侧体验在黑箱里"),
    ],
    "dev": [
        ("把一条手工流程做成一条命令",
         "挑一个现在需要多步手工操作的流程（构建/打包/发布/自测），做成单命令并给出退出码与产物路径。",
         "产物：脚本 + 一次真实执行的退出码与产物路径",
         "手工步骤多，容易漏且不可复现"),
        ("回滚演练：把上一个版本真的回滚一次",
         "按发版记录回滚到上一版本，记录耗时与失败点，补齐回滚脚本。",
         "产物：回滚日志（耗时/失败点）+ 回滚脚本",
         "回滚方案只在文档里，没演练过"),
    ],
    "academic": [
        ("前沿论文巡检与选题建议",
         "检索本领域最近 30 天的论文，挑 3 篇与产品相关的，给出可复现点与对本项目的具体用法。",
         "产物：docs/academic 巡检记录（论文/可复现点/用法）",
         "缺持续的外部输入，容易闭门"),
        ("证据分级：把已有结论按证据强度重排",
         "把项目里已有的技术结论按证据强度分级（实测/单次/推测），标出需要补实验的结论。",
         "产物：docs/academic 证据分级表（结论/等级/补实验计划）",
         "结论强弱不分，决策靠印象"),
    ],
    "research": [
        ("复现一篇论文的最小实验并给出偏差",
         "选一篇论文，做最小可跑复现，报告与原文指标的偏差及可能原因。",
         "产物：复现脚本 + 指标对比表（原文/复现/偏差原因）",
         "只读论文不复现，理解停在表面"),
        ("设计一组对照实验验证一个产品假设",
         "针对龙女或超模的一个假设设计对照实验（固定种子、明确指标、样本量），跑出结论。",
         "产物：实验脚本 + 结果表 + 结论（支持/不支持）",
         "产品决策缺实验支撑"),
    ],
    "memory": [
        ("检索质量评测：召回与排序的真实数字",
         "构造 30 条真实查询，测召回率与排序命中，给出短板与改法。",
         "产物：评测脚本 + 指标表（召回/命中/耗时）",
         "检索质量没有基线数字"),
        ("记忆衰减与时效价值实测",
         "给记忆条目加时效权重，对比开关前后在真实问答上的表现。",
         "产物：对照实验 + 指标对比 + 结论",
         "记忆只增不减，噪声越积越多"),
    ],
    "finance": [
        ("经营台账：把今日调用与花费逐通道入账",
         "从 logs/usage.jsonl 读出当日每条调用的通道、token、金额，按通道汇总成台账（调用数/输入输出 token/金额/占比），"
         "与 usage_config.json 的单价核对，差异逐条列出原因。",
         "产物：docs/finance 下当日台账（逐通道一行 + 合计）+ 与单价核对的差异表",
         "此前花费只有一个总数，没有任何可追溯台账"),
        ("单位成本核算：每百万 token 真实成本与免费通道替代率",
         "算出各通道每百万 token 的实际成本，以及免费通道承担了多少比例；给出「把某个任务从付费挪到免费」能省多少的测算。",
         "产物：docs/finance 成本表（通道/每百万 token 成本/占比）+ 替代测算",
         "只盯总额不盯单价，省不下来也说不清"),
        ("预算与告警线管理：把阈值和触发记录对齐",
         "核对 usage_config.json 的 daily_alert_yuan / hard_stop_yuan 与实际日花费，列出本月超线与接近线的天数，"
         "给下月预算建议（含 Colab、API、订阅三项）。",
         "产物：docs/finance 预算表（阈值/实际/差距/建议）+ 触发记录",
         "阈值是拍的，没有历史对照"),
        ("收款与结汇台账：把每一笔外部收入记账",
         "登记每笔远程接单/数字商品收入（金额、币种、渠道、到账日、结汇日、手续费），标出未到账与待结汇项。",
         "产物：docs/finance 收款台账（逐笔）+ 未到账/待结汇清单",
         "收入侧完全没有台账，赚没赚到不清楚"),
        ("成本优化提案：本月能砍掉的三项支出",
         "按台账找出最贵的三项支出，各给一条可执行的削减动作（换免费通道/降频/改批量档），估算月省金额。",
         "产物：docs/finance 优化提案（项目/现支出/动作/预计月省）",
         "成本只统计不优化"),
        ("资产与订阅清单：把在用的付费资源逐项登记",
         "登记所有在用的付费订阅与云资源（Colab Pro、API 额度、机场、域名等），写明到期日、续费金额、负责人，标出到期风险。",
         "产物：docs/finance 订阅清单（资源/金额/到期日/负责人/风险）",
         "订阅散落各处，容易漏续或白付"),
    ],
    "rnd": [
        ("技术路线论证：给一个未知问题列出 2-3 条路线并选出该走哪条",
         "选一个尚未定论的技术问题（长上下文 vs KV 量化、隐状态记忆 vs 检索、增量训练 vs 全量重训），"
         "列 2-3 条路线，写清各自代价/收益/失败模式，给出建议路线与判断依据，并说明什么实验结果会推翻该建议。",
         "产物：docs/rnd 下的路线论证（含决策表 + 反证条件）",
         "路线由人拍，缺论证留痕，出错也无法复盘"),
        ("可行性最小实验：用最小成本证伪一个假设",
         "挑一个当前被当成结论的假设，设计并跑一个最小实验（几十行代码 + 小样本），用数字给出支持/否证，"
         "明确写出样本量、指标、结论是否显著。",
         "产物：可复跑脚本 + 实验报告（假设/设置/结果/结论）",
         "研发结论常常只是别人的说法，没有自己的实验"),
        ("否定结论沉淀：把试错的死路写进清单",
         "整理本周被否掉的方案（自己或成员的），逐条写：试了什么、怎么失败的、什么条件下可能翻案；"
         "避免团队重复投入同一死路。",
         "产物：docs/rnd/negative_results.md（逐条）",
         "失败方案散落在会话里，下次还会重试"),
        ("研发到开发交接：把结论变成可开发规格",
         "选一条已验证的研发结论，写成开发能直接接手的规格：接口/数据/性能门槛/验收用例/回滚条件，"
         "交 @竹山 或对应开发负责人，并确认对方接受接手。",
         "产物：交接规格文档 + 接手人确认记录",
         "研发成果停在报告里，落不成产品"),
        ("前沿扫描并与产品线对齐：本周该跟进的一条",
         "扫一遍近期公开技术进展（论文/工程博客），挑一条与 Amika 或龙女直接相关，说明可怎么用在产品上、成本多少、风险在哪。",
         "产物：docs/rnd 前沿条目（来源链接 + 落点 + 成本 + 风险）",
         "前沿信息不进入产品决策"),
        ("研发课题排期：下周研发轨的 3 个课题与验收口径",
         "按产品线缺口排出下周 3 个研发课题，每个写清问题、验收指标、负责人、预计天数，并把验收口径写死可测。",
         "产物：docs/rnd 课题排期表（问题/指标/负责人/天数）",
         "研发轨没有排期，谁有空谁做"),
    ],
    "reslead": [
        ("科研课题池：本周能开题的 3 个问题（含证伪条件）",
         "按 Amika/龙女与 AutoDrive 两条主线，列 3 个可开题的科研问题：现状缺口、假设、证伪条件、最小实验、需要的数据/算力、预计天数。"
         "禁止把「调研一下」当课题，每个问题必须能被一次实验判死。",
         "产物：docs/research/topics.md（问题/假设/证伪/成本/负责人）",
         "科研轨没有自己的问题池，只能等派单"),
        ("基线复现：把一条外部结论在本机复现出来",
         "挑一条被团队当前依赖的外部结论（论文/博客/竞品说法），按原文设置复现，记录偏差；复现不出来的要写明是设置不同、数据不同还是结论本身站不住。",
         "产物：可复跑脚本 + 复现报告（原文设置 vs 本机设置 vs 偏差）",
         "团队大量结论来自别处，没人验过"),
        ("科研台账：本月每项投入产出了什么",
         "建科研台账：课题、投入（人日/算力/费用）、产出（脚本/报告/权重/被采纳的结论）、状态（进行/暂停/死路）。每月一版，死路也要登记原因。",
         "产物：docs/research/ledger.md + ledger.json",
         "科研投入看不见，无法判断该加码还是止损"),
        ("科研到研发交接：把已验证结论写成可研发规格",
         "选一条已复现/已验证的科研结论，写成研发能直接接手的规格（目标指标、数据、方法、验收、失败退回条件），交 @探源 并确认接手。",
         "产物：交接规格 + 探源确认记录",
         "科研结论停在报告里，进不了研发轨"),
        ("算力与数据申请：下阶段要什么、多少钱",
         "按课题池算出下阶段算力/数据需求（Colab Pro / Kaggle 配额 / 本地 GPU 小时），折算费用报 @计然 与 CEO，写明不用会怎样。",
         "产物：docs/research/resource_request.md（需求/金额/替代方案）",
         "算力靠临时喊，课题排不上"),
        ("科研线周报：本线 4 人各自在做什么、卡在哪",
         "每周汇总科研线成员在做的问题、进展数字、卡点、需要谁配合，点名空转的人并给下周任务。",
         "产物：docs/research/weekly_YYYY-MM-DD.md",
         "科研线没人管进度，各做各的"),
    ],
    "ceo": [
        ("全盘盘点：团队这周到底交付了什么",
         "拉看板与日志，按「交付 / 半成品 / 空转」三类盘点全队本周产出，点名谁在空转、空转原因是什么，"
         "给出下周必须拿到的 3 个结果与负责人。",
         "产物：docs/ceo 周度盘点（三类清单 + 下周 3 个结果）",
         "没有全盘视角，团队各干各的，没人对结果负责"),
        ("优先级裁决：两条产品线今天只能推一条时推哪条",
         "在 Amika 与龙女之间做一次明确的优先级裁决，写清依据（用户价值/时间窗/成本），"
         "并把另一条明确降级为维护态，通知相关负责人。",
         "产物：docs/ceo 优先级裁决单（含通知记录）",
         "两条线同时抢资源，都推不动"),
        ("阻塞清账：把超 24h 的 blocked 逐条了结",
         "拉出所有 blocked 任务，逐条判：改派 / 拆分 / 放弃，并写明理由；对卡在审核的，直接终审放行或打回重做。",
         "产物：docs/ceo 阻塞清账单（逐条结论）+ 看板状态更新",
         "阻塞堆着没人敢拍，等于团队停摆"),
        ("人事与编制：按缺口定下一步招谁、裁谁",
         "对着 HR 的编制缺口与在岗表现，给出下一步动作：补哪个岗、谁进观察期、谁该转岗；每条写清判断依据。",
         "产物：docs/ceo 人事建议（岗/人/依据）",
         "编制靠感觉加人，成本涨了产出没涨"),
        ("对外机会评估：本周该接的单与不该接的单",
         "把手上远程单/合作机会按「能收到钱 / 交付风险 / 占用人力」三项打分，给出本周接哪个、报价多少、谁负责交付。",
         "产物：docs/ceo 机会评估表（含报价与负责人）",
         "收入线没人拍板，机会来了也接不住"),
        ("经营对齐：把财务台账与研发进度对齐看",
         "把财务的日花费台账与研发进度放一起看：哪些钱花在没进展的方向上，哪些方向缺资源，给出下周资源再分配建议。",
         "产物：docs/ceo 经营对齐备忘（花费/进展/再分配）",
         "钱和活各看一张表，资源永远错配"),
    ],
    "rndeng": [
        ("实验脚手架：把一次对照实验做成可复跑脚本",
         "按研发负责人给的课题，写一个可复跑的对照实验脚本：固定随机种子、参数外置、结果落 CSV，"
         "并在本机跑通一次，把命令与耗时写进 README。",
         "产物：可复跑脚本 + 一次真实运行的输出与耗时",
         "实验一次性跑完就丢，别人无法复现"),
        ("指标采集：给情绪/记忆类能力加可测埋点",
         "给龙女情绪切换或记忆命中加埋点，采集切换频次/误切率/命中率等指标，输出一份 30 条交互的统计。",
         "产物：埋点代码 + 30 条样本的统计表",
         "能力好坏全靠感觉，没有数字"),
        ("性能剖析：找出一个真实瓶颈并给数字",
         "对一次真实推理或训练流程做 profile，指出最耗时的三个环节及各自占比，给一条可验证的优化动作。",
         "产物：profile 报告（三环节占比）+ 优化前后对比",
         "优化凭猜测，改完没变快"),
        ("论文复现：复现一个与产品线相关的方法",
         "选一篇与 Amika 或龙女直接相关的方法，按论文设置复现最小版本，报告与论文数字的差距及可能原因。",
         "产物：复现代码 + 对比表（论文值/复现值/差距原因）",
         "只看论文不做复现，落不了地"),
        ("实验日志：把本周跑过的实验整理成台账",
         "把本周所有实验（自己与同事的）整理成台账：假设、设置、结果、结论、是否支持假设、下一步。",
         "产物：docs/rnd 实验台账（逐条）",
         "实验结论散落，无法回溯"),
        ("工具链：把重复三次以上的手工步骤做成命令",
         "找出团队重复三次以上的手工操作（环境准备、数据清洗、跑测），做成一条命令并写清用法。",
         "产物：可复用命令 + 使用说明",
         "重复劳动消耗研发时间"),
    ],
    "generic": [
        ("把自己最近三次交付做一次复盘并固化改进",
         "逐条写清做成了什么、哪里返工、下次怎么避免，把可复用步骤写成清单。",
         "产物：docs/retro 下复盘记录 + 一份可复用清单",
         "不做复盘，同类返工反复发生"),
        ("给下游岗位提三条可执行改进",
         "从自己岗位视角指出下游环节的三个具体问题，每条给可执行改法与验收方式。",
         "产物：docs 下改进建议（问题/改法/验收）",
         "跨岗位问题没人提，堵点长期存在"),
    ],
}

KEYMAP = [
    ("首席执行官", "ceo"), ("CEO", "ceo"),
    ("技术总负责人", "cto"), ("CTO", "cto"),
    ("研发工程师", "rndeng"),
    ("研发", "rnd"), ("R&D", "rnd"),
    ("视觉", "visual"),
    ("设计", "design"),
    ("文档", "doc"), ("知识库", "doc"),
    ("调度", "pmo"), ("PMO", "pmo"),
    ("测试", "qa"), ("质量负责", "qa"),
    ("后端", "backend"), ("服务负责", "backend"),
    ("训练", "train"), ("数据", "train"),
    ("算法", "algo"),
    ("前端", "frontend"),
    ("人力", "hr"), ("招聘", "hr"), ("编制", "hr"),
    ("行政", "admin"), ("运营", "admin"),
    ("法务", "legal"), ("合规", "legal"),
    ("客户端", "client"), ("打包", "client"),
    ("开发", "dev"), ("交付", "dev"), ("发版", "dev"),
    ("学术", "academic"),
    ("科研负责人", "reslead"),
    ("科研", "research"), ("复现", "research"),
    ("检索", "memory"), ("记忆", "memory"),
    ("财务", "finance"), ("会计", "finance"), ("成本", "finance"), ("台账", "finance"),
]


def pool_of(post: str) -> list[tuple[str, str, str, str]]:
    for kw, key in KEYMAP:
        if kw in post:
            return POOLS[key]
    return POOLS["generic"]


# --------------------------------------------------------------- 派单
def enqueue(title: str, owner: str, detail: str, accept: str, novelty: str, area: str) -> bool:
    ideas = load(IDEAS, [])
    board = load(BOARD, {"tasks": []}).get("tasks") or []
    key = title[:16]
    for x in ideas + board:
        if (x.get("title") or "")[:16] == key:
            return False
    ideas.append({
        "kind": "role", "title": title, "owner": owner, "priority": 2,
        "mode": "ops", "area": area, "detail": detail, "novelty": novelty,
        "accept": accept, "scope": "idea", "attach": "",
        "origin": "member_duty", "focus": area, "created": now(),
    })
    save(IDEAS, ideas)
    return True


def board_stats() -> tuple[dict, dict]:
    tasks = load(BOARD, {"tasks": []}).get("tasks") or []
    doing, pending = {}, {}
    for t in tasks:
        o = t.get("owner")
        if t.get("status") == "doing":
            doing[o] = doing.get(o, 0) + 1
        elif t.get("status") in ("pending", "review"):
            pending[o] = pending.get(o, 0) + 1
    return doing, pending


def stale_blocked() -> int:
    tasks = load(BOARD, {"tasks": []}).get("tasks") or []
    cutoff = datetime.now() - timedelta(hours=BLOCKED_STALE_HOURS)
    n = 0
    for t in tasks:
        if t.get("status") != "blocked":
            continue
        try:
            ts = datetime.strptime(str(t.get("finished") or t.get("created") or "")[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:  # noqa: BLE001
            continue
        if ts < cutoff:
            n += 1
    return n


def once(member: str | None = None) -> int:
    roster = load(ROSTER, {"members": []})
    st = load(STATE, {"pushed": {}, "last_round": ""})
    doing, pending = board_stats()
    stale = stale_blocked()
    added = 0
    tnow = datetime.now()

    for m in roster.get("members") or []:
        mid = m.get("id")
        if member and mid != member:
            continue
        post = m.get("post") or ""
        pool = pool_of(post)
        is_cto = "技术总负责人" in post
        period = CTO_PERIOD_HOURS if is_cto else PERIOD_HOURS
        last = st["pushed"].get(mid)
        idle = doing.get(mid, 0) == 0 and pending.get(mid, 0) <= 1
        due = True
        if last:
            try:
                due = (tnow - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() >= period * 3600
            except Exception:  # noqa: BLE001
                due = True
        if not (idle and IDLE_PUSH) and not due:
            continue
        # 岗位池按天轮换，避免总是同一条
        idx = (tnow.timetuple().tm_yday + len(mid)) % len(pool)
        for k in range(len(pool)):
            title, detail, accept, why = pool[(idx + k) % len(pool)]
            full = f"职能｜{title}"
            if enqueue(full, mid, f"{detail}\n触发原因：{why}",
                       accept, f"由本人岗位职责池自主发起，针对{why}", "role"):
                st["pushed"][mid] = now()
                added += 1
                log(f"派单 {mid}（{post}）：{title}")
                break
    # CTO 额外：blocked 堆积强制裁决
    if stale and (member in (None, "moyan")):
        if enqueue("职能｜裁决长期阻塞任务（超 24 小时未解封）", "moyan",
                   f"当前超过 {BLOCKED_STALE_HOURS} 小时未解封的 blocked 任务 {stale} 条。\n"
                   "逐条判因并给出解封动作、责任人、时限；能解的当场改回 pending 并写理由。",
                   "产物：docs/cto 解封裁决表 + 已改状态任务号清单", "阻塞堆积超过一天，必须 CTO 裁决", "role"):
            added += 1
            log(f"派单 moyan（强制）：裁决 {stale} 条长期阻塞")
    st["last_round"] = now()
    save(STATE, st)
    journal("member_duty_round", member=member or "all", added=added,
            idle=len([k for k in set(list(doing) + list(pending)) if doing.get(k, 0) == 0]),
            stale_blocked=stale)
    log(f"本轮新派 {added} 条（闲置触发 + 周期轮换）")
    return added


def watch(interval: int) -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
    except OSError:
        log(f"端口 {LOCK_PORT} 被占，已有发动机在跑，退出")
        return
    globals()["_LOCK"] = s
    log(f"全员自主找活引擎启动，每 {interval}s 一轮")
    while True:
        try:
            once()
        except Exception as exc:  # noqa: BLE001
            log(f"异常：{type(exc).__name__}: {exc}")
        time.sleep(interval)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "once"
    if cmd == "once":
        who = None
        if "--member" in sys.argv:
            who = sys.argv[sys.argv.index("--member") + 1]
        print("新派", once(who), "条")
    elif cmd == "watch":
        iv = 1800
        if "--interval" in sys.argv:
            iv = int(sys.argv[sys.argv.index("--interval") + 1])
        watch(iv)
    else:
        print(__doc__)

