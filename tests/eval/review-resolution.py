#!/usr/bin/env python3
"""Report how many lines cited by saved /quiver:review reports changed before merge.

Usage, from the repository root: python3 tests/eval/review-resolution.py [reports-dir]
The reports dir defaults to .claude/reports. Free: reads git only, calls no model.

For each review-*.md it reads the reviewed commit from "HEAD at review", finds the
tip of the branch when it was merged (the second parent of the earliest merge on
the ancestry path that brought the reviewed commit in), and checks every cited path:line under
## Findings and ## Notes against the diff between the two.

A review of uncommitted changes records the parent commit as "HEAD at review" while
its line numbers come from the working tree, so those reports measure poorly.
For another project, run it from that project's root:
python3 ~/.claude/plugins/cache/quiver/quiver/<version>/tests/eval/review-resolution.py
"""
import os
import re
import subprocess
import sys

SEVERITIES = ["Critical", "High", "Medium", "Low"]
RESULTS = ["changed", "untouched", "file gone"]
PROXY = ("Changed means a line within 1 of the cited line was edited between the review "
         "and the merge. It counts a reformat as a fix, misses a fix made on another line, "
         "and skips squash or rebase merges.")

FINDING = re.compile(r"^\**\[([A-Z]+\d+)\]\s+\[(\w+)\]\s+\([^)]*\)\s+`?([^\s`]+?)`?\s+--")
NOTE = re.compile(r"^-\s+\[(\w+)\]\s+`?([^\s`]+?)`?\s+--")
CITE = re.compile(r"^(.+?)(?::(\d+)(?:-(\d+))?)?$")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+")


def git(*args):
    run = subprocess.run(["git"] + list(args), text=True, capture_output=True)
    return run.returncode, run.stdout.strip()


def ok(*args):
    return git(*args)[0] == 0


def sections(text):
    """Map each H2 heading to its lines, up to the next '## '."""
    out, current = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return out


def context_value(text, label):
    m = re.search(r"^-\s+\*\*%s\*\*:\s*(.*)$" % re.escape(label), text, re.M)
    return m.group(1).strip().strip("`") if m else ""


def end_point(sha, branch):
    """Tip of the branch that carried sha when it was merged, or None."""
    # Every merge on the ancestry path, oldest first: a first-parent walk from a branch
    # that later merged main in finds that update merge, whose second parent is main.
    _, merges = git("rev-list", "--merges", "--ancestry-path", "--topo-order", "--reverse", sha + "..HEAD")
    for c in merges.split():
        if ok("merge-base", "--is-ancestor", sha, c) and not ok("merge-base", "--is-ancestor", sha, c + "^1"):
            return git("rev-parse", c + "^2")[1]
    # Not merged into HEAD: fall back to the reviewed branch if it still holds the commit.
    # Any other branch that contains it (main, an unrelated branch) has an unrelated tip.
    _, names = git("branch", "--contains", sha, "--format=%(refname:short)")
    if branch not in names.split():
        return None
    return git("rev-parse", branch)[1]


def changed_ranges(sha, end, old, new):
    """Old-side line ranges touched by the diff; a pure insertion is the point a."""
    paths = [old] if old == new else [old, new]
    _, diff = git("diff", "-U0", "--no-ext-diff", "--no-color", "-M", sha, end, "--", *paths)
    ranges = []
    for line in diff.splitlines():
        m = HUNK.match(line)
        if m:
            a = int(m.group(1))
            n = 1 if m.group(2) is None else int(m.group(2))
            ranges.append((a, a) if n == 0 else (a, a + n - 1))
    return ranges


def classify(cite, statuses, sha, end, cache):
    m = CITE.match(cite)
    path = m.group(1)
    if m.group(2):
        start = int(m.group(2))
        stop = int(m.group(3) or start)
    else:  # no line cited: the whole file is the range
        start, stop = 1, float("inf")
    if path not in statuses:
        return "untouched", ""
    status, new = statuses[path]
    if status.startswith("D"):
        return "file gone", ""
    if (path, new) not in cache:
        cache[(path, new)] = changed_ranges(sha, end, path, new)
    hit = any(a <= stop + 1 and b >= start - 1 for a, b in cache[(path, new)])
    tag = " (renamed to %s)" % new if status.startswith("R") else ""
    return ("changed" if hit else "untouched"), tag


def main(argv):
    reports_dir = argv[1] if len(argv) > 1 else ".claude/reports"
    if not os.path.isdir(reports_dir):
        print("Reports directory not found: %s" % reports_dir)
        return 2
    if not ok("rev-parse", "--git-dir"):
        print("Not inside a git repository; run this from the repository root.")
        return 2

    totals = {row: dict.fromkeys(RESULTS, 0) for row in SEVERITIES + ["Notes"]}
    skipped = []
    for name in sorted(f for f in os.listdir(reports_dir) if f.startswith("review-") and f.endswith(".md")):
        with open(os.path.join(reports_dir, name)) as fh:
            text = fh.read()
        branch = context_value(text, "Branch")
        head = context_value(text, "HEAD at review").split()
        code, sha = git("rev-parse", "-q", "--verify", "--end-of-options", (head[0] if head else "") + "^{commit}")
        if code != 0 or not head:
            skipped.append((name, "review commit not found"))
            continue
        end = end_point(sha, branch)
        if not end:
            skipped.append((name, "merge point unknown (squash, rebase, or deleted branch)"))
            continue

        statuses = {}
        for line in git("diff", "--name-status", "-M", sha, end)[1].splitlines():
            parts = line.split("\t")
            statuses[parts[1]] = (parts[0], parts[-1])

        print("%s  %s  %s..%s" % (name, branch, sha[:7], end[:7]))
        sec = sections(text)
        cited = []
        for line in sec.get("Findings", []):
            m = FINDING.match(line.strip())
            if m:
                cited.append((m.group(1), m.group(2).capitalize(), m.group(3), m.group(2).capitalize()))
        for line in sec.get("Notes", []):
            m = NOTE.match(line.strip())
            if m:
                cited.append(("note", m.group(1).capitalize(), m.group(2), "Notes"))
        cache = {}
        for ident, severity, cite, row in cited:
            result, tag = classify(cite, statuses, sha, end, cache)
            if row in totals:
                totals[row][result] += 1
            print("  %-5s %-8s %-50s %s%s" % (ident, severity, cite, result, tag))
        print("")

    print("%-9s %7s %8s %10s %10s" % ("Severity", "cited", "changed", "untouched", "file gone"))
    for row in SEVERITIES + ["Notes"]:
        t = totals[row]
        print("%-9s %7d %8d %10d %10d" % (row, sum(t.values()), t["changed"], t["untouched"], t["file gone"]))
    print("")
    if skipped:
        print("Skipped reports:")
        for name, reason in skipped:
            print("  %s  %s" % (name, reason))
        print("")
    print(PROXY)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
