# Overrides need an install.sh that installs from VENDOR_CHECKOUT

> Captured: 2026-11-28

## What was happening

Implementing gv-47c1.3 (install a vendor at a git-deps override) and adding the
override case to `ci/real-install.sh`. The issue suggested overriding
`mangimangi/git-semver` to a commit with
`GIT_DEPS_OVERRIDES='https://github.com/mangimangi/git-semver=<sha>'`. git-semver's
`install.sh` sets `VERSION="${VENDOR_REF#v}"` and downloads each file with
`curl .../$SEMVER_REPO/v$VERSION/<path>` (or `gh api ...?ref=v$VERSION`). With
`VENDOR_REF=<sha>` it asks for `v<sha>`, which does not exist.

## Headache

Overrides install a vendor's files only if its install.sh copies from VENDOR_CHECKOUT. git-semver and git-cicd install.sh download from raw URLs at v$VERSION, and git-deps clones tag v$VERSION, so with VENDOR_REF set to a sha or branch they fetch v<sha> and fail. Because of that, the gv-47c1.3 real-install override case had to override git-vendored itself instead of git-semver. Also, git-deps matches override keys exactly, and git-vendored asks about owner/repo as https://github.com/owner/repo.git, so a key without .git matches nothing.
