#!/bin/bash
# test-flow-contract.sh
# Guards the strings /quiver:flow shares with the skills it invokes.
#
#   skills/create-pr/SKILL.md -- Step 4 takes flow's options into its question, and Step 5
#                                ends /create-pr with a continuation line.
#   skills/commit/SKILL.md    -- the output, cancelled or not, ends with the same line.
#   skills/work/SKILL.md      -- 5b says what changes when flow started the
#                                run, and the argument hint names --no-commit.
#   skills/flow/SKILL.md      -- the handoff fields, the flags it passes, and the steps
#                                it reads by name.
#   skills/shared-steps/SKILL.md -- the steps flow and /quiver:ship both read.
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
FLOW="$REPO_ROOT/skills/flow/SKILL.md"
SHIP="$REPO_ROOT/skills/ship/SKILL.md"
SHARED="$REPO_ROOT/skills/shared-steps/SKILL.md"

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
assert_in_range "$CREATE_PR" '## Step 4 -- Present' '## Step 5 -- Output' '/quiver:flow' "create-pr Step 4 names /quiver:flow"
assert_in_range "$WORK" '#### 5b -- ' '#### 5c -- ' '/quiver:flow' "work 5b names /quiver:flow"
if grep -qE '^argument-hint:.*--no-commit' "$WORK"; then
  pass "work's argument-hint names --no-commit"
else
  fail "work's argument-hint does not name --no-commit"
fi

# The handoff file is the only thing one session leaves for the next. A field written under
# one name and read under another sends a review-stage handoff back to the build, so the
# template and the routing text are checked apart. Fenced lines are skipped when looking for
# the section's end, as in test-ship-contract.sh.
echo ""
echo "=== 2. flow's handoff fields, flags, and pointers ==="

if [ ! -f "$FLOW" ]; then
  fail "skills/flow/SKILL.md not found"
else
  # split_state <1 = the State Files section, 0 = everything else>
  split_state() {
    awk -v want="$1" '
      /^```/ { fence = !fence }
      !fence && /^# / { on = /^# State Files[[:space:]]*$/ }
      (on ? 1 : 0) == want { print }
    ' "$FLOW"
  }
  STATE="$(split_state 1)"
  REST="$(split_state 0)"
  for f in phase stage plan branch review_report model; do
    if printf '%s\n' "$STATE" | grep -qE "^$f:"; then
      pass "the handoff template carries '$f:'"
    else
      fail "the handoff template has no line starting '$f:'"
    fi
  done
  for f in stage plan branch review_report; do
    if printf '%s\n' "$REST" | grep -qF -- "\`$f:\`"; then
      pass "flow reads '$f:' outside the template"
    else
      fail "flow never names \`$f:\` outside the template"
    fi
  done
  for s in '${CLAUDE_SESSION_ID}' '--no-commit' 'quiver:review' '--run-checks' '--output .claude/reports'; do
    assert_in "$FLOW" "$s" "flow names $s"
  done
  if OUT="$(SHIP_FILE=skills/flow/SKILL.md bash "$REPO_ROOT/tests/skills/test-ship-plan-pointers.sh" 2>&1)"; then
    pass "every skill step flow names exists"
  else
    fail "flow names a skill step that does not exist:"
    printf '%s\n' "$OUT" | grep 'FAIL:'
  fi
fi

# A caller that stops naming a shared step grows its own copy of it, and the two then drift
# with no error. The pointer test above and its run for ship check that each named step exists.
echo ""
echo "=== 3. ship and flow both read the shared steps ==="

for n in 1 2 3 4; do
  assert_in "$SHIP" "\`skills/shared-steps/SKILL.md\` Step $n" "ship names shared step $n"
  assert_in "$FLOW" "\`skills/shared-steps/SKILL.md\` Step $n" "flow names shared step $n"
done
# Claude Code fills these in only when it loads a skill body. The callers open this file with
# Read, so a variable here would reach the model as literal text.
if [ ! -f "$SHARED" ]; then
  fail "skills/shared-steps/SKILL.md not found"
elif grep -qF -- '${CLAUDE_' "$SHARED"; then
  fail "skills/shared-steps/SKILL.md holds a \${CLAUDE_...} variable, which nothing fills in there"
else
  pass "skills/shared-steps/SKILL.md holds no \${CLAUDE_...} variable"
fi

echo ""
echo "================================"
if [ $EXIT -eq 0 ]; then
  echo "All tests passed."
else
  echo "Some tests FAILED."
fi
exit $EXIT
