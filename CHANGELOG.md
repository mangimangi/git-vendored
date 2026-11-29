# Changelog

## [0.2.3] - 2026-11-29

**A private vendor stays private, and one vendor that cannot be read no longer stops the update for every vendor.**

- **The private flag is kept.** Adding a vendor with the private flag (`--private`, `VENDORED_PRIVATE=true`, or the `update-vendored` job's `private` input) now writes `"private": true` into that vendor's registry (`.vendored/manifests/<vendor>.registry`). Before, the flag was used for that one run and then forgotten, so the next update read the vendor without the read token and the host answered "not found". Updating one existing vendor by name (or by its repo) with the private flag now sets it too, also when the vendor is already current. A repository whose private vendor lost the flag is repaired by one run of the update for that vendor with the flag: `.vendored/install <vendor> --private`, or the `update-vendored` job with `vendor=<vendor>` and `private=true`. Without the flag an existing value is kept, and an absent one stays absent. `"private": true` in `.vendored/configs/<vendor>.json` has no effect: the key belongs in the registry.
- **`install all` goes on past a vendor it cannot read.** When a vendor's version cannot be resolved (git-deps cannot read it, the tags cannot be listed, the version has no tag), the vendor cannot be fetched, or a private vendor has no read token, `all` prints the error as before plus one line saying that a "not found" answer usually means a private repository and how to mark it. It then installs every other vendor that has an update (git-vendored included), opens their pull request with `--pr`, and exits non-zero at the end, naming each vendor it could not read. The pull request body lists the skipped vendors and why (this includes a version a label refused). An update for one named vendor that cannot be read fails as before.
- The `real-install` job gains a case: the newest release, with git-semver at an older version and one vendor whose URL cannot be read. `all` to the commit under test must update git-semver and git-vendored and fail, naming the other vendor.

## 0.2.1

**0.2.0 could not be reached by the update job from a registered 0.1.0. This version can.**

In a repository where git-vendored 0.1.0 is installed and registered (it has `.vendored/manifests/git-vendored.registry`, as every tool repository does), `.vendored/install all` (the `update-vendored` job) handed over to 0.2.0, which updated the first vendor in the order and then re-executed the old `.vendored/install` still on disk: git-vendored itself stayed at 0.1.0, the vendors after the first were not updated, and git-vendored was reported as changed, at 0.1.0. An update to 0.2.1 works from an installed 0.1.0 and from an installed 0.2.0, registered or not, whatever the order of the other vendors: git-vendored ends at 0.2.1, every other vendor is installed by 0.2.1's code, and the version reported for git-vendored is the one in its manifest.

- The installer re-executes `.vendored/install` only when the install it just ran wrote that file (git-vendored updating itself), and never in a handover, where the running installer is already the target version's.
- A push to an install branch is made with `CICD_WRITE_TOKEN` (else the deprecated `VENDOR_PAT`) whenever it is set, not only when the push carries workflow files. Before, a run that found the install branch's pull request already open updated it as `github-actions[bot]`, so the pull request's checks did not run on the new head.
- The tests no longer depend on git-deps being absent: every test starts with no git-deps (none installed in the checkout, none on `PATH`) unless it asks for one it controls, and a test runs the resolution tests under a planted git-deps that fails if any test reaches it.
- The `real-install` job gains two cases: the newest release, installed and registered, updated with `all` to the commit under test; and a registered 0.1.0 updated with `all` to the newest release. Until a release with this fix exists, the second case asserts and prints the known 0.2.0 result (git-vendored left at 0.1.0).

## 0.2.0

The installer asks git-deps which version to install.

**In a repository with git-deps** (installed as the vendor `git-deps`, `.vendored/pkg/git-deps/git-deps`, or on `PATH`):

- `latest` is the newest version no publisher's label (`defect`, `eol`) rules out. Each newer version it passed over is named, with its label's reason.
- A version named with `--version` that a label rules out is refused, with the label's reason and fixing version, and nothing is changed. `--allow-labelled` installs it anyway, with a warning. It never applies to `latest`.
- `install all` goes on past a refused vendor, updates the others (and opens their pull request with `--pr`), then fails, naming each refused vendor. The `update-vendored` job never passes `--allow-labelled`.
- The handover to the target git-vendored resolves the same way, so the update never hands over to a labelled git-vendored.
- If git-deps cannot read a vendor or its labels, the install fails with git-deps's message; it does not fall back to the tags alone.
- `GIT_DEPS_OVERRIDES` installs a vendor at an unreleased branch, tag or commit, for a test. The manifest records the ref and the commit, and a warning says so. `--pr` is refused while the variable is set, in CI or not and with a write token or without (the override is the reason given, ahead of a missing `CICD_WRITE_TOKEN`).

**In a repository without git-deps**, nothing changes: versions resolve from the tags exactly as before. One warning a run says that labels were not consulted.

**What git-vendored requires of its host.** git-vendored states what it requires of its host in `git-host.requires.json` (format 1 of git-host): the `CICD_WRITE_TOKEN` secret present, and scheduled CI runs enabled, each with its reason. `install.sh` (on a bootstrap and on an upgrade) installs it at `.vendored/pkg/git-vendored/git-host.requires.json` and lists it in git-vendored's manifest, so `git-host check` finds it with `.vendored/pkg/*/git-host.requires.json`. Nothing else about git-vendored changes, and it does not depend on git-host.

## [0.2.2] - 2026-11-29

### Changed
- Every pull request runs the upgrade check (`upgrade-check`, vendored from `mangimangi/git-dev`), taken into `.vendored/configs/git-cicd.json` with an `include` line that grants it no secret and no permission. `README.md` and `AGENTS.md` describe what it proves and how to run it by hand (`.vendored/pkg/git-dev/upgrade-check`).
