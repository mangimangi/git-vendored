# An upgrade of the vendored tools is one job run, whatever is installed

> A unit of plan `git-dev-aef7` (record: `mangimangi/git-dev`, `.pearls/docs/epics/git-dev-aef7.md`). Delivers into `plan/git-dev-aef7`. Re-check every code reference before using it.

## Problem

On 2026-11-28 it took four rounds of runs, three hand-opened pull requests and two installs made outside CI to bring the four git- repositories to the current tools. The owner: "this needs to be seamless when we make the consumer migration guide none of this stuff". What went wrong, each seen in a run:

1. **A defective installer could not install its own fix.** v0.0.32 and v0.0.33 could not read a vendor through git inside a CI checkout (fixed in v0.0.34, `gv-7c03`). The `update-vendored` job runs the *installed* `.vendored/install`, so in `mangimangi/git-semver` and `mangimangi/git-vendored` the job failed before and after the fix was released (runs 46157475659, 46160708320). The fix had to be installed outside CI and pushed by hand.
2. **Nothing tested the real path.** The unit tests use local git repositories and never run inside a checkout made by CI, so v0.0.32 was released with every CI install broken.
3. **git-vendored is not always a registered vendor.** In `mangimangi/git-cicd` (installed 0.0.28) and `mangimangi/git-deps` (bootstrapped at 0.0.31) there was no registry or config for git-vendored, so `all` did not see it; it had to be named as `mangimangi/git-vendored` in a separate run.
4. **The defective releases say nothing.** v0.0.32 and v0.0.33 are still what a repository gets if it asks for them.

(An install does regenerate the git-cicd workflows with the current versions: git-semver #120 and git-vendored #149 arrived with them. Nothing to do there.)

## What already was decided (do not reopen)

- **The update job's result does not depend on the installed installer being able to install.** Running the repository's normal update (`all`, or git-vendored by name) first brings git-vendored itself to the target version and then installs the rest *with the target version's code*. The step that does this is small, has no logic beyond "resolve the target git-vendored through git, fetch it, hand over to its installer with the same arguments", is covered by tests, and is designed so that a defect in the installer proper (version resolution, fetching vendors, manifests, pull requests) cannot stop it. Decide its exact place in refine (in `.vendored/install` before anything else, or a separate vendored entry point the job calls) and write down in the README what a repository whose installed version is defective has to do; the answer must be "run the same job", for every installed version from this release on. For a repository on an older version, the one documented repair is the bootstrap `install.sh <version>`; say so.
- **`all` covers git-vendored.** A repository where git-vendored is installed but not registered (no registry, no config) is treated as having it: `all` updates it and registers it. It never adds the workflows a current install no longer ships.
- **A job in this repository's git-cicd config runs a real install from inside the CI checkout**, on pull requests, before anything is released: in a scratch repository made in a temporary directory inside the job's checkout tree (so the checkout's git config applies as it does for a consumer), it bootstraps the candidate (this commit's code), installs one public vendor (`mangimangi/git-semver`) at a pinned version through git, then updates it to a second pinned version through the update path above, and checks manifests and `check`. It opens no pull request and pushes nothing. It runs once without a token and once with the job's declared token when one is present (the defect of v0.0.32 needed a token to show; a pull request from a fork has none, and then only the anonymous run happens and the job says so). This is the only place that reaches the network; the unit tests still do not. Declare the secret the job needs in the config and regenerate with `.vendored/pkg/git-cicd/git-cicd generate`.
- **Label the defective releases.** Run `.vendored/pkg/git-semver/git-semver label 0.0.32 defect --reason "..." --fixed-in 0.0.34` and the same for 0.0.33 (reason in one line: an install through git fails inside a CI checkout that carries its own authorization header; `Cannot access repo`), and commit `git-deps.labels.json`. Do not edit the file by hand.
- Everything is read through git; no call to a platform's API is added. No token is printed; the job's log is checked for the token with a sentinel in a test.
- Tests never read a real token; coverage stays at 99% or more per file and in total; shell changes come with bats tests. No vendor-protected file is added, changed or deleted in this repository and `.vendored/install` is not run on it; run `python3 .vendored/check --base origin/plan/git-dev-aef7` before finishing. Raise the version by a minor step (the update path changes) with what the repository keeps as release notes, so the version check passes against `origin/main`.

## What ships

- The update hands over to the target version — **gv-deff.1**
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `templates/install` (or a new small entry point under `templates/`), `install.sh`, `ci/update-vendored.sh`, `tests/`, `README.md`, `docs/`
- `all` covers an unregistered git-vendored — **gv-deff.2** (blocked by gv-deff.1)
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `templates/install` (`load_config` and the update path), `tests/`
- A real install runs in CI before a release — **gv-deff.3** (blocked by gv-deff.1)
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `.vendored/configs/git-cicd.json`, generated workflows, `ci/` (a new step script with bats tests), `README.md`, `AGENTS.md`
- v0.0.32 and v0.0.33 are labelled `defect` — **gv-deff.4**
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `git-deps.labels.json`, `README.md` (one line on where labels are)

## Acceptance

- A test: a scratch repository whose installed `.vendored/install` is replaced by a script that fails at once on any vendor read is still brought to the target git-vendored, and its other vendors updated, by the documented update command.
- A test: a repository with git-vendored installed and no registry or config for it; `all` updates and registers it.
- The new job is in the config and the generated workflows, and passes on this unit's pull request.
- `git-deps.labels.json` holds a `defect` label for `v0.0.32` and `v0.0.33` with `fixed_in` 0.0.34.
- `.vendored/pkg/git-cicd/git-cicd check --setup` and `git-cicd verify` pass.

## Issues

| ID | Scope |
|---|---|
| gv-deff.1 | Handover in `templates/install` (before `main()`): resolve target git-vendored through git, fetch, run its `templates/install` with the same argv; README/docs/adoption.md repair text; minor `VERSION` bump; acceptance test with a broken installer proper. |
| gv-deff.2 | `all` (and `git-vendored` by name) updates and registers an installed-but-unregistered git-vendored; no workflows added; tests. Blocked by gv-deff.1. |
| gv-deff.3 | `real-install` git-cicd job + `ci/real-install.sh` + `tests/bats/ci-real-install.bats` (sentinel), config tests, generated workflows, README/AGENTS.md. Blocked by gv-deff.1. |
| gv-deff.4 | `git-semver label` 0.0.32 and 0.0.33 `defect --fixed-in 0.0.34`, commit `git-deps.labels.json`, README line. |

## Refinement decisions

- Handover placement: in `templates/install` (`.vendored/install`), run from the `__main__` block before `main()`, argparse, migrations and `load_config`, not a separate entry point (gv-deff.1). Reason: consumer jobs already call `.vendored/install all --pr`, so "run the same job" works with no change to any consumer's job; no new shipped script, so install.sh, manifests and the coverage list stay as they are.
- Handover isolation: the handover has its own stdlib-only tag listing, version pick, shallow clone and auth env (including the `http.<url>.extraHeader` reset and the `GIT_CONFIG_PARAMETERS` drop) and calls nothing in the installer proper (gv-deff.1). Reason: a defect in version resolution, fetching, manifests or PRs must not be able to stop it.
- Handover triggers only for `all`, `git-vendored` by name, or git-vendored's repo spec; skipped with `--list`, `--post-install-only`, another single vendor, or when `GIT_VENDORED_HANDOVER` is set (loop guard) (gv-deff.1). Reason: the doc names "all, or git-vendored by name".
- Handover target version: the requested `--version` (default latest); the repo comes from git-vendored's registry, else `mangimangi/git-vendored`; no fetch happens when installed == target (gv-deff.1). Reason: same semantics as the update path; no extra network call.
- If the handover cannot list or fetch, it fails with `::error::` naming the bootstrap repair and does not fall back to the installed code (gv-deff.1). Reason: the result must not depend on the installed installer.
- Minor bump (0.0.34 -> 0.1.0) made once in gv-deff.1; other issues bump only if `VERSION` is not already above origin/main. Release notes go in the PR title/description, since the repository keeps no CHANGELOG.md (gv-deff.1, .2, .3, .4). Reason: one unit, one minor step.
- Acceptance test interpretation: the "installed `.vendored/install` that fails at once on any vendor read" is the candidate with its installer-proper vendor reads (`ls_remote`, `list_tags`, `fetch_vendor`, `resolve_version`) replaced by failing functions, with the handover left as it is (gv-deff.1). Reason: the handover is part of that file, so replacing the whole file would leave nothing to run the update.
- Unregistered git-vendored: counted as installed when `.vendored/install` or `.vendored/manifests/git-vendored.version` exists. It is registered with the canonical registry (the one in this repo's `.vendored/manifests/git-vendored.registry`), plus `.vendored/configs/git-vendored.json` `{}` when missing. It goes first in `all`, and the by-name `git-vendored` path also works (gv-deff.2). Reason: `load_config` needs both files, and `.vendored/check` needs the protected list.
- gv-deff.2 is blocked by gv-deff.1. Reason: both edit `main()` in `templates/install`, and the handover defines how git-vendored by name is treated.
- CI job: key `real-install`, open on `**`, paths the same as `test`, `manual: false`, `secrets: ["CICD_WRITE_TOKEN"]`, step `ci/real-install.sh` (gv-deff.3). Reason: the repository already sets this secret, and it is the one update-vendored gives `.vendored/install` as GH_TOKEN, so the token run reproduces that auth.
- CI scratch: a `git init` repository under a mktemp dir inside the checkout, with the checkout's local `http.*.extraheader` entries copied in (values never printed) (gv-deff.3). Reason: `.vendored/check` needs a git history, and a nested repository would not otherwise carry the checkout's header the way a consumer checkout does.
- CI pins: install git-semver v0.1.2, then update it to v0.2.0 with `.vendored/install git-semver --version 0.2.0` (gv-deff.3). Reason: both are released tags (checked 2026-11-28). The network handover for `all` would fetch the released git-vendored, not the candidate, so the handover is covered by gv-deff.1's unit tests.
- gv-deff.3 is blocked by gv-deff.1. Reason: the job exercises the update path that gv-deff.1 changes.
- No test for `git-deps.labels.json` (gv-deff.4). Reason: it is generated data written by the vendored git-semver and checked with `git-semver labels`; hand edits are forbidden.
