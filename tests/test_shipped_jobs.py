"""The git-cicd jobs git-vendored ships (gv-2792).

templates/jobs.json is installed as .vendored/pkg/git-vendored/jobs.json
with its step scripts, templates/update-vendored.sh and
templates/remove-vendored.sh. A repository takes the jobs with an include
line in its own git-cicd config. These tests run git-cicd's own validation
(the copy installed in this repository) on a scratch repository that does
so, so git-vendored's file and git-cicd's format cannot drift unnoticed.
git-vendored itself never runs git-cicd.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GIT_ISOLATION_ENV, with_coverage_env

ROOT = Path(__file__).resolve().parent.parent
GIT_CICD = ROOT / ".vendored" / "pkg" / "git-cicd" / "git-cicd"
JOBS = ROOT / "templates" / "jobs.json"
PKG = ".vendored/pkg/git-vendored"
SCRIPTS = ("update-vendored.sh", "remove-vendored.sh")
# The include line the README gives.
LIMIT = {"update-vendored": {"secrets": ["CICD_WRITE_TOKEN"]},
         "remove-vendored": {"secrets": ["CICD_WRITE_TOKEN"]}}
INCLUDE = [{"path": f"{PKG}/jobs.json", "jobs": LIMIT}]


def _jobs():
    with JOBS.open() as f:
        return json.load(f)


def _scratch(tmp_path, jobs, include=INCLUDE):
    """A git repository with the shipped files installed as install.sh
    installs them and a config that includes jobs.json."""
    repo = tmp_path / "repo"
    (repo / PKG).mkdir(parents=True)
    (repo / ".vendored" / "configs").mkdir(parents=True)
    for script in SCRIPTS:
        shutil.copy(ROOT / "templates" / script, repo / PKG / script)
        os.chmod(repo / PKG / script, 0o755)
    (repo / PKG / "jobs.json").write_text(json.dumps(jobs))
    (repo / ".vendored" / "configs" / "git-cicd.json").write_text(json.dumps(
        {"jobs": {}, "include": include}))
    env = with_coverage_env({**os.environ, **GIT_ISOLATION_ENV})
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    return repo


def _validate(repo):
    env = with_coverage_env({**os.environ, **GIT_ISOLATION_ENV})
    return subprocess.run([sys.executable, str(GIT_CICD), "validate"],
                          cwd=repo, capture_output=True, text=True, env=env)


def test_jobs_json_passes_git_cicd_validation(tmp_path):
    result = _validate(_scratch(tmp_path, _jobs()))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "config ok: 2 jobs"


@pytest.mark.parametrize("job", sorted(LIMIT))
def test_a_job_asking_for_another_secret_fails(tmp_path, job):
    jobs = _jobs()
    jobs["jobs"][job]["secrets"].append("VENDOR_PAT")
    result = _validate(_scratch(tmp_path, jobs))
    assert result.returncode != 0
    assert f"job {job}: secret VENDOR_PAT is not in the include line's " \
        "limit" in result.stderr


@pytest.mark.parametrize("job", sorted(LIMIT))
def test_a_job_asking_for_a_permission_fails(tmp_path, job):
    jobs = _jobs()
    jobs["jobs"][job]["permissions"] = {"contents": "write"}
    result = _validate(_scratch(tmp_path, jobs))
    assert result.returncode != 0
    assert f"job {job}: permission contents is not in the include line's " \
        "limit" in result.stderr


def test_a_narrower_limit_than_the_readme_gives_fails(tmp_path):
    include = copy.deepcopy(INCLUDE)
    include[0]["jobs"]["update-vendored"] = {}
    result = _validate(_scratch(tmp_path, _jobs(), include))
    assert result.returncode != 0
    assert "job update-vendored: secret CICD_WRITE_TOKEN is not in the " \
        "include line's limit" in result.stderr


def test_the_two_jobs():
    jobs = _jobs()
    assert set(jobs) == {"jobs"}
    update = jobs["jobs"]["update-vendored"]
    remove = jobs["jobs"]["remove-vendored"]
    assert set(jobs["jobs"]) == {"update-vendored", "remove-vendored"}

    assert update["name"] == "Update Vendored"
    assert update["on"] == []
    assert update["branches"] == ["main"]
    assert update["secrets"] == ["CICD_WRITE_TOKEN"]
    assert update["steps"] == [f"{PKG}/update-vendored.sh"]
    inputs = update["inputs"]
    assert set(inputs) == {"vendor", "version", "private"}
    assert inputs["vendor"]["default"] == "all"
    assert inputs["version"]["default"] == "latest"
    assert inputs["private"]["choices"] == ["false", "true"]
    assert inputs["private"]["default"] == "false"

    assert remove["name"] == "Remove Vendored"
    assert remove["on"] == []
    assert remove["branches"] == ["main"]
    assert remove["secrets"] == ["CICD_WRITE_TOKEN"]
    assert remove["steps"] == [f"{PKG}/remove-vendored.sh"]
    assert set(remove["inputs"]) == {"vendor"}
    assert remove["inputs"]["vendor"]["required"] is True

    for job in (update, remove):
        assert "permissions" not in job
        assert "cron" not in job


@pytest.mark.parametrize("script", SCRIPTS)
def test_the_scripts_are_executable(script):
    assert os.access(ROOT / "templates" / script, os.X_OK)


def test_no_git_vendored_command_reads_them():
    """The tools are not married: nothing in the commands git-vendored
    installs names the shipped jobs or their scripts."""
    for name in ("install", "remove", "check", "audit", "feedback"):
        text = (ROOT / "templates" / name).read_text()
        for shipped in ("jobs.json",) + SCRIPTS:
            assert shipped not in text, f"templates/{name} names {shipped}"


def test_readme_gives_the_include_line():
    readme = (ROOT / "README.md").read_text()
    assert "## The jobs git-vendored ships" in readme
    line = ('"include": [{"path": ".vendored/pkg/git-vendored/jobs.json", '
            '"jobs": {"update-vendored": {"secrets": ["CICD_WRITE_TOKEN"]}, '
            '"remove-vendored": {"secrets": ["CICD_WRITE_TOKEN"]}}}]')
    assert line in readme
