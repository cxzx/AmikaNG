#!/usr/bin/env sh
# AmikaNG one-line installer for Linux / macOS.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/cxzx/AmikaNG/main/installer/install.sh | sh
#   ./install.sh --prefix "$HOME/.local" --dry-run
#   ./install.sh --uninstall
set -eu

PREFIX="${AMIKA_PREFIX:-$HOME/.local/share/amika-ng}"
BIN_DIR="${HOME}/.local/bin"
VERSION="main"
FROM_DIR=""
WHEEL=""
DRY_RUN=0
UNINSTALL=0
NO_VENV=0
WITH_DEPS=0

say()  { printf '\033[1;36m==> %s\033[0m\n' "$1"; }
ok()   { printf '  [ok] %s\n' "$1"; }
warn() { printf '  [warn] %s\n' "$1"; }
fail() { printf 'error: %s\n' "$1" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) PREFIX="$2"; shift 2 ;;
    --prefix=*) PREFIX="${1#*=}"; shift ;;
    --version) VERSION="$2"; shift 2 ;;
    --version=*) VERSION="${1#*=}"; shift ;;
    --from-dir) FROM_DIR="$2"; shift 2 ;;
    --from-dir=*) FROM_DIR="${1#*=}"; shift ;;
    --wheel) WHEEL="$2"; shift 2 ;;
    --wheel=*) WHEEL="${1#*=}"; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --no-venv) NO_VENV=1; shift ;;
    --with-deps) WITH_DEPS=1; shift ;;
    -h|--help)
      echo "AmikaNG installer: [--prefix DIR] [--version main|vX.Y.Z] [--from-dir DIR] [--wheel FILE] [--dry-run] [--uninstall] [--no-venv] [--with-deps]"
      exit 0 ;;
    *) fail "unknown option: $1" ;;
  esac
done

APP_DIR="$PREFIX/app"
VENV_DIR="$PREFIX/venv"
SHIM="$BIN_DIR/amika-ng"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "AmikaNG installation plan (dry run, nothing will be changed)"
  echo "  install root : $PREFIX"
  if [ -n "$WHEEL" ]; then SRC="$WHEEL"; elif [ -n "$FROM_DIR" ]; then SRC="$FROM_DIR"; else SRC="https://github.com/cxzx/AmikaNG/archive/refs/heads/$VERSION.zip"; fi
  echo "  source       : $SRC"
  echo "  steps        : download/copy source -> venv -> pip install -> amika-ng shim -> deploy doctor"
  exit 0
fi

if [ "$UNINSTALL" -eq 1 ]; then
  say "Uninstalling AmikaNG from $PREFIX"
  rm -rf "$PREFIX"
  rm -f "$SHIM"
  ok "removed $PREFIX and $SHIM (user data outside the install root is kept)"
  exit 0
fi

say "Checking Python"
PYTHON_BIN="${AMIKA_PYTHON:-python3}"
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "python3 not found; install Python 3.9+ first"
PY_VER="$("$PYTHON_BIN" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
PY_MAJOR="${PY_VER%%.*}"; PY_MINOR="${PY_VER##*.}"
if [ "$PY_MAJOR" -lt 3 ] || { [ "$PY_MAJOR" -eq 3 ] && [ "$PY_MINOR" -lt 9 ]; }; then
  fail "Python 3.9+ is required, found $PY_VER"
fi
ok "Python $PY_VER ($PYTHON_BIN)"

say "Preparing source"
mkdir -p "$PREFIX"
rm -rf "$APP_DIR"
if [ -n "$WHEEL" ]; then
  [ -f "$WHEEL" ] || fail "wheel not found: $WHEEL"
else
  if [ -n "$FROM_DIR" ]; then
    [ -d "$FROM_DIR" ] || fail "source directory not found: $FROM_DIR"
    cp -R "$FROM_DIR" "$APP_DIR"
    rm -rf "$APP_DIR/.git"
    ok "copied source from $FROM_DIR"
  else
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT INT TERM
    if [ "$VERSION" = "main" ]; then
      URL="https://github.com/cxzx/AmikaNG/archive/refs/heads/main.zip"
    else
      URL="https://github.com/cxzx/AmikaNG/archive/refs/tags/$VERSION.zip"
    fi
    echo "  downloading $URL"
    if command -v curl >/dev/null 2>&1; then curl -fsSL "$URL" -o "$TMP/amika.zip"
    elif command -v wget >/dev/null 2>&1; then wget -qO "$TMP/amika.zip" "$URL"
    else fail "curl or wget is required"; fi
    "$PYTHON_BIN" - "$TMP/amika.zip" "$TMP/unpack" <<'PY'
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
PY
    INNER="$(find "$TMP/unpack" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
    [ -n "$INNER" ] || fail "downloaded archive was empty"
    mv "$INNER" "$APP_DIR"
    ok "downloaded $VERSION"
  fi
fi

say "Installing into isolated environment"
if [ "$NO_VENV" -eq 1 ]; then
  TARGET_PY="$PYTHON_BIN"
else
  rm -rf "$VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
  TARGET_PY="$VENV_DIR/bin/python"
  ok "venv created at $VENV_DIR"
fi
if [ -n "$WHEEL" ]; then TARGET="$WHEEL"; else TARGET="$APP_DIR"; fi
PIP_FLAGS="--no-warn-script-location --disable-pip-version-check"
if [ "$WITH_DEPS" -eq 0 ]; then PIP_FLAGS="$PIP_FLAGS --no-deps"; fi
# shellcheck disable=SC2086
"$TARGET_PY" -m pip install $PIP_FLAGS "$TARGET"
ok "AmikaNG package installed"

say "Creating launcher"
mkdir -p "$BIN_DIR"
cat > "$SHIM" <<EOF
#!/usr/bin/env sh
exec "$TARGET_PY" -m amika_ng "\$@"
EOF
chmod +x "$SHIM"
ok "$SHIM"

say "Health check"
if "$SHIM" deploy doctor; then :; else warn "deploy doctor reported issues; run: amika-ng doctor"; fi

echo ""
echo "AmikaNG is installed."
echo "  command : $SHIM"
echo "  hub     : $SHIM run"
echo "  deploy  : $SHIM deploy doctor"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "  note    : add $BIN_DIR to PATH: export PATH=\"$BIN_DIR:\$PATH\"" ;;
esac
echo "  docs    : https://github.com/cxzx/AmikaNG"