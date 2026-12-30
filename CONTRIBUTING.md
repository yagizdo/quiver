# Contributing to Quiver

Thanks for helping out. Quiver has one maintainer, so small, focused PRs get merged fastest. If you found a bug, open a PR. If you want to add a skill, an agent, or a hook, or change how one behaves, open an issue first so we can agree on the approach before you spend an evening on it. Every feature has to pass the admission test in `CLAUDE.md`: useful on its own, and able to feed or consume other skills.

## Setup

Quiver is prompts and bash. There is nothing to build.

```bash
git clone https://github.com/yagizdo/quiver.git
cd quiver
```

To try your changes in Claude Code without installing them, start a session with the clone as a plugin directory:

```bash
claude --plugin-dir /path/to/quiver
```

For OpenCode, `./install.sh` symlinks the clone into place, so every edit is live. The Codex CLI has its own plugin manager, and Cursor reads a Claude Code install or a clone of its own; see [Installation](README.md#installation) in the README.

## Tests

```bash
bash tests/run-all.sh
```

CI runs the same command on every PR. The tests are bash scripts under `tests/`, and most of them are contract checks: they read the real skill, agent, hook, and manifest files and fail when two copies of the same string drift apart. If you rename a heading or a frontmatter field and a test goes red, the test is pointing at the copy you have not updated yet. Fix the copy, not the test.

A new test goes at `tests/<area>/test-<name>.sh`. The runner discovers it, so nothing else needs editing. It must run under `bash` from any directory, exit 0 on pass, and exit nonzero on fail. Shared helpers are named `lib-*.sh` so the runner does not treat them as tests.

One skill does have a behaviour check: `bash tests/eval/run-review-golden.sh` runs a real `/quiver:review` over a throwaway fixture repo and grades the report against a list of regexes in `tests/eval/review-golden/expectations.txt`. Seven of them pin defects planted in the fixture diff and must match; three pin deliberate bait -- a defect outside the diff, a comprehension over a four-item constant, correct-but-odd tested code -- and must not. Two more baits are cleared only by checking the code: a README sentence the fixture's decision log requires, and a correct byte count in a code comment that a script in the fixture reproduces. They must stay out of the findings, and the grader notes whether review verification moved them to the filtered list. A sixth bait is true but minor, an unused import: it belongs under the report's notes, never its findings. It calls the API, so it costs money on every run, and that is why it is not named `test-*.sh`: `tests/run-all.sh` and CI discover tests by that glob and must never pick this one up. Run it by hand before a release, or after changing a review agent, the dispatch gates, or the model the review runs on, and put the scoreboard in the PR. If a planted defect goes unreported, say so -- that is the measurement, not a fixture to adjust until it passes.

`python3 tests/eval/review-resolution.py`, run from a repository root, is free: it reads the saved reports in `.claude/reports/` and counts, by severity, how many cited lines changed between the review and the merge, which is a proxy for how many findings were fixed rather than proof of it.

`bash tests/eval/run-stack-researcher-eval.sh` does the same for the `stack-researcher` agent: it hands the agent three pre-build questions in an empty directory and checks that each answer opens with a status heading, that Q1 gives Node's 1 MiB `maxBuffer` default, that Q2 quotes the typescript-eslint peer range the npm registry reports on the day of the run, and that Q3, which asks what a customer's own head unit build prints, comes back as `needs-measurement`. It costs money on every run; run it after any edit to `agents/research/stack-researcher.md`.

`bash tests/blender/run-asset-check.sh` is also started by hand: it runs the cases for `skills/3d-asset/check_asset.py` inside background Blender, which CI does not have. It costs nothing; run it before a merge that touches that script.

Skill behaviour has no automated tests; the contract tests only check that a skill's strings still match their copies elsewhere. Each skill carries a `TEST-PLAN.md` beside its `SKILL.md`. Run it in a real session and say in the PR what you saw.

## Code

- Skills are prompts, not scripts. The shell blocks gather data; the prose tells the model what to do with it. What a shell block may and may not contain is in the hard rules, `.claude/rules/skill-rules.md`.
- Agents are persona prompts under `agents/<category>/`. Create one by hand from an existing agent in the same category, then give it a row in `.claude/rules/agent-capability-rules.md` and the matching `disallowedTools` string -- `tests/agents/test-capability-profile-contract.sh` checks both. (The maintainer's `/create-agent` skill does the same, but it is gitignored and on their machines only; nothing tracked may depend on it.)
- A new skill or agent also needs a row in the README. `.claude/rules/readme-structure.md` says where it goes and which skills are deliberately left out.
- Hooks are bash scripts under `hooks/scripts/`, registered in `hooks/hooks.json`.
- ASCII only, unless the file already contains Unicode.
- Do not bump the version. It lives in three manifests and the README badge, and the maintainer's release script moves all four at once. `tests/manifests/test-manifest-parity.sh` fails when they disagree.
- `docs/` is gitignored. Notes that explain a PR belong in the PR description or in an issue.

## Pull requests

Branch from `master` and keep each PR to one change. The PR title usually becomes the commit subject on `master`, so write it in the imperative mood, like "Add a PreToolUse guard for destructive Bash commands". In the description, say what problem the PR solves, what changed, and how you tested it.

## AI tools

Quiver is a plugin for AI coding tools, so using one to work on it is expected. Read and understand every line before you submit it, because you are the one I will be talking to in review. Keep AI out of the git metadata: no "Generated with Claude Code" style lines in commits or PR descriptions, and no `Co-Authored-By:` trailers naming an AI tool. GitHub turns those trailers into contributor credits, and that list is for people. `AGENTS.md` and `CLAUDE.md` carry the rules a coding agent needs; point yours at them if it does not read them on its own.

Contributions are licensed under the [MIT License](LICENSE).
