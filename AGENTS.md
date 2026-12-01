# AGENTS.md

git-vendored installs, updates, removes and protects tools embedded in a repository (vendors under `.vendored/pkg/<vendor>/`, a vendor may be a package of a repository, addressed `owner/repo:package`), and ships the git-cicd jobs `update-vendored` and `remove-vendored` for other repositories. It is to become a package of `mangimangi/git-cicd` (rule 1).

## Where things are

- `templates/` (`install`, `check`, `remove`, `audit`, `feedback`, `lib/`, `jobs.json`, `update-vendored.sh`, `remove-vendored.sh`): the source `install.sh` ships; `validate` checks a vendor repository's contract; `VERSION` is the release version.
- `.vendored/`: this repository's installed copy of every vendor (`configs/<vendor>.json`, `manifests/`, `pkg/`), including git-vendored itself. Its jobs: `.vendored/configs/git-cicd.json` (`test`, `real-install`, `vendor-check`, `version-check`, `release`, `validate`, and `update-vendored`, `remove-vendored`, `upgrade-check` by `include`); `.github/workflows/git-cicd-*.yml` are generated from it (`.vendored/pkg/git-cicd/git-cicd generate`, checked by `git-cicd verify`).
- `ci/`: the job scripts (`setup.sh`, `test.sh`, `real-install.sh`, `vendor-check.sh`, `validate.sh`); `ci/real-install.sh` lists its cases at its top.
- `tests/`: pytest (each test in an empty directory of its own, `tests/conftest.py`), and bats under `tests/bats/` (stubs, no network).
- `docs/` and `README.md`: the adopter's documentation.
- Tests and checks, as CI runs them: `.vendored/pkg/git-cicd/git-cicd check --setup` once, then `.vendored/pkg/git-cicd/git-cicd check` (`--target <branch>` for a branch not into `main`; `--job <name> --force` for one job). Just the suite: `python3 -m pytest tests/`; `bats tests/bats/`. `ci/test.sh` fails below 99% line coverage of `templates/install`, `check`, `remove`, `audit`, `feedback` and `validate` (`pyproject.toml`); add the tests in the same pull request.
- `real-install` and `upgrade-check` fetch the commit under test from GitHub: run locally they pass only once the branch is pushed.
- Names to be renamed (rule 12), read today beside their old ones: `GIT_DEPS_OVERRIDES` → `VENDORED_OVERRIDES`, the labels file (still read under its old name) → `release-labels.json`, `VENDOR_PAT` → `CICD_READ_TOKEN`. Jobs to be renamed: `real-install` → `check-install`, `upgrade-check` → `check-upgrade`, `version-check` → `check-version`, `vendor-check` → `check-vendored`, `validate` → `check-vendor-contract`. Do not rename here.

## The rules

The full text, with the evidence, is the owner's `rules.md` in the planning workspace (`mangimangi/git-dev`).

1. Three packages, one tool repository, one workspace: `git-cicd`, `git-vendored`, `git-semver` become directories of `mangimangi/git-cicd`; `mangimangi/git-dev` is the private workspace (phase B).
2. A feature before a repository: a new need is a feature of the package that owns the concern; a new package, repository or script is the owner's decision.
3. A need felt here: a unit names the problem in this workspace or a consumer that it answers; otherwise it is a roadmap entry.
4. The packages are not married: they meet only through a documented file format, the repository's config naming a path or command, or an optional call that fails loudly when absent; none reads another's internals.
5. Ship jobs, do not copy them: a job other repositories run is shipped by the owning package in git-cicd's job format and taken with an `include` line limiting its secrets and permissions.
6. A package's contract is its data (config schema, `jobs.json`, `--help`, host requirements); docs are generated from those and `README.md`/`docs/`, never a second copy.
7. Run your vendored copy: automation runs the installed release of each package, never the source under change; the source is proved by its tests, `check-install` and `check-upgrade` (phase B).
8. Updates come from the workspace: no repository schedules its own updates; the owner's packages merge on green where the registry says `"automerge": true`.
9. A release is a merge: the version is raised in the pull request; merging into `main` tags it; only the owner merges into `main`.
10. Built around git, one home for the platform: what only a host or CI platform knows sits in one section of `git-cicd`; other packages reach it through git-cicd's commands (phase B).
11. Platform proposals are flagged: a brief says for each new behaviour whether it is git or platform; a platform one goes to the owner.
12. A name says what the thing does or holds, never a tool that is gone; jobs are verb first; a renamed file or variable is read under its old name for one release, loudly.
13. Tests build the world they describe: a test that depends on a tool, token, Python version or the network creates or removes that condition itself; a meeting point names the real-path check that proves it.
14. A platform mechanism is proved by a named real run, not by recalled documentation.
15. Read before changing: read how the code does a thing before proposing to change it, and run a fix on the real path before calling it done.

When the rules are silent, or a boundary is unclear, stop and ask the owner; do not decide by building.

## Process

- Never edit a vendor-protected file (`.vendored/manifests/<vendor>.files`; `.vendored/check` enforces it) and never run `.vendored/install` by hand: vendors are updated through the `update-vendored` job.
- A release is made by raising `VERSION` in the pull request when a file in `files` of `.vendored/configs/git-semver.json` changes: `.vendored/pkg/git-semver/git-semver bump patch --no-commit`; `version-check` fails otherwise.
- After changing `.vendored/configs/git-cicd.json`, run `.vendored/pkg/git-cicd/git-cicd generate` and commit the workflows it writes.
- Wait on the `Verdict / git-cicd:verdict` commit status of the pull request.
- Commits: `<type>: <description>` (`feat:`, `fix:`, `chore:`).

## From incidents

- The session container sets `PYTHONUNBUFFERED=1`; run `env -u PYTHONUNBUFFERED bash ci/real-install.sh` to see output-buffering bugs CI hits ([headache](.pearls/docs/headaches/pythonunbuffered-hides-buffering-bugs.md)).
- `ci/real-install.sh`'s override-to-HEAD cases cannot fetch an unpushed commit ([headache](.pearls/docs/headaches/real-install-override-to-head-needs-pushed-commit.md)).
- `git-semver bump --no-commit` writes a `CHANGELOG.md` block from commit subjects; replace it with a written entry ([headache](.pearls/docs/headaches/local-cicd-check-needs-push-and-bump-writes-auto-changelog.md)).
