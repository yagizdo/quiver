# AGENTS.md

Read `CONTRIBUTING.md` before changing anything. `CLAUDE.md` has a short architecture map, the steps for adding a component, and the test commands; the per-component rules are in `.claude/rules/`.

## Must-follow constraints

- Branching: Create a feature branch for any non-trivial change. If already on the correct branch, keep using it -- do not create additional branches or worktrees unless explicitly requested.
- Safety: Do not delete or overwrite user data. Avoid destructive commands.
- Tests: Run `bash tests/run-all.sh` before you finish. Most tests are contract checks between two copies of one string; a red test points at the copy you have not updated. Fix the copy, not the test.
- ASCII-first: Use ASCII characters only unless the file already contains Unicode.
- Release: Plugin version lives in `.claude-plugin/plugin.json` `"version"` field. Release is handled by a private project command -- do not bump version, create tags, or publish releases manually.

## Important locations

- `.claude-plugin/plugin.json` -- Plugin manifest (name, version, skill/agent registration).
- `.claude-plugin/marketplace.json` -- Marketplace listing metadata (keywords, tags, category).
- `hooks/hooks.json` -- Hook event registration: PreToolUse (`pre-tool-use-guard.sh`, classifies a Bash command as deny/ask/silence), PreCompact (`pre-compact-handover.sh`, shapes the compaction summary), PostCompact (`post-compact-handover.sh`, saves it as a handover), SessionStart (`session-start-auto-dispatch.sh`, emits the skill routing block).
- `hooks/scripts/post-compact-handover.sh` -- PostCompact hook; writes `compact_summary` to `.claude/handovers/` and keeps the 3 newest. No model call.
- `skills/handover/SKILL.md` -- the 8 handover headings sit under a `SYNC:` comment that points at the hook script.
- `hooks/scripts/pre-compact-handover.sh` -- the same 8 headings inside `PROMPT_PREFIX`, under a `SYNC:` comment that points back. `tests/hooks/test-handover-sync-contract.sh` fails when the two lists differ.
- `skills/local-files/SKILL.md` -- the rule that keeps `.claude/plans/`, `.claude/reports/`, `.claude/specs/`, `.claude/handovers/`, `.claude/work/`, `.claude/ship/`, `.claude/flow/`, and `.claude/3d-asset/`, and the file `CLAUDE.local.md`, out of git through `.git/info/exclude`. `hooks/scripts/post-compact-handover.sh` carries its one bash copy. `tests/skills/test-local-files-contract.sh` checks that each writer on its list names the rule; `tests/hooks/test-handover-local-exclude.sh` runs the hook's copy.

## Change safety rules

- Changing the timestamp format breaks lexicographic sort ordering of existing handover files.

## Known gotchas

- The automatic handover is Claude Code only: Codex and Cursor send no summary to a compaction hook.
- `ls -1r` in the prune loop relies on filenames being timestamps for correct sort order -- non-timestamp filenames will break pruning.
- The hook silently exits 0 on any failure (no `compact_summary` in the event, a failed write) -- check handover directory contents to verify it actually ran.
