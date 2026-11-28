"""The update hands over to the target git-vendored before installing.

The installed .vendored/install, run for the normal update (`all`, or
git-vendored by name or repo), resolves the target git-vendored through git
and runs that version's templates/install with the same arguments, so a
defect in the installed installer proper cannot stop the update.

git-vendored here is a local repository (the ``vendor_repo`` fixture's
file:// URLs): nothing reaches the network and no real token is read.
"""

import base64
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "templates" / "install"


def _load():
    loader = importlib.machinery.SourceFileLoader("vendored_install_handover",
                                                  str(INSTALL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(INSTALL)
    loader.exec_module(module)
    return module


inst = _load()

SENTINEL = "sentinel-token-deff"

# A stand-in for the target version's templates/install: records its argv,
# cwd and the handover variable, and exits with HANDOVER_TEST_EXIT.
RECORDER = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["HANDOVER_TEST_LOG"], "w") as f:
    json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(),
               "handover": os.environ.get("GIT_VENDORED_HANDOVER"),
               "script": os.path.abspath(__file__)}, f)
sys.exit(int(os.environ.get("HANDOVER_TEST_EXIT", "0")))
"""


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    """cwd: a repository with git-vendored installed at 0.0.1."""
    path = tmp_path / "adopter"
    (path / ".vendored" / "manifests").mkdir(parents=True)
    (path / ".vendored" / "configs").mkdir()
    (path / ".vendored" / "install").write_text("# installed\n")
    (path / ".vendored" / "manifests" / "git-vendored.version").write_text(
        "0.0.1\n")
    monkeypatch.chdir(path)
    # The running module is the installed .vendored/install.
    monkeypatch.setattr(inst, "__file__", str(path / ".vendored" / "install"))
    monkeypatch.setenv("HANDOVER_TEST_LOG", str(tmp_path / "handover.json"))
    monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)
    monkeypatch.delenv("VENDORED_VENDOR", raising=False)
    monkeypatch.delenv("VENDORED_VERSION", raising=False)
    return path


@pytest.fixture
def gv(vendor_repo, adopter):
    """A git-vendored repo tagged v0.0.1 and v0.2.0, registered in adopter."""
    repo = vendor_repo("git-vendored")
    repo.write("templates/install", RECORDER)
    repo.commit("one")
    repo.tag("v0.0.1")
    repo.commit("two")
    repo.tag("v0.2.0", annotated=True)
    repo.tag("v0.10.0-rc1")
    repo.tag("latest")
    repo.tag("component/v9.0.0")
    register(adopter, repo.url)
    return repo


def register(adopter, repo, **fields):
    registry = {"repo": repo, **fields}
    (adopter / ".vendored" / "manifests" / "git-vendored.registry").write_text(
        json.dumps(registry))


def log(adopter):
    path = Path(os.environ["HANDOVER_TEST_LOG"])
    return json.loads(path.read_text()) if path.exists() else None


def spy_run(monkeypatch):
    calls = []
    real = subprocess.run

    def spy(cmd, *args, **kwargs):
        calls.append((cmd, kwargs.get("env")))
        return real(cmd, *args, **kwargs)
    monkeypatch.setattr(inst.subprocess, "run", spy)
    return calls


def spy_mkdtemp(monkeypatch):
    made = []
    real = tempfile.mkdtemp

    def spy(*args, **kwargs):
        path = real(*args, **kwargs)
        made.append(path)
        return path
    monkeypatch.setattr(inst.tempfile, "mkdtemp", spy)
    return made


def run_handover(argv):
    with pytest.raises(SystemExit) as exc_info:
        inst.handover(argv)
    return exc_info.value.code


# ── when it hands over ────────────────────────────────────────────────────

class TestHandsOver:
    def test_all_hands_over_to_latest_with_same_argv(self, gv, adopter,
                                                     monkeypatch, capsys):
        made = spy_mkdtemp(monkeypatch)
        argv = ["all", "--pr", "--deps", "install", "--force"]
        assert run_handover(argv) == 0
        rec = log(adopter)
        assert rec["argv"] == argv
        assert rec["handover"] == "0.2.0"
        assert os.path.realpath(rec["cwd"]) == os.path.realpath(adopter)
        assert len(made) == 1
        assert rec["script"] == os.path.join(made[0], "templates", "install")
        assert not os.path.realpath(made[0]).startswith(
            os.path.realpath(adopter))
        assert not os.path.exists(made[0])
        assert "0.0.1 -> 0.2.0" in capsys.readouterr().out

    def test_git_vendored_by_name(self, gv, adopter):
        assert run_handover(["git-vendored"]) == 0
        assert log(adopter)["argv"] == ["git-vendored"]

    def test_git_vendored_by_repo(self, gv, adopter):
        assert run_handover([gv.url, "--version=0.2.0"]) == 0
        assert log(adopter)["handover"] == "0.2.0"

    def test_requested_version(self, gv, adopter):
        (adopter / ".vendored/manifests/git-vendored.version").write_text(
            "0.2.0\n")
        assert run_handover(["all", "--version", "v0.0.1"]) == 0
        rec = log(adopter)
        assert rec["handover"] == "0.0.1"
        assert rec["argv"] == ["all", "--version", "v0.0.1"]

    def test_exit_code_propagated_and_checkout_removed(self, gv, adopter,
                                                       monkeypatch):
        monkeypatch.setenv("HANDOVER_TEST_EXIT", "3")
        made = spy_mkdtemp(monkeypatch)
        assert run_handover(["all", "--pr"]) == 3
        assert made and not os.path.exists(made[0])

    def test_env_arguments(self, gv, adopter, monkeypatch):
        monkeypatch.setenv("VENDORED_VENDOR", " all ")
        monkeypatch.setenv("VENDORED_VERSION", "0.2.0")
        assert run_handover(["--name", "x", "--deps=warn"]) == 0
        assert log(adopter)["handover"] == "0.2.0"

    def test_not_installed_before(self, gv, adopter, capsys):
        os.remove(".vendored/manifests/git-vendored.version")
        assert run_handover(["all"]) == 0
        assert "(none) -> 0.2.0" in capsys.readouterr().out
        assert log(adopter)["handover"] == "0.2.0"

    def test_force_hands_over_at_installed_version(self, gv, adopter):
        (adopter / ".vendored/manifests/git-vendored.version").write_text(
            "0.2.0\n")
        assert run_handover(["all", "--force"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert run_handover(["all", "--force", "--version", "0.2.0"]) == 0

    def test_repo_from_config_vendor_block(self, gv, adopter):
        os.remove(".vendored/manifests/git-vendored.registry")
        (adopter / ".vendored/configs/git-vendored.json").write_text(
            json.dumps({"_vendor": {"repo": gv.url}}))
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"

    def test_repo_from_config_top_level(self, gv, adopter):
        os.remove(".vendored/manifests/git-vendored.registry")
        (adopter / ".vendored/configs/git-vendored.json").write_text(
            json.dumps({"repo": gv.url}))
        assert run_handover(["all"]) == 0


# ── when it does not ──────────────────────────────────────────────────────

class TestNoHandover:
    @pytest.mark.parametrize("argv", [
        ["--list"], ["all", "--post-install-only"], ["--help"], ["-h"],
        ["tool"], ["owner/tool"], [], ["  "],
    ])
    def test_skipped(self, gv, adopter, monkeypatch, argv):
        calls = spy_run(monkeypatch)
        assert inst.handover(argv) is None
        assert calls == []

    def test_handover_variable_set(self, gv, adopter, monkeypatch):
        monkeypatch.setenv(inst.HANDOVER_ENV, "0.2.0")
        calls = spy_run(monkeypatch)
        assert inst.handover(["all"]) is None
        assert calls == []

    def test_not_the_installed_script(self, gv, adopter, monkeypatch):
        monkeypatch.setattr(inst, "__file__", str(INSTALL))
        calls = spy_run(monkeypatch)
        assert inst.handover(["all"]) is None
        assert calls == []

    def test_installed_is_requested_version(self, gv, adopter, monkeypatch):
        calls = spy_run(monkeypatch)
        made = spy_mkdtemp(monkeypatch)
        assert inst.handover(["all", "--version", "0.0.1"]) is None
        assert calls == [] and made == []

    def test_installed_is_latest(self, gv, adopter, monkeypatch):
        (adopter / ".vendored/manifests/git-vendored.version").write_text(
            "0.2.0\n")
        calls = spy_run(monkeypatch)
        made = spy_mkdtemp(monkeypatch)
        assert inst.handover(["all"]) is None
        assert [c[0][:2] for c in calls] == [["git", "ls-remote"]]
        assert made == []
        assert log(adopter) is None

    def test_default_argv_is_sys_argv(self, gv, adopter, monkeypatch):
        monkeypatch.setattr(inst.sys, "argv", ["x", "--list"])
        assert inst.handover() is None


# ── failures: no fallback to the installed installer ──────────────────────

class TestFailure:
    def test_unreadable_repo(self, vendor_repo, adopter, tmp_path, capsys,
                             monkeypatch):
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        missing = (tmp_path / "nowhere").as_uri()
        register(adopter, missing)
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert f"::error::git-vendored handover: cannot list the tags of " \
               f"{missing}" in out
        assert "install.sh <X.Y.Z>" in out
        assert "not used in its place" in out
        assert SENTINEL not in out
        assert log(adopter) is None

    def test_no_such_version(self, gv, adopter, capsys):
        assert run_handover(["all", "--version", "7.7.7"]) == 1
        assert "cannot find version 7.7.7 in" in capsys.readouterr().out

    def test_no_version_tags(self, vendor_repo, adopter, capsys):
        repo = vendor_repo("empty-gv")
        repo.commit("one")
        repo.tag("latest")
        register(adopter, repo.url)
        assert run_handover(["all"]) == 1
        assert "cannot find version latest" in capsys.readouterr().out

    def test_clone_fails(self, gv, adopter, monkeypatch, capsys):
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        real = subprocess.run

        def run(cmd, *args, **kwargs):
            if cmd[:2] == ["git", "clone"]:
                return subprocess.CompletedProcess(
                    cmd, 128, "", f"fatal: denied {SENTINEL}\n")
            return real(cmd, *args, **kwargs)
        monkeypatch.setattr(inst.subprocess, "run", run)
        made = spy_mkdtemp(monkeypatch)
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert "cannot fetch v0.2.0 of" in out
        assert "fatal: denied ***" in out and SENTINEL not in out
        assert made and not os.path.exists(made[0])

    def test_no_installer_at_tag(self, vendor_repo, adopter, capsys,
                                 monkeypatch):
        repo = vendor_repo("bare-gv")
        repo.write("README", "x")
        repo.commit("one")
        repo.tag("v1.0.0")
        register(adopter, repo.url)
        made = spy_mkdtemp(monkeypatch)
        assert run_handover(["all"]) == 1
        assert "cannot find templates/install at v1.0.0" in \
            capsys.readouterr().out
        assert made and not os.path.exists(made[0])


# ── pieces ────────────────────────────────────────────────────────────────

class TestPieces:
    def test_parse(self, monkeypatch):
        monkeypatch.delenv("VENDORED_VENDOR", raising=False)
        monkeypatch.delenv("VENDORED_VERSION", raising=False)
        assert inst._hv_parse(["all", "--version"]) == \
            ("all", "latest", False, False)
        assert inst._hv_parse(["--version", "1.2.3", "all", "x"]) == \
            ("all", "1.2.3", False, False)
        assert inst._hv_parse(["all", "--allow-labelled", "--version", "1.0.0"]) \
            == ("all", "1.0.0", False, True)
        assert inst._hv_parse(["--list=x"]) is None

    def test_url(self):
        assert inst._hv_url("o/r") == "https://github.com/o/r.git"
        assert inst._hv_url("git@h:o/r.git") == "git@h:o/r.git"
        assert inst._hv_url("a/b/c") == "a/b/c"

    def test_registry_unreadable_or_not_an_object(self, adopter):
        reg = adopter / ".vendored/manifests/git-vendored.registry"
        reg.write_text("not json")
        cfg = adopter / ".vendored/configs/git-vendored.json"
        cfg.write_text("[1]")
        assert inst._hv_registry() == {}
        cfg.write_text(json.dumps({"_vendor": {"private": True}}))
        assert inst._hv_registry() == {}

    def test_token_order(self, monkeypatch):
        assert inst._hv_token(False) == ""
        monkeypatch.setenv("GITHUB_TOKEN", "gt")
        monkeypatch.setenv("VENDOR_PAT", "vp")
        assert inst._hv_token(False) == "gt"
        assert inst._hv_token(True) == "vp"
        monkeypatch.setenv("CICD_WRITE_TOKEN", "w")
        assert inst._hv_token(True) == "w"
        monkeypatch.setenv("CICD_READ_TOKEN", "r")
        assert inst._hv_token(True) == "r"
        monkeypatch.setenv("GH_TOKEN", "gh")
        assert inst._hv_token(False) == "gh"

    def test_private_registry_reads_with_read_token(self, gv, adopter,
                                                    monkeypatch):
        register(adopter, gv.url, private=True)
        monkeypatch.setenv("CICD_READ_TOKEN", SENTINEL)
        calls = spy_run(monkeypatch)
        assert run_handover(["all"]) == 0
        git_envs = [env for cmd, env in calls if cmd[0] == "git"]
        assert git_envs
        for env in git_envs:
            n = int(env["GIT_CONFIG_COUNT"])
            assert env[f"GIT_CONFIG_VALUE_{n - 2}"] == ""
            assert env[f"GIT_CONFIG_VALUE_{n - 1}"].startswith(
                "Authorization: Basic ")
        for cmd, _ in calls:
            assert not any(SENTINEL in part for part in cmd)
        # The target's run gets the plain environment, not the header.
        child_env = calls[-1][1]
        assert child_env[inst.HANDOVER_ENV] == "0.2.0"
        assert not any("Authorization" in v for v in child_env.values())

    def test_git_env_resets_inherited(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'http.extraheader'='x'")
        monkeypatch.setenv("GIT_CONFIG_COUNT", "bogus")
        env = inst._hv_git_env("", "file:///x")
        assert "GIT_CONFIG_PARAMETERS" not in env
        assert env["GIT_CONFIG_COUNT"] == "1"
        assert env["GIT_CONFIG_KEY_0"] == "http.file:///x.extraHeader"
        assert env["GIT_CONFIG_VALUE_0"] == ""
        assert env["GIT_TERMINAL_PROMPT"] == "0"

    def test_scrub(self):
        assert inst._hv_scrub(None, "t") == ""
        assert inst._hv_scrub(" a t b ", "t") == "a *** b"
        assert inst._hv_scrub("a t", "") == "a t"


# ── acceptance: a broken installed installer still updates ────────────────

BROKEN = '''

def _broken(*args, **kwargs):
    print("::error::broken installer proper: vendor read")
    sys.exit(97)


ls_remote = list_tags = fetch_vendor = resolve_version = _broken
'''

TOOL_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" > "$VENDOR_MANIFEST"
"""

GV_REGISTRY = {
    "install_branch": "chore/install-git-vendored",
    "protected": [".vendored/**", ".github/workflows/install-vendored.yml",
                  ".github/workflows/check-vendor.yml"],
    "allowed": [".vendored/config.json"],
}


def broken_candidate():
    """The candidate with its installer-proper vendor reads failing at once."""
    text = INSTALL.read_text()
    marker = '\nif __name__ == "__main__":'
    assert text.count(marker) == 1
    return text.replace(marker, BROKEN + marker)


def git_vendored_release(vendor_repo, version):
    """A file:// git-vendored at `version`: this commit's code."""
    repo = vendor_repo("git-vendored")
    shutil.copy(ROOT / "install.sh", repo.path / "install.sh")
    shutil.copy(ROOT / "git-host.requires.json",
                repo.path / "git-host.requires.json")
    shutil.copytree(ROOT / "templates", repo.path / "templates",
                    ignore=shutil.ignore_patterns("__pycache__"))
    repo.commit("release")
    repo.tag(f"v{version}")
    return repo


def run_program(script, args, cwd):
    return subprocess.run([sys.executable, str(script), *args], cwd=str(cwd),
                          capture_output=True, text=True, timeout=120,
                          env=dict(os.environ))


@pytest.fixture
def consumer(vendor_repo, tmp_path, monkeypatch):
    """A repository with git-vendored 0.0.1 (broken) and tool at 1.0.0."""
    monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)
    tool = vendor_repo("tool")
    tool.write("install.sh", TOOL_INSTALL_SH)
    tool.write("tool.sh", "echo one\n")
    tool.commit("v1")
    tool.tag("v1.0.0")
    gv = git_vendored_release(vendor_repo, "9.0.0")

    path = tmp_path / "consumer"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    added = run_program(INSTALL, [tool.url, "--version", "1.0.0"], path)
    assert added.returncode == 0, added.stdout + added.stderr
    tool.write("tool.sh", "echo two\n")
    tool.commit("v1.1")
    tool.tag("v1.1.0")

    manifests = path / ".vendored" / "manifests"
    (manifests / "git-vendored.registry").write_text(
        json.dumps({"repo": gv.url, **GV_REGISTRY}))
    (path / ".vendored" / "configs" / "git-vendored.json").write_text("{}\n")
    (manifests / "git-vendored.version").write_text("0.0.1\n")
    (path / ".vendored" / "install").write_text(broken_candidate())
    return path, gv


class TestBrokenInstalledInstaller:
    def test_broken_without_handover(self, consumer, monkeypatch):
        path, _ = consumer
        monkeypatch.setenv(inst.HANDOVER_ENV, "skip")
        result = run_program(".vendored/install", ["all"], path)
        assert result.returncode == 97
        assert "broken installer proper" in result.stdout

    @pytest.mark.parametrize("target", ["all", "git-vendored"])
    def test_update_command_brings_target_version(self, consumer, target):
        path, _ = consumer
        result = run_program(".vendored/install", [target], path)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert "handing the update over to git-vendored v9.0.0" in out
        assert "broken installer proper" not in out
        manifests = path / ".vendored" / "manifests"
        assert (manifests / "git-vendored.version").read_text().strip() == \
            "9.0.0"
        assert (path / ".vendored" / "install").read_text() == \
            INSTALL.read_text()
        # The upgrade installs what git-vendored requires of its host, under
        # .vendored/pkg/git-vendored/, and lists it in the manifest.
        requires = ".vendored/pkg/git-vendored/git-host.requires.json"
        assert (path / requires).read_text() == \
            (ROOT / "git-host.requires.json").read_text()
        assert requires in \
            (manifests / "git-vendored.files").read_text().splitlines()
        tool_version = (manifests / "tool.version").read_text().strip()
        if target == "all":
            assert tool_version == "1.1.0"
            assert (path / ".vendored/pkg/tool/tool.sh").read_text() == \
                "echo two\n"
        else:
            assert tool_version == "1.0.0"
        assert not (path / ".github/workflows/install-vendored.yml").exists()


# ── the target resolved through git-deps ──────────────────────────────────

from conftest import git_deps_answer  # noqa: E402


@pytest.fixture
def fresh_run(monkeypatch):
    monkeypatch.setattr(inst, "_LABELS_NOT_CONSULTED_SAID", False)


def gd_ok(version, sha, **fields):
    return git_deps_answer("ok", version, f"v{version}", sha, **fields)


class TestGitDeps:
    def test_present_ok_hands_over_to_its_answer(self, gv, adopter,
                                                 git_deps_stub, fresh_run,
                                                 capsys):
        # The newest tag is v0.3.0; git-deps passes it over for v0.2.0.
        gv.commit("three")
        gv.tag("v0.3.0")
        stub = git_deps_stub({"latest": gd_ok("0.2.0", gv.rev("v0.2.0^{}"))})
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        (call,) = stub.calls()
        assert call["argv"] == ["resolve", "--source", f"git:{gv.url}",
                                "--request", "latest", "--json"]
        assert "labels were not consulted" not in capsys.readouterr().out

    def test_present_ok_at_installed_version(self, gv, adopter, git_deps_stub,
                                             fresh_run):
        git_deps_stub({"latest": gd_ok("0.0.1", gv.rev("v0.0.1"))})
        assert inst.handover(["all"]) is None
        assert log(adopter) is None

    @pytest.mark.parametrize("status,expected", [
        ("unknown", "git-deps: unknown"),
        ("error", "git-deps: error"),
        ("ok", "git-deps: ok"),  # ok without a version or tag
    ])
    def test_present_not_ok_fails_without_cloning(
            self, gv, adopter, git_deps_stub, fresh_run, monkeypatch, capsys,
            status, expected):
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        made = spy_mkdtemp(monkeypatch)
        git_deps_stub({"*": git_deps_answer(status, error=f"no {SENTINEL}")})
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert expected in out
        assert "::error::git-vendored handover: cannot resolve version latest" in out
        assert "no ***" in out and SENTINEL not in out
        assert "The installed installer is not used in its place." in out
        assert made == [] and log(adopter) is None

    def test_present_finding_fails(self, gv, adopter, git_deps_stub,
                                   fresh_run, capsys):
        git_deps_stub({"*": git_deps_answer("finding", labels=[
            {"name": "defect", "reason": "bad", "fixed_in": "0.3.0"}, "odd",
            {"name": "eol"}])})
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert "cannot find a version no label rules out of" in out
        assert "  defect: bad (fixed in 0.3.0)" in out
        assert "  odd" in out and "  eol: (no reason given)" in out
        assert run_handover(["all", "--version", "0.2.0"]) == 1
        assert "install version 0.2.0 (ruled out by a label)" in \
            capsys.readouterr().out

    def test_absent_is_todays_target_with_the_line(self, gv, adopter,
                                                   no_git_deps, fresh_run,
                                                   capsys):
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        out = capsys.readouterr().out
        assert out.count("labels were not consulted") == 1
        assert "::warning::git-deps not found" in out

    @pytest.mark.parametrize("answer,why", [
        (dict(git_deps_answer(), format=2), "answered format 2"),
        ("nope", "did not print one JSON object"),
    ])
    def test_unusable_falls_back(self, gv, adopter, git_deps_stub, fresh_run,
                                 capsys, answer, why):
        git_deps_stub({"*": answer})
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        out = capsys.readouterr().out
        assert why in out and "labels were not consulted" in out

    def test_not_runnable_falls_back(self, gv, adopter, git_deps_stub,
                                     fresh_run, capsys):
        git_deps_stub({"*": gd_ok("0.0.1", "0" * 40)}, mode=0o644)
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert "cannot be run" in capsys.readouterr().out

    def test_line_printed_once_a_run(self, gv, adopter, no_git_deps,
                                     fresh_run, capsys):
        (adopter / ".vendored/manifests/git-vendored.version").write_text(
            "0.2.0\n")
        assert inst.handover(["all"]) is None
        inst.say_labels_not_consulted("not found")
        assert capsys.readouterr().out.count("labels were not consulted") == 1

    def test_token_only_in_env(self, gv, adopter, git_deps_stub, fresh_run,
                               monkeypatch):
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        stub = git_deps_stub({"latest": gd_ok("0.2.0", gv.rev("v0.2.0^{}"))})
        assert run_handover(["all"]) == 0
        (call,) = stub.calls()
        assert not any(SENTINEL in a for a in call["argv"])
        basic = base64.b64encode(f"x-access-token:{SENTINEL}".encode()).decode()
        n = int(call["env"]["GIT_CONFIG_COUNT"])
        assert f"Authorization: Basic {basic}" in [
            call["env"][f"GIT_CONFIG_VALUE_{i}"] for i in range(n)]


class TestGitDepsLabelled:
    def _labelled(self, gv, git_deps_stub):
        sha = gv.rev("v0.2.0^{}")
        return git_deps_stub({"0.2.0": git_deps_answer(
            "finding", "0.2.0", "v0.2.0", sha, exit_code=1, labels=[
                {"name": "defect", "reason": "no install works",
                 "fixed_in": "0.3.0"}])})

    def test_refused_by_name_without_cloning(self, gv, adopter, git_deps_stub,
                                             fresh_run, monkeypatch, capsys):
        self._labelled(gv, git_deps_stub)
        made = spy_mkdtemp(monkeypatch)
        assert run_handover(["all", "--version", "0.2.0"]) == 1
        out = capsys.readouterr().out
        assert "install version 0.2.0 (ruled out by a label)" in out
        assert "  defect: no install works (fixed in 0.3.0)" in out
        assert "--version 0.2.0 --allow-labelled. Nothing was changed." in out
        assert made == [] and log(adopter) is None

    def test_allow_labelled_hands_over_and_forwards_the_flag(
            self, gv, adopter, git_deps_stub, fresh_run, capsys):
        self._labelled(gv, git_deps_stub)
        argv = ["all", "--version", "0.2.0", "--allow-labelled"]
        assert run_handover(argv) == 0
        rec = log(adopter)
        assert rec["handover"] == "0.2.0" and rec["argv"] == argv
        out = capsys.readouterr().out
        assert ("::warning::git-vendored 0.2.0 is ruled out by a label; "
                "handing over to it because --allow-labelled was given:") in out
        assert "::warning::  defect: no install works (fixed in 0.3.0)" in out

    def test_allow_labelled_without_version_in_answer_refused(
            self, gv, adopter, git_deps_stub, fresh_run, capsys):
        git_deps_stub({"*": git_deps_answer("finding", labels=[])})
        assert run_handover(["all", "--version", "0.2.0",
                             "--allow-labelled"]) == 1
        assert "ruled out by a label" in capsys.readouterr().out

    def test_latest_all_ruled_out_fails_with_the_flag(self, gv, adopter,
                                                      git_deps_stub, fresh_run,
                                                      capsys):
        git_deps_stub({"latest": git_deps_answer("finding", labels=[
            {"name": "eol", "reason": "old"}])})
        for argv in (["all"], ["all", "--allow-labelled"]):
            assert run_handover(argv) == 1
            out = capsys.readouterr().out
            assert "cannot find a version no label rules out of" in out
            assert log(adopter) is None


class TestGitDepsOverride:
    def _next(self, gv):
        gv.git("checkout", "-q", "-b", "next")
        gv.write("templates/install", RECORDER + "# next\n")
        sha = gv.commit("next")
        gv.git("checkout", "-q", "main")
        return sha

    @pytest.mark.parametrize("ref_kind", ["branch", "sha"])
    def test_hands_over_to_the_override_commit(self, gv, adopter,
                                               git_deps_stub, fresh_run,
                                               monkeypatch, capsys, ref_kind):
        sha = self._next(gv)
        ref = "next" if ref_kind == "branch" else sha
        git_deps_stub({"*": git_deps_answer("ok", None, None, sha,
                                            overridden=True, override=ref)})
        made = spy_mkdtemp(monkeypatch)
        assert run_handover(["all"]) == 0
        rec = log(adopter)
        assert rec["handover"] == ref
        out = capsys.readouterr().out
        assert (f"::warning::git-vendored: handing over to override {ref} "
                f"({sha}), not a release; labels not consulted") in out
        assert f"handing the update over to git-vendored {ref} ({sha})" in out
        assert made and not os.path.exists(made[0])

    def test_already_at_the_override(self, gv, adopter, git_deps_stub,
                                     fresh_run):
        sha = self._next(gv)
        (adopter / ".vendored/manifests/git-vendored.version").write_text(
            "next\n")
        (adopter / ".vendored/manifests/git-vendored.commit").write_text(
            sha + "\n")
        git_deps_stub({"*": git_deps_answer("ok", None, None, sha,
                                            overridden=True, override="next")})
        assert inst.handover(["all"]) is None
        # The branch moved: the recorded commit is not the answer's.
        (adopter / ".vendored/manifests/git-vendored.commit").write_text(
            "0" * 40 + "\n")
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "next"

    def test_override_commit_that_cannot_be_fetched(self, gv, adopter,
                                                    git_deps_stub, fresh_run,
                                                    capsys):
        git_deps_stub({"*": git_deps_answer("ok", None, None, "2" * 40,
                                            overridden=True, override="gone")})
        assert run_handover(["all"]) == 1
        assert f"cannot fetch gone ({'2' * 40}) of" in capsys.readouterr().out
        assert log(adopter) is None

    def test_override_answer_without_sha_fails(self, gv, adopter,
                                               git_deps_stub, fresh_run,
                                               capsys):
        git_deps_stub({"*": git_deps_answer("ok", None, None, None,
                                            overridden=True, override="next")})
        assert run_handover(["all"]) == 1
        assert "git-deps: ok" in capsys.readouterr().out

    def test_pr_refused_while_overrides_set(self, gv, adopter, git_deps_stub,
                                            fresh_run, monkeypatch, capsys):
        stub = git_deps_stub({"*": git_deps_answer("ok", "0.2.0", "v0.2.0",
                                                   "0" * 40)})
        monkeypatch.setenv("GIT_DEPS_OVERRIDES", "git-vendored=next")
        assert run_handover(["all", "--pr"]) == 1
        out = capsys.readouterr().out
        assert "--pr is refused while GIT_DEPS_OVERRIDES is set" in out
        assert stub.calls() == [] and log(adopter) is None
        # Without --pr the handover goes on.
        assert run_handover(["all"]) == 0
