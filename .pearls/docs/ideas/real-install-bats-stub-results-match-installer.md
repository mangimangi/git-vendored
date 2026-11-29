# real-install bats stubs should produce the installer's real results output

> Captured: 2026-11-29

## Context

While evaluating epic gv-4842, an in-session run of `ci/real-install.sh` on f5cd684 failed in case `legacy`. The second `all` runs under the override, and git-vendored is already at it. The real installer leaves an unchanged vendor out of `results=` (`output_results` in `templates/install`), so `expect_gv` read an empty report (defect gv-4842.6). `tests/bats/ci-real-install.bats` passed because its stubbed installer always reports git-vendored.

## Idea

ci-real-install.bats stubs should derive the installer's result output from templates/install (output_results only lists changed vendors), so a stub-vs-real mismatch like gv-4842.6 fails bats instead of only the networked real-install run
