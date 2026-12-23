# Agent Capability Rules

Hard rules and learned lessons for the capability contract carried by every file under `agents/`: which tools an agent is denied, how much reasoning budget it gets, and how the two stay in sync with `tests/agents/test-capability-profile-contract.sh`.

For skill authoring rules, see `skill-rules.md`. For review-agent discipline, see `review-agent-rules.md`. For CLI overlay rules, see `cli-overlay-rules.md`.

**Scope:** The contract is enforced at runtime on Claude Code only. `.cursor-plugin/plugin.json` registers all 22 agents -- parity with the Claude manifest is asserted by `tests/manifests/test-manifest-parity.sh` -- and `.codex-plugin/plugin.json` registers none, so on that CLI the `disallowedTools` and `effort` fields are documentation rather than enforcement. This is a coverage limitation of the overlays, not a violation of the contract -- the same values ship to every CLI, and no overlay forks them. The verifier checks text, not behavior: it proves the frontmatter matches the assignment, not that the runtime honored it. Behavioral confirmation is a manual `/quiver:review --deep` transcript read.

The verifier runs in CI. `.github/workflows/tests.yml` calls `tests/run-all.sh` on every pull request and on every push to `master`, and the runner discovers this test along with the rest of `tests/`. It also stays directly invocable on its own: `bash tests/agents/test-capability-profile-contract.sh`. CI is the enforcement point; no PostToolUse hook is needed for it.

---

## Hard Rules

Non-negotiable. Every agent file must satisfy all of these, and the verifier fails the tree when one is broken.

**CP1. Every agent declares a profile.** Every file under `agents/` appears in the `## Assignments` table below with a profile and an effort tier. An agent absent from the table fails the verifier, and a table row with no matching agent file fails it too.

**CP2. The canonical string is copied verbatim.** The `disallowedTools` value in an agent's frontmatter is byte-identical to its profile's canonical string in the `## Profiles` table, after quote-stripping and comma-whitespace normalization. The string lives in two places by construction; the verifier is what keeps the copies honest.

**CP3. Denylist only, never an allowlist.** Agents set `disallowedTools`, never `tools`. An allowlist that names an unavailable tool is a launch failure, and `disallowedTools` emptying a `tools` list launches a subagent with zero tools and no refusal from Claude Code.

**CP4. No `mcp__` pattern in any profile.** context7 and codegraph are load-bearing for 10 agents, and a bare `mcp__*` entry in `disallowedTools` removes every MCP tool from every server. Server-scoped denial (`mcp__<server>` or `mcp__<server>__*`) does work and leaves other servers intact, but no current profile needs it -- add one deliberately if that changes, never as a blanket pattern.

**CP5. Field spelling is per artifact type.** Agents use camelCase `disallowedTools`. Skills use kebab-case `disallowed-tools`. A wrong-case key produces no warning, no error, and applies no restriction. Never document the two as one string.

Measured on Claude Code 2.1.233: `claude plugin validate ./ --strict` does not inspect agent markdown frontmatter. With `disallowedTools` deliberately misspelled as kebab-case `disallowed-tools` in `agents/workflow/plan-reviewer.md`, validate passed in both modes -- marketplace-manifest mode (chosen when `.claude-plugin/marketplace.json` is present) and plugin-manifest mode. It reports on the JSON manifest only. `tests/agents/test-capability-profile-contract.sh` is therefore the sole gate against this trap, and it catches the kebab-case spelling by reporting the camelCase field as absent.

**CP6. Value format is a comma-separated string.** YAML list form is documented for the `--agents` JSON flag and the SDK, not for agent markdown frontmatter. Use `Edit, Write, NotebookEdit` -- unquoted, one space after each comma.

**CP7. `effort` is per agent, never per profile.** Profiles carry the tool contract only. Folding budget into the profile forces profile proliferation (`read-only-cheap`, `read-only-expensive`) the moment one agent needs different tuning. `disallowedTools` has a right answer per profile; `effort` is per-agent tuning with no right answer.

**CP8. `maxTurns` is banned on any agent whose output feeds a synthesis step.** An agent that hits the cap terminates with result subtype `error_max_turns` and returns no text at all, not a partial report. A synthesizer cannot distinguish that from a legitimate zero-findings result. This covers every current Quiver agent.

**CP9. `disallowedTools` resolves before `tools`.** If a future agent sets both, the deny list is applied first and the allow list resolves against what remains. A tool named in both is removed.

---

## Profiles

| Profile | Canonical `disallowedTools` |
|---------|------------------------------|
| `read-only` | `Edit, Write, NotebookEdit, AskUserQuestion, WebSearch, WebFetch, Skill` |
| `read-only-web` | `Edit, Write, NotebookEdit, AskUserQuestion, Skill` |
| `adapter` | `AskUserQuestion, WebSearch, WebFetch, Skill` |
| `worktree-write` | `AskUserQuestion, WebSearch, WebFetch, Skill` |

`read-only` reads code and git history and emits findings. It has no reason to modify files, prompt the user from a subagent, or reach the network. context7 and codegraph stay available because they are MCP tools, not web tools, and CP4 keeps them out of every denylist.

`read-only-web` is `read-only` with `WebSearch` and `WebFetch` restored. It has two members. `best-practices-researcher` validates library versions against upstream release notes that context7 does not always carry. `stack-researcher` answers open technical questions before code exists, from current docs and registries: every answer quotes a versioned doc page, a registry entry, or source at a release tag, and context7 counts only as a lead for it. `WebSearch` is how it finds a page it cannot already name, and `WebFetch` is how it reads one.

`adapter` belongs to `codex-code-reviewer`, which shells out to the Codex CLI and persists the wrapped reviewer's raw output. It is the only agent that writes outside a worktree, and it writes a transcript, not source.

`worktree-write` belongs to `finding-verifier`, which settles one review finding by running a scratch check or mutating the cited line. It writes only inside its own worktree: its frontmatter sets `isolation: worktree`, it compares the absolute `git rev-parse --git-dir` with `--git-common-dir` before any write and stays read-only when the two are equal, and it restores every edit before it returns. The string matches `adapter` on purpose. It is a separate profile because the two agents write for different reasons, and a change to one must not move the other.

`Bash` stays in all four profiles. Frontmatter denies tools by name and cannot scope a command pattern, and read-only agents need `git diff`, `git log`, and `git blame`. `AskUserQuestion` is denied everywhere because a subagent that tries to prompt the user stalls instead of returning a result.

---

## Assignments

Effort tiers: `low` = mechanical lookup or single-pass parsing with no hypothesis and no branching. `medium` = one analysis pass over a bounded input where conclusions follow from what was read. `high` = multiple competing hypotheses, adversarial construction, or cross-file reasoning that must hold together.

| Agent | Profile | Effort |
|-------|---------|--------|
| `waste-detector` | `read-only` | `medium` |
| `security-audit` | `read-only` | `high` |
| `architecture-strategist` | `read-only` | `high` |
| `developer-experience-auditor` | `read-only` | `medium` |
| `logic-reviewer` | `read-only` | `high` |
| `test-reviewer` | `read-only` | `medium` |
| `stress-tester` | `read-only` | `high` |
| `codex-code-reviewer` | `adapter` | `medium` |
| `finding-verifier` | `worktree-write` | `high` |
| `report-checker` | `read-only` | `medium` |
| `senior-reviewer` | `read-only` | `high` |
| `best-practices-researcher` | `read-only-web` | `medium` |
| `stack-researcher` | `read-only-web` | `medium` |
| `project-context-analyst` | `read-only` | `medium` |
| `code-navigator` | `read-only` | `medium` |
| `code-locator` | `read-only` | `low` |
| `code-tracer` | `read-only` | `medium` |
| `log-analyzer` | `read-only` | `low` |
| `regression-finder` | `read-only` | `medium` |
| `environment-checker` | `read-only` | `medium` |
| `fix-reviewer` | `read-only` | `medium` |
| `plan-reviewer` | `read-only` | `medium` |

---

## Learned Lessons

**LC1. `Agent` is deliberately in no denylist.**
Every profile leaves the `Agent` tool available, so a subagent can spawn subagents of its own (measured on Claude Code 2.1.258: depth 3 below main, 20 concurrent per session). The obvious hardening is to add `Agent` to `read-only`, on the theory that a deep-mode review of ten agents each fanning out would hit the concurrency cap and multiply cost. Measured 2026-09-06 across 109 review-agent transcripts in the maintainer's local session logs: 3 calls to `Agent`, all inside one review of the 31-file capability-contract change, each a single spawn of `claude-code-guide` to verify agent frontmatter semantics against the official docs. No reviewer spawned a reviewer, no run touched the cap, and the worst observed concurrency was 13. The shape is a route around the profile's web denial, not a fan-out, and it appeared only because the code under review was Claude Code plugin configuration -- a case context7 does not cover and a normal project never presents. Those three spawns produced verified citations where the alternative was a guess, which is what RA8 asks for. Denying `Agent` would also reach every `read-only` member at once, closing legitimate delegation such as `code-navigator` handing a locate query to `code-locator`, for a problem measured at zero.
*Prevention:* Do not add `Agent` to a profile on the fan-out argument without a new measurement. Re-open this when a review transcript shows a reviewer spawning more than one subagent, a reviewer spawning another review agent, or the string `Concurrent subagent limit reached`. The measurement is a grep for `"name":"Agent"` over the `agent-*.jsonl` files in the project's transcript directory, split by whether the file's first message carries a `## Diff Manifest`. Add `LC2`, `LC3`, ... as issues surface, following the `*Prevention:*` format used in the other rules files.

**LC2. `Skill` is denied in every profile.**
Each agent started with a list of every installed skill, about 9,500 first-turn tokens on Opus 5.6 on a machine with about 130 skills (one `/quiver:review` run compared with two before the change, Claude Code 2.1.355, 2026-12-23), and Quiver agents called `Skill` 0 times in 298 recorded runs. Denying the tool removes the list. A file read of a `SKILL.md` is not a `Skill` call and still works. The saving follows the number of installed skills, so it is small on a plain install.
*Prevention:* Reopen this when an agent needs to invoke a skill. Give that agent its own profile without `Skill`; do not drop it from a shared profile.
