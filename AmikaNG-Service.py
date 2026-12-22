"""AmikaNG Windows 服务入口脚本（安装程序自动生成，由 SCM 通过 python 调用）。"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(str(ROOT))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("AMIKA_NG_CONFIG", str(ROOT / "config.json"))

from amika_ng.service import run_service

if __name__ == "__main__":
    run_service()
