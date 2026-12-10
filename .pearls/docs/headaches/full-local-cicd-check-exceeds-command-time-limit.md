# Full local git-cicd check exceeds the session's command time limit

> Captured: 2026-12-10

## What was happening

Solo session on gv-5bd7 (regenerate git-cicd's workflows after an install, update or removal). After `ci/test.sh` passed, `.vendored/pkg/git-cicd/git-cicd check` was run to cover every job as CI does. It was moved to the background and then killed at the background time limit partway through `real-install`.

## Headache

The full local `git-cicd check` (test plus real-install: about 7 minutes of pytest, then a networked real-install with 13 cases run twice) takes longer than a session's 10-minute foreground/background command limit, so it is killed partway through real-install. What works is running the jobs one at a time with `check --job <name> --force` and a long background timeout.

Also, `tests/bats/ci-real-install.bats` pins exact call counts (python3 calls, `gh_token=` lines, commits, extraheader lines), so every new real-install case means working out five magic numbers again.
