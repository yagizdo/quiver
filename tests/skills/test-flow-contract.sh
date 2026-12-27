#!/bin/bash
# test-flow-contract.sh
# Guards the strings /quiver:flow shares with the skills it invokes.
#
#   skills/create-pr/SKILL.md -- Step 5 ends /create-pr with a continuation line.
#   skills/commit/SKILL.md    -- the output, cancelled or not, ends with the same line.
#   skills/work/SKILL.md      -- 4d, 5a, and 5b each say what changes when flow started
#                                the run, and the argument hint names --no-commit.
#
# The Skill tool does not return, so the continuation line is the only thing that carries
# the turn back into flow. When one of these is lost nothing raises an error: the turn ends
# inside the called skill, /work runs its own review before flow's or asks its closing
# question, or flow passes a flag /work reads as part of the plan path. Every assertion
# reads the live skill files. No fixture is written.
#
# Run directly: bash tests/skills/test-flow-contract.sh

set -u

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
EXIT=0

WORK="$REPO_ROOT/skills/work/SKILL.md"
COMMIT="$REPO_ROOT/skills/commit/SKILL.md"
CREATE_PR="$REPO_ROOT/skills/create-pr/SKILL.md"

pass() { echo "  PASS: $1"; }
fail() { echo "  FAIL: $1"; EXIT=1; }

# assert_in <file> <pattern> <label>
assert_in() {
  if grep -qF -- "$2" "$1"; then
    pass "$3"
  else
    fail "$3"
  fi
}

# assert_in_range <file> <start prefix> <end prefix> <pattern> <label>
# Reads from the line starting with <start prefix> up to the next line starting with
# <end prefix>. A missing start or end heading fails: a range that ran on to the end of
# the file could be satisfied by a mention in another section.
assert_in_range() {
  local body
  if ! body="$(awk -v s="$2" -v e="$3" '
    !on && index($0, s) == 1 { on = 1; next }
    on && index($0, e) == 1 { closed = 1; exit }
    on { print }
    END { exit !closed }
  ' "$1")"; then
    fail "$5 (no section from '$2' to '$3')"
  elif printf '%s\n' "$body" | grep -qF -- "$4"; then
    pass "$5"
  else
    fail "$5"
  fi
}

echo ""
echo "=== 1. /work, /commit and /create-pr hand back to flow ==="

for f in "$WORK" "$COMMIT" "$CREATE_PR"; do
  [ -f "$f" ] || fail "${f#"$REPO_ROOT"/} not found"
done

assert_in_range "$CREATE_PR" '## Step 5 -- Output' '# ' 'follow its continuation step' "create-pr Step 5 says 'follow its continuation step'"
assert_in "$COMMIT" 'follow its continuation step' "commit says 'follow its continuation step'"
assert_in_range "$WORK" '#### 4d -- ' '#### 4e -- ' '/quiver:flow' "work 4d names /quiver:flow"
assert_in_range "$WORK" '#### 5a -- ' '#### 5b -- ' '/quiver:flow' "work 5a names /quiver:flow"
assert_in_range "$WORK" '#### 5b -- ' '#### 5c -- ' '/quiver:flow' "work 5b names /quiver:flow"
if grep -qE '^argument-hint:.*--no-commit' "$WORK"; then
  pass "work's argument-hint names --no-commit"
else
  fail "work's argument-hint does not name --no-commit"
fi

echo ""
echo "================================"
if [ $EXIT -eq 0 ]; then
  echo "All tests passed."
else
  echo "Some tests FAILED."
fi
exit $EXIT
