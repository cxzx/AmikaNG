import re

p = "orchestrator.py"
s = open(p, encoding="utf-8").read()

s = s.replace(
    'READ_CMDS = ("dir", "type", "where", "findstr", "select-string", "get-childitem",',
    'READ_CMDS = ("cd", "dir", "type", "where", "findstr", "select-string", "get-childitem",',
    1,
)
s = s.replace(
    'SHELL_ALLOW = ("python", "py", "pythonw", "pytest", "git", "node", "npm", "npx", "dir", "type",',
    'SHELL_ALLOW = ("cd", "python", "py", "pythonw", "pytest", "git", "node", "npm", "npx", "dir", "type",',
    1,
)
old = r'r"```[ \t]*(?:read|open|cat)[ \t]*:?[ \t]*([^\s`\n]+)"'
new = r'r"```[ \t]*(?:read|open|cat)[ \t]*:?[ \t]*\n?[ \t]*([^\s`\n]+)"'
assert old in s, "read fence regex not found"
s = s.replace(old, new, 1)

open(p, "w", encoding="utf-8").write(s)
print("cd in READ_CMDS:", '"cd", "dir"' in s)
print("cd in SHELL_ALLOW:", '("cd", "python"' in s)
print("read fence fixed:", new in s)