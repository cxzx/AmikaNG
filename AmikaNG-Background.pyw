"""AmikaNG 当前用户登录后台启动入口（pythonw 静默运行：托盘 + 大脑网关 + 实时同传）。"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(str(ROOT))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("AMIKA_NG_CONFIG", str(ROOT / "config.json"))

from amika_ng.cli import main

if __name__ == "__main__":
    sys.argv = ["amika_ng", "run"]
    raise SystemExit(main(["run"]))
