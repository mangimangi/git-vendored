# Tracker skills fail to push on a branch without upstream

> Captured: 2026-11-30

## What was happening

Solo run for gv-7078 on the fresh branch `gv-7078/impl`. `/create-issue-estimate`, `/mark-issue-implemented` and `/create-issue-eval` each committed `.pearls/issues.jsonl` and then failed on `git push` with `fatal: The current branch gv-7078/impl has no upstream branch.` (exit 128).

## Headache

The tracker skills (create-issue-estimate, mark-issue-implemented, create-issue-eval) commit and then fail on `git push`, because a fresh solo branch has no upstream yet, so each one reports a push failure. They should either push with `--set-upstream` or skip the push when the branch has no upstream.
