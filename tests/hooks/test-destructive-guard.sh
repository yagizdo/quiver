#!/bin/bash
# test-destructive-guard.sh
# Guards the destructive-command classifier:
#   producer  hooks/scripts/pre-tool-use-guard.sh -- classifies a Bash command into deny / ask / silence
#   consumer  Claude Code's PreToolUse hook contract -- reads permissionDecision off stdout
#
# Each case builds a real PreToolUse payload, JSON-escaping the command exactly the way the CLI
# does, and pipes it to the script. Feeding an unescaped command would test a payload Claude Code
# never sends: the spike in .claude/plans/2026-08-20-destructive-command-guard-plan.md recorded
# that `echo "rm -rf /"` arrives as "echo \"rm -rf /\"", and that escaping is load-bearing for
# the quoted false-positive cases. json_escape below encodes newlines as \n for the same reason --
# a raw newline in a JSON string literal is invalid JSON, so a harness that left them raw could
# not express a multi-line command at all.
#
# A silent case asserts zero bytes of stdout AND exit 0. Both halves are measured, not assumed:
# stdout is captured through a file rather than a command substitution, because $( ) strips
# trailing newlines and would let a script that prints a blank line pass as silent. A hook that
# exits nonzero on an ordinary command breaks every Bash call in the session.
#
# Run directly: bash tests/hooks/test-destructive-guard.sh

set -u

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO_ROOT/hooks/scripts/pre-tool-use-guard.sh"

# A maintainer who turned the prompts off in their own settings would fail every ask case below.
unset QUIVER_GUARD_PROMPTS

TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_TEST"' EXIT
OUTFILE="$TMPDIR_TEST/out"

EXIT=0
pass() { echo "  PASS: $1"; }
fail() { echo "  FAIL: $1"; EXIT=1; }

# Escape a command string for embedding in a JSON string literal: backslash first, then quote,
# then fold the line breaks into \n so a multi-line command stays valid JSON.
json_escape() {
  printf '%s' "$1" \
    | sed 's/\\/\\\\/g; s/"/\\"/g' \
    | awk '{printf "%s%s", sep, $0; sep="\\n"}'
}

# Render a command as a single-line test label. A multi-line command would otherwise break the
# PASS/FAIL column alignment and make a failure hard to read.
label_of() {
  printf '%s' "$1" | tr '\n' '~'
}

# Feed a raw payload to the script. Sets OUT, OUT_BYTES and CODE.
feed() {
  printf '%s' "$1" | bash "$SCRIPT" > "$OUTFILE" 2>/dev/null
  CODE=$?
  OUT="$(cat "$OUTFILE")"
  OUT_BYTES="$(wc -c < "$OUTFILE" | tr -d ' ')"
}

# payload_for <command> -- the exact JSON the CLI sends for a Bash tool call.
payload_for() {
  esc="$(json_escape "$1")"
  printf '{"hook_event_name":"PreToolUse","tool_name":"Bash","tool_input":{"command":"%s","description":"test case"},"tool_use_id":"toolu_test"}' "$esc"
}

# run_case <command> <deny|ask|silent>
run_case() {
  feed "$(payload_for "$1")"
  assert_decision "$(label_of "$1")" "$2"
}

# run_reason <command> <deny|ask> <substring the reason must contain>
# The reason string is the guard's entire marginal value over the prompt the CLI already shows,
# and it interpolates a target lifted out of the command, so it is asserted rather than trusted.
run_reason() {
  feed "$(payload_for "$1")"
  lbl="$(label_of "$1")"
  assert_decision "$lbl" "$2"
  reason="$(printf '%s' "$OUT" | sed -n 's/.*"permissionDecisionReason":"\([^"]*\)".*/\1/p')"
  case "$reason" in
    *"$3"*) pass "[$lbl] reason names '$3'" ;;
    "")     fail "[$lbl] reason is empty -- expected it to name '$3'" ;;
    *)      fail "[$lbl] reason does not name '$3', got: $reason" ;;
  esac
}

# run_reason_excludes <command> <deny|ask> <substring the reason must NOT contain>
run_reason_excludes() {
  feed "$(payload_for "$1")"
  lbl="$(label_of "$1")"
  assert_decision "$lbl" "$2"
  reason="$(printf '%s' "$OUT" | sed -n 's/.*"permissionDecisionReason":"\([^"]*\)".*/\1/p')"
  case "$reason" in
    *"$3"*) fail "[$lbl] reason should not name '$3', got: $reason" ;;
    *)      pass "[$lbl] reason omits '$3'" ;;
  esac
}

# assert_decision <label> <deny|ask|silent> -- reads OUT, OUT_BYTES and CODE.
assert_decision() {
  label="$1"
  expect="$2"
  if [ "$CODE" -ne 0 ]; then
    fail "[$label] expected $expect, but the script exited $CODE (a hook must always exit 0)"
    return
  fi
  case "$expect" in
    silent)
      if [ "$OUT_BYTES" -eq 0 ]; then
        pass "[$label] silent"
      else
        fail "[$label] expected silence, got $OUT_BYTES bytes: $OUT"
      fi
      ;;
    deny|ask)
      case "$OUT" in
        *"\"permissionDecision\":\"$expect\""*)
          pass "[$label] $expect"
          ;;
        "")
          fail "[$label] expected $expect, got no output"
          ;;
        *)
          fail "[$label] expected $expect, got: $OUT"
          ;;
      esac
      ;;
  esac
}

echo ""
echo "=== 1. Preflight ==="
if [ ! -f "$SCRIPT" ]; then
  fail "missing $SCRIPT -- every classification case below will fail."
else
  pass "classifier present at hooks/scripts/pre-tool-use-guard.sh"
  if bash -n "$SCRIPT" 2>/dev/null; then
    pass "classifier parses (bash -n)"
  else
    fail "classifier has a syntax error (bash -n) -- fix before reading the cases below."
  fi
fi

echo ""
echo "=== 2. Deny tier: irreversible, never legitimate ==="
run_case 'rm -rf /'          deny
run_case 'rm -fr /'          deny
run_case 'sudo rm -rf /'     deny
run_case 'rm -rf ~'          deny
run_case 'rm -rf ~/'         deny
run_case 'rm -rf $HOME'      deny
run_case 'rm -rf $HOME/'     deny
run_case 'rm -rf ${HOME}'    deny
run_case 'rm -rf ${HOME}/'   deny
run_case 'foo $(rm -rf /)'   deny

echo ""
echo "=== 2b. Deny tier: the glob spellings erase exactly the same thing ==="
run_case 'rm -rf /*'         deny
run_case 'rm -rf ~/*'        deny
run_case 'rm -rf $HOME/*'    deny
run_case 'rm -rf ${HOME}/*'  deny

echo ""
echo "=== 2c. Deny tier: quoting the target does not downgrade it ==="
# Quoting "$HOME" is the spelling shellcheck asks for, so the guard must see through it.
run_case 'rm -rf "/"'        deny
run_case 'rm -rf "$HOME"'    deny
run_case "rm -rf '/'"        deny
run_case "rm -rf '\$HOME'"   deny

echo ""
echo "=== 2d. Deny tier: sudo options sit between sudo and the command ==="
run_case 'sudo -E rm -rf /'            deny
run_case 'sudo -u root rm -rf /'       deny
run_case 'sudo --preserve-env rm -rf /' deny

echo ""
echo "=== 3. Safe-target allowlist: regenerable directories stay silent ==="
run_case 'rm -rf node_modules'   silent
run_case 'rm -rf ./dist'         silent
run_case 'rm -rf build/'         silent
run_case 'rm -rf "node_modules"' silent
# The two Python caches are caches at any depth. src/build can be source, so it keeps the prompt.
run_case 'rm -rf src/__pycache__ "tests/.pytest_cache/"' silent
run_case 'rm -rf src/build'      ask

echo ""
echo "=== 3b. Temp roots: scratch output below one stays silent ==="
# AI tools write and delete scratch output under a temp root on most long tasks. A prompt on every
# one of them was approved unread, which spent the prompt a project delete depends on. 9 of the 10
# rm asks replayed from real transcripts were this shape, 7 of them through a variable.
run_case 'rm -rf /private/tmp/claude-501/s/after.app'  silent
run_case 'rm -rf /tmp/build-out'                       silent
run_case 'rm -rf "/var/folders/xy/T/run"'              silent
run_case 'SP=/private/tmp/s && rm -rf $SP/after.app'   silent
run_case 'SP=/tmp/s; rm -rf "$SP"'                     silent
run_case 'SP=/tmp/s && rm -rf "${SP}/x"'               silent
run_case 'SP="/tmp/s" && rm -rf "$SP/x"'               silent
run_case 'SP=/tmp/s
rm -rf $SP/x'                                          silent
run_case 'cd ex && SP=/private/tmp/c/scratchpad && flutter build ios 2>&1 | tail -1 && rm -rf $SP/after.app && cp -R b/Runner.app $SP/after.app && echo saved' silent
# A value that extends a temp variable is still below the temp root.
run_case 'SP=/tmp/a && SP=$SP/b && rm -rf $SP'         silent
run_case 'OUT=/tmp/x; OUT=${OUT}/build; rm -rf "$OUT"' silent

echo ""
echo "=== 4. rm ask tier: recoverable but destructive ==="
run_case 'rm -rf src'    ask
run_case 'rm -rf .'      ask
run_case 'rm -r -f data' ask

# mktemp prints the path of something it has just created, so the variable holding it is disposable.
run_case 'd=$(mktemp -d); echo x > "$d/f"; rm -rf "$d"'                 silent
run_case 'd="$(mktemp -d /tmp/x.XXXX)" && cd "$d" && rm -rf $d'         silent
run_case 'a=$(mktemp -d); b=$(mktemp); rm -rf "$a" "${b}"'               silent
run_case 'd=$(mktemp -d); t=$d; rm -rf $t'                              silent
run_case 'd=$(mktemp -d); for x in "$d" dist; do rm -rf "$x"; done'     silent

echo ""
echo "=== 4b. Temp roots: only below one, and only through a variable proven to hold one ==="
run_case 'rm -rf /tmp'                                ask
run_case 'rm -rf /tmp/*'                              ask
run_case 'rm -rf /tmp/?'                              ask
run_case 'rm -rf /tmp/[a-z]'                          ask
run_case 'rm -rf /tmp//'                              ask
run_case 'rm -rf /tmp/../Users/me/proj'               ask
run_case 'rm -rf $SP/x'                               ask
run_case 'SP=/Users/me/proj && rm -rf $SP'            ask
run_case 'SP=/tmp/a && SP=/Users/me/p && rm -rf $SP'  ask
run_case 'SP=/tmp/a && rm -rf $SPX'                   ask
# When mktemp fails it prints nothing and $d is empty: "$d"/* is then /*, and find $d searches the
# current directory. Only the variable on its own is harmless empty.
run_case 'd=$(mktemp -d); rm -rf "$d"/*'                                ask
run_case 'd=$(mktemp -d); rm -rf $d/'                                   ask
run_case 'd=$(mktemp -d); rm -rf "$d/out"'                              ask
run_case 'd=/tmp/a; d=$(mktemp -d); rm -rf "$d/out"'                    ask
run_case 'd=$(mktemp -d); t=$d; rm -rf "$t/out"'                        ask
run_case 'd=$(mktemp -d); for x in "$d"; do rm -rf "$x/out"; done'      ask
run_case 'd=$(mktemp -d); find $d -delete'                              ask
# Only the output of mktemp itself counts, and only while nothing else wrote the name.
run_case 'd=$(mktemp -d); d=$PWD; rm -rf "$d"'                          ask
run_case 'd=$(dirname $(mktemp -d)); rm -rf "$d"'                       ask
run_case 'd=$(mktemp -d || pwd); rm -rf "$d"'                           ask
run_case 'd=$(mktemp -d)/../..; rm -rf "$d"'                            ask
run_case 'd=$(mktemp -d); d+=/../..; rm -rf "$d"'                         ask
run_case 'd=$(mktemp -d); rm -rf "$d" src'                              ask
run_case 'd=$(mktemp -d); rm -rf "$d" ~'                                deny
# TMPDIR holds the whole temp root when the assignment did not run.
run_case 'test -n "$X" && TMPDIR=$(mktemp -d); rm -rf "$TMPDIR"'        ask
# Segmentation drops && and ||, so the write that ran is unknown; any non-temp write keeps the ask.
run_case '[ -d "$OUT" ] && SP=$PWD || SP=/tmp/s; rm -rf $SP' ask
# export and read write the variable in a form the assignment recorder does not see.
run_case 'SP=/tmp/a && export SP=/Users/me && rm -rf $SP'   ask
run_case 'SP=/tmp/a && read SP && rm -rf $SP'               ask
# The prefix form sets SP for rm's environment only; the shell expands $SP before that.
run_case 'SP=/tmp/a rm -rf $SP/b'                     ask
# Single quotes name a file literally called $SP, not the variable.
run_case "SP=/tmp/a && rm -rf '\$SP'"                 ask
# TMPDIR is unset on many Linux hosts, and $TMPDIR/x then expands to /x.
run_case 'rm -rf $TMPDIR/x'                           ask

echo ""
echo "=== 4c. A subagent's own worktree and scratchpad globs stay silent ==="
# run_agent <command> <agent_id or empty> <cwd> <deny|ask|silent>
run_agent() {
  extra="\"cwd\":\"$3\""
  if [ -n "$2" ]; then
    extra="$extra,\"agent_id\":\"$2\""
  fi
  base="$(payload_for "$1")"
  feed "{$extra,${base#?}"
  assert_decision "$(label_of "$1") [agent=${2:-none} cwd=$3]" "$4"
}
A=a01c8db411b5868fa
P=/Users/me/proj
W="$P/.claude/worktrees/agent-$A"
S=/private/tmp/claude-501/s/1/scratchpad

run_agent 'rm -rf .verify-scratch /tmp/a/f1.sh' "$A" "$W" silent
run_agent "rm -rf '$W'/zz"                      "$A" "$W" silent
run_agent "rm -rf $W/Kit/.build"                "$A" "$W" silent
run_agent 'rm -rf ./out/'                       "$A" "$W" silent
run_agent 'rm -rf x'                            "$A" "$W/sub" silent

for c in 'rm -rf .' 'rm -rf ./' 'rm -rf ././' "rm -rf $W" "rm -rf $W/" 'rm -rf ../x' \
  "rm -rf $W/../agent-b/x" 'rm -rf *' 'rm -rf $X/y' "rm -rf {a,$P/p}" "rm -rf \\$P/p" \
  "rm -rf $P/src" "cd $P; rm -rf src" 'builtin cd /x && rm -rf src' \
  "rm -rf .verify-scratch $P/src" 'git checkout -- .' 'git reset --hard'; do
  run_agent "$c" "$A" "$W" ask
done
run_agent 'rm -rf ~/'   "$A" "$W" deny
run_agent 'rm -rf .x /' "$A" "$W" deny

# The folder alone proves nothing: the payload has to name the agent that owns it.
run_agent 'rm -rf .verify-scratch' ""          "$W" ask
run_agent 'rm -rf .verify-scratch' a99999999   "$W" ask
run_agent 'rm -rf .verify-scratch' "$A"        "$P" ask

run_case "rm -rf '$S'/*.png $S/t"        silent
run_case "rm -rf $S/dnd/*.log"           silent
run_case "rm -rf $S/.cache/*.log"        silent
run_case "rm -rf $S/*"                   silent
run_case 'rm -rf /private/tmp/claude-501/s/*/scratchpad/x' ask
run_case "rm -rf $S/../*"                ask
run_case "rm -rf $S/.*/x"                ask
run_case 'rm -rf /private/tmp/other/*'   ask
run_case "rm -rf $S/*.png src"           ask

# /work and flow ask before they delete one run's notes. The folder of all runs still asks.
run_case 'rm -rf .claude/work/2026-01-01-x-plan'      silent
run_case "rm -rf '.claude/work/x-plan/'"              silent
run_case "rm -rf $P/.claude/work/x-plan"              silent
for c in '.claude/work' '.claude/work/' '.claude/work/.' '.claude/work/*' '.claude/work/../plans' \
  '.claude/work/$X' '.claude/work/x src' 'my.claude/work/x' '.claude/plans/x'; do
  run_case "rm -rf $c" ask
done

echo ""
echo "=== 5. git ask tier: history and working-tree loss ==="
run_case 'git push --force origin main'   ask
run_case 'git push -f'                    ask
run_case 'git push --force-with-lease'    ask
run_case 'git push --force-with-lease=main:abc123' ask
run_case 'git push --force-if-includes'   ask
# A leading + forces one ref, with no flag to see.
run_case 'git push origin +main'          ask
run_case 'git push origin "+main:main"'   ask
run_reason 'git push --mirror backup'     ask 'OVERWRITES THE WHOLE REMOTE --'
# The first ask wins, so --force in front must not turn this into the one-branch warning.
run_reason 'git push --force --mirror backup' ask 'OVERWRITES THE WHOLE REMOTE --'
run_reason 'git stash clear'              ask 'DELETES EVERY STASH --'
run_case 'git stash drop'                 silent
run_case 'git reset --hard HEAD~1'        ask
run_case 'git checkout .'                 ask
run_case 'git restore .'                  ask

echo ""
echo "=== 5b. git clean: the f and d bits accumulate across arguments ==="
# `git clean -f -d` is the spelling git's own hint text prints, so the split form must reach the
# same prompt as the cluster form. --dry-run deletes nothing and must not.
run_case 'git clean -fdx'        ask
run_case 'git clean -f -d'       ask
run_case 'git clean -d -f'       ask
run_case 'git clean --force -d'  ask
run_case 'git clean -f'          silent
run_case 'git clean --dry-run -f' silent

echo ""
echo "=== 5c. git branch: -D is shorthand for --delete --force ==="
run_case 'git branch -D feature'               ask
run_case 'git branch -d -f feature'            ask
run_case 'git branch --delete --force feature' ask
run_case 'git branch -d feature'               silent
run_case 'git branch --delete feature'         silent

# A branch whose commits are all on the remote loses nothing, so its cleanup after a squash merge is
# not asked about. An unpushed commit is the only copy and must keep the question.
REPO="$TMPDIR_TEST/repo"
(
  export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
  export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
  git init -q "$REPO" && cd "$REPO" || exit 1
  git symbolic-ref HEAD refs/heads/main
  git commit -q --allow-empty -m base
  git branch feat/merged
  git update-ref refs/remotes/origin/main HEAD
  git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
  git checkout -q -b feat/pushed
  git commit -q --allow-empty -m pushed
  git update-ref refs/remotes/origin/feat/pushed HEAD
  git checkout -q -b feat/ahead
  git update-ref refs/remotes/origin/feat/ahead HEAD
  git commit -q --allow-empty -m local
  git checkout -q main
) || fail "could not build the trial repository"
for c in 'git branch -D feat/pushed' "git branch -D 'feat/pushed' feat/merged" \
  'git switch main && git pull --ff-only; git branch -D feat/pushed 2>&1; git push origin --delete feat/pushed' \
  'git branch -D feat/pushed 2>/dev/null'; do
  run_agent "$c" "" "$REPO" silent
done
for c in 'git branch -D feat/ahead' 'git branch -D feat/pushed feat/ahead' 'git branch -D none' \
  'git branch -D $B' 'git branch -D' 'git branch -D -r origin/feat/pushed' \
  'cd /x; git branch -D feat/pushed' 'git -C /x branch -D feat/pushed' \
  'GIT_DIR=/x git branch -D feat/pushed' \
  'git commit -am x && git switch main && git branch -D feat/pushed' \
  'git -c user.name="A B" commit -am x && git switch main && git branch -D feat/pushed' \
  'git ci -am x && git switch main && git branch -D feat/pushed' \
  'git branch -D feat/pushed 2>&1 feat/ahead' 'git branch -D feat/pushed &>/dev/null feat/ahead' \
  'git branch -D feat/pushed `git branch | grep ahead`' \
  'git branch -D feat/pushed feat/merged feat/pushed feat/merged'; do
  run_agent "$c" "" "$REPO" ask
done
run_agent 'git branch -D feat/pushed' "" "$TMPDIR_TEST" ask

echo ""
echo "=== 5d. git switch: the /work worktree sync must stay silent ==="
# skills/work/orchestrator.md instruction 1 syncs every worktree subagent with these two
# commands. An ask here stops each subagent on a prompt in an interactive run and is denied
# outright under claude -p, which is why the sync stopped using reset --hard.
run_case 'git branch --show-current'                                   silent
run_case 'git switch -C worktree-agent-abb2c1541f3ac171a feat/x'       silent
run_case 'git switch --force-create worktree-agent-abb2c1541f3ac171a feat/x' silent

echo ""
echo "=== 6. Chained commands: classify every segment, not just the first ==="
run_case 'npm test && rm -rf tmp' ask

echo ""
echo "=== 6b. A quoted argument must not blank the classifier for what follows ==="
# The command arrives JSON-escaped, so a double quote anywhere earlier once truncated extraction
# and silenced everything after it. `git commit -m "msg" && git push --force` is the shape
# skills/commit/SKILL.md emits, so this is an everyday command, not an evasion.
run_case 'echo "done" && rm -rf /'                deny
run_case 'cd "my dir" && rm -rf /'                deny
run_case 'echo "start"; rm -rf /'                 deny
run_case 'git commit -m "msg" && git push --force' ask
run_case 'echo "done" && git reset --hard'        ask
run_case 'echo "done" && git clean -fdx'          ask
run_case 'echo "done" && git branch -D main'      ask
run_case 'echo "done" && git checkout .'          ask

echo ""
echo "=== 6c. Multi-line commands: a newline is a separator too ==="
# Two quoted lines with a command between them: the text between two strings is not a string.
run_case 'echo "a"
rm -rf src
echo "b"'                                 ask
# A newline arrives as the two characters \ n. Until the classifier decoded them, a multi-line
# script collapsed into one segment and only its first line was ever classified.
run_case 'npm test
rm -rf /' deny
run_case 'cd /tmp
sudo rm -rf /' deny
run_case 'cd /tmp
rm -rf ~' deny
run_case 'git add -A
git commit -m x
git push --force' ask
run_case 'rm -rf /
echo done' deny
run_case 'npm run build
npm test' silent

echo ""
echo "=== 6d. An environment prefix does not hide the command behind it ==="
# `NAME=value cmd` puts the assignment in the first-word slot, so every command behind an env
# prefix once classified silent, rm -rf ~ included.
run_case 'X=1 rm -rf ~'           deny
run_case 'A=1 B=2 rm -rf /'       deny
run_case 'X=1 sudo rm -rf /'      deny
run_case 'CI=1 git reset --hard'  ask
run_case 'CI=1 npm test'          silent
# env and sudo take the same NAME=value words before the command they run.
run_case 'env X=1 rm -rf ~'          deny
run_case 'env rm -rf /'              deny
run_case 'env -i rm -rf /'           deny
run_case 'env -u PATH rm -rf /'      deny
run_case 'sudo X=1 rm -rf /'         deny
run_case 'sudo env X=1 rm -rf /'     deny
run_case 'env X=1 git push --force'  ask
run_case 'env X=1 npm test'          silent
run_case 'env'                       silent

echo ""
echo "=== 6e. A wrapper word does not hide the command behind it ==="
# Each wrapper gets the bare command's tier. A temp or regenerable target stays silent behind one,
# because a prompt on scratch output gets approved unread whatever is written in front of it.
run_case 'command rm -rf /'             deny
run_case 'nohup rm -rf /'               deny
run_case 'timeout 5 rm -rf /'           deny
run_case 'timeout -k 3 5 rm -rf /'      deny
run_case 'nice -n 10 rm -rf /'          deny
run_case 'time rm -rf /'                deny
run_case 'exec rm -rf /'                deny
run_case 'sudo timeout 5 rm -rf /'      deny
run_case 'timeout 5 git reset --hard'   ask
run_case 'timeout 5 rm -rf /tmp/x'      silent
run_case 'timeout 120 npm test'         silent
run_case 'command -v git'               silent
# A redirection is not a target, wherever it sits.
run_case '/bin/rm -rf /tmp/x >/dev/null 2>&1'                  silent
run_case 'if [ -d dist ]; then rm -rf dist 2>/dev/null; fi'    silent
run_case 'rm -rf 2> /dev/null dist'                            silent
run_case 'rm -rf / 2>/dev/null'                                deny
run_reason_excludes 'rm -rf src 2>/dev/null' ask               '/dev/null'
run_case '/bin/rm -rf /'                deny
run_case '/usr/bin/git reset --hard'    ask
run_case '/bin/rm -rf node_modules'     silent
run_case '\rm -rf /'                    deny
run_case '\rm -rf src'                  ask
run_case '\rm -rf /tmp/x'               silent
run_case '\rm -rf dist'                 silent

echo ""
echo "=== 6f. Shell keywords: the command after one still runs ==="
run_case 'if true; then rm -rf /; fi'            deny
run_case 'for i in 1 2; do rm -rf /; done'       deny
run_case '{ rm -rf /; }'                         deny
run_case '! rm -rf /'                            deny
run_case 'if git diff --quiet; then git push; fi' silent
# An assignment behind a keyword is recorded like any other.
run_case 'SP=/tmp/a; if x; then SP=/Users/me; fi; rm -rf $SP' ask
# A loop variable is disposable only when every listed word is.
run_case 'for d in /tmp/a dist; do rm -rf "$d"; done'    silent
run_case 'for d in /tmp/a src; do rm -rf "$d"; done'     ask
run_case 'd=/tmp/a; for d in src; do rm -rf $d; done'    ask

echo ""
echo "=== 6g. sh -c and eval: the string is a command, so its first word classifies ==="
run_case 'sh -c "rm -rf /"'                      deny
run_case "bash -c 'rm -rf /'"                    deny
run_case "/bin/bash -lc 'git reset --hard'"      ask
run_case 'bash -euo pipefail -c "rm -rf src"'    ask
run_case 'bash -c "rm -rf \"$HOME\""'            deny
run_case 'eval "rm -rf /"'                       deny
run_case 'eval "$CMD"'                           silent
run_case 'sh -c "rm -rf /tmp/x"'                 silent
run_case "sh -c 'git commit -m \"rm -rf /\"'"    silent
# The string is classified like a command of its own: keywords, assignments, loops, every segment.
run_case "bash -c '{ rm -rf /; }'"                              deny
run_case "bash -c 'for d in dist build; do rm -rf \$d; done'"   silent
run_case "bash -c 'SP=/tmp/x; rm -rf \$SP; echo ok'"            silent
run_case 'time for d in dist; do rm -rf $d; done'               silent
run_case "bash -c 'cd app && /bin/rm -rf dist'"                 silent
run_case "bash -c 'cd app && git reset --hard'"                 ask
run_case "bash -c 'cd app && rm -rf /'"                         deny
# A quote nested in the string is data again, and its stray quote keeps the refusal away.
run_case "bash -c 'git commit -m \"a; rm -rf /\"'"              ask
# The outer double quotes expand $SP before bash sees the single ones.
run_case "SP=/tmp/a; bash -c \"rm -rf '\$SP'\""                 silent
# Text glued to the closing quote is part of the target: this deletes ~/<name>, not ~.
run_case "bash -c 'rm -rf ~/'\"\$name\""                        ask
# Double quotes on both sides of the closing single quote do not hide it: the string ends where it
# ends, and the next line is classified as its own command.
run_case "bash -c 'echo \"hi\"'
echo \"x\"; rm -rf '/tmp/x' /"                                  deny
run_case "bash -c 'echo \"hi\"; ls'
echo \"x\"; rm -rf 'dist'"                                      silent
# What echo and printf print is text, separators included: a test payload piped into a script once
# asked about the rm inside it. Code between two strings, and a substitution, still runs.
run_case "printf '%s' '{\"command\":\"cd /x; rm -rf src\"}' | bash hook.sh" silent
run_case "printf '%s' '{\"command\":\"bash -c '\\''cd /x; rm -rf src; ls'\\''\"}' | bash hook.sh" silent
run_case 'echo "a; then rm -rf src"'                            silent
run_case "bash -c 'x; echo done' && rm -rf src && echo 'ok'"    ask
run_case "echo it\\'s; rm -rf src; echo 'x'"                    ask
run_case "echo a # it's
rm -rf src
echo 'x'"                                                       ask
run_case 'echo "$(rm -rf src)"'                                 ask
run_case "echo \$'it\\'s'; rm -rf src; echo 'x'"                ask
run_case "echo 'a;b'; rm -rf ~"                                 deny

# \\ is a backslash, so the quote after it closes the string.
run_case 'bash -c "echo \\"; rm -rf "$HOME"'                    deny
# No -c: these words are arguments to a script, and what it does with them is unknown.
run_case 'bash run.sh rm -rf /'                  silent

echo ""
echo "=== 6h. git global options sit between git and the subcommand ==="
run_case 'git -C . reset --hard'         ask
run_case 'git -c a=b reset --hard'       ask
run_case 'git --no-pager reset --hard'   ask
run_case 'git -C . push --force'         ask
run_case 'git -C . status'               silent
run_case 'git -C . push'                 silent

echo ""
echo "=== 6i. find: a delete with no filter in front of it is rm -rf on the path ==="
run_case 'find / -delete'                                    deny
run_case 'find / -exec rm -rf {} +'                          deny
run_case 'find src -type f -delete'                          ask
# find applies its expressions in order, so this deletes everything before -name is read.
run_reason 'find . -delete -name "*.tmp"'                    ask 'PERMANENT DELETE -- .'
run_case "find . -name '*.pyc' -delete"                      silent
run_case 'find . -name __pycache__ -prune -exec rm -rf {} +' silent
run_case 'find ~ -maxdepth 1 -type f -delete'                silent
run_case 'find ~ -type l -delete'                            silent
# -delete fails on a directory that is not empty, so -type d removes no file; -exec rm -rf does.
run_case 'find ~ -type d -delete'                            silent
run_case 'find src -type d -exec rm -rf {} +'                ask
# BSD find reads -depth 1 as a filter and a lone -depth as an order.
run_case 'find ~ -depth 1 -type f -delete'                   silent
run_case 'find ~ -depth -delete'                             deny
run_case 'find ~ -type d -exec rm -f {}/.DS_Store \;'        silent
run_case 'find dist -delete'                                 silent
run_case 'find /tmp/x -delete'                               silent
run_case 'find . -type f'                                    silent
# xargs reads its targets from a pipe, so a prompt could not name what would be lost.
run_case 'ls | xargs rm -rf'                                 silent

echo ""
echo "=== 7. False-positive traps: the pattern appears as data, not as a command ==="
# An escaped quote is text. Removing it would leave rm as the first word of a segment.
run_case 'git commit -m "docs: refuses root deletes (\"rm -rf /\")"'     silent
run_case 'git commit -m "docs: reset; \"git reset --hard\" now asks"'    silent
run_case "echo 'Refused; '\\''rm -rf /'\\'' never runs'"                 silent
# A lone quoted " opens nothing, so the multi-line string after it is still dropped.
run_case "grep '\"' f; echo \"note:
rm -rf / is bad\""                                                       silent
run_case 'grep -rn "rm -rf /" docs/'      silent
run_case 'echo "rm -rf /"'                silent
run_case 'git status'                     silent
run_case 'echo "a;b"'                     silent
run_case 'sed -i "" "s/rm -rf //" f.txt'  silent
# A heredoc body is written, not run. Classification stops at the opener, so a documentation
# edit that quotes a destructive command on its own line is never denied.
run_case 'cat <<EOF > notes.md
rm -rf /
EOF'                                      silent
run_case 'cat <<EOF > notes.md
git push --force
EOF'                                      silent
# ...but anything before the opener still classifies.
run_case 'rm -rf / && cat <<EOF
hello
EOF'                                      deny
# A multi-line double-quoted argument is text being printed, not an argument list, and is dropped
# for the same reason a heredoc body is. Without this the second line of a sentence *about* a
# destructive command is classified as that command -- and the deny tier cannot be overridden.
run_case 'echo "line one
rm -rf src"'                              silent
run_case 'echo "note:
rm -rf / is bad"'                         silent
run_case 'echo "warning:
git push --force loses commits"'          silent
# A single-line quoted span is still an argument list, so its target survives.
run_case 'rm -rf "$HOME"'                 deny
run_case 'echo "done" && rm -rf /'        deny

echo ""
echo "=== 8. Malformed input: never break the session ==="
feed ""
assert_decision "empty stdin" silent

feed '{"tool_name":"Bash","tool_input":{"command":'
assert_decision "malformed JSON" silent

feed '{"hook_event_name":"PreToolUse","tool_name":"Write","tool_input":{"file_path":"/tmp/x","content":"rm -rf /"}}'
assert_decision "tool_name is Write, not Bash" silent

echo ""
echo "=== 8b. Tier precedence: deny wins across segments, first ask wins ==="
# The deferred-ASK_REASON design at the bottom of the classifier exists only so that a deny found
# in a later segment still beats an ask found in an earlier one. Without a case that orders them
# that way, replacing set_ask with an immediate emit would pass every other test in this file.
run_case 'rm -rf src && rm -rf /'  deny
run_case 'git push --force && rm -rf /' deny
run_reason 'rm -rf src && git push --force' ask 'PERMANENT DELETE -- src'

echo ""
echo "=== 8c. Reason text: the prompt must name what is about to be lost ==="
# A tier with an empty or wrong target tells the user nothing the CLI's own prompt does not.
run_reason 'rm -rf /'                deny 'REFUSED, NOT ASKED -- recursive force delete of /.'
run_reason 'rm -rf "$HOME"'          deny 'REFUSED, NOT ASKED -- recursive force delete of $HOME.'
run_reason 'rm -rf /*'               deny 'REFUSED, NOT ASKED -- recursive force delete of /*.'
run_reason 'rm -rf src'              ask  'PERMANENT DELETE -- src and'
run_reason 'rm -rf node_modules src' ask  'PERMANENT DELETE -- src and'
run_reason_excludes 'rm -rf node_modules src' ask 'node_modules'
run_reason 'git push --force'        ask  'REWRITES REMOTE HISTORY --'
run_reason 'git reset --hard'        ask  'DISCARDS UNCOMMITTED WORK --'
run_reason 'git clean -f -d'         ask  'DELETES UNTRACKED FILES --'
run_reason 'git branch -D feature'   ask  'FORCE-DELETES A BRANCH --'

# The all-caps label alone is not the warning. Asserting only the label lets the body be
# replaced with anything -- "totally fine, go ahead." included -- while the suite stays green,
# and the body is the half that says what is lost. Each label above is paired with the
# consequence clause it must carry.
run_reason 'git push --force'        ask  'lost, for everyone using that branch'
run_reason 'git push --mirror'       ask  'exist only on the remote are deleted'
run_reason 'git stash clear'         ask  'It is on no branch'
run_reason 'git reset --hard'        ask  'no git command brings them back'
run_reason 'git clean -f -d'         ask  'in no commit and no stash'
run_reason 'git branch -D feature'   ask  'becomes unreachable'
run_reason 'git checkout .'          ask  'DISCARDS UNCOMMITTED WORK -- every change in the working tree, overwritten'

echo ""
echo "=== 8d. Output is valid JSON the CLI can parse ==="
feed "$(payload_for 'rm -rf "my dir"')"
if printf '%s' "$OUT" | python3 -c 'import json,sys; json.load(sys.stdin)' 2>/dev/null; then
  pass "a target carrying quotes still emits parseable JSON"
else
  fail "a target carrying quotes emitted unparseable JSON: $OUT"
fi

echo ""
echo "=== 8e. QUIVER_GUARD_PROMPTS=off turns the prompts off, never the refusals ==="
# The opt-out a user sets in the env block of settings.json. A refusal costs nobody anything, so it
# stays; any value other than off leaves the prompts on.
export QUIVER_GUARD_PROMPTS=off
run_case 'rm -rf src'          silent
run_case 'git push --force'    silent
run_case 'git reset --hard'    silent
run_case 'rm -rf /'            deny
run_case 'X=1 rm -rf ~'        deny
export QUIVER_GUARD_PROMPTS=on
run_case 'rm -rf src'          ask
unset QUIVER_GUARD_PROMPTS

echo ""
echo "=== 9. ASCII-only (R8) ==="
for f in "$SCRIPT" "$REPO_ROOT/tests/hooks/test-destructive-guard.sh"; do
  if [ ! -f "$f" ]; then
    continue
  fi
  # BSD grep has no \x escapes, so a bracket range is not portable here. Delete every ASCII
  # byte and measure what survives: nonzero means a non-ASCII byte is present.
  if [ "$(LC_ALL=C tr -d '\000-\177' < "$f" | wc -c | tr -d ' ')" != "0" ]; then
    fail "$(basename "$f") contains non-ASCII bytes"
  else
    pass "$(basename "$f") is ASCII-only"
  fi
done

echo ""
echo "=== 10. Packaging: the guard must actually ship ==="
# hooks.json registers this script by path. If .gitignore swallows it, the plugin installs with a
# PreToolUse hook pointing at a file that is not there, and every Bash call in the session pays for
# a hook that cannot run. A bare `scripts/` rule in .gitignore did exactly this once; the rule is
# anchored to /scripts/ now, and this case is what keeps it anchored.
if git -C "$REPO_ROOT" rev-parse --git-dir >/dev/null 2>&1; then
  if git -C "$REPO_ROOT" check-ignore -q "$SCRIPT" 2>/dev/null; then
    fail "hooks/scripts/pre-tool-use-guard.sh is gitignored -- hooks.json would register a path that does not ship"
  else
    pass "hooks/scripts/pre-tool-use-guard.sh is not gitignored"
  fi
else
  pass "not a git repository -- packaging check skipped"
fi

echo ""
echo "=== 11. Budget: the hook runs before every Bash call ==="
# hooks/hooks.json sets "timeout": 5. The rm branch is the only one whose cost scales with the
# command, so a large delete is the shape that can cross it.
BIG="rm -rf$(awk 'BEGIN{for(i=0;i<1000;i++) printf " f%d", i}')"
START="$(date +%s)"
feed "$(payload_for "$BIG")"
ELAPSED="$(( $(date +%s) - START ))"
if [ "$CODE" -ne 0 ]; then
  fail "1000-target delete exited $CODE"
elif [ "$ELAPSED" -ge 5 ]; then
  fail "1000-target delete took ${ELAPSED}s -- at or over the 5s timeout in hooks/hooks.json"
else
  pass "1000-target delete classified in under 5s (${ELAPSED}s)"
fi
# Escaped quotes inside a shell string once cost 24s here: bash 3.2 rescans the whole string for
# each one it replaces.
BIG="bash -c \"rm -rf$(awk 'BEGIN{for(i=0;i<1000;i++) printf " \\\"f%d\\\"", i}')\""
START="$(date +%s)"
run_case "$BIG" ask > /dev/null
ELAPSED="$(( $(date +%s) - START ))"
if [ "$ELAPSED" -ge 5 ]; then
  fail "1000 quoted targets behind bash -c took ${ELAPSED}s -- at or over the 5s timeout"
else
  pass "1000 quoted targets behind bash -c classified in under 5s (${ELAPSED}s)"
fi

# One long quoted word once cost 20s at 8000 bytes; the hook then timed out and never asked about
# the src behind it.
BIG="rm -rf \"$(awk 'BEGIN{for(i=0;i<20000;i++) printf "a"}')\" src"
START="$(date +%s)"
run_case "$BIG" ask > /dev/null
ELAPSED="$(( $(date +%s) - START ))"
if [ "$ELAPSED" -ge 5 ]; then
  fail "a 20000 byte quoted word took ${ELAPSED}s -- at or over the 5s timeout"
else
  pass "a 20000 byte quoted word classified in under 5s (${ELAPSED}s)"
fi

echo ""
echo "================================"
if [ $EXIT -eq 0 ]; then
  echo "All tests passed."
else
  echo "Some tests FAILED."
fi
exit $EXIT
