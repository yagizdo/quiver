#!/usr/bin/env bash
# PreCompact hook -- stdout on exit 0 becomes instructions for the compaction summary.
# hooks/scripts/post-compact-handover.sh saves that summary as the handover.

# SYNC: The 8 section headings below must match skills/handover/SKILL.md, under its
# own SYNC marker. Verified by tests/hooks/test-handover-sync-contract.sh.
PROMPT_PREFIX='Use exactly these H2 markdown headings in the summary, in this order. They set the layout only: keep everything a normal summary carries, with every user message under Summary and the current and pending work under Next Steps.
## Summary
## What Was Done
## What We Tried / Dead Ends
## Bugs & Fixes
## Key Decisions (and Why)
## Gotchas / Things to Watch Out For
## Next Steps
## Important Files Map
Write each heading exactly as above.'

printf '%s\n' "$PROMPT_PREFIX"
