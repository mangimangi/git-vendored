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
               "old_overrides": os.environ.get("GIT_DEPS_OVERRIDES"),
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
        # One scratch to read the labels, one checkout; both removed.
        assert len(made) == 2
        assert os.path.basename(made[0]).startswith("gv-labels-")
        checkout = made[1]
        assert os.path.basename(checkout).startswith("gv-handover-")
        assert rec["script"] == os.path.join(checkout, "templates", "install")
        assert not os.path.realpath(checkout).startswith(
            os.path.realpath(adopter))
        assert not any(os.path.exists(p) for p in made)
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
        # The tags are listed and the labels read; nothing is cloned.
        assert [c[0][:2] for c in calls][0] == ["git", "ls-remote"]
        assert not any("clone" in c[0] for c in calls)
        assert all(os.path.basename(p).startswith("gv-labels-") for p in made)
        assert not any(os.path.exists(p) for p in made)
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

    # The one token order (README, "Tokens"): private CICD_READ_TOKEN,
    # CICD_WRITE_TOKEN, VENDOR_PAT; public GITHUB_TOKEN, GH_TOKEN. The
    # handover picks as the installer's get_auth_token does.
    @pytest.mark.parametrize("env, private, public", [
        ({}, None, ""),
        ({"GH_TOKEN": "gh"}, None, "gh"),
        ({"GITHUB_TOKEN": "gt", "GH_TOKEN": "gh"}, None, "gt"),
        ({"GITHUB_TOKEN": "", "GH_TOKEN": "gh"}, None, "gh"),
        ({"VENDOR_PAT": "vp", "GITHUB_TOKEN": "gt"}, "vp", "gt"),
        ({"CICD_WRITE_TOKEN": "w", "VENDOR_PAT": "vp"}, "w", ""),
        ({"CICD_READ_TOKEN": "r", "CICD_WRITE_TOKEN": "w",
          "VENDOR_PAT": "vp", "GITHUB_TOKEN": "gt", "GH_TOKEN": "gh"},
         "r", "gt"),
    ])
    def test_token_order(self, monkeypatch, env, private, public):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        assert inst._hv_token(False) == public
        assert inst.get_auth_token() == public
        if private is not None:
            assert inst._hv_token(True) == private
            assert inst.get_auth_token(private=True) == private

    def test_vendor_pat_used_is_said_once(self, monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", "vp")
        assert inst._hv_token(True) == "vp"
        assert inst._hv_token(True) == "vp"
        err = capsys.readouterr().err
        assert [line for line in err.splitlines()
                if "CICD_READ_TOKEN" in line] == [
            "git-vendored: VENDOR_PAT is the old name of CICD_READ_TOKEN; it "
            "is still read for this release: use CICD_READ_TOKEN instead"]
        monkeypatch.setenv("CICD_READ_TOKEN", "r")
        assert inst._hv_token(True) == "r"
        assert inst._hv_token(False) == ""
        assert capsys.readouterr().err == ""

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


# ── the target resolved from labels, or at an override ────────────────────

from conftest import labels_file  # noqa: E402


@pytest.fixture
def fresh_run(monkeypatch):
    """A new run: no labels or override refs read yet."""
    inst._LABELS_READ.clear()
    inst._OVERRIDE_SHAS.clear()
    monkeypatch.delenv(OV, raising=False)
    monkeypatch.delenv(OLD_OV, raising=False)


OV, OLD_OV = "VENDORED_OVERRIDES", "GIT_DEPS_OVERRIDES"
LABELS, OLD_LABELS = "release-labels.json", "git-deps.labels.json"


def label_gv(gv, labels, name=LABELS):
    """Commit git-vendored's labels file: {tag: [(name, reason, fixed_in)]}."""
    gv.write(name, labels_file(**{
        tag: [(n, r, f, "0" * 40) for n, r, f in entries]
        for tag, entries in labels.items()}))
    gv.commit("labels")


class TestLabels:
    def test_latest_passes_over_a_labelled_newest(self, gv, adopter,
                                                  fresh_run, capsys):
        gv.commit("three")
        gv.tag("v0.3.0")
        label_gv(gv, {"v0.3.0": [("defect", "bad", "0.4.0")]})
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        out = capsys.readouterr().out
        assert ("git-vendored: passed over 0.3.0 (newer than 0.2.0): "
                "defect: bad (fixed in 0.4.0)") in out
        assert "labels were not consulted" not in out

    def test_no_labels_file_hands_over_to_the_newest(self, gv, adopter,
                                                     fresh_run, capsys):
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert "passed over" not in capsys.readouterr().out

    def test_latest_at_installed_version(self, gv, adopter, fresh_run):
        label_gv(gv, {"v0.2.0": [("eol", "old", None)]})
        assert inst.handover(["all"]) is None
        assert log(adopter) is None

    def test_refused_by_name_without_cloning(self, gv, adopter, fresh_run,
                                             monkeypatch, capsys):
        label_gv(gv, {"v0.2.0": [("defect", "no install works", "0.3.0")]})
        made = []
        real = inst.tempfile.mkdtemp
        monkeypatch.setattr(inst.tempfile, "mkdtemp", lambda *a, **k: (
            made.append(k.get("prefix")) or real(*a, **k)))
        before = sorted(p.name for p in adopter.rglob("*"))
        for requested in ("0.2.0", "v0.2.0"):
            assert run_handover(["all", "--version", requested]) == 1
            out = capsys.readouterr().out
            assert (f"cannot install version {requested} (ruled out by a "
                    "label) of") in out
            assert "  defect: no install works (fixed in 0.3.0)" in out
            assert (f"--version {requested} --allow-labelled. Nothing was "
                    "changed.") in out
        assert "gv-handover-" not in made and log(adopter) is None
        assert sorted(p.name for p in adopter.rglob("*")) == before

    def test_allow_labelled_hands_over_and_forwards_the_flag(
            self, gv, adopter, fresh_run, capsys):
        label_gv(gv, {"v0.2.0": [("defect", "no install works", "0.3.0")]})
        argv = ["all", "--version", "0.2.0", "--allow-labelled"]
        assert run_handover(argv) == 0
        rec = log(adopter)
        assert rec["handover"] == "0.2.0" and rec["argv"] == argv
        out = capsys.readouterr().out
        assert ("::warning::git-vendored 0.2.0 is ruled out by a label; "
                "handing over to it because --allow-labelled was given:") in out
        assert "::warning::  defect: no install works (fixed in 0.3.0)" in out

    def test_latest_all_ruled_out_fails_with_the_flag(self, gv, adopter,
                                                      fresh_run, capsys):
        label_gv(gv, {"v0.2.0": [("eol", "old", None)],
                      "v0.0.1": [("defect", "older", None)]})
        for argv in (["all"], ["all", "--allow-labelled"]):
            assert run_handover(argv) == 1
            out = capsys.readouterr().out
            assert "cannot find a version no label rules out of" in out
            assert "  0.2.0: eol: old" in out
            assert "  0.0.1: defect: older" in out
            assert log(adopter) is None

    def test_unreadable_labels_fail(self, gv, adopter, fresh_run,
                                    monkeypatch, capsys):
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        gv.write(LABELS, f'{{"format": 2, "x": "{SENTINEL}"}}')
        gv.commit("format 2")
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert ("::error::git-vendored handover: cannot read the labels "
                "(release-labels.json) of") in out
        assert "has format 2" in out
        assert "The installed installer is not used in its place." in out
        assert log(adopter) is None

    def test_labels_read_with_the_token_in_env_only(self, gv, adopter,
                                                    fresh_run, monkeypatch):
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        calls = spy_run(monkeypatch)
        assert run_handover(["all"]) == 0
        basic = base64.b64encode(f"x-access-token:{SENTINEL}".encode()).decode()
        fetch = [env for cmd, env in calls if "fetch" in cmd and "HEAD" in cmd]
        assert fetch
        n = int(fetch[0]["GIT_CONFIG_COUNT"])
        assert f"Authorization: Basic {basic}" in [
            fetch[0][f"GIT_CONFIG_VALUE_{i}"] for i in range(n)]
        assert not any(SENTINEL in " ".join(cmd) or basic in " ".join(cmd)
                       for cmd, _ in calls)


class TestOverride:
    def _next(self, gv):
        gv.git("checkout", "-q", "-b", "next")
        gv.write("templates/install", RECORDER + "# next\n")
        sha = gv.commit("next")
        gv.git("checkout", "-q", "main")
        return sha

    @pytest.mark.parametrize("ref_kind", ["branch", "sha"])
    def test_hands_over_to_the_override_commit(self, gv, adopter, fresh_run,
                                               monkeypatch, capsys, ref_kind):
        sha = self._next(gv)
        ref = "next" if ref_kind == "branch" else sha
        # Labels do not matter under an override.
        label_gv(gv, {"v0.2.0": [("defect", "bad", None)]})
        monkeypatch.setenv(OV, f"git-vendored={ref}")
        made = spy_mkdtemp(monkeypatch)
        assert run_handover(["all"]) == 0
        rec = log(adopter)
        assert rec["handover"] == ref
        out = capsys.readouterr().out
        assert (f"::warning::git-vendored: handing over to override {ref} "
                f"({sha}), not a release; labels not consulted") in out
        assert f"handing the update over to git-vendored {ref} ({sha})" in out
        assert made and not any(os.path.exists(p) for p in made)

    def test_by_url_with_git_prefix(self, gv, adopter, fresh_run,
                                    monkeypatch):
        self._next(gv)
        monkeypatch.setenv(OV, f"git:{gv.url}=next")
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "next"

    def test_tag_override_hands_over_as_its_version(self, gv, adopter,
                                                    fresh_run, monkeypatch):
        monkeypatch.setenv(OV, "git-vendored=v0.2.0")
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"

    def test_already_at_the_override(self, gv, adopter, fresh_run,
                                     monkeypatch):
        sha = self._next(gv)
        (adopter / ".vendored/manifests/git-vendored.version").write_text(
            "next\n")
        (adopter / ".vendored/manifests/git-vendored.commit").write_text(
            sha + "\n")
        monkeypatch.setenv(OV, "git-vendored=next")
        assert inst.handover(["all"]) is None
        # The branch moved: the recorded commit is not the ref's.
        (adopter / ".vendored/manifests/git-vendored.commit").write_text(
            "0" * 40 + "\n")
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "next"

    @pytest.mark.parametrize("value, why", [
        ("git-vendored=gone", "has no tag or branch gone"),
        ("git-vendored=" + "2" * 40, "has no commit " + "2" * 40),
        ("git-vendored=next,x", "'x' is not a <name-or-source>=<ref> pair"),
    ])
    def test_bad_override_fails(self, gv, adopter, fresh_run, monkeypatch,
                                capsys, value, why):
        monkeypatch.setenv(OV, value)
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert ("::error::git-vendored handover: cannot use "
                "VENDORED_OVERRIDES for") in out
        assert why in out
        assert log(adopter) is None

    def test_other_vendor_override_resolves_as_usual(self, gv, adopter,
                                                     fresh_run, monkeypatch):
        monkeypatch.setenv(OV, "tool=next")
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"

    def test_override_commit_that_cannot_be_fetched(self, gv, adopter,
                                                    fresh_run, monkeypatch,
                                                    capsys):
        sha = self._next(gv)
        monkeypatch.setenv(OV, "git-vendored=next")
        monkeypatch.setattr(inst, "_hv_fetch_commit", lambda *a: (
            subprocess.CompletedProcess([], 128, "", "fatal: gone")))
        assert run_handover(["all"]) == 1
        assert f"cannot fetch next ({sha}) of" in capsys.readouterr().out
        assert log(adopter) is None

    def test_fetch_commit_failure_is_returned(self, gv, adopter, tmp_path):
        result = inst._hv_fetch_commit(gv.url, "3" * 40, str(tmp_path / "co"),
                                       "")
        assert result.returncode != 0

    def test_pr_refused_while_overrides_set(self, gv, adopter, fresh_run,
                                            monkeypatch, capsys):
        monkeypatch.setenv(OV, "git-vendored=next")
        assert run_handover(["all", "--pr"]) == 1
        out = capsys.readouterr().out
        assert "--pr is refused while VENDORED_OVERRIDES is set" in out
        assert log(adopter) is None

    def test_pr_not_refused_when_empty(self, gv, adopter, fresh_run,
                                       monkeypatch):
        monkeypatch.setenv(OV, "")
        monkeypatch.setenv(OLD_OV, " ")
        assert run_handover(["all", "--pr"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert log(adopter)["old_overrides"] == " "


# ── the old names, read for one release ───────────────────────────────────

def naming(err, new):
    """The stderr lines that name `new`."""
    return [line for line in err.splitlines() if new in line]


def notice(old, new, where=""):
    return (f"git-vendored: {old}{where} is the old name of {new}; it is "
            f"still read for this release: use {new} instead")


class TestOldOverrideName:
    def test_only_new_is_passed_on_under_the_old_name_too(
            self, gv, adopter, fresh_run, monkeypatch, capsys):
        # A target released before the rename reads only the old name.
        monkeypatch.setenv(OV, "tool=next")
        assert run_handover(["all"]) == 0
        assert log(adopter)["old_overrides"] == "tool=next"
        assert naming(capsys.readouterr().err, OV) == []

    def test_only_old_works_and_is_said_once(self, gv, adopter, fresh_run,
                                              monkeypatch, capsys):
        sha = TestOverride()._next(gv)
        monkeypatch.setenv(OLD_OV, "git-vendored=next")
        assert run_handover(["all"]) == 0
        rec = log(adopter)
        assert rec["handover"] == "next"
        assert rec["old_overrides"] == "git-vendored=next"
        out, err = capsys.readouterr()
        assert f"handing over to override next ({sha})" in out
        assert naming(err, OV) == [notice(OLD_OV, OV)]

    def test_both_new_wins(self, gv, adopter, fresh_run, monkeypatch,
                           capsys):
        TestOverride()._next(gv)
        monkeypatch.setenv(OV, "git-vendored=next")
        monkeypatch.setenv(OLD_OV, "git-vendored=v0.2.0")
        assert run_handover(["all"]) == 0
        rec = log(adopter)
        assert rec["handover"] == "next"
        assert rec["old_overrides"] == "git-vendored=next"
        assert naming(capsys.readouterr().err, OV) == []

    def test_neither(self, gv, adopter, fresh_run, capsys):
        assert run_handover(["all"]) == 0
        assert log(adopter)["old_overrides"] is None
        assert naming(capsys.readouterr().err, OV) == []

    def test_bad_old_value_names_it(self, gv, adopter, fresh_run,
                                    monkeypatch, capsys):
        monkeypatch.setenv(OLD_OV, "git-vendored=gone")
        assert run_handover(["all"]) == 1
        assert ("::error::git-vendored handover: cannot use "
                f"{OLD_OV} for") in capsys.readouterr().out

    @pytest.mark.parametrize("names, shown", [
        ((OLD_OV,), f"{OLD_OV} is set"),
        ((OV, OLD_OV), f"{OV} and {OLD_OV} are set"),
    ], ids=["old", "both"])
    def test_pr_refused_naming_each_set(self, gv, adopter, fresh_run,
                                        monkeypatch, capsys, names, shown):
        for name in names:
            monkeypatch.setenv(name, "git-vendored=next")
        assert run_handover(["all", "--pr"]) == 1
        out = capsys.readouterr().out
        assert f"--pr is refused while {shown}: an override" in out
        assert f"Unset {' and '.join(names)} to open a pull request." in out
        assert log(adopter) is None


class TestOldLabelsName:
    def test_only_new(self, gv, adopter, fresh_run, capsys):
        gv.commit("three")
        gv.tag("v0.3.0")
        label_gv(gv, {"v0.3.0": [("defect", "bad", None)]})
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert naming(capsys.readouterr().err, LABELS) == []

    def test_only_old_works_and_is_said_once(self, gv, adopter, fresh_run,
                                              capsys):
        gv.commit("three")
        gv.tag("v0.3.0")
        label_gv(gv, {"v0.3.0": [("defect", "bad", None)]}, OLD_LABELS)
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert naming(capsys.readouterr().err, LABELS) == [
            notice(OLD_LABELS, LABELS, f" (read from {gv.url})")]

    def test_both_new_wins_and_old_not_read(self, gv, adopter, fresh_run,
                                            capsys):
        gv.commit("three")
        gv.tag("v0.3.0")
        gv.write(OLD_LABELS, "{not read")
        label_gv(gv, {"v0.3.0": [("defect", "bad", None)]})
        assert run_handover(["all"]) == 0
        assert log(adopter)["handover"] == "0.2.0"
        assert naming(capsys.readouterr().err, LABELS) == []

    def test_unreadable_old_names_it(self, gv, adopter, fresh_run, capsys):
        gv.write(OLD_LABELS, "{broken")
        gv.commit("broken")
        assert run_handover(["all"]) == 1
        out = capsys.readouterr().out
        assert ("cannot read the labels (git-deps.labels.json) of") in out
        assert "git-deps.labels.json is not valid JSON" in out
