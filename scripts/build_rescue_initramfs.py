"""Build the rescue initramfs into amika_ng/assets (run on Windows or Linux)."""
from pathlib import Path
import argparse
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from amika_ng import rescue  # noqa: E402

ap = argparse.ArgumentParser(description="Build AmikaNG rescue initramfs for one or more architectures")
ap.add_argument("--arch", action="append", default=None,
                help="x86_64 / arm64 / armv7（可重复；默认当前构建机架构）")
args = ap.parse_args()
arches = args.arch or [rescue.normalize_rescue_arch()]
for arch in arches:
    names = rescue.asset_names(arch)
    out = ROOT / "amika_ng" / "assets" / names["initramfs"]
    r = rescue.build_initramfs(output=str(out), arch=arch)
    print("arch:", r.get("arch"), "initramfs:", r["ok"], r["bytes"],
          "busybox:", r["busybox_included"], "ai_model_kernel:", r.get("ai_included"),
          "ai_files:", r.get("ai_files_included"), "out:", out)
    if arch == rescue.normalize_rescue_arch():
        st = rescue.rescue_status()
        print("READY:", st["ready"], "kernel:", st["kernel"].get("version"), st["kernel"].get("image"))
        print(rescue.format_rescue_status(st))