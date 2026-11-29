"""A private vendor's flag is kept; one unreadable vendor does not stop `all`.

gv-b54a. (1) The private flag given when a vendor is added (or when one
existing vendor is updated by name) is written into its registry as
`"private": true`, a repository-owned field every later update keeps. (2) An
update for `all` goes on past a vendor whose version cannot be resolved or
that cannot be fetched: the others are installed and reported (and get their
pull request), the unreadable one is named with a hint on marking it private,
and the run exits non-zero. An update for that one vendor fails as before.

Vendors are local repositories (file:// URLs); an unreadable vendor is one
whose registry names a repository that does not exist.
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from conftest import git_deps_answer

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "templates" / "install"


def _load():
    loader = importlib.machinery.SourceFileLoader("vendored_install_unreadable",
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

HINT = ('a "not found" answer usually means a private repository; mark it '
        'private by running the update for that vendor once with the '
        'private flag')


@pytest.fixture(autouse=True)
def _fresh_run(monkeypatch):
    monkeypatch.setattr(inst, "_LABELS_NOT_CONSULTED_SAID", False)
    monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)
    monkeypatch.delenv("VENDORED_PRIVATE", raising=False)
    monkeypatch.delenv("VENDORED_VENDOR", raising=False)
    monkeypatch.delenv("VENDORED_VERSION", raising=False)


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def make_tool(vendor_repo, name, versions=("1.0.0", "1.1.0")):
    repo = vendor_repo(name)
    repo.write("install.sh", INSTALL_SH)
    for v in versions:
        repo.write("tool.sh", f"echo {name} {v}\n")
        repo.commit(v)
        repo.tag(f"v{v}")
    return repo


def _main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def registry(adopter, name):
    return json.loads((adopter / ".vendored" / "manifests" /
                       f"{name}.registry").read_text())


def set_registry(adopter, name, **fields):
    reg = registry(adopter, name)
    reg.update(fields)
    (adopter / ".vendored" / "manifests" / f"{name}.registry").write_text(
        json.dumps(reg))


def version(adopter, name):
    return (adopter / ".vendored" / "manifests" /
            f"{name}.version").read_text().strip()


# ── (1) the private flag is kept ──────────────────────────────────────────

class TestPrivateFlag:
    @pytest.fixture(autouse=True)
    def _read_token(self, monkeypatch):
        monkeypatch.setenv("CICD_READ_TOKEN", "fake-read-token")

    @pytest.mark.parametrize("how", ["argument", "env"])
    def test_add_with_the_flag_writes_private(self, vendor_repo, adopter,
                                              monkeypatch, how):
        repo = make_tool(vendor_repo, "tool")
        if how == "env":
            monkeypatch.setenv("VENDORED_PRIVATE", "true")
            _main(monkeypatch, repo.url)
        else:
            _main(monkeypatch, repo.url, "--private")
        assert registry(adopter, "tool")["private"] is True

    def test_add_without_the_flag_writes_none(self, vendor_repo, adopter,
                                              monkeypatch):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url)
        assert "private" not in registry(adopter, "tool")

    @pytest.mark.parametrize("current", [True, False])
    def test_update_by_name_with_the_flag_sets_it(self, vendor_repo, adopter,
                                                  monkeypatch, capsys,
                                                  current):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url, *([] if current else
                                       ["--version", "1.0.0"]))
        assert "private" not in registry(adopter, "tool")
        _main(monkeypatch, "tool", "--private")
        assert registry(adopter, "tool")["private"] is True
        assert version(adopter, "tool") == "1.1.0"
        out = capsys.readouterr().out
        assert ("tool: marked private in .vendored/manifests/tool.registry"
                in out)

    def test_update_by_repo_with_the_flag_sets_it(self, vendor_repo, adopter,
                                                  monkeypatch):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url, "--version", "1.0.0")
        _main(monkeypatch, repo.url, "--private")
        assert registry(adopter, "tool")["private"] is True
        assert version(adopter, "tool") == "1.1.0"

    def test_registry_only_in_the_config_is_marked(self, vendor_repo, adopter,
                                                   monkeypatch):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url)
        reg_file = adopter / ".vendored" / "manifests" / "tool.registry"
        reg = json.loads(reg_file.read_text())
        reg_file.unlink()
        (adopter / ".vendored" / "configs" / "tool.json").write_text(
            json.dumps({"_vendor": reg}))
        _main(monkeypatch, "tool", "--private")
        assert registry(adopter, "tool")["private"] is True

    def test_already_private_is_not_rewritten(self, vendor_repo, adopter,
                                              monkeypatch, capsys):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url, "--private")
        capsys.readouterr()
        _main(monkeypatch, "tool", "--private")
        assert "marked private" not in capsys.readouterr().out
        assert registry(adopter, "tool")["private"] is True

    @pytest.mark.parametrize("before", [True, None])
    def test_update_without_the_flag_keeps_it(self, vendor_repo, adopter,
                                              monkeypatch, before):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url, "--version", "1.0.0",
              *(["--private"] if before else []))
        for target in ("tool", "all"):
            _main(monkeypatch, target)
            assert version(adopter, "tool") == "1.1.0"
            assert registry(adopter, "tool").get("private") is before

    def test_all_with_the_flag_marks_nothing(self, vendor_repo, adopter,
                                             monkeypatch):
        repo = make_tool(vendor_repo, "tool")
        _main(monkeypatch, repo.url, "--version", "1.0.0")
        _main(monkeypatch, "all", "--private")
        assert "private" not in registry(adopter, "tool")


# ── (2) `all` goes on past an unreadable vendor ───────────────────────────

NAMES = ("alpha", "beta", "gamma")


def three_vendors(vendor_repo, adopter, monkeypatch, bad, tmp_path):
    """alpha, beta and gamma at 1.0.0 (1.1.0 released); `bad` unreadable."""
    for name in NAMES:
        repo = make_tool(vendor_repo, name)
        _main(monkeypatch, repo.url, "--version", "1.0.0")
    missing = (tmp_path / f"no-such-{bad}").as_uri()
    set_registry(adopter, bad, repo=missing)
    return missing


class TestAllPastAnUnreadableVendor:
    @pytest.mark.parametrize("bad", NAMES)
    def test_others_updated_and_run_fails_naming_it(
            self, vendor_repo, adopter, monkeypatch, capsys, tmp_path, bad):
        missing = three_vendors(vendor_repo, adopter, monkeypatch, bad,
                                tmp_path)
        capsys.readouterr()
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all")
        assert exc.value.code == 1
        others = [n for n in NAMES if n != bad]
        for name in others:
            assert version(adopter, name) == "1.1.0"
        assert version(adopter, bad) == "1.0.0"
        out = capsys.readouterr().out
        # What was printed before, then the hint, for the failed vendor.
        assert f"::error::Cannot access repo: {missing}" in out
        assert f"::error::{bad}: {HINT}: .vendored/install {bad} --private" \
            in out
        results = json.loads(out.split("results=", 1)[1].splitlines()[0])
        assert [r["vendor"] for r in results] == others
        assert out.rstrip().endswith(
            f"::error::{bad} could not be read (cannot access repo "
            f"{missing}); it was not installed")

    def test_git_deps_unknown_is_skipped_too(self, vendor_repo, adopter,
                                             monkeypatch, capsys, tmp_path,
                                             git_deps_stub):
        """As in the run that found this: git-deps answers `unknown`."""
        repos = {n: make_tool(vendor_repo, n) for n in NAMES}
        for repo in repos.values():
            _main(monkeypatch, repo.url, "--version", "1.0.0")
        stub = git_deps_stub({})
        answers = {}
        for name, repo in repos.items():
            sha = repo.rev("v1.1.0^{commit}")
            answers[f"git:{repo.url} latest"] = git_deps_answer(
                "ok", "1.1.0", "v1.1.0", sha)
        answers[f"git:{repos['beta'].url} latest"] = git_deps_answer(
            "unknown", error="cannot list the tags: Repository not found")
        stub.set(answers)
        capsys.readouterr()
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all")
        assert exc.value.code == 1
        assert [version(adopter, n) for n in NAMES] == \
            ["1.1.0", "1.0.0", "1.1.0"]
        out = capsys.readouterr().out
        assert "::error::git-deps could not read" in out
        assert f"::error::beta: {HINT}" in out
        assert "::error::beta could not be read (git-deps could not read" \
            in out

    def test_one_named_vendor_fails_as_before(self, vendor_repo, adopter,
                                              monkeypatch, capsys, tmp_path):
        three_vendors(vendor_repo, adopter, monkeypatch, "beta", tmp_path)
        capsys.readouterr()
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "beta")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "::error::Cannot access repo:" in out
        assert HINT not in out
        assert [version(adopter, n) for n in NAMES] == ["1.0.0"] * 3

    def test_every_vendor_unreadable(self, vendor_repo, adopter, monkeypatch,
                                     capsys, tmp_path):
        three_vendors(vendor_repo, adopter, monkeypatch, "beta", tmp_path)
        for name in ("alpha", "gamma"):
            set_registry(adopter, name,
                         repo=(tmp_path / f"gone-{name}").as_uri())
        prs = []
        monkeypatch.setattr(inst, "create_pull_request",
                            lambda *a: prs.append(a))
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--pr")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        for name in NAMES:
            assert f"::error::{name} could not be read" in out
        assert prs == [] and "results=" not in out

    def test_fetch_failure_is_skipped(self, vendor_repo, adopter,
                                      monkeypatch, capsys, tmp_path):
        """Listed, but the clone fails: the vendor is skipped the same way."""
        three_vendors(vendor_repo, adopter, monkeypatch, "beta", tmp_path)
        set_registry(adopter, "beta",
                     repo=registry(adopter, "alpha")["repo"].replace(
                         "alpha", "beta"))
        real = inst.subprocess.run

        def run(cmd, *args, **kwargs):
            if cmd[:2] == ["git", "clone"] and cmd[-2].endswith("/beta"):
                return subprocess.CompletedProcess(cmd, 128, "",
                                                   "fatal: not found")
            return real(cmd, *args, **kwargs)
        monkeypatch.setattr(inst.subprocess, "run", run)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all")
        assert exc.value.code == 1
        assert [version(adopter, n) for n in NAMES] == \
            ["1.1.0", "1.0.0", "1.1.0"]
        out = capsys.readouterr().out
        assert "::error::beta could not be read (failed to fetch" in out

    def test_private_vendor_without_a_token_is_skipped(
            self, vendor_repo, adopter, monkeypatch, capsys, tmp_path):
        three_vendors(vendor_repo, adopter, monkeypatch, "beta", tmp_path)
        set_registry(adopter, "beta", private=True)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all")
        assert exc.value.code == 1
        assert version(adopter, "alpha") == "1.1.0"
        assert version(adopter, "gamma") == "1.1.0"
        assert ("::error::beta could not be read (CICD_READ_TOKEN (or "
                "CICD_WRITE_TOKEN) is required for a private vendor)"
                in capsys.readouterr().out)


class TestPullRequestNamesTheSkipped:
    def test_pr_for_the_updated_names_the_skipped(
            self, vendor_repo, adopter, monkeypatch, capsys, tmp_path):
        three_vendors(vendor_repo, adopter, monkeypatch, "beta", tmp_path)
        origin = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)],
                       check=True)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t",
               "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "remote", "add", "origin", str(origin)],
                       check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
        # gh is the double the suite uses for pull requests; git is real.
        gh = []
        real = inst.subprocess.run

        def run(cmd, *args, **kwargs):
            if cmd[0] == "gh":
                gh.append(cmd)
                return MagicMock(returncode=0, stderr="",
                                 stdout="https://github.com/o/r/pull/9\n")
            return real(cmd, *args, **kwargs)
        monkeypatch.setattr(inst.subprocess, "run", run)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--pr")
        assert exc.value.code == 1
        (create,) = [c for c in gh if c[:3] == ["gh", "pr", "create"]]
        title = create[create.index("--title") + 1]
        body = create[create.index("--body") + 1]
        assert title == "chore: install alpha v1.1.0, gamma v1.1.0"
        assert "**Skipped** (not installed; the run failed for them):" in body
        assert "- beta: could not be read (cannot access repo " in body
        assert "Created PR: https://github.com/o/r/pull/9" in \
            capsys.readouterr().out
        pushed = subprocess.run(
            ["git", "--git-dir", str(origin), "ls-tree", "-r", "--name-only",
             inst.MULTI_VENDOR_INSTALL_BRANCH], capture_output=True,
            text=True, check=True).stdout.split()
        assert ".vendored/pkg/alpha/tool.sh" in pushed

    def test_metadata_without_skipped_is_unchanged(self, adopter):
        results = [{"vendor": "a", "old_version": "1", "new_version": "2",
                    "changed": True},
                   {"vendor": "b", "old_version": "1", "new_version": "2",
                    "changed": True}]
        assert inst.get_pr_metadata(results) == \
            inst.get_pr_metadata(results, [])
        assert "Skipped" not in inst.get_pr_metadata(results)["body"]
        assert inst.get_pr_metadata([], ["x: y"]) is None


# ── through a handover: git-vendored itself among the updated ─────────────

GV_REGISTRY = {
    "install_branch": "chore/install-git-vendored",
    "protected": [".vendored/**", ".github/workflows/install-vendored.yml",
                  ".github/workflows/check-vendor.yml"],
    "allowed": [".vendored/config.json"],
}


def git_vendored_release(vendor_repo, version):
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
                          capture_output=True, text=True, timeout=180,
                          env=dict(os.environ))


class TestThroughAHandover:
    @pytest.mark.parametrize("bad", NAMES)
    def test_git_vendored_and_the_others_updated(self, vendor_repo, tmp_path,
                                                 bad):
        gv = git_vendored_release(vendor_repo, "9.0.0")
        path = tmp_path / "consumer"
        (path / ".vendored").mkdir(parents=True)
        (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
        for name in NAMES:
            repo = make_tool(vendor_repo, name)
            added = run_program(INSTALL, [repo.url, "--version", "1.0.0"],
                                path)
            assert added.returncode == 0, added.stdout + added.stderr
        manifests = path / ".vendored" / "manifests"
        reg = json.loads((manifests / f"{bad}.registry").read_text())
        reg["repo"] = (tmp_path / f"no-such-{bad}").as_uri()
        (manifests / f"{bad}.registry").write_text(json.dumps(reg))
        (manifests / "git-vendored.registry").write_text(
            json.dumps({"repo": gv.url, **GV_REGISTRY}))
        (path / ".vendored" / "configs" / "git-vendored.json").write_text(
            "{}\n")
        (manifests / "git-vendored.version").write_text("0.0.1\n")
        shutil.copy(INSTALL, path / ".vendored" / "install")

        result = run_program(".vendored/install", ["all"], path)
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert "handing the update over to git-vendored v9.0.0" in out
        assert (manifests / "git-vendored.version").read_text().strip() == \
            "9.0.0"
        for name in NAMES:
            want = "1.0.0" if name == bad else "1.1.0"
            assert (manifests / f"{name}.version").read_text().strip() == \
                want
        assert f"::error::{bad}: {HINT}" in out
        assert f"::error::{bad} could not be read (cannot access repo" in out
        results = json.loads(out.split("results=", 1)[1].splitlines()[0])
        assert {r["vendor"] for r in results} == \
            {"git-vendored", *(n for n in NAMES if n != bad)}
