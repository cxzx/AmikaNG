#!/bin/sh
# Build a minimal AmikaNG rescue kernel for Linux 7.4-rc7 in WSL/Linux.
# Usage: bash scripts/build_rescue_kernel_wsl.sh [workdir] [win_output_dir] [x86_64|arm64|armv7]
set -eu
WORK="${1:-/root/amika-rescue-build}"
WIN_OUT="${2:-/mnt/c/Users/Terry/DoubaoWork/chats/2026-12-20/new-chat/AmikaNG/rescue/kernel}"
ARCH_ARG="${3:-${AMIKA_ARCH:-x86_64}}"
case "$ARCH_ARG" in
  x86_64|amd64) ARCH="x86_64"; KARCH="x86"; IMG="arch/x86/boot/bzImage"; SUFFIX=""; CROSS="";;
  arm64|aarch64) ARCH="arm64"; KARCH="arm64"; IMG="arch/arm64/boot/Image"; SUFFIX="-arm64"; CROSS="${CROSS_COMPILE:-aarch64-linux-gnu-}";;
  armv7|armhf|arm) ARCH="armv7"; KARCH="arm"; IMG="arch/arm/boot/zImage"; SUFFIX="-armv7"; CROSS="${CROSS_COMPILE:-arm-linux-gnueabihf-}";;
  *) echo "unsupported arch: $ARCH_ARG" >&2; exit 2;;
esac
TARBALL="$WORK/linux-7.4-rc7.tar.gz"
SRC="$WORK/linux-7.4-rc7"
OUT="$WORK/out"
JOBS="$(nproc 2>/dev/null || echo 4)"
mkdir -p "$WORK" "$OUT"
cd "$WORK"
if [ ! -f "$TARBALL" ]; then
  echo "[amika] downloading Linux 7.4-rc7 source..."
  curl -L --retry 3 -sS -o "$TARBALL" \
    "https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/snapshot/linux-7.4-rc7.tar.gz"
fi
if [ ! -d "$SRC" ]; then
  echo "[amika] extracting $TARBALL ..."
  tar -xzf "$TARBALL"
fi
cd "$SRC"
VER="$(awk -F' = ' '/^VERSION = /{v=$2} /^PATCHLEVEL = /{p=$2} /^SUBLEVEL = /{s=$2} /^EXTRAVERSION = /{e=$2} END{print v"."p"."s e}' Makefile)"
echo "[amika] source version: $VER"
[ "$VER" = "7.4.0-rc7" ] || { echo "version mismatch: $VER"; exit 1; }
echo "[amika] ($ARCH) tinyconfig + rescue options ..."
make ARCH="$KARCH" CROSS_COMPILE="$CROSS" tinyconfig >/tmp/amika-tinyconfig.log 2>&1
CFG=./scripts/config
args_config() { "$CFG" --file .config "$@"; }
enable() { "$CFG" --file .config --enable "$1"; }
disable() { "$CFG" --file .config --disable "$1"; }
for k in BLK_DEV_INITRD RD_GZIP DEVTMPFS DEVTMPFS_MOUNT TMPFS PROC_FS SYSFS \
         BINFMT_ELF BINFMT_SCRIPT EXT4_FS EXT4_USE_FOR_EXT2 VFAT_FS MSDOS_FS \
         BLK_DEV_SD ATA ATA_PIIX SATA_AHCI VIRTIO VIRTIO_PCI VIRTIO_BLK VIRTIO_MMIO \
         NVME_CORE BLK_DEV_NVME EFI_PARTITION MSDOS_PARTITION PRINTK TTY \
         SMP PCI BLOCK MULTIUSER UNIX98_PTYS DEVPTS_FS \
         CC_OPTIMIZE_FOR_SIZE TTY_PRINTK EARLY_PRINTK SHMEM; do enable "$k"; done
if [ "$ARCH" = "x86_64" ]; then
  for k in SERIAL_8250 SERIAL_8250_CONSOLE 64BIT EFI EFI_STUB; do enable "$k"; done
else
  for k in SERIAL_AMBA_PL011 SERIAL_AMBA_PL011_CONSOLE ARM_AMBA ARM_GIC VIRTIO_MMIO \
           ARM_AMBA FB_EFI EFI EFI_STUB; do enable "$k"; done
fi
disable MODULES
disable DEBUG_INFO
disable SYSTEM_TRUSTED_KEYRING
disable MODULE_SIG
"$CFG" --file .config --set-str LOCALVERSION "-qinglong"
make ARCH="$KARCH" CROSS_COMPILE="$CROSS" olddefconfig >/tmp/amika-olddefconfig.log 2>&1
echo "[amika] ($ARCH) building with $JOBS jobs (log: $WORK/build-$ARCH.log) ..."
make ARCH="$KARCH" CROSS_COMPILE="$CROSS" -j"$JOBS" "$(basename "$IMG")" > "$WORK/build-$ARCH.log" 2>&1 || {
  echo "[amika] BUILD FAILED; tail:"; tail -80 "$WORK/build-$ARCH.log"; exit 1;
}
KREL="$(cat include/config/kernel.release 2>/dev/null || echo unknown)"
KIMG="$OUT/vmlinuz-7.4.0-rc7-qinglong$SUFFIX"
KCFG="$OUT/config-7.4.0-rc7-qinglong$SUFFIX"
cp "$IMG" "$KIMG"
cp .config "$KCFG"
npm="$(grep -c '^CONFIG_.*=y' .config || true)"
echo "[amika] ($ARCH) built: $(ls -lh "$KIMG" | awk '{print $5}') kernelrelease=$KREL enabled=$npm"
if [ -d "$WIN_OUT" ] || mkdir -p "$WIN_OUT" 2>/dev/null; then
  cp "$KIMG" "$KCFG" "$WIN_OUT/"
  echo "[amika] copied to $WIN_OUT"
fi
ASSETS="$(dirname "$(dirname "$WIN_OUT")")/amika_ng/assets"
if cp "$KIMG" "$KCFG" "$ASSETS/" 2>/dev/null; then
  echo "[amika] copied kernel/config to $ASSETS"
fi
# generate busybox + initramfs into assets and verify
if cd "$(dirname "$(dirname "$WIN_OUT")")" && command -v python3 >/dev/null 2>&1; then
  python3 scripts/build_rescue_initramfs.py --arch "$ARCH" || true
fi