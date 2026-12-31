#!/bin/zsh -f
set -eu
umask 077
ROOT=${0:A:h:h}
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "需要原生 Apple Silicon Mac 和 macOS 15.4 以上。" >&2
  exit 1
fi
if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find clang++ >/dev/null 2>&1; then
  echo "请先运行 xcode-select --install 安装 Apple 命令行工具，完成后重试。" >&2
  exit 1
fi
unset TAKEFORM_PYTHON TAKEFORM_MODEL
source "$ROOT/tools/runtime.zsh"
exec /usr/bin/python3 -I -B "$ROOT/tools/bootstrap.py" "$@"
