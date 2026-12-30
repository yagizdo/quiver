#!/bin/bash
# run-asset-check.sh
# Runs the cases in asset_cases.py against skills/3d-asset/check_asset.py inside
# background Blender.
#
# Not named test-*.sh on purpose: tests/run-all.sh would pick it up, CI has no Blender,
# and a skipped test must not count as passed.
#
# Run by hand before a merge that touches check_asset.py:
#   bash tests/blender/run-asset-check.sh [--only <case name>]
#
# Blender is found through BLENDER_PATH, then PATH, then the macOS application folder.

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
BLENDER="${BLENDER_PATH:-}"
[ -x "$BLENDER" ] || BLENDER="$(command -v blender || command -v Blender)"
[ -x "$BLENDER" ] || BLENDER="/Applications/Blender.app/Contents/MacOS/Blender"
if [ ! -x "$BLENDER" ]; then
  echo "Blender not found: set BLENDER_PATH to the Blender program." >&2
  exit 1
fi

"$BLENDER" --version 2>/dev/null | head -n 1
exec "$BLENDER" --background --factory-startup --python-exit-code 1 \
  --python "$HERE/asset_cases.py" -- "$@"
