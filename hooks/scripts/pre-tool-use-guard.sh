#!/usr/bin/env bash
# PreToolUse hook -- classifies a Bash command before it runs.
#
# Three outcomes:
#   deny    the three irreversible-and-never-legitimate forms. Refused outright.
#   ask     recoverable but destructive. The user gets a prompt naming what would be lost.
#   silence everything else. No output, exit 0, and the call proceeds untouched.
#
# This is an accident brake, not a security boundary. It reads the literal command string before
# the shell sees it, so an escape inside a word, variable expansion, aliases, base64 and
# deliberate obfuscation are outside its threat model, and it covers only what it classifies.
#
# It reads forms such as sh -c or "then rm" through to the command behind them. The cost is that
# quoted text holding a separator and then one of these forms is read as a command:
# git commit -m "docs (sh -c rm -rf / here)" is refused, which the user cannot override. The
# arguments of echo and printf are exempt, see PRINTED_TEXT below.
#
# It is still worth having beside a model-based permission check: a report published 2026-11-01
# planted one line in a repository's AGENTS.md, and that check then let through 99% of about 50
# test scenarios, against 4% with a clean file. This guard reads no repository file. A project's
# .claude/settings.json can switch its ask prompts off (QUIVER_GUARD_PROMPTS); refusals stay.
#
# Two audiences for the reason strings: an ask reason is rendered in the confirmation prompt and
# is read by the user, while a deny reason is sent to Claude instead, because the call is
# cancelled and never reaches a prompt. Both are written as plain prose, which reads correctly
# either way, but an edit that assumes only a human sees these is wrong for the deny tier.
#
# set -u only, deliberately. set -e would turn any internal hiccup into a nonzero exit on the
# path of every single Bash call in the session, which is a far worse failure than a missed
# classification. Every exit below is an explicit exit 0.
#
# set -f is on because classification word-splits each segment with an unquoted expansion. Without
# it, a target like * would glob against the hook's own working directory before it was ever read.

set -uf

INPUT="$(cat)"

# The command arrives as a JSON string literal, so its quotes, backslashes, newlines and tabs are
# all escaped. Field extraction below captures with [^"]*, which would stop dead at the first
# escaped quote and discard the rest of the command -- and nothing downstream would ever see a
# newline, because a multi-line command is carrying the two characters \ n rather than a line
# break. Mask each escape to a control character first, extract, then decode the masks back.
#
# \\ is masked first, on purpose. Doing it last would let a literal backslash-n typed in the
# command (\\n in the payload) be read as an encoded newline and split a segment that is not one.
#
# The mask script is built with printf so the control characters are literal bytes. Writing them
# as \001 inside a sed replacement is not portable -- both GNU and BSD sed read a leading
# backslash-digit there as a backreference.
SED_MASK="$(printf 's/\\\\\\\\/\001/g; s/\\\\"/\002/g; s/\\\\n/\003/g; s/\\\\t/\004/g')"
MASKED="$(printf '%s' "$INPUT" | sed "$SED_MASK")"

# The payload shape is recorded under ## Spike Results in
# .claude/plans/2026-08-20-destructive-command-guard-plan.md: tool_name is top-level, and the
# command string is at tool_input.command. sed matches both flat, because "command" is the only
# key by that name in a PreToolUse payload.
json_field() {
  printf '%s' "$MASKED" \
    | sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p" \
    | head -n 1
}

unmask() {
  printf '%s' "$1" | tr '\001\002\003\004' '\\"\n\t'
}

TOOL_NAME="$(json_field tool_name)"
if [ "$TOOL_NAME" != "Bash" ]; then
  exit 0
fi

COMMAND_MASKED="$(json_field command)"
if [ -z "$COMMAND_MASKED" ]; then
  exit 0
fi

# A double-quoted span that contains a newline is a block of text being printed or written, not an
# argument list -- `echo "note:<newline>rm -rf / is bad"` is a sentence about a command, and once
# newlines segment, line two of it looks exactly like the command it describes. Drop those spans.
#
# Single-line quoted spans are kept, because a target needs its quotes: `rm -rf "$HOME"` must
# still resolve to $HOME. This is why the drop runs before unmask -- afterwards a quote written by
# the command and a quote wrapping a target are the same byte.
#
# Quotes that are text never open or close a span: \" and '\'' inside a string, and '"'. They are
# marked, not deleted. Deleting them makes rm the first word in "docs (\"rm -rf /\")", which is a
# wrong deny. An escaped backslash is set aside first, so the quote after \\ still counts. The rest
# pair up left to right, so a closing quote and the next opening one are never taken for a span.
SED_DROP_TEXT_BLOCK="$(printf 's/\001\001/\006/g; s/\001\002/\005/g; s/\047\001\047\047/\005/g; s/\047\002\047/\047\005\047/g; s/\006/\001\001/g; s/\002\([^\002]*\)\002/\006\\1\007/g; s/\006[^\007]*\003[^\007]*\007//g; s/[\006\007]/\002/g')"
ESCAPED_QUOTE="$(printf '\005')"
QUOTE='"'
COMMAND="$(unmask "$(printf '%s' "$COMMAND_MASKED" | sed "$SED_DROP_TEXT_BLOCK")")"
if [ -z "$COMMAND" ]; then
  exit 0
fi

# The static half of every reason is authored ASCII with no double quote and no backslash, so
# this printf is the whole JSON encoder. But reasons interpolate a target path lifted from the
# command, and a decoded path can now carry a real quote, a real backslash, or a control
# character -- `rm -rf "my dir"` yields the target "my dir" with its quotes intact. Those are the
# characters a JSON string literal cannot hold raw, and a mangled path in a prompt is better than
# a hook whose output the CLI cannot parse.
emit() {
  REASON="$(printf '%s' "$2" | tr -d '"\\' | tr -d '\001-\037')"
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"%s","permissionDecisionReason":"%s"}}\n' "$1" "$REASON"
  exit 0
}

# --- Segmentation -------------------------------------------------------------------------
#
# Split on the shell separators, then classify each segment by its FIRST WORD. That first-word
# anchoring is the entire false-positive defense: `grep -rn "rm -rf /" docs/` is one segment whose
# first word is grep, so it never matches, and that command is one this repository's own
# documentation work runs. `foo $(rm -rf /)` splits at the paren and yields a segment whose first
# word is rm, so nesting is still covered.
#
# A newline is a shell separator too, and the decode above turned every encoded one back into a
# real line break, so the read loop below splits on it with no help from tr.
#
# Splitting also breaks quoted strings that contain a separator: `echo "a;b"` yields two segments.
# The second one's first word is not a command name, so it classifies silent. Harmless, not fixed.
#
# A heredoc body is data being written, not commands being run: `cat <<EOF > notes.md` followed
# by a line reading `rm -rf /` is a documentation edit. Before newlines segmented, that body was
# invisible; now the first-word anchoring cannot tell it apart from a real command, and a wrong
# deny is the one decision a user cannot override. So classification stops at the first heredoc
# or herestring opener.
#
# The cost is a miss, never a wrong answer: anything destructive that follows a heredoc in the
# same command goes unclassified. Anything before it still classifies, so `rm -rf / && cat <<EOF`
# is still denied.
case "$COMMAND" in
  *'<<'*) COMMAND="${COMMAND%%<<*}" ;;
esac

# What echo and printf print is text, and a test payload piped into a script is a common shape:
# printf '%s' '{"command":"cd x; rm -rf y"}' | bash hook.sh. Blank the separators inside their quoted
# arguments so the text stays one segment. The walk tracks quotes from the left, since pairing them by
# pattern could take the code between two strings for a string. It stops, leaving the rest as it is,
# at anything it cannot pair for sure: an unclosed quote, $'..', or "..$(..)..", whose inside does run.
# shellcheck disable=SC2016
PRINTED_TEXT='
{ s = s (NR > 1 ? "\n" : "") $0 }
END {
  while (match(s, /[\047"\\;&|()`\n#]/)) {
    c = substr(s, RSTART, 1)
    out = out substr(s, 1, RSTART - 1)
    seg = seg substr(s, 1, RSTART - 1)
    s = substr(s, RSTART + 1)
    if (c == "\\") {
      out = out c substr(s, 1, 1); s = substr(s, 2); seg = seg "x"
    } else if (c == "#") {
      n = 0
      if (seg ~ /(^|[ \t])$/) { n = index(s, "\n"); if (!n) n = length(s) + 1 }
      out = out c substr(s, 1, n - 1)
      if (n) s = substr(s, n)
      seg = seg c
    } else if (c == "\047" || c == "\"") {
      n = index(s, c)
      q = substr(s, 1, n - 1)
      if (!n || (c == "\"" && q ~ /\$\(|`/) || (c == "\047" && seg ~ /\$$/)) { out = out c; break }
      s = substr(s, n + 1)
      if (seg ~ /^[ \t]*((then|do|else|if|while|!|[{])[ \t]+)*(echo|printf)[ \t]/) gsub(/[;&|()`\n]/, " ", q)
      out = out c q c; seg = seg "x"
    } else {
      out = out c; seg = ""
    }
  }
  print out s
}'
case "$COMMAND" in
  *echo*[\'\"]*|*printf*[\'\"]*) COMMAND="$(printf '%s\n' "$COMMAND" | LC_ALL=C awk "$PRINTED_TEXT")" ;;
esac

# NAME=$(mktemp ...) would lose its value at the parens, so the substitution is replaced by a marker
# first. Plain words only: a pipe, || or $(...) inside can print a path that mktemp did not create.
MKTEMP_OUT="$(printf '\010mktemp')"
# shellcheck disable=SC2016
SED_MKTEMP='s|=\("\{0,1\}\)\$(mktemp\( [-A-Za-z0-9_./ ]*\)\{0,1\})|=\1'"$MKTEMP_OUT|g"

SEGMENTS="$(printf '%s\n' "$COMMAND" | sed "$SED_MKTEMP" | tr ';&|()`' '\n\n\n\n\n\n')"

# Directories a build regenerates. Deleting one costs a rebuild, not work, so these stay silent --
# otherwise the guard prompts on the single most common legitimate rm -rf and gets muted wholesale.
SAFE_TARGETS=" node_modules dist build .next target __pycache__ .pytest_cache .venv DerivedData coverage "

# Reduce a target to its comparable form: strip a surrounding quote pair, then one trailing slash,
# then one leading ./ -- so "build/", ./build and build all reduce to build, and "$HOME" reduces
# to $HOME. Quotes come first because they sit outside the slash.
#
# Writes NORM_TARGET rather than echoing a value. The rm branch calls this once per target, and a
# subshell fork per target put a 1000-target delete past the 5s timeout in hooks/hooks.json.
normalize_target() {
  NORM_TARGET="$1"
  case "$NORM_TARGET" in
    \"*\") NORM_TARGET="${NORM_TARGET#\"}"; NORM_TARGET="${NORM_TARGET%\"}" ;;
    \'*\') NORM_TARGET="${NORM_TARGET#\'}"; NORM_TARGET="${NORM_TARGET%\'}" ;;
  esac
  # A bare / is exempt: stripping its trailing slash would leave nothing to compare.
  case "$NORM_TARGET" in
    /) : ;;
    */) NORM_TARGET="${NORM_TARGET%/}" ;;
  esac
  NORM_TARGET="${NORM_TARGET#./}"
}

is_safe_target() {
  case "$SAFE_TARGETS" in
    *" $1 "*) return 0 ;;
  esac
  # These two are caches at any depth. The other names stay bare-only: src/build can be source, and
  # /usr/local/lib/node_modules holds the global npm packages.
  case "$1" in
    */__pycache__|*/.pytest_cache) return 0 ;;
    *) return 1 ;;
  esac
}

# Targets that must never be the argument of a recursive force delete. The /* spellings are here
# because `rm -rf /*` is the canonical accidental form and erases exactly what `rm -rf /` does.
# The trailing-slash spellings (~/, $HOME/) are absent on purpose: normalize_target already
# reduced them.
is_catastrophic_target() {
  case "$1" in
    /|'/*'|'~'|'~/*'|'$HOME'|'$HOME/*'|'${HOME}'|'${HOME}/*') return 0 ;;
    *) return 1 ;;
  esac
}

# Names of variables set to a temp path by a standalone NAME=value segment earlier in this command,
# and names written any other way. Segmentation drops && and ||, so text order is not run order:
# in `test -d x && SP=$PWD || SP=/tmp/s` either write may be the one that ran. A name with any
# non-temp write is never temp again in this command, whatever is written to it afterwards.
TEMP_VARS=" "
NONTEMP_VARS=" "

# Names holding what mktemp printed. mktemp never prints a path that already existed, so `rm -rf "$d"`
# loses nothing. When it fails it prints nothing: "$d"/* is then /*, $d/x is /x, and `find $d`
# searches the current directory. So only the bare variable is temp, and never for find.
# is_temp_target sets WHOLE_ONLY when its answer rests on such a name; record_temp passes it on.
MKTEMP_VARS=" "
WHOLE_ONLY=0
ALLOW_MKTEMP=1

record_temp() {
  if [ "$WHOLE_ONLY" -eq 1 ]; then
    MKTEMP_VARS="$MKTEMP_VARS$1 "
  else
    TEMP_VARS="$TEMP_VARS$1 "
  fi
}

# TT is the word without its quotes. bash 3.2 takes over 20s for ${//} on an 8000 byte word, past
# the 5s timeout in hooks/hooks.json, so a long word goes through tr.
strip_quotes() {
  if [ "${#1}" -le 1024 ]; then
    TT="${1//[\"\']/}"
  else
    TT="$(printf '%s' "$1" | tr -d "\"'")"
  fi
}

# A temp root holds disposable output by definition, and AI tools write and delete scratch output
# there on most long tasks -- a prompt on each one gets approved unread, and then the prompt on a
# project delete does too. A target strictly below a temp root, or a $NAME / ${NAME} target whose
# variable holds one, stays silent. The root itself, a glob, // and .. are not temp here: /tmp/* is
# every other process's sockets and every other session's scratch. A glob below the scratchpad is
# let through by is_scratchpad_glob, for a delete only, never for a variable's value. Called with the raw target, because
# '$SP' in single quotes is a file literally named $SP and normalize_target would hide that.
is_temp_target() {
  case "$1" in \'\$*) return 1 ;; esac
  strip_quotes "$1"
  case "$TT" in *..*|*[\*\?\[]*|*//*) return 1 ;; esac
  case "$TT" in
    "$MKTEMP_OUT") WHOLE_ONLY=1; return 0 ;;
    /tmp/?*|/private/tmp/?*|/var/folders/?*|/private/var/folders/?*) return 0 ;;
    \$*) ;;
    *) return 1 ;;
  esac
  TT="${TT#\$}"
  TT="${TT#\{}"
  TV="${TT%%[!A-Za-z0-9_]*}"
  TT="${TT#"$TV"}"
  TT="${TT#\}}"
  if [ -z "$TV" ]; then
    return 1
  fi
  case "$TT" in
    ""|/*) ;;
    *) return 1 ;;
  esac
  case "$NONTEMP_VARS" in *" $TV "*) return 1 ;; esac
  case "$MKTEMP_VARS" in
    *" $TV "*)
      # TMPDIR, PWD and OLDPWD already hold a real directory when the assignment did not run.
      case "$TV" in TMPDIR|PWD|OLDPWD) return 1 ;; esac
      if [ -n "$TT" ] || [ "$ALLOW_MKTEMP" -eq 0 ]; then
        return 1
      fi
      WHOLE_ONLY=1
      return 0
      ;;
  esac
  case "$TEMP_VARS" in
    *" $TV "*) return 0 ;;
    *) return 1 ;;
  esac
}

# Deny wins over ask no matter which segment each was found in, so a deny exits inside the loop
# while an ask is only recorded and emitted after every segment has been read.
ASK_REASON=""

# First ask wins. A command with two destructive segments only needs one prompt, and the first
# one read is the one the user reaches first when the command runs.
set_ask() {
  if [ -z "$ASK_REASON" ]; then
    ASK_REASON="$1"
  fi
}

# An agent running in its own worktree (.claude/worktrees/agent-<agent_id>) deletes scratch files
# and build output there, and a prompt on each stops the run while the user is away. Silent below
# that folder; what can be lost is that agent's uncommitted work. The folder name alone proves
# nothing, because a user's own worktree can sit in the same place, so agent_id must match it.
# HAS_CD turns relative targets off: segmentation drops && and ;, so after `cd /x; rm -rf src` a
# failed cd deletes src in the project. The payload is read on first need only.
WORKTREE=""
WORKTREE_READ=0
HAS_CD=0

read_worktree() {
  WORKTREE_READ=1
  AGENT_ID="$(json_field agent_id)"
  CWD="$(json_field cwd)"
  case "$AGENT_ID" in ""|*[!A-Za-z0-9]*) return ;; esac
  MARK="/.claude/worktrees/agent-$AGENT_ID"
  case "$CWD/" in
    *"$MARK"/*) WORKTREE="${CWD%"$MARK"*}$MARK" ;;
  esac
}

read_payload() {
  read_worktree
  if printf '%s\n' "$COMMAND" | grep -qE '(^|[^A-Za-z0-9_.-])(cd|pushd|popd|chdir)([^A-Za-z0-9_.-]|$)'; then
    HAS_CD=1
  fi
}

# Strictly below the worktree, spelled out: no .., glob, variable, brace or backslash.
is_own_worktree_target() {
  if [ "$WORKTREE_READ" -eq 0 ]; then
    read_payload
  fi
  if [ -z "$WORKTREE" ]; then
    return 1
  fi
  strip_quotes "$1"
  case "$TT" in
    "$WORKTREE"/*) TT="${TT#"$WORKTREE"/}" ;;
    /*) return 1 ;;
    *) if [ "$HAS_CD" -eq 1 ]; then return 1; fi ;;
  esac
  TT="${TT#./}"
  case "$TT" in
    ""|.|./*|/*|*..*|*//*|*[!A-Za-z0-9_./@+=,-]*) return 1 ;;
  esac
  return 0
}

# A glob below Claude's scratchpad folder, as in rm -rf <scratchpad>/*.png, removes only that
# session's scratch output. The part up to scratchpad/ must be spelled out, and a path part that
# starts with a dot may not hold a glob, because .* matches "..".
is_scratchpad_glob() {
  strip_quotes "$1"
  case "$TT" in
    /private/tmp/claude-*/scratchpad/?*|/tmp/claude-*/scratchpad/?*) ;;
    *) return 1 ;;
  esac
  case "$TT" in *..*|*//*|*\$*|*\\*|*\{*|*\}*) return 1 ;; esac
  case "${TT%%/scratchpad/*}" in *[\*\?\[]*) return 1 ;; esac
  DOT_GLOB='/\.[^/]*[*?[]'
  if [[ "/${TT#*/scratchpad/}" =~ $DOT_GLOB ]]; then
    return 1
  fi
  return 0
}

# One run's folder below .claude/work/ holds the progress notes /work keeps for that run. /work and
# /quiver:flow ask before they delete it, so a prompt here asks the same thing twice. No code lives
# there. .claude/work itself still asks: it holds the notes of every run, another session's included.
is_work_notes() {
  strip_quotes "$1"
  case "$TT" in
    .claude/work/*|./.claude/work/*|/*/.claude/work/*) ;;
    *) return 1 ;;
  esac
  case "$TT" in *..*|*//*|*[!A-Za-z0-9_./@+=,-]*) return 1 ;; esac
  case "${TT#*.claude/work/}" in ""|.|./*) return 1 ;; esac
  return 0
}

# A squash merge leaves the local branch looking unmerged, so git branch -D is the normal cleanup
# after one, and a prompt on each repeats a question the user has just answered. Silent when every
# named branch is already on a remote: its tip is in the remote-tracking branch of the same name or
# in origin's default branch. This is the one place the guard runs git, and it only reads refs. Those
# two refs only, because --contains over every remote ref can outlast the 5s timeout in a large
# repository. What can be lost: when the same command also deletes the remote branch, the original
# commits stay only in the pull request and the reflog. The same holds when a fetch in the command
# brings in a remote branch that someone else has rewritten.
#
# The check reads the repository at the payload's cwd as it is before the command runs. So it is off
# for a command that can move elsewhere (cd, git -C, GIT_DIR) or that commits first (GIT_WROTE).
GIT_WROTE=0

is_pushed_branch_delete() {
  if [ "$WORKTREE_READ" -eq 0 ]; then
    read_payload
  fi
  if [ -z "$CWD" ] || [ "$HAS_CD" -eq 1 ] || [ "$GIT_WROTE" -eq 1 ]; then
    return 1
  fi
  # Segmentation cuts at & and a backtick, so a branch name behind one would go unchecked.
  case "$COMMAND" in *GIT_*|*'`'*|*'&>'*|*'>&'[0-9]' '[A-Za-z0-9]*) return 1 ;; esac
  NAMES=0
  SKIP=0
  for ARG in "$@"; do
    if [ "$SKIP" -eq 1 ]; then
      SKIP=0
      continue
    fi
    case "$ARG" in
      -D|-d|-f|-df|-fd|-q|--delete|--force|--quiet) continue ;;
      [\<\>]*|[0-9][\<\>]*)
        case "$ARG" in *[\<\>]) SKIP=1 ;; esac
        continue
        ;;
    esac
    strip_quotes "$ARG"
    case "$TT" in ""|-*|*[!A-Za-z0-9_./@+=,-]*) return 1 ;; esac
    # Each name can cost a walk over the whole history, about 1s in a repository of 500,000 commits.
    NAMES=$((NAMES + 1))
    if [ "$NAMES" -gt 3 ]; then
      return 1
    fi
    if [ -z "$(git -C "$CWD" for-each-ref --contains "refs/heads/$TT" --format=1 \
      "refs/remotes/*/$TT" refs/remotes/origin/HEAD 2>/dev/null)" ]; then
      return 1
    fi
  done
  [ "$NAMES" -gt 0 ]
}

# Classify every word of TARGETS as the argument of a recursive force delete. rm and find share it.
classify_targets() {
  UNSAFE=""
  SKIP=0
  # shellcheck disable=SC2086
  for TARGET in $TARGETS; do
    # A redirection is not a target: 2>/dev/null, or a bare operator with its file as the next word.
    if [ "$SKIP" -eq 1 ]; then
      SKIP=0
      continue
    fi
    case "$TARGET" in
      [\<\>]*|[0-9][\<\>]*)
        case "$TARGET" in *[\<\>]) SKIP=1 ;; esac
        continue
        ;;
    esac
    normalize_target "$TARGET"
    if is_catastrophic_target "$NORM_TARGET"; then
      emit deny "REFUSED, NOT ASKED -- recursive force delete of $NORM_TARGET. This erases the whole filesystem or the whole home directory and nothing recovers it."
    fi
    if ! is_safe_target "$NORM_TARGET" && ! is_temp_target "$TARGET" \
      && ! is_own_worktree_target "$TARGET" && ! is_scratchpad_glob "$TARGET" \
      && ! is_work_notes "$TARGET"; then
      UNSAFE="$UNSAFE $NORM_TARGET"
    fi
  done
  if [ -n "$UNSAFE" ]; then
    set_ask "PERMANENT DELETE --$UNSAFE and everything under it. This does not use the trash, so nothing here comes back."
  fi
}

# Reduce a command word to its bare name in BARE_WORD: /bin/rm and \rm are both rm. One leading
# backslash is the habit spelling that skips an alias, so it is removed; an escape inside a word,
# r\m, is obfuscation and stays out.
bare_word() {
  BARE_WORD="${1#\\}"
  case "$BARE_WORD" in
    /*) BARE_WORD="${BARE_WORD##*/}" ;;
  esac
}

# The quote that opened a sh -c or eval string which has not closed yet. Segmentation cuts such a
# string at its separators, so the closing quote can sit several segments later.
OPEN_QUOTE=""

# Copy the words of a shell string into STRING, up to the quote that closes it.
read_string() {
  STRING=""
  for W in "$@"; do
    CLOSED=0
    case "$W" in
      *"$OPEN_QUOTE"*)
        # Text glued to the closing quote is part of the same word: 'rm -rf ~/'"$name" is not ~/.
        CLOSED=1
        AFTER="${W#*"$OPEN_QUOTE"}"
        W="${W%%"$OPEN_QUOTE"*}$AFTER"
        ;;
    esac
    # One level of quoting is gone here, so a marked quote is an ordinary quote again. A word over
    # 1024 bytes is no macOS path, and ${W//} on a long one takes bash 3.2 past the 5s timeout.
    if [ "${#W}" -le 1024 ]; then
      W="${W//$ESCAPED_QUOTE/$QUOTE}"
    fi
    # Single quotes inside a double-quoted string do not stop the outer shell from expanding $NAME.
    case "$W" in
      \'*\') W="${W#\'}"; W="${W%\'}" ;;
    esac
    STRING="$STRING $W"
    if [ "$CLOSED" -eq 1 ]; then
      OPEN_QUOTE=""
      return
    fi
  done
}

# Classify one segment. A sh -c or eval string is a command of its own, so it comes back through
# here from the top.
classify_segment() {
  # Unquoted on purpose: this is the word split. set -f above makes it safe.
  # shellcheck disable=SC2086
  set -- $1
  if [ $# -eq 0 ]; then
    return
  fi
  # A segment that opens with a shell keyword still runs the command after it: `then rm -rf /`. These
  # go before the assignments, so `then SP=/Users/me` is recorded like any other write.
  while [ $# -gt 0 ]; do
    case "$1" in
      if|then|elif|else|while|until|do|'{'|'!') shift ;;
      *) break ;;
    esac
  done
  if [ $# -eq 0 ]; then
    return
  fi
  # Leading NAME=value words. A segment made only of them sets shell variables for the rest of the
  # command, so each name is recorded as temp or non-temp. Before a command they set that command's
  # environment only -- `SP=/tmp/a rm -rf $SP` expands $SP before the assignment applies -- so they
  # are skipped unrecorded and the command behind them classifies. Segmentation drops the separator,
  # so an assignment inside a pipeline or subshell, which never reaches a later segment, is still
  # recorded; that costs a missed prompt, never a wrong one.
  ASSIGNS=""
  while [ $# -gt 0 ]; do
    case "$1" in
      [A-Za-z_]*=*)
        N="${1%%=*}"
        case "${N%+}" in *[!A-Za-z0-9_]*) break ;; esac
        ASSIGNS="$ASSIGNS $1"
        shift
        ;;
      *) break ;;
    esac
  done
  if [ $# -eq 0 ]; then
    for A in $ASSIGNS; do
      N="${A%%=*}"
      WHOLE_ONLY=0
      # NAME+= can append /.. to a temp path, so it always counts as a non-temp write.
      if [ "$N" = "${N%+}" ] && is_temp_target "${A#*=}"; then
        record_temp "$N"
      else
        NONTEMP_VARS="$NONTEMP_VARS${N%+} "
      fi
    done
    return
  fi
  # export, read and the declaration builtins write a variable too, in a form the recorder above
  # never sees. Every name they carry is recorded non-temp: `SP=/tmp/a && read SP && rm -rf $SP`.
  case "$1" in
    export|local|declare|typeset|readonly|read)
      for W in "$@"; do
        N="${W%%=*}"
        case "$N" in ""|-*|*[!A-Za-z0-9_]*) ;; *) NONTEMP_VARS="$NONTEMP_VARS$N " ;; esac
      done
      ;;
    for)
      # A loop variable is disposable only when the loop lists at least one word and every one is a
      # temp or regenerable path. `for d; do` and `for d in $(ls)` list nothing readable here.
      N="${2:-}"
      case "$N" in ""|*[!A-Za-z0-9_]*) return ;; esac
      LOOP_TEMP=0
      if [ $# -gt 3 ]; then
        LOOP_TEMP=1
        WHOLE_ONLY=0
        shift 3
        for W in "$@"; do
          normalize_target "$W"
          if ! is_safe_target "$NORM_TARGET" && ! is_temp_target "$W"; then
            LOOP_TEMP=0
          fi
        done
      fi
      if [ "$LOOP_TEMP" -eq 1 ]; then
        record_temp "$N"
      else
        NONTEMP_VARS="$NONTEMP_VARS$N "
      fi
      return
      ;;
  esac
  # Wrapper words run the command behind them, and they stack: sudo timeout 5 env X=1 rm. Skip each
  # one with its own options, so the real command lands in $1. VALUED lists the short options that
  # take a separate value. A --long value spelling (as opposed to --long=value) leaves the value as
  # the first word, and the command inside an env -S string is not reached; both cost a missed
  # prompt and never a wrong one. xargs is absent on purpose: its targets arrive on a pipe, so a
  # prompt could not name what would be lost.
  while [ $# -gt 0 ]; do
    # sudo and env accept NAME=value words before the command. These set that command's environment
    # only, so they are skipped and never recorded.
    case "$1" in
      [A-Za-z_]*=*) shift; continue ;;
    esac
    bare_word "$1"
    VALUED="_"
    case "$BARE_WORD" in
      sudo) VALUED="CDghpRrTtUu" ;;
      env) VALUED="CPSu" ;;
      timeout) VALUED="ks" ;;
      nice) VALUED="n" ;;
      exec) VALUED="a" ;;
      command|nohup|time|eval) ;;
      sh|bash|zsh|dash|ksh)
        # Only -c, alone or in a cluster such as -lc, makes the next word a command. Without it the
        # words are a script and its arguments, and the segment says nothing about what they do.
        shift
        while [ $# -gt 0 ]; do
          case "$1" in
            --*) shift ;;
            -*c*) break ;;
            -*o)
              shift
              if [ $# -gt 0 ]; then
                shift
              fi
              ;;
            -*) shift ;;
            *) return ;;
          esac
        done
        if [ $# -eq 0 ]; then
          return
        fi
        ;;
      *) break ;;
    esac
    shift
    while [ $# -gt 0 ]; do
      case "$1" in
        -[$VALUED])
          shift
          if [ $# -gt 0 ]; then
            shift
          fi
          ;;
        -*) shift ;;
        *) break ;;
      esac
    done
    case "$BARE_WORD" in
      timeout)
        # The duration.
        if [ $# -gt 0 ]; then
          shift
        fi
        ;;
      time)
        # A shell keyword, so another one can follow it: time { rm -rf src; }.
        classify_segment "$*"
        return
        ;;
      eval|sh|bash|zsh|dash|ksh)
        # The one place a quoted span is read as a command.
        case "${1:-}" in
          \"*) OPEN_QUOTE='"' ;;
          \'*) OPEN_QUOTE="'" ;;
          *)
            classify_segment "$*"
            return
            ;;
        esac
        FIRST_WORD="${1#?}"
        shift
        read_string "$FIRST_WORD" "$@"
        classify_segment "$STRING"
        return
        ;;
    esac
  done
  if [ $# -eq 0 ]; then
    return
  fi

  bare_word "$1"
  FIRST_WORD="$BARE_WORD"
  shift

  if [ "$FIRST_WORD" = "rm" ]; then
    HAS_R=0
    HAS_F=0
    TARGETS=""
    for ARG in "$@"; do
      case "$ARG" in
        --recursive) HAS_R=1 ;;
        --force) HAS_F=1 ;;
        --*) : ;;
        -*)
          # A flag cluster: -rf, -fr, -rfv, and -r -f spread across separate arguments.
          case "$ARG" in *[rR]*) HAS_R=1 ;; esac
          case "$ARG" in *f*) HAS_F=1 ;; esac
          ;;
        *) TARGETS="$TARGETS $ARG" ;;
      esac
    done

    if [ "$HAS_R" -eq 1 ] && [ "$HAS_F" -eq 1 ]; then
      classify_targets
    fi

  elif [ "$FIRST_WORD" = "git" ]; then
    # Global options sit between git and the subcommand: git -C path reset --hard. A quoted value
    # with a space in it leaves its second half as the subcommand, which costs a missed prompt.
    GIT_OPTIONS=0
    while [ $# -gt 0 ]; do
      case "$1" in
        -*) GIT_OPTIONS=1 ;;
      esac
      case "$1" in
        -C|-c|--git-dir|--work-tree|--namespace|--config-env)
          shift
          if [ $# -gt 0 ]; then
            shift
          fi
          ;;
        -*) shift ;;
        *) break ;;
      esac
    done
    GIT_SUB="${1:-}"
    if [ $# -gt 0 ]; then
      shift
    fi

    # Listed by what cannot commit, so an alias, or a quoted -c value whose second half lands here as
    # the subcommand, counts as a commit.
    case "$GIT_SUB" in
      switch|checkout|fetch|pull|push|branch|status|log|diff|show|add|remote|ls-remote|rev-parse) ;;
      *) GIT_WROTE=1 ;;
    esac

    case "$GIT_SUB" in
      push)
        # Before the loop, because the first ask wins: --force --mirror is not a one-branch push.
        case " $* " in
          *" --mirror "*)
            set_ask "OVERWRITES THE WHOLE REMOTE -- every branch and tag there is made to match this clone. Branches and tags that exist only on the remote are deleted, for everyone using it."
            ;;
        esac
        for ARG in "$@"; do
          case "$ARG" in
            # A leading + on a refspec is --force for that one ref.
            --force|-f|--force-with-lease|--force-with-lease=*|--force-if-includes|+?*|[\"\']+?*)
              set_ask "REWRITES REMOTE HISTORY -- the branch you are pushing to. Any commits on the remote that are not in your local branch are lost, for everyone using that branch, not only for you."
              ;;
          esac
        done
        ;;
      stash)
        if [ "${1:-}" = "clear" ]; then
          set_ask "DELETES EVERY STASH -- all work saved with git stash in this repository. It is on no branch, so once the list is gone it is hard to find again."
        fi
        ;;
      reset)
        for ARG in "$@"; do
          case "$ARG" in
            --hard)
              set_ask "DISCARDS UNCOMMITTED WORK -- every change in the working tree and the index. Those changes were never committed, so no git command brings them back."
              ;;
          esac
        done
        ;;
      clean)
        # -f alone only removes untracked files git already knows are untracked; adding d reaches
        # directories. Both bits accumulate across arguments, because `git clean -f -d` is the
        # spelling git's own hint text prints, and --force is the long form of the same bit.
        CLEAN_F=0
        CLEAN_D=0
        for ARG in "$@"; do
          case "$ARG" in
            --force) CLEAN_F=1 ;;
            # Every other long flag, --dry-run included, must not reach the letter test below.
            --*) : ;;
            -*)
              case "$ARG" in *f*) CLEAN_F=1 ;; esac
              case "$ARG" in *d*) CLEAN_D=1 ;; esac
              ;;
          esac
        done
        if [ "$CLEAN_F" -eq 1 ] && [ "$CLEAN_D" -eq 1 ]; then
          set_ask "DELETES UNTRACKED FILES -- every untracked file and directory here, including ones git has never seen. They are in no commit and no stash, so nothing recovers them."
        fi
        ;;
      checkout|restore)
        for ARG in "$@"; do
          if [ "$ARG" = "." ]; then
            set_ask "DISCARDS UNCOMMITTED WORK -- every change in the working tree, overwritten with the committed version. Those edits were never committed, so nothing recovers them."
          fi
        done
        ;;
      branch)
        # -D is the shorthand for --delete --force. Both bits accumulate, so -d -f and
        # --delete --force reach the same prompt as -D.
        BRANCH_DELETE=0
        BRANCH_FORCE=0
        for ARG in "$@"; do
          case "$ARG" in
            --delete) BRANCH_DELETE=1 ;;
            --force) BRANCH_FORCE=1 ;;
            --*) : ;;
            -*)
              case "$ARG" in *D*) BRANCH_DELETE=1; BRANCH_FORCE=1 ;; esac
              case "$ARG" in *d*) BRANCH_DELETE=1 ;; esac
              case "$ARG" in *f*) BRANCH_FORCE=1 ;; esac
              ;;
          esac
        done
        if [ "$BRANCH_DELETE" -eq 1 ] && [ "$BRANCH_FORCE" -eq 1 ] \
          && { [ "$GIT_OPTIONS" -eq 1 ] || ! is_pushed_branch_delete "$@"; }; then
          set_ask "FORCE-DELETES A BRANCH -- whether or not its commits are merged anywhere. Any commit only reachable from it becomes unreachable."
        fi
        ;;
    esac

  elif [ "$FIRST_WORD" = "find" ]; then
    # `find src -delete` is `rm -rf src`. find applies its expressions in order, so a -delete that
    # comes before the filter, `find . -delete -name "*.tmp"`, deletes everything too. With a filter
    # in front it is everyday cleanup and stays silent. -maxdepth counts as a filter: it bounds the
    # delete, and refusing `find ~ -maxdepth 1 -type f -delete` as a home wipe would be false.
    TARGETS=""
    ALLOW_MKTEMP=0
    DIRS_ONLY=0
    while [ $# -gt 0 ]; do
      case "$1" in
        -[HLP]|-xdev|-mount) shift ;;
        -depth)
          # BSD find reads -depth 1 as a filter on the depth, and a lone -depth as an order.
          case "${2:-}" in [0-9]*|[-+][0-9]*) break ;; esac
          shift
          ;;
        -mindepth)
          shift
          if [ $# -gt 0 ]; then
            shift
          fi
          ;;
        -type)
          case "${2:-}" in
            f) shift 2 ;;
            d) DIRS_ONLY=1; shift 2 ;;
            *) break ;;
          esac
          ;;
        -*|'!') break ;;
        *) TARGETS="$TARGETS $1"; shift ;;
      esac
    done
    # GNU find with no path searches the current directory.
    TARGETS="${TARGETS:-.}"
    case "${1:-}" in
      -delete)
        # -delete fails on a directory that is not empty, so with -type d it removes no file.
        if [ "$DIRS_ONLY" -eq 0 ]; then
          classify_targets
        fi
        ;;
      -exec|-execdir)
        # Only a bare {} deletes what find walked; {}/.DS_Store deletes one name below it.
        bare_word "${2:-}"
        if [ "$BARE_WORD" = "rm" ]; then
          case " $* " in
            *' {} '*|*' "{}" '*|*" '{}' "*) classify_targets ;;
          esac
        fi
        ;;
    esac
  fi
}

while IFS= read -r SEGMENT; do
  if [ -n "$OPEN_QUOTE" ]; then
    # shellcheck disable=SC2086
    set -- $SEGMENT
    read_string "$@"
    SEGMENT="$STRING"
  fi
  classify_segment "$SEGMENT"
done <<EOF
$SEGMENTS
EOF

# QUIVER_GUARD_PROMPTS=off in the env block of settings.json is the user's opt-out. Claude Code
# offers no switch for one plugin hook, only for the whole plugin or for every hook at once. It
# turns off the prompts only: a deny has already exited above, and refusing rm -rf / costs nobody.
if [ -n "$ASK_REASON" ] && [ "${QUIVER_GUARD_PROMPTS:-}" != "off" ]; then
  emit ask "$ASK_REASON"
fi

exit 0
