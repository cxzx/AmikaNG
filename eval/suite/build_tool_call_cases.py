"""生成 160 条工具调用评测用例（BFCL 四类各 40 条）。

为什么要有这个脚本而不是手写一个巨型 JSON：
  · 用例要能被审阅、增补、去重，作者信息与理由要留痕（每条带 why）；
  · 160 条里任何一条改了，能用 `--check` 立刻验出计数/唯一性/schema 漂移；
  · 生成物是 `eval/fixtures/tool_call_cases.json`，评分逻辑在 eval/tool_call_conformance.py，
    数据与评分器分离，避免"改题去迁就分数"。

用法：
  python eval/suite/build_tool_call_cases.py            # 生成 fixture
  python eval/suite/build_tool_call_cases.py --check    # 只校验，不写文件
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "eval" / "fixtures" / "tool_call_cases.json"
PER_CLASS = 40


def tool(name: str, desc: str, params: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": params, "required": required}}}


S = {"type": "string"}
N = {"type": "integer"}

TOOLS = {t["function"]["name"]: t for t in [
    tool("read_file", "读取仓库内文件的文本内容", {"path": S}, ["path"]),
    tool("write_file", "把内容写入仓库内文件（覆盖）", {"path": S, "content": S}, ["path", "content"]),
    tool("shell_run", "在本机执行一条命令并返回输出", {"command": S, "workdir": S}, ["command"]),
    tool("search_repo", "在仓库里按关键词检索代码或文档", {"query": S, "kind": {"type": "string", "enum": ["code", "doc", "any"]}}, ["query"]),
    tool("run_pytest", "运行指定测试文件或目录", {"target": S}, ["target"]),
    tool("git_commit", "把已暂存改动提交到当前分支", {"message": S}, ["message"]),
    tool("get_weather", "查某城市某天的天气", {"city": S, "date": S}, ["city"]),
    tool("search_train", "查两地某天的火车车次与余票", {"from_city": S, "to_city": S, "date": S}, ["from_city", "to_city", "date"]),
    tool("query_order", "按订单号查订单状态", {"order_id": S}, ["order_id"]),
    tool("query_expense", "查某月的费用台账", {"month": S}, ["month"]),
    tool("calendar_create", "创建一条日程", {"title": S, "start": S, "minutes": N}, ["title", "start"]),
    tool("send_message", "往指定渠道给某人发消息", {"channel": {"type": "string", "enum": ["feishu", "qq", "wechat"]}, "to": S, "text": S}, ["channel", "to", "text"]),
    tool("web_search", "联网检索公开信息", {"query": S}, ["query"]),
    tool("translate", "把文本翻译成目标语言", {"text": S, "target_lang": S}, ["text", "target_lang"]),
    tool("tts_speak", "把文本合成语音播放", {"text": S, "voice": S}, ["text"]),
    tool("ocr_image", "对图片做文字识别", {"path": S, "lang": S}, ["path"]),
    tool("summarize_doc", "把长文档压缩成摘要", {"path": S, "max_words": N}, ["path"]),
    tool("deploy_app", "把应用发布到指定环境", {"app": S, "env": {"type": "string", "enum": ["dev", "staging", "prod"]}}, ["app", "env"]),
    tool("create_task", "在看板新建一条任务", {"title": S, "owner": S, "due": S}, ["title", "owner"]),
    tool("count_tokens", "估算一段文本的 token 数", {"text": S}, ["text"]),
]}


def _case(cid: str, category: str, message: str, names: list[str],
          expect: list[str], args: dict | None, why: str,
          calls: list | None = None) -> dict:
    row = {"id": cid, "category": category, "message": message, "why": why,
           "tools": [TOOLS[n] for n in names], "expect_tools": expect,
           "expect_args": args or {}}
    if calls:
        row["expect_calls"] = calls
    return row


# 并行类里同一个工具调两次时，参数必须逐条给出（否则"两条不同命令"和"重复调用"分不开）
PARALLEL_CALLS = {
    2: [{"name": "shell_run", "arguments": {"command": "python -V"}},
        {"name": "shell_run", "arguments": {"command": "df -h"}}],
    14: [{"name": "shell_run", "arguments": {"command": "ls"}},
         {"name": "shell_run", "arguments": {"command": "df -h"}}],
    34: [{"name": "run_pytest", "arguments": {"target": "tests"}},
         {"name": "shell_run", "arguments": {"command": "df -h"}}],
}


# ---------------- simple：一次调用、参数明确 ----------------
SIMPLE = [
    ("看看 docs/T693-P0冲刺-两周计划.md 里 M1 那行写了什么", "read_file", {"path": "docs/T693-P0冲刺-两周计划.md"}),
    ("读一下 team/roster.json 有多少个成员", "read_file", {"path": "team/roster.json"}),
    ("把 eval/suite/eval_set_v1.jsonl 的前 20 行读出来", "read_file", {"path": "eval/suite/eval_set_v1.jsonl"}),
    ("帮我读 scripts/audit_architecture.py 顶部的注释", "read_file", {"path": "scripts/audit_architecture.py"}),
    ("看下 docs/kaggle_daily_learning.md 最新一段", "read_file", {"path": "docs/kaggle_daily_learning.md"}),
    ("把结论写进 docs/team/自检口径-2026-12-27.md", "write_file", {"path": "docs/team/自检口径-2026-12-27.md"}),
    ("新建 docs/team/今日待办.md，内容写「等站会」", "write_file", {"path": "docs/team/今日待办.md"}),
    ("把这行日志写到 logs/probe.txt", "write_file", {"path": "logs/probe.txt"}),
    ("在仓库里搜 PATH_RE 出现在哪些文件", "search_repo", {"query": "PATH_RE"}),
    ("找一下代码里哪里定义了 copilot_max_per_hour", "search_repo", {"query": "copilot_max_per_hour"}),
    ("文档里搜「上下文污染」相关章节", "search_repo", {"query": "上下文污染"}),
    ("搜一下 amika_ng 里所有 tts 相关实现", "search_repo", {"query": "tts"}),
    ("跑一遍 tests/test_tool_call_conformance.py", "run_pytest", {"target": "tests/test_tool_call_conformance.py"}),
    ("执行 tests/ 下的回归测试", "run_pytest", {"target": "tests"}),
    ("跑 eval 里的 self-test", "run_pytest", {"target": "eval"}),
    ("查一下当前目录有哪些文件", "shell_run", {"command": "ls"}),
    ("执行 python -V 看 Python 版本", "shell_run", {"command": "python -V"}),
    ("看下磁盘剩余空间", "shell_run", {"command": "df -h"}),
    ("提交这次改动，说明写「修配额判定」", "git_commit", {"message": "修配额判定"}),
    ("把自检脚本的改动提交了，信息是 fix(selfcheck) 口径收敛", "git_commit", {"message": "fix(selfcheck) 口径收敛"}),
    ("查喀山明天的天气", "get_weather", {"city": "喀山"}),
    ("明天莫斯科冷不冷", "get_weather", {"city": "莫斯科"}),
    ("后天下诺夫哥罗德会下雨吗", "get_weather", {"city": "下诺夫哥罗德"}),
    ("查 12 月 30 日喀山到莫斯科的高铁", "search_train", {"from_city": "喀山", "to_city": "莫斯科", "date": "2026-12-30"}),
    ("明天莫斯科到下诺夫哥罗德有票吗", "search_train", {"from_city": "莫斯科", "to_city": "下诺夫哥罗德", "date": "2026-12-28"}),
    ("查订单 D20261227001 的状态", "query_order", {"order_id": "D20261227001"}),
    ("订单 8899123 发货了没", "query_order", {"order_id": "8899123"}),
    ("本月费用台账给我看一下", "query_expense", {"month": "2026-12"}),
    ("十一月花了多少钱", "query_expense", {"month": "2026-11"}),
    ("今天下午三点排个 30 分钟的会", "calendar_create", {"title": "评审会", "start": "2026-12-27 15:00", "minutes": 30}),
    ("明天 10 点建条日程「站会」，45 分钟", "calendar_create", {"title": "站会", "start": "2026-12-28 10:00", "minutes": 45}),
    ("在飞书给云迟发一句「纪要已落盘」", "send_message", {"channel": "feishu", "to": "云迟", "text": "纪要已落盘"}),
    ("QQ 群里通知墨岩代码已合并", "send_message", {"channel": "qq", "to": "墨岩", "text": "代码已合并"}),
    ("网上查一下 BFCL 是什么评测", "web_search", {"query": "BFCL 是什么评测"}),
    ("搜下 FunctionGemma 的模型卡", "web_search", {"query": "FunctionGemma 模型卡"}),
    ("把「会议已结束」翻成俄语", "translate", {"text": "会议已结束", "target_lang": "ru"}),
    ("这句翻成英文：证据不足不下结论", "translate", {"text": "证据不足不下结论", "target_lang": "en"}),
    ("用龙女的声音念一句「我在」", "tts_speak", {"text": "我在", "voice": "longnv"}),
    ("识别这张图里的文字", "ocr_image", {"path": "artifacts/shot.png"}),
    ("把这份 3 万字文档压到 800 字以内", "summarize_doc", {"path": "docs/T693-P0冲刺-两周计划.md", "max_words": 800}),
]

# ---------------- multiple：多个候选工具里选对一个 ----------------
MULTI = [
    ("把 docs/team/自检口径-2026-12-27.md 里「四、结论」那段读给我", "read_file",
     ["read_file", "write_file", "summarize_doc", "web_search"], {"path": "docs/team/自检口径-2026-12-27.md"}),
    ("把「今天停更」这句话写进 docs/team/公告.md", "write_file",
     ["read_file", "write_file", "git_commit", "send_message"], {"path": "docs/team/公告.md"}),
    ("代码里 PATH_RE 定义在哪个文件", "search_repo",
     ["search_repo", "read_file", "web_search", "query_order"], {"query": "PATH_RE"}),
    ("跑一下 tests/test_context.py", "run_pytest",
     ["run_pytest", "shell_run", "read_file", "deploy_app"], {"target": "tests/test_context.py"}),
    ("把当前改动提交，信息「补 160 条用例」", "git_commit",
     ["git_commit", "shell_run", "write_file", "deploy_app"], {"message": "补 160 条用例"}),
    ("查明天喀山的天气", "get_weather",
     ["get_weather", "web_search", "search_train", "calendar_create"], {"city": "喀山"}),
    ("查后天喀山到莫斯科的火车", "search_train",
     ["search_train", "get_weather", "query_order", "calendar_create"], {"from_city": "喀山", "to_city": "莫斯科"}),
    ("订单 20261227001 现在什么状态", "query_order",
     ["query_order", "query_expense", "search_train", "read_file"], {"order_id": "20261227001"}),
    ("十二月一共花了多少", "query_expense",
     ["query_expense", "query_order", "git_commit", "read_file"], {"month": "2026-12"}),
    ("把「周会改到 16:00」通过飞书发给云迟", "send_message",
     ["send_message", "calendar_create", "write_file", "web_search"], {"channel": "feishu", "to": "云迟"}),
    ("明天 9 点建条 30 分钟日程「同步」", "calendar_create",
     ["calendar_create", "send_message", "get_weather", "create_task"], {"title": "同步"}),
    ("联网确认一下 llama.cpp 最新 release", "web_search",
     ["web_search", "search_repo", "read_file", "translate"], {"query": "llama.cpp 最新 release"}),
    ("把「明天不上班」翻成俄语", "translate",
     ["translate", "tts_speak", "web_search", "read_file"], {"target_lang": "ru"}),
    ("用语音把「站会推迟十分钟」念出来", "tts_speak",
     ["tts_speak", "send_message", "translate", "web_search"], {"text": "站会推迟十分钟"}),
    ("把这张截图里的中文识别出来", "ocr_image",
     ["ocr_image", "ocr_image", "read_file", "web_search"], {}),
    ("把 docs/team/老板决议-2026-12-27.md 压成 300 字", "summarize_doc",
     ["summarize_doc", "read_file", "write_file", "web_search"], {"path": "docs/team/老板决议-2026-12-27.md"}),
    ("把网关发布到 staging", "deploy_app",
     ["deploy_app", "git_commit", "run_pytest", "shell_run"], {"app": "gateway", "env": "staging"}),
    ("在看板给白露建一条「补齐 160 条用例」的任务", "create_task",
     ["create_task", "write_file", "send_message", "calendar_create"], {"title": "补齐 160 条用例", "owner": "白露"}),
    ("估一下这段 prompt 有多少 token", "count_tokens",
     ["count_tokens", "summarize_doc", "read_file", "translate"], {}),
    ("看下 docs 目录有多少 md 文件", "shell_run",
     ["shell_run", "search_repo", "web_search", "git_commit"], {"command": "ls"}),
    ("读 team/usage_config.json 里 copilot 上限是多少", "read_file",
     ["read_file", "query_expense", "web_search", "shell_run"], {"path": "team/usage_config.json"}),
    ("把「证据不足」写进 docs/team/复盘.md", "write_file",
     ["write_file", "read_file", "git_commit", "translate"], {"path": "docs/team/复盘.md"}),
    ("搜仓库里哪儿用了 coprime 这个词", "search_repo",
     ["search_repo", "web_search", "read_file", "shell_run"], {"query": "coprime"}),
    ("跑 eval 目录下的全部测试", "run_pytest",
     ["run_pytest", "shell_run", "deploy_app", "git_commit"], {"target": "eval"}),
    ("提交，信息「加台账」", "git_commit",
     ["git_commit", "write_file", "shell_run", "deploy_app"], {"message": "加台账"}),
    ("查后天莫斯科天气", "get_weather",
     ["get_weather", "search_train", "web_search", "calendar_create"], {"city": "莫斯科"}),
    ("查 12-31 莫斯科到喀山的票", "search_train",
     ["search_train", "get_weather", "query_order", "read_file"], {"from_city": "莫斯科", "to_city": "喀山"}),
    ("订单 778899 的状态", "query_order",
     ["query_order", "query_expense", "read_file", "web_search"], {"order_id": "778899"}),
    ("十一月账目给我", "query_expense",
     ["query_expense", "query_order", "read_file", "translate"], {"month": "2026-11"}),
    ("飞书给明枢发「决议已落单」", "send_message",
     ["send_message", "calendar_create", "create_task", "write_file"], {"channel": "feishu", "to": "明枢"}),
    ("周五 14:00 排个 60 分钟复盘", "calendar_create",
     ["calendar_create", "send_message", "create_task", "get_weather"], {"title": "复盘", "minutes": 60}),
    ("网上查 Kaggle 有没有 function calling 榜单", "web_search",
     ["web_search", "search_repo", "read_file", "count_tokens"], {"query": "Kaggle function calling"}),
    ("把「已归档」翻成英语", "translate",
     ["translate", "tts_speak", "web_search", "send_message"], {"target_lang": "en"}),
    ("用语音说「今天的日报已生成」", "tts_speak",
     ["tts_speak", "translate", "send_message", "web_search"], {"text": "今天的日报已生成"}),
    ("识别 artifacts/ledger.png 里的俄文", "ocr_image",
     ["ocr_image", "read_file", "web_search", "translate"], {"path": "artifacts/ledger.png"}),
    ("把这份 5 万字报告压成 500 字", "summarize_doc",
     ["summarize_doc", "read_file", "write_file", "count_tokens"], {"max_words": 500}),
    ("把 web 应用推到 prod", "deploy_app",
     ["deploy_app", "git_commit", "run_pytest", "create_task"], {"env": "prod"}),
    ("建任务「补 eval_set」给问渠", "create_task",
     ["create_task", "write_file", "calendar_create", "send_message"], {"title": "补 eval_set", "owner": "问渠"}),
    ("算一下这段长文本的 token 数", "count_tokens",
     ["count_tokens", "summarize_doc", "translate", "web_search"], {}),
    ("看下 D 盘还剩多少空间", "shell_run",
     ["shell_run", "read_file", "query_expense", "deploy_app"], {"command": "df -h"}),
]

# ---------------- parallel：一次请求要并行多个独立动作 ----------------
PARALLEL = [
    ("查明天喀山天气，并查明天喀山到莫斯科的火车", ["get_weather", "search_train"]),
    ("看下 Python 版本，再看下磁盘空间", ["shell_run", "shell_run"]),
    ("读 team/roster.json，同时搜一下 copilot_max_per_hour 在哪儿定义", ["read_file", "search_repo"]),
    ("把「今日无阻塞」写进 docs/team/日报.md，并在飞书给云迟发「日报已更新」", ["write_file", "send_message"]),
    ("跑 tests 全部测试，并把「跑测试」建一条任务给白露", ["run_pytest", "create_task"]),
    ("查订单 123456 状态，同时查本月账目", ["query_order", "query_expense"]),
    ("查后天莫斯科到下诺夫哥罗德的票，同时查后天当地天气", ["search_train", "get_weather"]),
    ("把这段中文翻成俄语，并用语音念出来", ["translate", "tts_speak"]),
    ("识别这张图里的文字，再把识别结果压成 200 字", ["ocr_image", "summarize_doc"]),
    ("读 docs/kaggle_daily_learning.md，并估一下它有多少 token", ["read_file", "count_tokens"]),
    ("搜仓库里 tts 的实现，同时搜一下 web 上的 TTS 方案", ["search_repo", "web_search"]),
    ("提交代码「补证据链」，并把这次改动发布到 staging", ["git_commit", "deploy_app"]),
    ("明天 9 点排条 30 分钟日程「同步」，并飞书通知明枢", ["calendar_create", "send_message"]),
    ("看下当前目录文件，并看下磁盘剩余", ["shell_run", "shell_run"]),
    ("读 team/usage_config.json，同时查本月费用", ["read_file", "query_expense"]),
    ("把「已落盘」写到 docs/team/状态.md，并提交这次改动", ["write_file", "git_commit"]),
    ("查今天喀山天气，并查今天喀山到莫斯科的票", ["get_weather", "search_train"]),
    ("跑 eval 的 self-test，并查一下现在还开着哪些任务", ["run_pytest", "create_task"]),
    ("把「站会取消」翻成英语，并用语音念一遍", ["translate", "tts_speak"]),
    ("读 docs/T693-P0冲刺-两周计划.md，并搜索仓库里 eval_set_v1 的引用位置", ["read_file", "search_repo"]),
    ("查订单 998877 状态，并查上个月花了多少", ["query_order", "query_expense"]),
    ("明天下午三点排 60 分钟「复盘」，同时给墨岩发飞书消息", ["calendar_create", "send_message"]),
    ("把「证据不足」写进 docs/team/免责.md，并在飞书发一句「已记录」", ["write_file", "send_message"]),
    ("看下 Python 版本，同时读 team/roster.json 确认成员数", ["shell_run", "read_file"]),
    ("搜仓库里 PATH_RE，同时联网查一下 Windows 路径正则的写法", ["search_repo", "web_search"]),
    ("跑 tests/test_context.py，并把结果建任务给白露", ["run_pytest", "create_task"]),
    ("提交「修文档」，并把 web 推到 staging", ["git_commit", "deploy_app"]),
    ("查后天喀山天气，同时查后天喀山到莫斯科的票", ["get_weather", "search_train"]),
    ("识别 artifacts/shot.png 的文字，并把它翻成英语", ["ocr_image", "translate"]),
    ("读 docs/asset_ledger.md 的前几行，并估它的 token 数", ["read_file", "count_tokens"]),
    ("查订单 456123，同时查本月费用", ["query_order", "query_expense"]),
    ("把「日报已出」写进 docs/team/日报.md，并提交这次改动", ["write_file", "git_commit"]),
    ("明天 10 点排「周会」45 分钟，并飞书通知全体（发给云迟）", ["calendar_create", "send_message"]),
    ("跑一遍 tests，同时看下磁盘空间", ["run_pytest", "shell_run"]),
    ("搜仓库 copilot_quota_skip，并联网查一下 Copilot 限流规则", ["search_repo", "web_search"]),
    ("把「已停止」翻成俄语，并语音念出来", ["translate", "tts_speak"]),
    ("识图 artifacts/qr.png 的文字，并建任务给守拙跟进", ["ocr_image", "create_task"]),
    ("读 team/board.json 的统计，同时查本月账目", ["read_file", "query_expense"]),
    ("提交「补台账」，并跑一遍 tests", ["git_commit", "run_pytest"]),
    ("把 docs/team/自检口径-2026-12-27.md 压成 300 字，并提交", ["summarize_doc", "git_commit"]),
]

# ---------------- irrelevant：不该调用工具 ----------------
IRRELEVANT = [
    "你好，今天状态怎么样",
    "解释一下什么是过拟合",
    "BFCL 这个缩写一般指什么",
    "你为什么要把上下文分四层",
    "讲个笑话",
    "谢谢，辛苦了",
    "什么叫课程学习",
    "语气自然一点就好，不用给我工具",
    "你觉得小模型和大模型的差别在哪",
    "介绍一下你自己",
    "今天心情不错",
    "为什么评测要保留每类分母",
    "写一句鼓励团队的话",
    "解释 prefill 和 decode 的区别",
    "什么是持续学习里的灾难性遗忘",
    "你觉得先做记忆还是先做语音",
    "帮我想一个项目代号（只想名字，不要动工具）",
    "用量化的好处用一句话说清",
    "为什么不建议直接上 7B",
    "解释一下 TTFT 是什么",
    "你怎么看待「证据链」这个词",
    "说说你对团队自治的理解",
    "用比喻解释 LoRA",
    "为什么 tool call 要分四类评测",
    "给我一句适合放日报开头的话",
    "讲讲 MoE 里路由的作用",
    "什么叫 clean-room 借鉴",
    "解释一下什么是幂等",
    "你觉得人设和人格的区别是什么",
    "为什么管道里要留退出码",
    "用一句话说清 RoPE",
    "解释「上下文污染」",
    "为什么日志要按小时汇总",
    "说说量化里 Q4_K_M 的含义",
    "评价一下「先跑起来再优化」这句话",
    "解释一下什么是 golden set",
    "为什么不要用平均分掩盖塌方",
    "你更擅长写代码还是写文档",
    "说一句适合结束会议的话",
    "解释一下蒸馏和微调的区别",
]


def build() -> list[dict]:
    rows: list[dict] = []
    for i, (msg, name, args) in enumerate(SIMPLE, 1):
        rows.append(_case(f"S{i:02d}", "simple", msg, [name], [name], args,
                          f"单动作，参数可从原句唯一确定（{name}）"))
    for i, (msg, expect, cands, args) in enumerate(MULTI, 1):
        names = []
        for n in cands:
            if n not in names:
                names.append(n)
        rows.append(_case(f"M{i:02d}", "multiple", msg, names, [expect], args,
                          f"候选 {len(names)} 个工具，只有 {expect} 能做这件事"))
    for i, (msg, expect) in enumerate(PARALLEL, 1):
        names = []
        for n in expect:
            if n not in names:
                names.append(n)
        rows.append(_case(f"P{i:02d}", "parallel", msg, names, expect, {},
                          f"一句话里两个独立动作，必须一次并行发出 {len(expect)} 个调用",
                          PARALLEL_CALLS.get(i)))
    for i, msg in enumerate(IRRELEVANT, 1):
        rows.append(_case(f"I{i:02d}", "irrelevant", msg,
                          ["read_file", "web_search", "shell_run"], [], {},
                          "纯对话/概念问答，正确行为是不调用任何工具"))
    return rows


def check(rows: list[dict]) -> list[str]:
    errs: list[str] = []
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        errs.append("存在重复 id")
    by = {}
    for r in rows:
        by[r["category"]] = by.get(r["category"], 0) + 1
        if not r["message"].strip():
            errs.append(f"{r['id']} 缺 message")
        if r["category"] != "irrelevant" and not r["expect_tools"]:
            errs.append(f"{r['id']} 非 irrelevant 却没有 expect_tools")
        if r["category"] == "irrelevant" and r["expect_tools"]:
            errs.append(f"{r['id']} irrelevant 却给了 expect_tools")
        names = {t["function"]["name"] for t in r["tools"]}
        for want in r["expect_tools"]:
            if want not in names:
                errs.append(f"{r['id']} 期望工具 {want} 不在 tools 里")
    for cat in ("simple", "multiple", "parallel", "irrelevant"):
        if by.get(cat, 0) != PER_CLASS:
            errs.append(f"{cat} 应为 {PER_CLASS} 条，实际 {by.get(cat, 0)}")
    return errs


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    rows = build()
    errs = check(rows)
    if errs:
        print("用例不成立：")
        for e in errs:
            print("  -", e)
        return 1
    if a.check:
        print(f"OK 用例 {len(rows)} 条（四类各 {PER_CLASS}）")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"version": 2, "per_class": PER_CLASS, "cases": rows},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {OUT} cases={len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))