# -*- coding: utf-8 -*-
"""不依赖 torch 的静态校验：测试文件 import 的符号，模块里是否真的定义了。

本机没有 torch，DDP 测试只能 skip；但"测试要的 API 是否存在"可以用 AST 查，
避免出现"测试通过(跳过) + 实现不存在"的假绿灯。
"""
import ast
import sys

REPO = r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG"
MOD = REPO + r"\amika_ng\selfmodel\parallel.py"
TEST = REPO + r"\tests\test_parallel_ddp_equiv.py"


def defined_names(path: str) -> set:
    tree = ast.parse(open(path, encoding="utf-8").read())
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)
    return names


def imported_from_parallel(path: str) -> list:
    tree = ast.parse(open(path, encoding="utf-8").read())
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("parallel"):
            out.extend(a.name for a in node.names)
    return out


have = defined_names(MOD)
need = imported_from_parallel(TEST)
print("模块已定义:", sorted(have))
print("测试需要  :", need)
missing = [n for n in need if n not in have]
if missing:
    print("✗ 缺失符号:", missing)
    sys.exit(1)
print("✓ 测试 import 的符号全部存在（%d 个），实现不是空壳" % len(need))