# Tracker skills fail to push on a fresh branch with no upstream

> Captured: 2026-12-01

## What was happening

Solo gv-4021 on branch `gv-4021/impl`. `/create-issue-estimate`, `/mark-issue-implemented` and `/create-issue-eval` each committed `.pearls/issues.jsonl`, then `git push` failed with `fatal: The current branch gv-4021/impl has no upstream branch.` The commits stayed local until the session's final `git push -u origin gv-4021/impl`.

## Headache

Tracker skills (create-issue-estimate, mark-issue-implemented, create-issue-eval) each commit then fail to push on a fresh gv-*/impl branch with no upstream; solo has to push -u itself at the end (seen in gv-4021)
