# Local git-cicd check needs a push; git-semver bump writes an auto changelog block

> Captured: 2026-11-29

## What was happening

Solo gv-b54a. Running `.vendored/pkg/git-cicd/git-cicd check` on the committed but unpushed implementation, `real-install` and `upgrade-check` failed with `fatal: remote error: upload-pack: not our ref <sha>`. Both fetch the commit under test from GitHub, so they only pass once the branch is pushed. Separately, `.vendored/pkg/git-semver/git-semver bump patch --no-commit` added a `## [0.2.3]` CHANGELOG block made from commit subjects ("create issue gv-b54a: ...", "#168"), which had to be removed by hand in favour of the written entry.

## Headache

git-cicd check locally fails real-install and upgrade-check with "upload-pack: not our ref" until the branch is pushed (they fetch the commit under test from GitHub); and git-semver bump --no-commit writes an auto CHANGELOG block from commit subjects ("create issue ...") that has to be removed by hand
