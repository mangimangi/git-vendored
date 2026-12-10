# Changelog

## [0.4.1] - 2026-12-10

### Fixed
- gv-5bd7: **An install, update or removal regenerates git-cicd's workflows when git-cicd is installed.** After the run's installs (or a removal), and before the commit `--pr` makes, `.vendored/install` and `.vendored/remove` run `.vendored/pkg/git-cicd/git-cicd generate` from the repository's root when `.vendored/pkg/git-cicd/git-cicd` and `.vendored/configs/git-cicd.json` exist, so a vendor's changed jobs file no longer leaves the pull request with stale `.github/workflows/git-cicd-*.yml` and a failing verdict (git-vendored 0.4.0's install pull requests did). One line says which workflows changed, or that none did; it is not run again when git-cicd's own installer was the last to run; without git-cicd nothing is run or said. A failing generate is printed with its reason on stderr, the pull request is still opened with a section saying why, and the run exits non-zero. An update from an older git-vendored ends regenerated too, since it hands over to this installer (proved by the new `real-install` cases `regenerate`, from 0.3.3, and `regenerate-control`).
- gv-8c5a: **The vendor check allows a change to a registry's repository-owned fields again.** Since 0.4.0 `.vendored/check` rejected any change to `.vendored/manifests/<vendor>.registry` outside the vendor's install branch, so an owner's pull request setting `"automerge": true` (the documented way) failed. Now such a change is a violation only when a vendor-owned field differs from the base (`repo`, `package`, `install_branch`, `protected`, `allowed`, `dogfood`, `support`, read from the installer's own definition; a field in neither set counts as vendor-owned), or when the registry is not valid JSON or is deleted; the message names the file and the fields. `private`, `automerge` and `dependency_mode` may change; `allowed` and `install_branch` are still read from the base, and `.deps` and `.post-installed` stay protected (proved by the new `real-install` case `registry`).

## [0.4.0] - 2026-12-01

### Changed
- gv-38d8: git-vendored installs a package of a repository by name; two protection defects closed (the entries under [Unreleased], "For vendor authors" and "For repository owners")

## [0.3.3] - 2026-11-30

### Changed
- gv-7078: take update-vendored and remove-vendored from the installed git-vendored (#186)
- chore: install git-cicd v0.5.1, git-vendored v0.3.2 (#185)
- chore: remove git-deps (#184)

## [0.3.2] - 2026-11-29

### Changed
- gv-e1e6: owner's tools merge on green; manual remove-vendored job; update-vendored started, not scheduled (#181)
- chore: install git-dev v0.2.0, git-vendored v0.3.1 (#180)

### Added
- gv-2792: **git-vendored ships its `update-vendored` and `remove-vendored` jobs.** `install.sh` installs `.vendored/pkg/git-vendored/jobs.json` (two jobs written as in a git-cicd config, both started, never scheduled, on `main`, each asking for `CICD_WRITE_TOKEN` only) and their step scripts `update-vendored.sh` and `remove-vendored.sh`, lists them in the manifest and so protects them. A repository that uses git-cicd takes the jobs with one include line instead of writing and keeping its own `ci/` scripts in step (README, "The jobs git-vendored ships"); one that wants its own schedule declares its own job with the shipped script as its step. Nothing in `.vendored/install` or `.vendored/remove` reads them, and a repository without git-cicd ignores them. A test validates `jobs.json` with git-cicd's own validation as an included file. This repository keeps its own `ci/update-vendored.sh`, `ci/remove-vendored.sh` and jobs until a release that ships them is installed here.

## [0.3.1] - 2026-11-29

### Changed
- gv-f46b: a multi-vendor update PR requests auto-merge when every changed vendor allows it (#178)
- chore: install git-cicd v0.5.0, git-semver v0.5.1, git-vendored v0.3.0 (#177)

## [Unreleased]

### For vendor authors

- gv-38d8.1: **A vendor can be a package of a repository.** A registry carries a new vendor-owned field `package` beside `repo` (absent for a repository's root vendor). A `_vendor` block that ships `package` (or another `repo`) is taken on update like any vendor-owned field, so a vendor can move to being a package of another repository through an ordinary update; a block that names the same `repo` and no `package` keeps the one registered.

- gv-38d8.2: **A package is released by its own tags, `<name>/vX.Y.Z`, and labelled by them.** For a package vendor every version question uses its series: `latest` is the highest `<name>/vX.Y.Z` no label rules out, `--version X` (or `vX`) is the tag `<name>/vX`, `.vendored/manifests/<vendor>.version` records the bare `X.Y.Z`, and messages print the full tag. The root series still leaves out tags that contain `/`. A label keyed `<name>/vX.Y.Z` rules out that package's version only; a root key (`vX.Y.Z`) never applies to a package, nor a package's key to the root.

- gv-38d8.3: **A package is installed by `<name>/install.sh`.** For package `<name>` the installer is `<name>/install.sh`, run with `VENDOR_CHECKOUT` the repository's root, the new `VENDOR_PACKAGE=<name>` and `VENDOR_REF` the full tag `<name>/vX.Y.Z`; a root vendor's installer runs with `VENDOR_PACKAGE` removed from its environment. `fetch_file` and `fetch_dir` of the helper library resolve a relative path under `<name>/` when `VENDOR_PACKAGE` is set (in the checkout and in the API fallback, which passes the full tag as the ref), so a package's installer is written as a root one is. `<name>/deps.json` and `<name>/templates/config.schema` are read before the root ones. A `deps.json` entry may name a package (`"package"`, or `repo` typed as `owner/repo:package`); `--deps=install` installs it under the entry's name. README "Vendor Contract" describes packages and no longer says a component's tags are ignored.

- gv-38d8.4: **Publish labels as `release-labels.json`.** The installer reads a vendor's labels from `release-labels.json` at the root of its default branch. For one release the old name `git-deps.labels.json` (what git-semver writes today) is still read when `release-labels.json` is not there, and the install says once on stderr that it is the old name; when both are there only `release-labels.json` is read. Messages about labels name the file read.

- gv-38d8.5: **Check a package with `validate owner/repo:package`** before releasing it: it resolves the package's own series, finds `<name>/install.sh` and dry-runs it with `VENDOR_PACKAGE=<name>` and `VENDOR_REF=<name>/vX.Y.Z`, as an install does.

### For repository owners

- gv-38d8.1: **A vendor is addressed as `owner/repo:package`.** `owner/repo:package` (or `<url>:package`) names one package of a repository; `owner/repo` (or a URL) still names the repository's root vendor. The package is what follows a colon after the last `/`, so `git@github.com:owner/repo:package` and `https://host/owner/repo.git:package` parse and `git@github.com:owner/repo` has no package. A package name is `[A-Za-z0-9][A-Za-z0-9._-]*`; anything else after that colon is refused. The address form is only how a vendor is typed (the command line, the `vendor` input of `update-vendored`); the registry stores `repo` and `package`. A package vendor's default name is the package's. Two packages of one repository, or a package and the root vendor, are separate vendors; the same package added again under another `--name` is refused, naming both. `.vendored/feedback` shows a vendor's package.

- gv-38d8.2: **An override keyed by a repository covers every package installed from it.** A `VENDORED_OVERRIDES` (or `GIT_DEPS_OVERRIDES`) key naming a repository's URL (or owner/repo) installs its root vendor and each of its package vendors at the one ref; a key naming a vendor, or `<repo>:<package>`, covers only that vendor. An override ref that is a package's tag (`<name>/vX.Y.Z`) records the bare `X.Y.Z`.

- gv-38d8.3: **`owner/repo` on a repository that releases only packages lists them.** Naming a repository with no root `install.sh` whose tags hold package series (`<name>/vX.Y.Z`, read with git) installs nothing and prints each package as `.vendored/install owner/repo:<name>`. A package vendor is updated and removed (`.vendored/remove <name>`, `--pr`) by its vendor name like any vendor.

- gv-38d8.4: **New names `VENDORED_OVERRIDES` and `CICD_READ_TOKEN`; the old names still read, with a notice.** The override variable is `VENDORED_OVERRIDES`; `GIT_DEPS_OVERRIDES` is still read when it has no value, and `--pr` is refused while either is set (the message names each one set). The token that reads private vendors is `CICD_READ_TOKEN` (then `CICD_WRITE_TOKEN`); `VENDOR_PAT` is still read after them. Whenever an old name is the one used, one line on stderr (once per run) names the new one; when both are set the new one wins. **One token order everywhere** (README, "Which token does what"): a private vendor is read with `CICD_READ_TOKEN`, `CICD_WRITE_TOKEN`, `VENDOR_PAT`, a public one with `GITHUB_TOKEN`, then `GH_TOKEN`. The handover now picks `GITHUB_TOKEN` before `GH_TOKEN` as the installer does, `validate` reads the private names before the public ones (it read only `GH_TOKEN` and `GITHUB_TOKEN`), and `vendor-helpers.sh` reads `GITHUB_TOKEN` before `GH_TOKEN`. The handover passes `VENDORED_OVERRIDES` on under the old name too, for a target released before the rename; the `update-vendored` step passes a `VENDOR_PAT` on as `CICD_WRITE_TOKEN`.

- gv-38d8.6: **A pull request can no longer widen its own exemptions.** `.vendored/check` now protects each vendor's `.vendored/manifests/<vendor>.registry`, `.deps` and `.post-installed` like its `.files`, `.version` and `.commit`, and reads the vendor's `allowed` and `install_branch` from its registry at the base branch, not from the branch under test (a vendor new on the branch uses the branch's registry; with `--staged` the base is `HEAD`). A branch that adds a file to `allowed`, or sets `install_branch` to its own name, and edits a protected file in the same change gets both reported. `.vendored/install --pr` names an update's branch from the registry as it was before the update, so an update whose new version ships a different `install_branch` still lands on a branch the base accepts. `.vendored/remove` also deletes `.vendored/manifests/<vendor>.post-installed`, so a removal on `chore/remove-<vendor>` leaves nothing the check reports as not removed.

- gv-38d8.7: **`install-vendored.yml` no longer runs input text as shell.** The workflow's `vendor`, `version` and `private` inputs reach the `Run vendored install` step through `env:` (`INPUT_VENDOR`, `INPUT_VERSION`, `INPUT_PRIVATE`) and are used as quoted shell variables, so a value such as `x"; echo INJECTED; "` reaches `.vendored/install` as one argument instead of being run. Unset inputs still mean `all` and `latest`; `private: true` still adds `--private`. A test fails if any shipped workflow template puts a `${{ inputs.… }}` expression inside a `run:` script. A repository that installed the old template gets the fixed one with its next git-vendored update.

- gv-38d8.5: **`validate` checks a package.** `validate owner/repo:package` (and the `validate` job's `repo` input) checks the package's installer (`<name>/install.sh`), its tag series (`<name>/vX.Y.Z`) and the manifest of a dry run given `VENDOR_PACKAGE` and the full tag, as it checks a root vendor; a package without `install.sh` fails naming `<name>/install.sh`. The `real-install` job gains four cases (`package`, `package-labelled`, `package-override`, `package-bare`) that prove package vendors through the real command path against a scratch vendor repository.

- **A pull request that updates several vendors requests auto-merge when every one of them allows it.** Before, only a run that updated one vendor read `automerge`; the pull request of a run that updated several (`all` on `chore/install-vendors`, the normal weekly update whenever more than one tool was released) never requested auto-merge, whatever the configs said. Now one rule decides for one vendor and for several: auto-merge is requested when every vendor the pull request changes has `"automerge": true`, and not when any one has it `false` or unset; a vendor the run skipped or found current does not count. The description says which in one line (`**Auto-merge:** requested: ...` or `**Auto-merge:** not requested: <vendors> do(es) not allow it ...`). A refused request (the host does not allow auto-merge) leaves the pull request open and the run successful, and is now printed instead of ignored silently. A removal (`.vendored/remove --pr`) still never requests it. Branch names, titles, the rest of the body and the token rules are unchanged.

## [0.3.0] - 2026-11-29

**git-vendored reads labels and overrides itself; git-deps is retired.** On 2026-11-29 the owner decided to fold labels and install-at-a-ref into git-vendored and retire git-deps (`mangimangi/git-dev`, decision "fold labels and install-at-a-ref into git-vendored, retire git-deps"). What 0.2.0 to 0.2.3 did only in a repository with git-deps installed is now unconditional, and nothing needs to be installed for it.

- **Labels, always.** Every install reads the vendor's `git-deps.labels.json` (format 1, written by git-semver) from the root of its default branch, through git. `latest` is the newest version no `defect` or `eol` label rules out, each newer one named with its labels; a labelled version named with `--version` is refused unless `--allow-labelled`; `all` goes on past a refused vendor and exits non-zero. A labels file that cannot be read (not JSON, a format other than 1, the source unreadable) means the vendor is not installed; no file means no labels. A component's prefixed tags are labelled under their full tag name, so the "labels are not consulted for prefixed tags" warning is gone, as is the "git-deps not found ... labels were not consulted" line.
- **Overrides, read by git-vendored.** `GIT_DEPS_OVERRIDES` (same name, same forms as git-deps 0.2.0: `<name-or-source>=<ref>` pairs, or a JSON file) is parsed by the installer. A key matches a vendor by name or source URL, with or without `git:`; a 40-hex ref is a commit, anything else a tag then a branch. A malformed value or a ref the source lacks stops the run before anything changes; a key naming no vendor of the run is said once. The manifest records the ref (the bare `X.Y.Z` for a `vX.Y.Z` tag) and the sha. `--pr` is refused while the variable is non-empty.
- **git-deps is never run.** Neither an installed `.vendored/pkg/git-deps/git-deps` nor a `git-deps` on `PATH` is called, by the installer or the handover. A repository with git-deps installed as a vendor keeps it as an ordinary vendor (listed, updated by `all`, removable with `.vendored/remove git-deps`).
- **A vendor is removed through a pull request.** `.vendored/check` reads the vendors registered at the base: a vendor there and not on the branch is a removal, accepted only on `chore/remove-<vendor>` (or `chore/remove-<vendor>/...`) and only when complete, as `.vendored/remove` leaves it; anywhere else, or when partial, it is a violation. `.vendored/remove` prints that branch name, keeps a file another vendor's manifest lists, and says the change goes in a pull request the repository's owner merges.
- **`.vendored/remove <vendor> --pr` opens the removal's pull request itself.** From the current commit it creates `chore/remove-<vendor>`, makes one commit holding exactly the removal, pushes it to `origin` and opens a pull request into the branch it started from, prints the URL and checks that branch out again. It implies `--force`. The token rules, the push and the pull request call are `.vendored/install --pr`'s (the write token `CICD_WRITE_TOKEN`, else the deprecated `VENDOR_PAT`, sent as a header and never printed or written to `.git/config`; workflow files left out and listed when the token may not write them); the helpers are copies of install's, kept identical by a test, since each script is copied into `.vendored/` on its own. Auto-merge is never requested, whatever `automerge` says: the owner merges a removal. It refuses, with nothing changed, without a write token, with a working tree that is not clean, a detached `HEAD`, a removal branch that exists (here or on `origin`) or `GIT_DEPS_OVERRIDES` set; a failed push or pull request call checks the starting branch out again as it was. Without `--pr` nothing changes. The README shows a manual git-cicd job (`vendor` input, `CICD_WRITE_TOKEN` secret) that runs it, and the `real-install` job's `remove` case runs it against a scratch origin with `gh` stubbed.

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
