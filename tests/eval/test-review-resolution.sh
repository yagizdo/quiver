#!/usr/bin/env bash
# Build a throwaway repo with a reviewed branch, its fix commit, its merge, and a
# later commit on main; then check what tests/eval/review-resolution.py reports.
set -euo pipefail

python3 - "$(cd "$(dirname "$0")" && pwd)/review-resolution.py" <<'PY'
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

script = sys.argv.pop()

ENV = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

PROXY = ("Changed means a line within 1 of the cited line was edited between the review "
         "and the merge. It counts a reformat as a fix, misses a fix made on another line, "
         "and skips squash or rebase merges.")


def numbered(name, count):
    return "".join("%s line %d\n" % (name, i) for i in range(1, count + 1))


def edit_line(path, lineno, text):
    lines = path.read_text().splitlines(True)
    lines[lineno - 1] = text + "\n"
    path.write_text("".join(lines))


def report(branch, sha):
    return """# Code Review Report

## Review Context
- **Branch**: %s
- **HEAD at review**: %s

## Findings

### High
[H1] [HIGH] (logic-reviewer) a.py:5 -- edited before merge
### Medium
**[M1] [Medium] (logic-reviewer) a.py:15 -- edited on main after the merge only**
### Low
[L1] [LOW] (waste-detector) b.py:3 -- file deleted before merge
[L2] [LOW] (logic-reviewer) c.py:4 -- file renamed and line edited
[L3] [LOW] (logic-reviewer) d.py:2 -- never touched

## Notes
- [Low] a.py:6 -- comment is stale

## Verdict
Approve.
""" % (branch, sha)


class ReviewResolutionTest(unittest.TestCase):
    def test_resolution_against_merge_tip(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            reports = Path(tmp) / "reports"
            reports.mkdir()

            def git(*args):
                return subprocess.run(["git", "-C", str(repo)] + list(args), env=ENV,
                                      check=True, text=True, capture_output=True).stdout.strip()

            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], env=ENV, check=True)
            git("config", "user.name", "Quiver Eval")
            git("config", "user.email", "eval@example.invalid")
            git("config", "commit.gpgsign", "false")
            for name in ("a", "b", "c", "d"):
                (repo / (name + ".py")).write_text(numbered(name, 20))
            git("add", "-A")
            git("commit", "-q", "-m", "base")
            base = git("rev-parse", "--short=7", "HEAD")

            git("checkout", "-q", "-b", "feat")
            edit_line(repo / "a.py", 10, "a line 10 feature")
            git("commit", "-q", "-am", "feature")
            reviewed = git("rev-parse", "--short=7", "HEAD")

            edit_line(repo / "a.py", 5, "a line 5 fixed")
            git("rm", "-q", "b.py")
            git("mv", "c.py", "c2.py")
            edit_line(repo / "c2.py", 4, "c line 4 fixed")
            git("add", "-A")
            git("commit", "-q", "-m", "fix review findings")

            git("checkout", "-q", "main")
            git("merge", "-q", "--no-ff", "-m", "merge feat", "feat")
            edit_line(repo / "a.py", 15, "a line 15 later on main")
            git("commit", "-q", "-am", "later main change")

            (reports / "review-2026-01-01_00-00-00.md").write_text(report("feat", reviewed))
            (reports / "review-2026-01-02_00-00-00.md").write_text(report("gone", "0000000"))
            # A mainline commit reviewed on a branch that no longer exists: no merge brought
            # it in, and the branches that contain it are not the reviewed branch.
            (reports / "review-2026-01-03_00-00-00.md").write_text(report("deleted-branch", base))

            run = subprocess.run(["python3", script, str(reports)], cwd=str(repo), env=ENV,
                                 text=True, capture_output=True)
            out = run.stdout

            # Run again from a branch cut before the merge that later took main in: its
            # only first-parent merge is that update, whose second parent is main's tip.
            git("checkout", "-q", "-b", "feat2", base)
            (repo / "e.py").write_text(numbered("e", 3))
            git("add", "e.py")
            git("commit", "-q", "-m", "feat2 work")
            git("merge", "-q", "--no-ff", "-m", "merge main into feat2", "main")
            run2 = subprocess.run(["python3", script, str(reports)], cwd=str(repo), env=ENV,
                                  text=True, capture_output=True)
            self.assertEqual(run2.returncode, 0, run2.stdout + run2.stderr)
            self.assertRegex(run2.stdout, r"M1\s+Medium\s+a\.py:15\s+untouched")
            self.assertEqual(run.returncode, 0, out + run.stderr)

            self.assertRegex(out, r"H1\s+High\s+a\.py:5\s+changed")
            # The end point is the merged branch tip, not HEAD: main's later edit is not counted.
            self.assertRegex(out, r"M1\s+Medium\s+a\.py:15\s+untouched")
            self.assertRegex(out, r"L1\s+Low\s+b\.py:3\s+file gone")
            # git diff --name-status limited to the old path loses rename detection and reports
            # the file deleted, so the script reads statuses for the whole diff first.
            self.assertRegex(out, r"L2\s+Low\s+c\.py:4\s+changed \(renamed to c2\.py\)")
            self.assertRegex(out, r"L3\s+Low\s+d\.py:2\s+untouched")
            self.assertRegex(out, r"note\s+Low\s+a\.py:6\s+changed")
            self.assertRegex(out, r"review-2026-01-02_00-00-00\.md\s+review commit not found")
            self.assertRegex(out, r"review-2026-01-03_00-00-00\.md\s+merge point unknown")
            self.assertIn(PROXY, out)

    def test_missing_reports_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run(["python3", script, str(Path(tmp) / "none")], cwd=tmp,
                                 env=ENV, text=True, capture_output=True)
            self.assertEqual(run.returncode, 2, run.stdout + run.stderr)


unittest.main()
PY
