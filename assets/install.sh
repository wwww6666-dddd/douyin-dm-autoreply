#!/usr/bin/env bash
# 用法：bash assets/install.sh [安装目录]   默认 ~/douyin-dm
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/douyin-dm}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ -f "$HERE/douyin-dm-tools.zip" ]; then
  unzip -q "$HERE/douyin-dm-tools.zip" -d "$TMP"
  SRC="$TMP"
else
  SRC="$(cd "$HERE/.." && pwd)"
fi

mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  cp -r "$SRC/tools" "$DEST/"
  [ -f "$SRC/requirements.txt" ] && cp "$SRC/requirements.txt" "$DEST/"
fi

if [ ! -x "$DEST/.venv/bin/python" ]; then
  python3 -m venv "$DEST/.venv"
fi
"$DEST/.venv/bin/pip" install -q -r "$DEST/requirements.txt"
mkdir -p "$DEST/cache/playwright"
PLAYWRIGHT_BROWSERS_PATH="$DEST/cache/playwright" "$DEST/.venv/bin/playwright" install chromium

echo "装好了：$DEST"
echo "下一步：cd $DEST/tools && ../.venv/bin/python dm_setup.py --interactive"
