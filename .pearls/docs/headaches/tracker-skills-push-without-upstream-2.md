# Tracker skills push to a branch that has no upstream

> Captured: 2026-11-28

## What was happening

During `/solo gv-7c03` on the new local branch `gv-7c03/impl`, each of `/create-issue-estimate`, `/mark-issue-implemented` and `/create-issue-eval` committed its `.pearls/issues.jsonl` change and then ran a plain `git push`. It failed with `fatal: The current branch gv-7c03/impl has no upstream branch.` (exit 128), and the skill reported it as a failure. The branch was pushed later with `git push -u` before the PR was opened.

## Headache

The tracker skills (create-issue-estimate, mark-issue-implemented, create-issue-eval) each run a plain `git push` on a solo branch that has no upstream yet. The push fails and the skill reports a failure. Either solo should set the upstream early, or the skills should push with `--set-upstream`.
