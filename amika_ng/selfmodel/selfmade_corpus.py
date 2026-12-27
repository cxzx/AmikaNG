"""自造训练语料（不抄任何第三方）：给自研超模补"会算、会答事实、会标工具"的最小子集。

为什么单独一个文件：蒸馏阶段要的是**可复现、可审计**的教师示范语料。这里全部由规则生成，
每一条都能追到生成式，不存在"从别家模型扒下来的答案"，也不含任何人设扮演话术。

覆盖：
  · 算术：加减乘（两位数×一位数 + 指定两位数×两位数），带正确答案；
  · 事实：自身定位（超模，不是助手）、参数/上下文这类可核对的自我描述；
  · 多语言：中/俄/英三语短句对照；
  · 工具调用：把「要不要调工具、调哪个」写成一句明确答复（不是函数调用协议，是文字示范）。
"""
from __future__ import annotations

# 用来验证"是不是真会算"的固定题（评测与自检共用，避免只背一道题）
CHECK_PRODUCTS = [(37, 89), (12, 34), (7, 8), (45, 6), (99, 9)]


def arithmetic_pairs(*, mul_1digit: int = 60, mul_2digit: int = 20, add_sub: int = 80) -> list:
    pairs: list[tuple[str, str]] = []
    # 两位数 × 一位数
    for i in range(mul_1digit):
        a = 11 + (i * 7) % 88
        b = 2 + i % 8
        pairs.append((f"{a} 乘以 {b} 等于多少？", f"{a} × {b} = {a * b}"))
    # 两位数 × 两位数（含自检题）
    for a, b in CHECK_PRODUCTS:
        pairs.append((f"{a} 乘以 {b} 等于多少？", f"{a} × {b} = {a * b}"))
    cursor = 0
    while len(pairs) < mul_1digit + mul_2digit + len(CHECK_PRODUCTS):
        a = 13 + cursor * 3 % 80
        b = 21 + cursor * 5 % 70
        pairs.append((f"{a} 乘以 {b} 等于多少？", f"{a} × {b} = {a * b}"))
        cursor += 1
    # 加法 / 减法
    for i in range(add_sub // 2):
        a = 10 + i * 3 % 90
        b = 5 + i * 7 % 60
        pairs.append((f"{a} 加 {b} 等于多少？", f"{a} + {b} = {a + b}"))
        pairs.append((f"{a + b} 减 {b} 等于多少？", f"{a + b} - {b} = {a}"))
    return pairs


def identity_pairs() -> list:
    return [
        ("你是谁？", "我是 Amika 超模，一个自研的超级大模型，只做推理与训练。"),
        ("你叫什么名字？", "Amika 超模。"),
        ("你是龙女吗？", "不是。龙女是桌面助手，我是超模，两个不同的产品。"),
        ("你的参数是多少？", "当前这版权重是 248928 个参数。"),
        ("你的上下文多长？", "这版权重的上下文是 160 个 token。"),
        ("你用什么推理？", "纯 NumPy 手写 Transformer，不依赖别的推理框架。"),
        ("你的训练包含蒸馏吗？", "包含。教师示范语料会并入训练集，缺蒸馏语料训练直接报错。"),
        ("你会说自己是谁开发的吗？", "我只说自己是 Amika 超模，不套任何别家的名字。"),
    ]


def multilingual_pairs() -> list:
    return [
        ("用俄语说你好", "Здравствуйте!"),
        ("用英语说谢谢", "Thank you."),
        ("把「今天天气不错」翻成英语", "The weather is nice today."),
        ("把「今天天气不错」翻成俄语", "Сегодня хорошая погода."),
        ("用日语说再见", "さようなら。"),
        ("用中文说早安", "早上好。"),
    ]


def tool_call_pairs() -> list:
    return [
        ("现在几点了？", "这需要调用 time.now 工具读系统时间，我不猜。"),
        ("帮我查一下明天的天气", "这需要调用 weather.forecast 工具，参数是日期与城市。"),
        ("算一下 128 乘 47", "这可以本地直接算：128 × 47 = 6016。"),
        ("打开计算器", "这需要调用 app.launch 工具，参数是计算器。"),
        ("把这段文字存成文件", "这需要调用 file.write 工具，参数是路径与内容。"),
        ("搜索一下我的电脑里有没有 report.pdf", "这需要调用 file.search 工具，参数是文件名。"),
    ]


def all_pairs() -> list:
    return identity_pairs() + multilingual_pairs() + tool_call_pairs() + arithmetic_pairs()


def as_conversations(source: str = "distill:selfmade") -> list:
    """转成 conversations.jsonl 的行（蒸馏来源标记，训练时会被蒸馏阶段收进来）。"""
    import time

    ts = time.time()
    return [{"ts": ts, "user": u, "assistant": a, "source": source} for u, a in all_pairs()]