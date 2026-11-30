# AGENTS.md

git-vendored: automated vendor install control for repo-embedded tools via GitHub workflows.

## Repo structure

```
.vendored/           # framework commands and vendor data
  install            # add/update vendors
  check              # file protection checks (runs on PRs)
  remove             # uninstall vendors
  audit              # validate configs against schemas
  feedback           # vendor feedback collection
  configs/           # per-vendor config (<vendor>.json)
  pkg/               # vendor-installed files (<vendor>/)
  manifests/         # file lists, versions, schemas, registries
  lib/               # shared Python modules
install.sh           # bootstrap installer (repo root)
tests/               # pytest suite
ci/                  # git-cicd job scripts (setup.sh, test.sh, vendor-check.sh,
                     #   real-install.sh, update-vendored.sh, validate.sh)
docs/                # guides and planning
```

## Commands

```bash
python3 .vendored/install <owner/repo>       # install a vendor
python3 .vendored/install all                 # update all vendors
python3 .vendored/install all --pr            # update all + open PR
python3 .vendored/remove <vendor>             # uninstall a vendor (working tree only)
python3 .vendored/remove <vendor> --pr        # commit it on chore/remove-<vendor>, push, open a PR (CICD_WRITE_TOKEN; never auto-merged)
python3 .vendored/check                       # run file protection checks
python3 .vendored/audit                       # validate configs against schemas
python3 .vendored/feedback                    # vendor support/bug-report info
python3 .vendored/install --list              # list installed vendors
python3 validate <owner/repo> --version latest # check a repo implements the vendor contract
```

Every pull request also runs the upgrade check (`upgrade-check`, Upgrade
Check), vendored from `mangimangi/git-dev` at `.vendored/pkg/git-dev/` and
updated by the `update-vendored` job like any vendor (never edit it here).
The config takes it with an `include` line of `.vendored/pkg/git-dev/jobs.json`
with an empty limit (no secret, no permission). In a scratch repository it
installs each baseline of the four tools from `baselines.json`, upgrades to
the newest releases with `.vendored/install all` as the update job does, then
upgrades git-vendored to the commit under test through an override, and after
each step proves the versions, `.vendored/check`, `git-cicd generate` and
`verify`, `decide`, git-semver, and that a second update changes nothing; one
result line per baseline. It pushes nothing and opens no pull request. It
overlaps `real-install` on purpose (that one is this repository's own). Run it
by hand from the repository root: `.vendored/pkg/git-dev/upgrade-check`.

git-vendored ships two git-cicd jobs for other repositories to include:
`install.sh` installs `templates/jobs.json`, `templates/update-vendored.sh`
and `templates/remove-vendored.sh` as `.vendored/pkg/git-vendored/jobs.json`,
`update-vendored.sh` and `remove-vendored.sh` (listed in the manifest,
protected). A repository takes them with an include line whose limit gives
each job `CICD_WRITE_TOKEN` (README, "The jobs git-vendored ships");
`tests/test_shipped_jobs.py` validates the file with git-cicd's own
validation. No git-vendored command reads them. This repository takes them
the same way, from its installed copy (`.vendored/pkg/git-vendored/`, never
`templates/`): an include line in `.vendored/configs/git-cicd.json` beside
git-dev's, each job limited to `CICD_WRITE_TOKEN`. It has no script of its
own for either job; the shipped ones are tested by
`tests/bats/shipped-*.bats`.

Release, vendor update, vendor removal and vendor validation are git-cicd jobs too
(`.vendored/configs/git-cicd.json`): `release` (runs on merge to `main`;
`.vendored/pkg/git-semver/release` tags the landed commit `v<VERSION>` and
creates the GitHub release, or does nothing if that version is tagged; it
pushes nothing to `main`),
`update-vendored` (included from git-vendored; started, never scheduled: the
workspace's roll-out job in `mangimangi/git-dev` starts it with
`git-cicd start update-vendored` when a newer release exists, or a person
starts it by hand, on `main`; `.vendored/pkg/git-vendored/update-vendored.sh`
runs `.vendored/install <vendor> --version <version> --pr --deps=install`,
`GH_TOKEN` from `CICD_WRITE_TOKEN` when set; an update that changes only git-vendored, git-semver, git-cicd
and git-dev merges by itself on a green verdict, since their registries in
`.vendored/manifests/` say `"automerge": true`), `remove-vendored` (included from
git-vendored; manual only; `.vendored/pkg/git-vendored/remove-vendored.sh` runs `.vendored/remove <vendor> --pr` with
the required `vendor` input and `CICD_WRITE_TOKEN`; the owner merges the
removal pull request) and `validate` (manual only;
`ci/validate.sh` runs `validate <repo> --version <version>`). The
`real-install` job (pull requests, same paths as `test`; `ci/real-install.sh`)
is the only check that reaches the network: in a scratch repository under
the CI checkout (with the checkout's `http.*.extraheader` copied in) it
runs eight cases, each in its own scratch; none installs git-deps for this
commit's code to use (labels and overrides are its own). Four bootstrap
this commit's code with `install.sh`: `install` (installs
`mangimangi/git-semver` 0.1.2 through git, updates it to 0.2.0, runs
`.vendored/check`; nothing says labels were not consulted), `labelled`
(`git-vendored --version 0.0.33`, labelled `defect`, is refused through the
handover with nothing changed, and `latest` installs the version the script
computes from the tags and `git-deps.labels.json` read through git, never
0.0.32 or 0.0.33), `override` (git-vendored overridden with
`GIT_DEPS_OVERRIDES` to the head of its `main`: `--pr` refused, then the
manifest records the sha) and `remove` (git-semver installed, then removed
with `.vendored/remove` on `chore/remove-git-semver`: `.vendored/check`
passes as on that branch and fails as on another; then, back on the
starting branch, `.vendored/remove git-semver --pr` against a scratch bare
origin with `gh` stubbed, the only part replaced: the pushed branch is one
commit and passes `.vendored/check`, the call is into the starting branch). The other four start
from a released, registered git-vendored and run `all`: `legacy` from 0.2.3
with git-deps 0.2.0 and git-semver installed, to this commit (overridden to
the checkout's HEAD), then with the installed git-deps and one on `PATH`
replaced by tripwires installs again and must never run them; `upgrade`
from the newest release to this commit (overridden with
`GIT_DEPS_OVERRIDES` to the checkout's HEAD; it must end at that sha, with
this checkout's installer and the sha reported), `first` from 0.1.0 to the
newest release (while that is 0.2.0, which cannot be reached from a
registered 0.1.0, it asserts and prints that known result); and
`unreadable` (the newest release with git-semver at an older version and
one vendor whose URL cannot be read: `all` to this commit must update
git-semver and git-vendored and exit non-zero naming the other). The cases
that override to the checkout's HEAD need that commit on GitHub (a pull
request's head is); run locally on an unpushed commit, they cannot fetch
it. It runs once without a token and once with `GH_TOKEN` from
`CICD_WRITE_TOKEN` when the secret is present (a fork's pull request has
none: anonymous run only). It opens no pull request and pushes nothing
(but to the remove case's scratch origin). A job gets only
the secrets it declares (`secrets` in the config or the included file):
`update-vendored` and `remove-vendored` declare `CICD_WRITE_TOKEN` (the
include line's limit), `version-check` declares
`CICD_WRITE_TOKEN` (so `check-bump` can push a missing bump), `real-install`
declares `CICD_WRITE_TOKEN` (for its token run); the check-only
jobs (`test`, `real-install`, `vendor-check`, `version-check`) say `"manual": false` and no
job declares `permissions`. Start one by hand: Actions tab -> **Manual**
workflow -> Run workflow, pick the job in the `job` dropdown and fill in its
named input fields:

```
release          (no inputs: tags the branch's current commit)
update-vendored  vendor=git-cicd version=latest   # defaults: all, latest; private: false|true (only for a new vendor)
remove-vendored  vendor=git-deps                  # required; opens the removal PR (never auto-merged)
validate         repo=owner/repo                  # version defaults to latest
```

### Releasing

The version is raised in the pull request (`"bump_on": "pull_request"` in
`.vendored/configs/git-semver.json`). A change to a file listed in its `files`
(`install.sh`, `git-host.requires.json`, `validate`, `templates/**`,
`docs/**`, `AGENTS.md`, `README.md`) runs `.vendored/pkg/git-semver/git-semver bump patch --no-commit`
(`minor`/`major` if it breaks an adopter) and commits `VERSION` with the
change; the `version-check` job (pull requests into `main`) runs
`.vendored/pkg/git-semver/git-semver check-bump` and fails if the version was
not raised above `main`'s. Merging into `main` tags and publishes it. There is
no bump commit or bump pull request.

## Tests

Pull request checks run through git-cicd (`.vendored/configs/git-cicd.json`):
the `test` job (`ci/setup.sh` installs the Python floor from `requires-python`
in `pyproject.toml` plus pytest, pyyaml, coverage and bats; `ci/test.sh` runs
the pytest suite under coverage, enforces 99%, then runs the bats tests) and
the `vendor-check` job (`ci/vendor-check.sh` runs `.vendored/check`). Run them
locally the same way:

```bash
.vendored/pkg/git-cicd/git-cicd check --setup   # setup, then every needed job
.vendored/pkg/git-cicd/git-cicd check           # reuse the setup
```

Or just the suite: `pip install pytest pyyaml && python3 -m pytest tests/ -v`.

Every test starts in an empty current directory of its own (`_empty_cwd`
in `tests/conftest.py`), so nothing of this checkout is read by a test that
did not set it up. Labels (`git-deps.labels.json`) and `GIT_DEPS_OVERRIDES`
are the installer's own: the tests commit a labels file into a local vendor
repository (`labels_file`) or set the variable, and
`tests/test_never_runs_git_deps.py` fails if anything the installer, the
handover or `.vendored/remove` does runs a program named git-deps (a
tripwire one first on `PATH` and one installed as the vendor git-deps).

### Shell tests (bats)

`install.sh`, `templates/lib/vendor-helpers.sh` and the `ci/` scripts have
bats tests under `tests/bats/` (`install.bats`, `vendor-helpers.bats`,
`ci-setup.bats`, `ci-test.bats`, `ci-vendor-check.bats`,
`ci-validate.bats`,
`ci-real-install.bats`, and `shipped-update-vendored.bats`,
`shipped-remove-vendored.bats` for the shipped step scripts). `ci/test.sh` runs
them after pytest, and a failing bats test fails the `test` job. They stub
`curl`, `gh`, `git`, `uv`, the Python interpreters and `bats` on a temporary `PATH`
and run in temp dirs: no network, nothing installed. `ci/setup.sh` provides
bats (the one on `PATH`, or a pinned bats-core it downloads into the cache).
There is no coverage figure for shell. Run them alone:

```bash
bats tests/bats/        # or ~/.cache/git-vendored-ci/bats-<version>/bin/bats tests/bats/
```

### Coverage

The `test` job measures line coverage of the six Python scripts the repo
ships, and nothing else: `templates/install`, `templates/check`,
`templates/remove`, `templates/audit`, `templates/feedback` and `validate`
(named by path in `[tool.coverage.run]` in `pyproject.toml`, since they have
no `.py` extension; `tests/` and `.vendored/` are not measured). `ci/test.sh`
runs `coverage run -m pytest tests/ -v`, then `coverage combine` and
`coverage report`.

Subprocess runs count: `ci/setup.sh` puts a `.pth` startup hook
(`coverage.process_startup()`) in the floor venv, and `ci/test.sh` exports
`COVERAGE_PROCESS_START` and `GIT_VENDORED_ROOT`, so a script a test starts as
a program is measured too (`tests/test_entrypoints.py` does this for the
`__main__` lines). `tests/conftest.py` keeps those variables in any `env=` a
test passes to subprocess. Use the venv (`git-cicd check --setup` once) for
the same figures as CI; without the hook `ci/test.sh` warns that subprocess
runs are not counted.

Reading the report: `Stmts` is the executable lines in the file, `Miss` how
many of them no test ran, `Cover` the percentage run, and `Missing` the line
numbers (ranges like `100-113`) still untested. To see one file after a run:
`<venv>/bin/python -m coverage report --include=templates/check`.

The rule: each of the six scripts, and their total, must stay at 99% line
coverage or more. `ci/test.sh` fails the `test` job (and so
`Verdict / git-cicd:verdict`) when the total is below `fail_under = 99`
(`pyproject.toml`) or when any one file is, naming the file, its figure and
its missing lines. The `Cover` column rounds, so trust the `ci/test.sh:` line.
A change that lowers coverage below 99% adds its tests in the same pull
request. A line is excluded with `# pragma: no cover` only when no test can
reach it, with the reason in a comment on that line.
After changing the git-cicd config, run `.vendored/pkg/git-cicd/git-cicd generate`
and commit every `.github/workflows/git-cicd-*.yml` it writes (open, merge,
one manual workflow per job; no cron, since no job here is scheduled); `git-cicd verify` checks they match.

## Contributing

- Commits: `<type>: <description>` (e.g., `feat:`, `fix:`, `chore:`)
- A change to a file git-semver watches raises `VERSION` in the same PR (`.vendored/pkg/git-semver/git-semver bump patch --no-commit`)
- Keep every shipped Python script at >= 99% line coverage: a change that lowers it fails the `test` job, so add its tests in the same PR (`# pragma: no cover` only for lines no test can reach, reason on the line)
- PRs run `tests/`, a real install (`real-install`) and `.vendored/check` as git-cicd jobs (`Open / ... / git-vendored:<job>` rows, `Verdict / git-cicd:verdict` status), plus `version-check` on pull requests into `main`; `release` runs on merge; `update-vendored`, `remove-vendored` and `validate` are started (by hand, or `update-vendored` by the workspace's roll-out)
- Vendor configs live in `.vendored/configs/<vendor>.json`, not the legacy `config.json`
- All vendor-installed files go under `.vendored/pkg/<vendor>/`
- Manifests at `.vendored/manifests/<vendor>.files` drive protection rules

## Key files

- `VERSION` — current release version
- `pyproject.toml` — declares the Python floor (`requires-python = ">=3.11"`); CI tests on Python 3.11
- `madreperla.yaml` — repo metadata for madreperla orchestration
- `pearls.yaml` — issue tracker config for pearls/prl
- See `docs/` for adoption guide and vendor install dir guide
