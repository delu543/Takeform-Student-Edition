#!/bin/sh
set -eu
umask 077
ROOT=$(CDPATH='' cd -P -- "$(dirname -- "$0")" && pwd)
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)
    target=aarch64-apple-darwin
    sha=3bd0bed8be496ce15ab7cd4e6d0426a43d72c238c3e101a618f078b8204ce937 ;;
  Darwin-x86_64)
    target=x86_64-apple-darwin
    sha=d09ad35535460dab4e0138ff7773c6d28694efa012898b5ae82d278e9d6f157d ;;
  *) echo "Use portable.ps1 on Windows x64. This script requires macOS." >&2; exit 1 ;;
esac
dir="$(dirname "$ROOT")/.tf-portable/$target"
py="$dir/python/bin/python3.12"
if [ -L "$(dirname "$dir")" ] || [ -L "$dir" ] || [ -L "$dir/python" ]; then
  echo "Unexpected runtime link. Use a fresh workspace." >&2; exit 1
fi
if [ ! -x "$py" ]; then
  if [ "${1:-}" != install ] || [ -e "$dir/python" ]; then
    echo "Run portable.sh install in a clean workspace first." >&2; exit 1
  fi
  mkdir -p "$dir"
  temp=$(mktemp -d "$dir/setup.XXXXXXXX")
  url="https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.12.16%2B20261211-$target-install_only_stripped.tar.gz"
  /usr/bin/curl -qfsSL --proto '=https' --proto-redir '=https' --connect-timeout 20 --retry 3 "$url" -o "$temp/python.tgz"
  [ "$(/usr/bin/shasum -a 256 "$temp/python.tgz" | cut -d' ' -f1)" = "$sha" ] || { echo "Python SHA-256 mismatch" >&2; exit 1; }
  /usr/bin/tar -xzf "$temp/python.tgz" -C "$temp"
  [ ! -e "$dir/python" ] && mv "$temp/python" "$dir/python"
  rm "$temp/python.tgz"
  rmdir "$temp"
fi
exec "$py" -I -B -X utf8 "$ROOT/tools/portable.py" "$@"
