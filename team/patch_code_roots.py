import py_compile

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\orchestrator.py"
s = open(P, encoding="utf-8").read()

old = 'CODE_ALLOWED_ROOTS = ("amika_ng", "experiments", "scripts", "tests", "docs", "team")'
new = 'CODE_ALLOWED_ROOTS = ("amika_ng", "experiments", "scripts", "tests", "docs", "team", "os")'
assert old in s, "未找到原常量"
s = s.replace(old, new)
open(P, "w", encoding="utf-8").write(s)

py_compile.compile(P, doraise=True)
print("CODE_ALLOWED_ROOTS 已加 os，编译通过")

# 复核
src = open(P, encoding="utf-8").read()
for line in src.splitlines():
    if "CODE_ALLOWED_ROOTS =" in line:
        print("现行:", line.strip())