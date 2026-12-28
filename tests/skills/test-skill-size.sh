#!/bin/bash
# test-skill-size.sh
# Keeps every SKILL.md under 60,000 bytes.
#
# After a compaction Claude Code puts a loaded skill back cut at 60,000 characters
# (measured on 2.1.348 and 2.1.355). Everything past the cut is gone and nothing
# reports it: /quiver:review lost the steps that save its report, hand back to the
# caller, and ask before a pull request comment. Bytes are never fewer than
# characters, so the byte count is the safe side.
#
# Finding no SKILL.md is a failure, not a pass.
#
# Run directly: bash tests/skills/test-skill-size.sh

set -u

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LIMIT=60000

EXIT=0
pass() { echo "  PASS: $1"; }
fail() { echo "  FAIL: $1"; EXIT=1; }

echo ""
echo "=== Every SKILL.md is at most $LIMIT bytes ==="
found=0
for file in "$REPO_ROOT"/skills/*/SKILL.md; do
  [ -f "$file" ] || continue
  found=1
  name="${file#"$REPO_ROOT"/}"
  size=$(($(wc -c < "$file")))
  if [ "$size" -le "$LIMIT" ]; then
    pass "$name ($size bytes)"
  else
    fail "$name is $size bytes -- move a part that only one step needs into a file beside it, and read that file at the step"
  fi
done
[ "$found" -eq 1 ] || fail "no skills/*/SKILL.md found"

echo ""
echo "================================"
if [ $EXIT -eq 0 ]; then
  echo "All tests passed."
else
  echo "Some tests FAILED."
fi
exit $EXIT
