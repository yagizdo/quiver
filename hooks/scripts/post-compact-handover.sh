#!/usr/bin/env bash
# PostCompact hook -- saves the summary Claude Code wrote at compaction as a handover.
set -euo pipefail
# Exit 0 on every path: a failed save must not surface as a hook error.
trap 'exit 0' EXIT
# sed and tr work on bytes, so a UTF-8 summary passes through untouched.
export LC_ALL=C

# compact_summary is a JSON string. Mask its escapes to control characters, extract,
# then decode, as hooks/scripts/pre-tool-use-guard.sh does. \\ is masked first so a
# literal backslash-n is not read as a newline. \r is dropped; \uXXXX stays as is.
SED_MASK="$(printf 's/\\\\\\\\/\001/g; s/\\\\"/\002/g; s/\\\\n/\003/g; s/\\\\t/\004/g; s/\\\\r/\005/g')"
MASKED=$(sed "$SED_MASK")
# A subagent's compaction is not this session's handover. Its event carries agent_id;
# a quoted "agent_id" inside the summary is masked and does not match.
if grep -q '"agent_id"[[:space:]]*:[[:space:]]*"' <<<"$MASKED"; then
  exit 0
fi
CONTENT=$(printf '%s\n' "$MASKED" \
  | sed -n 's/.*"compact_summary"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' \
  | tr -d '\005' \
  | tr '\001\002\003\004' '\\"\n\t' \
  | sed -e '1{/^<summary>$/d;}' -e '${/^<\/summary>$/d;}')

# Guard: no summary in the event
if [[ -z "$CONTENT" ]]; then
  exit 0
fi

# Resolve project dir
PROJECT_DIR="${CLAUDE_PROJECT_DIR:-$(pwd)}"
HANDOVER_DIR="${PROJECT_DIR}/.claude/handovers"

# Keep handovers out of git: the bash copy of the keep-local rule in
# skills/local-files/SKILL.md (bound by tests/skills/test-local-files-contract.sh).
# A hook cannot read project instructions, so tracked files under the directory are
# its only "track this" signal. Every git call sits in a condition: under set -e a
# nonzero exit (check-ignore 1, ls-files 128 outside a repo) would end the hook.
if git -C "$PROJECT_DIR" rev-parse --git-dir >/dev/null 2>&1 \
  && [[ -z "$(git -C "$PROJECT_DIR" ls-files .claude/handovers 2>/dev/null)" ]]; then
  # check-ignore exits 0 when ignored, 1 when not, 128 on an error such as a
  # symlinked .claude. Only 1 means "add the entry".
  IGNORE_RC=0
  git -C "$PROJECT_DIR" check-ignore -q .claude/handovers/x 2>/dev/null || IGNORE_RC=$?
  # Exclude patterns are relative to the repo top; the project dir may sit below it.
  PREFIX=$(git -C "$PROJECT_DIR" rev-parse --show-prefix 2>/dev/null) || PREFIX=""
  EXCLUDE_FILE=$(git -C "$PROJECT_DIR" rev-parse --git-path info/exclude 2>/dev/null) || EXCLUDE_FILE=""
  if [[ "$IGNORE_RC" -eq 1 && -n "$EXCLUDE_FILE" ]]; then
    # --git-path can print a path relative to the project dir, not the hook's cwd.
    [[ "$EXCLUDE_FILE" == /* ]] || EXCLUDE_FILE="${PROJECT_DIR}/${EXCLUDE_FILE}"
    ENTRY="${PREFIX}.claude/handovers/"
    {
      # A .gitignore negation outranks this file, so check-ignore can still exit 1
      # with the entry already in; the exact-line check stops a re-append.
      if ! grep -qxF -- "$ENTRY" "$EXCLUDE_FILE"; then
        mkdir -p "$(dirname "$EXCLUDE_FILE")"
        # Append, never rewrite; a missing final newline would join the user's last line.
        if [[ -s "$EXCLUDE_FILE" && -n "$(tail -c 1 "$EXCLUDE_FILE")" ]]; then
          printf '\n' >> "$EXCLUDE_FILE"
        fi
        printf '%s\n' "$ENTRY" >> "$EXCLUDE_FILE"
      fi
    } 2>/dev/null || true
  fi
fi

# Ensure handover directory exists
mkdir -p "$HANDOVER_DIR"

# Save handover to timestamped file
TIMESTAMP=$(date '+%Y-%m-%d_%H-%M-%S')
OUT_FILE="${HANDOVER_DIR}/${TIMESTAMP}.md"
printf '%s\n' "$CONTENT" > "$OUT_FILE"

# Prune: keep only the 3 most recent handovers. Timestamp names only: the directory
# may be a symlink to a folder that holds other notes.
# ls -1r gives reverse alpha order; filenames are timestamps so newest sort last alphabetically,
# meaning ls -1r gives newest first.
count=0
while IFS= read -r f; do
  count=$((count + 1))
  if (( count > 3 )); then
    rm -f "$f"
  fi
done < <(ls -1r "${HANDOVER_DIR}"/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]_[0-9][0-9]-[0-9][0-9]-[0-9][0-9].md 2>/dev/null)

exit 0
