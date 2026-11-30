"""Guard the jobs in .vendored/configs/git-cicd.json (gv-05c2.5).

The repository's own CI, release, vendor update and vendor validation run as
git-cicd jobs; these tests keep their triggers, inputs and steps from
drifting, and check that the steps they name exist and are executable.
update-vendored and remove-vendored are not written here: they are taken
with an include line from the installed git-vendored's
.vendored/pkg/git-vendored/jobs.json (gv-7078), which git-vendored tests.
"""

import json
import os
from pathlib import Path

ROOT = Path(__file__).parent.parent
CONFIG_PATH = ROOT / ".vendored" / "configs" / "git-cicd.json"
SHIPPED_JOBS = ".vendored/pkg/git-vendored/jobs.json"
SEMVER_CONFIG_PATH = ROOT / ".vendored" / "configs" / "git-semver.json"


def _config():
    with CONFIG_PATH.open() as f:
        return json.load(f)


def _jobs():
    return _config()["jobs"]


def _include_line(path):
    lines = [line for line in _config()["include"] if line["path"] == path]
    assert len(lines) == 1, path
    return lines[0]


def _included_jobs():
    """The jobs the config takes from the installed git-vendored."""
    with (ROOT / SHIPPED_JOBS).open() as f:
        shipped = json.load(f)["jobs"]
    return {name: shipped[name] for name in _include_line(SHIPPED_JOBS)["jobs"]}


def test_job_set():
    assert set(_jobs()) == {"test", "real-install", "vendor-check",
                            "version-check", "release", "validate"}


def test_update_and_remove_jobs_are_included_from_git_vendored():
    """The two jobs come from the installed git-vendored, each limited to
    CICD_WRITE_TOKEN, beside git-dev's include line (gv-7078)."""
    line = _include_line(SHIPPED_JOBS)
    assert line["jobs"] == {
        "update-vendored": {"secrets": ["CICD_WRITE_TOKEN"]},
        "remove-vendored": {"secrets": ["CICD_WRITE_TOKEN"]},
    }
    _include_line(".vendored/pkg/git-dev/jobs.json")
    for name, job in _included_jobs().items():
        assert job["on"] == [], name
        assert "cron" not in job, name
        assert job.get("manual", True) is True, name
        assert job["branches"] == ["main"], name
        assert job["secrets"] == ["CICD_WRITE_TOKEN"], name
        assert "permissions" not in job, name
        for step in job["steps"]:
            path = ROOT / (step if isinstance(step, str) else step[0])
            assert path.is_file(), f"job {name}: {path} is missing"
            assert os.access(path, os.X_OK), f"job {name}: {path} is not executable"


def test_no_ci_script_for_the_included_jobs():
    for name in ("update-vendored", "remove-vendored"):
        assert not (ROOT / "ci" / f"{name}.sh").exists(), name


def test_every_step_is_an_executable_file():
    for name, job in _jobs().items():
        for step in [job.get("setup")] + job["steps"]:
            if step is None:
                continue
            path = ROOT / (step if isinstance(step, str) else step[0])
            assert path.is_file(), f"job {name}: {path} is missing"
            assert os.access(path, os.X_OK), f"job {name}: {path} is not executable"


def test_real_install_job():
    """A real install through git inside the CI checkout runs on every pull
    request the unit tests run on, before anything is released (gv-deff.3)."""
    jobs = _jobs()
    job = jobs["real-install"]
    assert job["name"] == "Real Install"
    assert job["on"] == ["open"]
    assert job["branches"] == ["**"]
    assert job["paths"] == jobs["test"]["paths"]
    assert job["manual"] is False
    assert job["steps"] == ["ci/real-install.sh"]
    assert "setup" not in job


def test_version_check_job():
    """Pull requests into main must raise the version when they change a
    file git-semver watches (bump_on: pull_request)."""
    job = _jobs()["version-check"]
    assert job["on"] == ["open"]
    assert job["branches"] == ["main"]
    assert job["paths"] == ["**"]
    assert job["steps"] == [[".vendored/pkg/git-semver/git-semver", "check-bump"]]


def test_release_job():
    """release tags the landed commit: no subcommand, and none of the bump
    inputs, which git-semver refuses in bump_on: pull_request mode."""
    job = _jobs()["release"]
    assert job["on"] == ["merge"]
    assert job["branches"] == ["main"]
    assert job.get("manual", True) is True
    assert job["steps"] == [".vendored/pkg/git-semver/release"]
    assert "inputs" not in job


def test_semver_files_are_not_needs_nothing():
    """A change to only a file git-semver watches still runs version-check."""
    with CONFIG_PATH.open() as f:
        needs_nothing = json.load(f)["needs_nothing"]
    with SEMVER_CONFIG_PATH.open() as f:
        semver = json.load(f)
    assert semver["bump_on"] == "pull_request"
    for pattern in semver["files"]:
        assert pattern not in needs_nothing
    assert "*.md" not in needs_nothing


def test_update_vendored_job():
    """Started, never scheduled (gv-e1e6): the workspace's roll-out starts
    it where a newer release exists, or a person does by hand."""
    job = _included_jobs()["update-vendored"]
    assert job["name"] == "Update Vendored"
    assert job["steps"] == [".vendored/pkg/git-vendored/update-vendored.sh"]
    inputs = job["inputs"]
    assert set(inputs) == {"vendor", "version", "private"}
    assert inputs["vendor"]["default"] == "all"
    assert inputs["version"]["default"] == "latest"
    assert inputs["private"]["choices"] == ["false", "true"]
    assert inputs["private"]["default"] == "false"


def test_no_job_is_scheduled():
    for name, job in {**_jobs(), **_included_jobs()}.items():
        assert "cron" not in job.get("on", []), name
        assert "cron" not in job, name


def test_remove_vendored_job_is_manual_only():
    job = _included_jobs()["remove-vendored"]
    assert job["name"] == "Remove Vendored"
    assert job["steps"] == [".vendored/pkg/git-vendored/remove-vendored.sh"]
    assert job["inputs"] == {"vendor": {"description": "Vendor to remove",
                                        "required": True}}


def test_validate_job_is_manual_only():
    job = _jobs()["validate"]
    assert job["on"] == []
    assert job.get("manual", True) is True
    assert job["steps"] == ["ci/validate.sh"]
    inputs = job["inputs"]
    assert set(inputs) == {"repo", "version"}
    assert inputs["repo"]["required"] is True
    assert "default" not in inputs["repo"]
    assert inputs["version"]["default"] == "latest"


def test_declared_secrets():
    """git-cicd 0.2.0 hands a job only the secrets it declares (gv-a509):
    version-check needs the write token to push a missing bump and
    real-install for its token run (the included update-vendored and
    remove-vendored declare only it too); no other job gets a secret, and
    no job declares permissions."""
    jobs = _jobs()
    assert jobs["version-check"]["secrets"] == ["CICD_WRITE_TOKEN"]
    assert jobs["real-install"]["secrets"] == ["CICD_WRITE_TOKEN"]
    for name in ("test", "vendor-check", "release", "validate"):
        assert "secrets" not in jobs[name], name
    for name, job in jobs.items():
        assert "permissions" not in job, name


def test_check_only_jobs_are_not_manual():
    """The open jobs only check a pull request, so the Manual form does not
    offer them; release, validate and the included update-vendored and
    remove-vendored stay manual."""
    jobs = {**_jobs(), **_included_jobs()}
    for name, job in jobs.items():
        if "open" in job["on"]:
            assert job["manual"] is False, name
    for name in ("release", "update-vendored", "remove-vendored", "validate"):
        assert jobs[name].get("manual", True) is True, name
