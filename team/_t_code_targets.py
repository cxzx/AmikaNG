import sys
import re

sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
import orchestrator as O

BT = chr(96) * 3
txt = BT + "file:os/AutoDriveOS/src/ok.py" + chr(10) + "print(1)" + chr(10) + BT
print("原文:", repr(txt))
pat = re.compile(r"```file:([^\n`]+)\n(.*?)```", re.S)
print("正则命中:", pat.findall(txt))
print("code_targets:", O.code_targets(txt))
print("ALLOWED:", O.CODE_ALLOWED_ROOTS)

bad = BT + "file:os/AutoDriveOS/src/<CI入口>.py" + chr(10) + "x" + chr(10) + BT
print("占位符:", O.code_targets(bad))