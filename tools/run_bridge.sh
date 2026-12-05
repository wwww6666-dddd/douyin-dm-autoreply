#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/tools"
mkdir -p "$ROOT/state" "$ROOT/cache/playwright"
export PLAYWRIGHT_BROWSERS_PATH="$ROOT/cache/playwright"
export PYTHONUNBUFFERED=1
exec "$ROOT/.venv/bin/python" dm_bridge.py run >> "$ROOT/state/bridge.out.log" 2>&1
