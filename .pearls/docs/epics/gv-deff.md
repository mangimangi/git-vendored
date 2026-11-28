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

- The update hands over to the target version
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `templates/install` (or a new small entry point under `templates/`), `install.sh`, `ci/update-vendored.sh`, `tests/`, `README.md`, `docs/`
- `all` covers an unregistered git-vendored
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `templates/install` (`load_config` and the update path), `tests/`
- A real install runs in CI before a release
  - vehicle: type: issue
  - source repo: git-vendored
  - target repo: git-vendored
  - affected surface: `.vendored/configs/git-cicd.json`, generated workflows, `ci/` (a new step script with bats tests), `README.md`, `AGENTS.md`
- v0.0.32 and v0.0.33 are labelled `defect`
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
