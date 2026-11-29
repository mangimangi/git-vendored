"""Guard the jobs in .vendored/configs/git-cicd.json (gv-05c2.5).

The repository's own CI, release, vendor update and vendor validation run as
git-cicd jobs; these tests keep their triggers, inputs and steps from
drifting, and check that the steps they name exist and are executable.
"""

import json
import os
from pathlib import Path

ROOT = Path(__file__).parent.parent
CONFIG_PATH = ROOT / ".vendored" / "configs" / "git-cicd.json"
SEMVER_CONFIG_PATH = ROOT / ".vendored" / "configs" / "git-semver.json"


def _jobs():
    with CONFIG_PATH.open() as f:
        return json.load(f)["jobs"]


def test_job_set():
    assert set(_jobs()) == {"test", "real-install", "vendor-check",
                            "version-check", "release", "update-vendored",
                            "remove-vendored", "validate"}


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
    job = _jobs()["update-vendored"]
    assert job["on"] == []
    assert "cron" not in job
    assert job["branches"] == ["main"]
    assert job.get("manual", True) is True
    assert job["steps"] == ["ci/update-vendored.sh"]
    inputs = job["inputs"]
    assert set(inputs) == {"vendor", "version", "private"}
    assert inputs["vendor"]["default"] == "all"
    assert inputs["version"]["default"] == "latest"
    assert inputs["private"]["choices"] == ["false", "true"]
    assert inputs["private"]["default"] == "false"


def test_no_job_is_scheduled():
    for name, job in _jobs().items():
        assert "cron" not in job.get("on", []), name
        assert "cron" not in job, name


def test_remove_vendored_job_is_manual_only():
    job = _jobs()["remove-vendored"]
    assert job["name"] == "Remove Vendored"
    assert job["on"] == []
    assert job.get("manual", True) is True
    assert job["steps"] == ["ci/remove-vendored.sh"]
    assert job["secrets"] == ["CICD_WRITE_TOKEN"]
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
    update-vendored needs the write token (VENDOR_PAT is its deprecated
    fallback) and version-check needs it to push a missing bump; no other
    job gets a secret, and no job declares permissions."""
    jobs = _jobs()
    assert jobs["update-vendored"]["secrets"] == ["CICD_WRITE_TOKEN", "VENDOR_PAT"]
    assert jobs["version-check"]["secrets"] == ["CICD_WRITE_TOKEN"]
    assert jobs["real-install"]["secrets"] == ["CICD_WRITE_TOKEN"]
    assert jobs["remove-vendored"]["secrets"] == ["CICD_WRITE_TOKEN"]
    for name in ("test", "vendor-check", "release", "validate"):
        assert "secrets" not in jobs[name], name
    for name, job in jobs.items():
        assert "permissions" not in job, name


def test_check_only_jobs_are_not_manual():
    """The open jobs only check a pull request, so the Manual form does not
    offer them; release, update-vendored and validate stay manual."""
    jobs = _jobs()
    for name, job in jobs.items():
        if "open" in job["on"]:
            assert job["manual"] is False, name
    for name in ("release", "update-vendored", "validate"):
        assert jobs[name].get("manual", True) is True, name
