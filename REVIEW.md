# Review Rules

- Silenced checks: report every new comment that switches a checker off for a line or a file, such as `# shellcheck disable=`, `# noqa`, `# type: ignore`, `// eslint-disable`, or `// @ts-ignore`.
- Weakened tests: report a test under `tests/` that is deleted, skipped, or left without its check, such as a removed comparison, an early `exit 0`, or `|| true` added after a check.
- Secrets and lowered limits: report a secret written into a file (a token, an API key, a password, a private key), and a limit in a check's settings changed so that the check passes more easily, such as a raised `LIMIT` in `tests/skills/test-skill-size.sh`.
