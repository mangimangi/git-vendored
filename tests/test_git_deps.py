"""Overrides through git-deps, until git-vendored reads them itself.

The installer asks `git-deps resolve --source git:<url> --request <r>
--json` and decides from the object's `status`. A stub git-deps (conftest's
``git_deps_stub``) prints chosen objects; the real git-deps v0.2.0 is cloned
when the network allows (``real_git_deps``, skipped otherwise). Vendors are
local repositories (file:// URLs).
"""

import base64
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import git_deps_answer, labels_file

ROOT = Path(__file__).parent.parent
INSTALL = ROOT / "templates" / "install"


def _import_install():
    filepath = str(INSTALL)
    loader = importlib.machinery.SourceFileLoader("vendored_install_gd", filepath)
    spec = importlib.util.spec_from_file_location("vendored_install_gd",
                                                  filepath, loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = filepath
    spec.loader.exec_module(module)
    return module


inst = _import_install()

TOKEN = "s3cret-gd-token"

VENDOR_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
echo "$VENDOR_REF" > "$VENDOR_INSTALL_DIR/ref.txt"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" "$VENDOR_INSTALL_DIR/ref.txt" \\
    > "$VENDOR_MANIFEST"
"""


@pytest.fixture(autouse=True)
def _fresh_run(monkeypatch):
    """Each test is a new run: the once-a-run warning is not yet printed."""
    monkeypatch.setattr(inst, "_LABELS_NOT_CONSULTED_SAID", False)


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def make_tool(vendor_repo, name="tool", versions=("1.0.0", "1.1.0")):
    """A vendor with one tagged commit per version; returns (repo, {v: sha})."""
    repo = vendor_repo(name)
    repo.write("install.sh", VENDOR_INSTALL_SH)
    shas = {}
    for v in versions:
        repo.write("tool.sh", f"echo {v}\n")
        repo.commit(v)
        shas[v] = repo.tag(f"v{v}")
    return repo, shas


def ok(version, sha, **fields):
    return git_deps_answer("ok", version, f"v{version}", sha, **fields)


def finding(version, sha, *labels, **fields):
    return git_deps_answer(
        "finding", version, f"v{version}" if version else None, sha,
        labels=[{"name": n, "reason": r, "fixed_in": f, "date": "2026-11-28"}
                for n, r, f in labels], exit_code=1, **fields)


def _main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def porcelain(path):
    return subprocess.run(["git", "status", "--porcelain", "--ignored"],
                          cwd=str(path), capture_output=True, text=True).stdout


# ── finding git-deps ──────────────────────────────────────────────────────

class TestFind:
    def test_installed_vendor_wins_over_path(self, adopter, git_deps_stub):
        git_deps_stub({}, where="path")
        git_deps_stub({}, where="installed")
        assert inst.find_git_deps() == inst.GIT_DEPS_INSTALLED

    def test_on_path(self, adopter, git_deps_stub):
        stub = git_deps_stub({}, where="path")
        assert inst.find_git_deps() == str(stub.path)

    def test_absent(self, adopter, no_git_deps):
        assert inst.find_git_deps() is None


# ── an install at a git-deps override ─────────────────────────────────────

def overridden(ref, sha, version=None, tag=None):
    return git_deps_answer("ok", version, tag, sha, overridden=True,
                           override=ref)


@pytest.fixture
def remote(adopter, tmp_path):
    """adopter gets a commit and a bare origin; returns a refs reader."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)

    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t",
             "-c", "commit.gpgsign=false", *args], cwd=str(adopter),
            capture_output=True, text=True, check=True).stdout
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("remote", "add", "origin", str(bare))
    git("push", "-q", "origin", "HEAD:refs/heads/main")

    def refs():
        return subprocess.run(["git", "--git-dir", str(bare), "for-each-ref"],
                              capture_output=True, text=True).stdout
    return refs


@pytest.fixture
def gh_log(tmp_path, monkeypatch):
    """A gh on PATH that records each call; returns the log path."""
    bindir = tmp_path / "gh-bin"
    bindir.mkdir()
    log = tmp_path / "gh.log"
    (bindir / "gh").write_text(f'#!/bin/bash\necho "$*" >> {log}\n')
    (bindir / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return log


class TestOverride:
    def _next(self, vendor_repo):
        """tool at v1.0.0, then a branch `next` one commit on."""
        repo, shas = make_tool(vendor_repo, versions=("1.0.0",))
        repo.git("checkout", "-q", "-b", "next")
        repo.write("tool.sh", "echo next\n")
        sha = repo.commit("next")
        repo.git("checkout", "-q", "main")
        return repo, shas, sha

    @pytest.mark.parametrize("ref_kind", ["branch", "sha"])
    def test_installs_the_ref_and_records_ref_and_sha(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys,
            ref_kind):
        repo, _, sha = self._next(vendor_repo)
        ref = "next" if ref_kind == "branch" else sha
        git_deps_stub({"*": overridden(ref, sha)})
        _main(monkeypatch, repo.url)
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == f"{ref}\n"
        assert (manifests / "tool.commit").read_text() == f"{sha}\n"
        pkg = adopter / ".vendored" / "pkg" / "tool"
        assert (pkg / "tool.sh").read_text() == "echo next\n"
        assert (pkg / "ref.txt").read_text() == f"{ref}\n"  # VENDOR_REF
        out = capsys.readouterr().out
        assert (f"::warning::{repo.url}: installing override {ref} ({sha}), "
                "not a release; labels not consulted") in out
        assert "passed over" not in out
        assert f"new_version={ref}" in out

    def test_tag_ref_gives_install_sh_the_bare_version(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, tmp_path):
        repo, shas = make_tool(vendor_repo, versions=("1.0.0",))
        repo.write("install.sh", VENDOR_INSTALL_SH.replace(
            'echo "$VENDOR_REF"', 'echo "$VENDOR_REF $1"'))
        repo.commit("args")
        sha = repo.tag("v1.1.0")
        git_deps_stub({"*": overridden("v1.1.0", sha, "1.1.0", "v1.1.0")})
        _main(monkeypatch, repo.url)
        pkg = adopter / ".vendored" / "pkg" / "tool"
        assert (pkg / "ref.txt").read_text() == "v1.1.0 1.1.0\n"
        version = adopter / ".vendored" / "manifests" / "tool.version"
        assert version.read_text() == "v1.1.0\n"

    def test_update_skips_only_when_ref_and_sha_are_recorded(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys):
        repo, shas, sha = self._next(vendor_repo)
        stub = git_deps_stub({"*": ok("1.0.0", shas["1.0.0"])})
        _main(monkeypatch, repo.url)
        stub.set({"*": overridden("next", sha)})
        _main(monkeypatch, "tool")
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == "next\n"
        capsys.readouterr()
        _main(monkeypatch, "tool")
        assert (f"tool: already at override next ({sha}), skipping"
                in capsys.readouterr().out)
        # The branch moves: same ref, new commit, installed again.
        repo.git("checkout", "-q", "next")
        repo.write("tool.sh", "echo next2\n")
        sha2 = repo.commit("next2")
        repo.git("checkout", "-q", "main")
        stub.set({"*": overridden("next", sha2)})
        _main(monkeypatch, "tool")
        assert (manifests / "tool.commit").read_text() == f"{sha2}\n"
        assert (adopter / ".vendored/pkg/tool/tool.sh").read_text() == \
            "echo next2\n"

    def test_unknown_commit_fails_to_fetch(self, vendor_repo, adopter,
                                           git_deps_stub, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": overridden("gone", "1" * 40)})
        with pytest.raises(SystemExit):
            _main(monkeypatch, repo.url)
        assert (f"::error::Failed to fetch {repo.url} at gone ({'1' * 40})"
                in capsys.readouterr().out)
        assert not (adopter / ".vendored" / "manifests").exists()

    @pytest.mark.parametrize("in_ci", [False, True], ids=["local", "ci"])
    @pytest.mark.parametrize("token", [None, "CICD_WRITE_TOKEN", "VENDOR_PAT"],
                             ids=["no-token", "write-token", "vendor-pat"])
    def test_pr_refused_early_while_overrides_set(
            self, vendor_repo, adopter, git_deps_stub, remote, gh_log,
            monkeypatch, capsys, in_ci, token):
        # The override refusal wins over the missing-token refusal: in CI or
        # not, with a write token or without (gv-1984). The test sets and
        # clears both itself rather than inheriting them.
        for name in ("GITHUB_ACTIONS", "CICD_WRITE_TOKEN", "VENDOR_PAT"):
            monkeypatch.delenv(name, raising=False)
        if in_ci:
            monkeypatch.setenv("GITHUB_ACTIONS", "true")
        if token:
            monkeypatch.setenv(token, "fake-write-token")
        repo, _, sha = self._next(vendor_repo)
        stub = git_deps_stub({"*": overridden("next", sha)})
        monkeypatch.setenv("GIT_DEPS_OVERRIDES", f"{repo.url}=next")
        before_refs, before_tree = remote(), porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--pr")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "::error::--pr is refused while GIT_DEPS_OVERRIDES is set" in out
        assert "Nothing was changed." in out
        assert "needs a CICD_WRITE_TOKEN" not in out
        assert stub.calls() == []
        assert remote() == before_refs and porcelain(adopter) == before_tree
        assert not gh_log.exists()

    def test_pr_backstop_refuses_an_overridden_result(
            self, vendor_repo, adopter, git_deps_stub, remote, gh_log,
            monkeypatch, capsys):
        # The variable is unset, so the early check passes; the answer is
        # still an override, and the pull request is refused before a push.
        repo, _, sha = self._next(vendor_repo)
        git_deps_stub({"*": overridden("next", sha)})
        before_refs = remote()
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--pr")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert ("::error::No pull request: tool installed at a git-deps "
                "override") in out
        assert remote() == before_refs
        assert not gh_log.exists()
        branches = subprocess.run(["git", "branch", "--list"], cwd=str(adopter),
                                  capture_output=True, text=True).stdout
        assert "chore/" not in branches

    def test_real_git_deps_override(self, vendor_repo, adopter, real_git_deps,
                                    monkeypatch, capsys):
        repo, _, sha = self._next(vendor_repo)
        monkeypatch.setenv("PATH", f"{real_git_deps.parent}{os.pathsep}"
                                   f"{os.environ['PATH']}")
        for ref in ("next", sha):
            monkeypatch.setenv("GIT_DEPS_OVERRIDES", f"{repo.url}={ref}")
            if ref == "next":
                _main(monkeypatch, repo.url)
            else:
                _main(monkeypatch, "tool")
            manifests = adopter / ".vendored" / "manifests"
            assert (manifests / "tool.version").read_text() == f"{ref}\n"
            assert (manifests / "tool.commit").read_text() == f"{sha}\n"
            assert (adopter / ".vendored/pkg/tool/tool.sh").read_text() == \
                "echo next\n"
            assert f"installing override {ref} ({sha})" in capsys.readouterr().out


# ── the override line survives the self-bootstrap re-exec ─────────────────
#
# gv-de3f: when the overridden vendor is git-vendored, its install.sh writes
# a new .vendored/install and the installer re-execs it (_maybe_reexec). The
# override line was printed before that, and os.execv drops Python's buffered
# stdout when it is a pipe or a file (CI, run_logged's log): the line was
# lost. These run the installer as a program with stdout piped and Python's
# buffering on, as CI does.

# An older installer, as released code that knows nothing of overrides: it
# only says it ran.
OLD_INSTALLER = """#!/usr/bin/env python3
print("old installer ran: " + " ".join(__import__("sys").argv[1:]))
"""

GV_INSTALL_SH = """#!/bin/bash
set -euo pipefail
cp "$VENDOR_CHECKOUT/old-install" .vendored/install
printf '%s\\n' .vendored/install > "$VENDOR_MANIFEST"
"""


def _run_buffered(*args):
    """templates/install as a program in cwd, stdout piped, buffered."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUNBUFFERED"}
    return subprocess.run([sys.executable, str(INSTALL), *args],
                          capture_output=True, text=True, env=env)


class TestOverrideLineBeforeReexec:
    def test_git_vendored_overriding_itself_prints_the_line_once(
            self, vendor_repo, adopter, git_deps_stub):
        repo = vendor_repo("git-vendored")
        repo.write("install.sh", GV_INSTALL_SH)
        repo.write("old-install", OLD_INSTALLER)
        sha = repo.commit("older installer")
        # Installed and registered, as after the bootstrap: the installed
        # .vendored/install is this branch's, the override's is older.
        (adopter / ".vendored" / "install").write_text(INSTALL.read_text())
        (adopter / ".vendored" / "config.json").write_text(json.dumps(
            {"vendors": {"git-vendored": {"repo": repo.url}}}))
        git_deps_stub({"*": overridden(sha, sha)})
        result = _run_buffered("git-vendored")
        assert result.returncode == 0, result.stdout + result.stderr
        out = result.stdout
        # The re-exec happened: the older installer ran, and printed
        # nothing about overrides.
        assert "Coordinator updated on disk, re-executing" in out
        assert "old installer ran:" in out and "--post-install-only" in out
        line = (f"::warning::git-vendored: installing override {sha} ({sha}), "
                "not a release; labels not consulted")
        assert out.count(line) == 1
        assert out.count("installing override") == 1
        assert out.index(line) < out.index("old installer ran:")
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "git-vendored.version").read_text() == f"{sha}\n"
        assert (manifests / "git-vendored.commit").read_text() == f"{sha}\n"

    def test_other_vendor_overridden_prints_the_line_once(
            self, vendor_repo, adopter, git_deps_stub):
        repo, _ = make_tool(vendor_repo, versions=("1.0.0",))
        repo.git("checkout", "-q", "-b", "next")
        repo.write("tool.sh", "echo next\n")
        sha = repo.commit("next")
        git_deps_stub({"*": overridden("next", sha)})
        result = _run_buffered(repo.url)
        assert result.returncode == 0, result.stdout + result.stderr
        out = result.stdout
        assert "re-executing" not in out
        assert out.count(f"tool: installing override next ({sha})") == 1
        assert out.count("installing override") == 1
