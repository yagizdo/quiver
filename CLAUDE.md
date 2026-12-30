# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository. Setup, tests, and PR expectations for contributors are in `CONTRIBUTING.md`; `AGENTS.md` is the short form for other coding agents. Keep the three in agreement.

# Quiver

Composable development lifecycle plugin for AI coding CLIs. Expert tools for every development moment -- independently useful, optionally combined.
Dependencies: `bash`, `claude` CLI.

## Architecture

- **Manifests** -- `.claude-plugin/` (`plugin.json`, `marketplace.json`) is canonical; `.cursor-plugin/`, `.codex-plugin/`, and `.opencode/` are overlays.
- **`skills/`** -- 26 skill directories, each with `SKILL.md` and `TEST-PLAN.md`. A `SKILL.md` is a self-contained prompt; the reference files that `work` and `review` keep beside theirs are read at the step that needs them. Its `name` field doubles as the slash invocation.
- **Reference skills** -- `verification`, `tdd`, `code-navigation`, `local-files`, and `shared-steps` are read by other skills, never invoked. The non-prompt code in `skills/` is `server.py` in `visual-companion` and `check_asset.py` in `3d-asset`.
- **Skills that call skills** -- `/quiver:ship` runs phase after phase through `/work` and `quiver:review` and opens no pull request. `/quiver:flow` carries one piece of work across sessions through `/work`, `quiver:review`, `/commit`, and `/create-pr`, and reads parts of `/plan` by path. Both read `shared-steps`.
- **`agents/`** -- 16 agent definitions in `review/`, `research/`, `debug/`, and `workflow/`: persona prompts spawned as subagents.
- **`hooks/`** -- `hooks.json` registers four hooks, implemented in `scripts/`: PreToolUse (destructive command guard), PreCompact and PostCompact (handover), SessionStart (skill routing block).
- **`install.sh`** -- symlinks a clone into runtimes with no plugin manager. It stays at the repo root, because `.gitignore` drops `/scripts/`.
- **External MCP** -- Context7 (`plugin.json` > `mcpServers`) gives review agents current library docs.
- **Where Quiver writes** in a user's project (`.claude/` directories and how they stay out of git): `skills/local-files/SKILL.md`.

## Rules

Read the file before the work it covers.

- `.claude/rules/skill-rules.md` -- before designing, writing, or changing a skill, or describing what another skill, agent, or hook does.
- `.claude/rules/review-agent-rules.md` -- before adding or changing an agent that `/quiver:review` dispatches, or its dispatch gates.
- `.claude/rules/cli-overlay-rules.md` -- before adding or changing support for another CLI, or working around one CLI's limits in shared files.
- `.claude/rules/agent-capability-rules.md` -- before adding an agent, changing its tools or effort, or relying on what an agent can use. It does not load by itself until a matching file is read.
- `.claude/rules/readme-structure.md` -- before changing the README or adding anything it lists. It does not load by itself until a matching file is read.
- Read `REVIEW.md` before writing code, and do not loosen it to make a change pass.

## Development Standards

### Feature Admission Test

Every proposed feature must pass both conditions before design begins:

1. **Standalone:** It must be useful when invoked in isolation, without any other Quiver skill having been run.
2. **Composable:** It must accept input from other skills and/or produce output that other skills can consume.

If a feature only works inside a pipeline (requires prior skill X to have run), redesign it to accept equivalent input from any source. If it produces no output that other skills can use and accepts no input from them, it is a utility -- still valid, but verify it belongs in Quiver rather than in the user's project.

### Adding a Skill

- The hard rules in `.claude/rules/skill-rules.md` apply, shell blocks included.
- `skills/<name>/TEST-PLAN.md` is the merge gate. It holds five parts (Trigger / Setup / Expected behavior / Verification checklist / Known gotchas) under `# Test Plan -- /<name>`.
- The six skills that are not slash-invoked (`code-navigation`, `tdd`, `verification`, `visual-companion`, `local-files`, `shared-steps`) drop the slash in that heading and are left out of user-facing docs.

### Adding an Agent

- Create `agents/<category>/<name>.md` from an existing agent in the same category, with `name`, `description`, and `model` in the frontmatter.
- Register the file in the `agents` array of both `.claude-plugin/plugin.json` and `.cursor-plugin/plugin.json`.
- Give it a capability profile, an effort tier, and a row in the assignments table of `.claude/rules/agent-capability-rules.md`.
- If it searches the codebase beyond files it already knows, include the Code Navigation Strategy block from `skills/code-navigation/SKILL.md`; the dispatching skill passes `lsp_available`.
- If `/quiver:review` dispatches it, follow `.claude/rules/review-agent-rules.md`, its dispatch gate table included.

### Adding or Modifying a Hook

- Register the event in `hooks/hooks.json` with `"type": "command"`; the script goes in `hooks/scripts/`.
- Use `$CLAUDE_PROJECT_DIR` (falls back to `pwd`) for the project root. `$CLAUDE_PLUGIN_ROOT` works in hooks; for skill and agent text see R4 in `.claude/rules/skill-rules.md`.
- Run `bash -n` on a hook script you edit.

### Invariants

- **Retention policy** -- exactly the 3 most recent handovers in `.claude/handovers/` are kept; the handover skill and `hooks/scripts/post-compact-handover.sh` prune independently.
- **Timestamp format** -- filenames use `date '+%Y-%m-%d_%H-%M-%S'`, which sorts lexicographically.
- **Handover headings** -- the 8 headings in `skills/handover/SKILL.md` and in `hooks/scripts/pre-compact-handover.sh` stay identical.

## Testing

- **All tests** -- `bash tests/run-all.sh` runs every `tests/**/test-*.sh`; CI runs the same on pull requests and on pushes to `master`.
- **Asset check** (free, needs Blender) -- `bash tests/blender/run-asset-check.sh`: before a merge that touches `skills/3d-asset/check_asset.py`. CI does not run it.
- **A new test** goes at `tests/<area>/test-<name>.sh` and is found with no other edit. It runs under `bash` from any directory and exits nonzero on failure; a shared helper is named `lib-*.sh`.
- **What a test protects** is in its header comment; most are contract checks between two copies of one string. Fix the copy, not the test.
- **A new reader or writer of a shared string** goes into that string's contract test in the same change. A consumer the test does not list is one a rename silently skips.
- **Skill behavior** has no automated test: run the skill in a session and follow its `TEST-PLAN.md`.
- **Review eval (costs money)** -- `bash tests/eval/run-review-golden.sh`: before a release and after any change to the review agents, the dispatch gates, or the model the review runs on.
- **Stack researcher eval (costs money)** -- `bash tests/eval/run-stack-researcher-eval.sh`: after any edit to `agents/research/stack-researcher.md`.
- **Review resolution rate (free)** -- `python3 tests/eval/review-resolution.py` reads saved reports and counts how many cited lines changed before the merge.

## Known Gotchas

- Write `/quiver:review`, `/quiver:design`, `/quiver:ship`, and `/quiver:flow` namespaced wherever a user is told what to type. Measured on Claude Code 2.1.267, bare `/review` runs the bundled reviewer and bare `/design` runs Claude Design; a bundled `/ship` commits, pushes, and opens a pull request (from its docs; what bare `/ship` runs beside this plugin is not measured). The other 18 skill names of that time collided with nothing. `flow` is namespaced for consistency. Renaming was declined. Overlay docs (`.opencode/`, `.codex-plugin/`) keep the bare names, and a test parses them as skill names.
- `.gitignore` ignores `docs/` at any depth, so a test under `tests/docs/` never reaches CI. Check `git check-ignore` before adding a directory.
- The PreToolUse guard catches accidents. It is not a security boundary; read the comments in `hooks/scripts/pre-tool-use-guard.sh` before editing its classifier.
- These shared strings break with no error on a rename: `## Global Constraints` (`plan`, `work` and its orchestrator, `review`, `ship`), and `**Provides:**` and `blockedBy` (written by `plan`, `blockedBy` also by `ship`; read by the orchestrator).
- `/quiver:review` reads a project's `REVIEW.md` from the base branch on purpose, so a branch cannot loosen its own review. An edit takes effect after it merges.
