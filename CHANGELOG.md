# Changelog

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
