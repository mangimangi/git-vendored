"""A pull request requests auto-merge when every vendor it changes allows it.

gv-f46b. One rule for one vendor and for several: auto-merge is requested
when every vendor the pull request changes has `"automerge": true`, and not
when any one of them has it false or unset. A vendor an `all` run skipped
does not count. The body says which, in one line; a refused request (the host
does not allow auto-merge) leaves the pull request open and the run
successful, with a line saying so.

Vendors are local repositories (file:// URLs) and git is real; `gh` is the
double the suite uses for pull requests (the boundary install's tests
replace).
"""

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest


ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "templates" / "install"


def _load():
    loader = importlib.machinery.SourceFileLoader("vendored_install_automerge",
                                                  str(INSTALL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(INSTALL)
    loader.exec_module(module)
    return module


inst = _load()

INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" > "$VENDOR_MANIFEST"
"""

PR_URL = "https://github.com/o/r/pull/9"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t",
       "-c", "commit.gpgsign=false"]


@pytest.fixture(autouse=True)
def _fresh_run(monkeypatch):
    inst._LABELS_READ.clear()
    for name in (inst.HANDOVER_ENV, "VENDORED_PRIVATE", "VENDORED_VENDOR",
                 "VENDORED_VERSION", "CICD_WRITE_TOKEN", "VENDOR_PAT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "workflow-token")


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def _main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def set_registry(adopter, name, **fields):
    path = adopter / ".vendored" / "manifests" / f"{name}.registry"
    reg = json.loads(path.read_text())
    for key, value in fields.items():
        if value is None:
            reg.pop(key, None)
        else:
            reg[key] = value
    path.write_text(json.dumps(reg))


def vendors(vendor_repo, adopter, monkeypatch, tmp_path, automerge,
            skipped=()):
    """Each vendor of `automerge` (name -> true/false/None for unset) at
    1.0.0 with 1.1.0 released, committed and pushed to a scratch origin;
    the ones in `skipped` cannot be read."""
    for name, value in automerge.items():
        repo = vendor_repo(name)
        repo.write("install.sh", INSTALL_SH)
        for v in ("1.0.0", "1.1.0"):
            repo.write("tool.sh", f"echo {name} {v}\n")
            repo.commit(v)
            repo.tag(f"v{v}")
        _main(monkeypatch, repo.url, "--version", "1.0.0")
        set_registry(adopter, name, automerge=value)
    for name in skipped:
        set_registry(adopter, name,
                     repo=(tmp_path / f"no-such-{name}").as_uri())
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run([*GIT, "remote", "add", "origin", str(origin)], check=True)
    subprocess.run([*GIT, "add", "-A"], check=True)
    subprocess.run([*GIT, "commit", "-q", "-m", "base"], check=True)


@pytest.fixture
def gh(monkeypatch):
    """Replace `gh` (pull request and merge calls); git stays real."""
    calls = []
    state = {"merge": MagicMock(returncode=0, stdout="", stderr="")}
    real = inst.subprocess.run

    def run(cmd, *args, **kwargs):
        if cmd[0] == "gh":
            calls.append(cmd)
            if cmd[:3] == ["gh", "pr", "merge"]:
                return state["merge"]
            return MagicMock(returncode=0, stderr="", stdout=PR_URL + "\n")
        return real(cmd, *args, **kwargs)
    monkeypatch.setattr(inst.subprocess, "run", run)

    class Gh:
        def refuse_merge(self, stderr):
            state["merge"] = MagicMock(returncode=1, stdout="", stderr=stderr)

        def create(self):
            (create,) = [c for c in calls if c[:3] == ["gh", "pr", "create"]]
            return create

        def body(self):
            create = self.create()
            return create[create.index("--body") + 1]

        def merges(self):
            return [c for c in calls if c[:3] == ["gh", "pr", "merge"]]
    return Gh()


def requested(gh):
    merges = gh.merges()
    assert len(merges) <= 1
    if merges:
        assert merges[0][3:] == [PR_URL, "--auto", "--squash"]
    return bool(merges)


class TestSeveralVendors:
    def test_two_changed_both_true_request_it(
            self, vendor_repo, adopter, monkeypatch, tmp_path, gh, capsys):
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": True, "beta": True})
        capsys.readouterr()
        _main(monkeypatch, "all", "--pr")
        assert requested(gh)
        create = gh.create()
        assert create[create.index("--head") + 1] == \
            inst.MULTI_VENDOR_INSTALL_BRANCH
        assert create[create.index("--title") + 1] == \
            "chore: install alpha v1.1.0, beta v1.1.0"
        assert ("**Auto-merge:** requested: every updated vendor (alpha, "
                "beta) allows it (`automerge` is `true`)." in gh.body())
        out = capsys.readouterr().out
        assert f"Auto-merge requested for {PR_URL}" in out

    def test_one_true_one_false_do_not_and_name_it(
            self, vendor_repo, adopter, monkeypatch, tmp_path, gh):
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": True, "beta": False})
        _main(monkeypatch, "all", "--pr")
        assert not requested(gh)
        assert ("**Auto-merge:** not requested: beta does not allow it "
                "(`automerge` is not `true`)." in gh.body())

    def test_two_not_allowing_are_both_named(
            self, vendor_repo, adopter, monkeypatch, tmp_path, gh):
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": None, "beta": True, "gamma": False})
        _main(monkeypatch, "all", "--pr")
        assert not requested(gh)
        assert ("**Auto-merge:** not requested: alpha, gamma do not allow "
                "it (`automerge` is not `true`)." in gh.body())

    @pytest.mark.parametrize("third", [False, None])
    def test_two_true_and_a_skipped_third_request_it(
            self, vendor_repo, adopter, monkeypatch, tmp_path, gh, third):
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": True, "beta": third, "gamma": True},
                skipped=("beta",))
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--pr")
        assert exc.value.code == 1
        assert requested(gh)
        body = gh.body()
        assert ("**Auto-merge:** requested: every updated vendor (alpha, "
                "gamma) allows it" in body)
        assert "- beta: could not be read" in body

    def test_a_current_vendor_does_not_count(
            self, vendor_repo, adopter, monkeypatch, tmp_path, gh):
        """Only the vendors the pull request changes decide."""
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": True, "beta": False})
        _main(monkeypatch, "beta")  # beta now current
        subprocess.run([*GIT, "commit", "-qam", "beta"], check=True)
        _main(monkeypatch, "all", "--pr")
        assert requested(gh)
        assert gh.create()[gh.create().index("--title") + 1] == \
            "chore: install alpha v1.1.0"


class TestOneVendor:
    @pytest.mark.parametrize("value, expected", [
        (True, True), (None, False), (False, False)],
        ids=["true", "unset", "false"])
    def test_one_vendor(self, vendor_repo, adopter, monkeypatch, tmp_path,
                        gh, value, expected):
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": value})
        _main(monkeypatch, "alpha", "--pr")
        assert requested(gh) is expected
        create = gh.create()
        assert create[create.index("--head") + 1] == \
            "chore/install-alpha-v1.1.0"
        if expected:
            assert ("**Auto-merge:** requested: every updated vendor "
                    "(alpha) allows it" in gh.body())
        else:
            assert ("**Auto-merge:** not requested: alpha does not allow it"
                    in gh.body())


class TestHostRefuses:
    @pytest.mark.parametrize("target", ["alpha", "all"])
    def test_refused_request_leaves_the_pr_open_and_the_run_successful(
            self, vendor_repo, adopter, monkeypatch, tmp_path, gh, capsys,
            target):
        vendors(vendor_repo, adopter, monkeypatch, tmp_path,
                {"alpha": True, "beta": True})
        monkeypatch.setenv("GITHUB_TOKEN", "workflow-token-123")
        gh.refuse_merge("GraphQL: Auto merge is not allowed for this "
                        "repository (workflow-token-123)")
        capsys.readouterr()
        _main(monkeypatch, target, "--pr")  # no SystemExit: the run succeeds
        assert requested(gh)
        out = capsys.readouterr().out
        assert f"Created PR: {PR_URL}" in out
        assert (f"Auto-merge could not be requested for {PR_URL} (the host "
                "may not allow auto-merge here): GraphQL: Auto merge is not "
                "allowed for this repository" in out)
        assert "the pull request stays open for a person to merge" in out
        assert "workflow-token-123" not in out

