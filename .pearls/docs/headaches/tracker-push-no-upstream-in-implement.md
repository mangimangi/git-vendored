# Tracker skills' git push fails in an implement session: the impl branch has no upstream

> Captured: 2026-12-01

## What was happening

Implementing epic gv-38d8 (seven children) on branch `gv-38d8/impl`. Each `/mark-issue-implemented <id> <sha>` ran `prl impl`, committed `.pearls/issues.jsonl` ("pearls: gv-38d8.N implemented"), then `git push`, which failed every time with `fatal: The current branch gv-38d8/impl has no upstream branch.` (exit 128). The skill is limited to its listed commands, so it stops and asks whether to run `git push --set-upstream origin gv-38d8/impl`. The tracker commits exist only locally.

## Headache

mark-issue-implemented and start-issue: git push fails on every call in an implement session because the impl branch has no upstream (fatal: no upstream branch); the tracker commit lands locally only, seven times this session (gv-38d8)
