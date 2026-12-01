# Package-vendor follow-ups from gv-38d8 eval

> Captured: 2026-12-01

## Context

Eval pass of epic gv-38d8 (git-vendored installs a package of a repository by name; two protection defects closed). All seven children (gv-38d8.1 to .7, commits 7744630, be69471, dbade30, 5095b24, 763a12e, 211a31e, 79f370a on `gv-38d8/impl`) scored above every threshold and closed. The full local `git-cicd check --setup` passed: 1274 pytest, 100% coverage, 288 bats, real-install including the four package cases, and upgrade-check. The review still found these minor issues. None of them pulled a score below its threshold.

## Idea

Package-vendor follow-ups from gv-38d8 eval:

1. **`override_version` records a root tag as a package version** (`templates/install` around line 3756). A URL override at a root tag `vX.Y.Z` records the bare `X.Y.Z` for a package vendor too, so the version comes from the wrong series. When a real `<pkg>/vX.Y.Z` lands later, it is skipped as "already at". Fix: only `<pkg>/vX.Y.Z` should record a bare version for a package vendor; record any other ref as given. `tests/test_packages.py:262` currently asserts the opposite.
2. **`refresh_registry` can silently drop `package`.** It keeps `package` only when the shipped `_vendor.repo` is exactly the same string as the registered repo. A spelling variant (an `https://` URL against `owner/repo`) drops it without a word. Compare with `_repo_key` instead.
3. **The `VENDOR_PAT` old-name notice can print twice in one run.** It is keyed on `(old, new)`, so a run can print it once for `CICD_WRITE_TOKEN` and again for `CICD_READ_TOKEN`. The rule is at most once per name.
4. **The labels old-name notice names only the first vendor** that still publishes `git-deps.labels.json`, because it is said once per process.
5. **real-install `case_package` checks less than it claims.** It runs `.vendored/check` only on the update and remove commits, never on the add commit, and never on a branch where the check should fail, so the check could pass vacuously. Its removal assertions also skip `.vendored/pkg/a/` and `.post-installed`.
6. **The `<name>/deps.json`-first lookup has no test.** The test named for "deps_and_schema" checks only the schema.
7. **Wording leftovers.** README still says "deprecated `VENDOR_PAT`" (around lines 179 and 215) and "a component's tags" (line 132). A stale multi-vendor auto-merge bullet from 0.3.1 is still under CHANGELOG `[Unreleased]`.
