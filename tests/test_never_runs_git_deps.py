"""git-vendored never runs git-deps.

Labels and overrides are the installer's own, so nothing it does starts a
program named git-deps: not one first on PATH, not one installed as the
vendor git-deps (.vendored/pkg/git-deps/git-deps). Both are tripwires here
that record the call and fail. A repository with git-deps installed as a
vendor keeps it as an ordinary vendor: listed, updated by `all`, removable.

The installer runs as a program (as CI runs it), in a repository whose
vendors are local repositories (file:// URLs).
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "templates" / "install"
REMOVE = ROOT / "templates" / "remove"

TRIPWIRE = """#!/bin/sh
printf '%s|%s\\n' "$0" "$*" >> '{log}'
echo "::error::tripwire git-deps ($0) was run" >&2
exit 97
"""

# A vendor that installs one file, `tool.sh`, or (for git-deps) the
# tripwire as its program, as git-deps's install.sh installs git-deps.
VENDOR_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/$PROGRAM_FILE" "$VENDOR_INSTALL_DIR/$PROGRAM_FILE"
chmod +x "$VENDOR_INSTALL_DIR/$PROGRAM_FILE"
printf '%s\\n' "$VENDOR_INSTALL_DIR/$PROGRAM_FILE" > "$VENDOR_MANIFEST"
"""

# git-vendored's own install.sh, reduced: install this checkout's installer.
GV_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p .vendored
cp "$VENDOR_CHECKOUT/templates/install" .vendored/install
printf '%s\\n' .vendored/install > "$VENDOR_MANIFEST"
"""


@pytest.fixture
def world(vendor_repo, tmp_path, monkeypatch):
    """A consumer with git-vendored, git-deps (a tripwire) and tool."""
    log = tmp_path / "git-deps-calls.log"
    tripwire = TRIPWIRE.format(log=log)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "git-deps").write_text(tripwire)
    (bindir / "git-deps").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("GIT_DEPS_OVERRIDES", raising=False)
    monkeypatch.delenv("GIT_VENDORED_HANDOVER", raising=False)

    def vendor(name, program, content, versions):
        repo = vendor_repo(name)
        repo.write("install.sh", VENDOR_INSTALL_SH.replace(
            "$PROGRAM_FILE", program))
        for v in versions:
            repo.write(program, content + f"# {v}\n")
            repo.commit(v)
            repo.tag(f"v{v}")
        return repo

    git_deps = vendor("git-deps", "git-deps", tripwire, ("1.0.0", "1.1.0"))
    tool = vendor("tool", "tool.sh", "echo tool\n", ("1.0.0", "1.1.0"))
    tool.git("checkout", "-q", "-b", "next")
    tool.write("tool.sh", "echo next\n")
    next_sha = tool.commit("next")
    tool.git("checkout", "-q", "main")
    gv = vendor_repo("git-vendored")
    gv.write("install.sh", GV_INSTALL_SH)
    gv.write("templates/install", INSTALL.read_text())
    gv.commit("gv")
    gv.tag("v9.0.0")
    # Labels must be read for every vendor: one of git-deps's is labelled.
    git_deps.write("git-deps.labels.json", json.dumps({
        "format": 1, "versions": {"v1.1.0": [
            {"name": "eol", "reason": "old", "date": "2026-11-29",
             "commit": "0" * 40}]}}))
    git_deps.commit("labels")
    git_deps.write("git-deps", tripwire + "# 1.2.0\n")
    git_deps.commit("1.2.0")
    git_deps.tag("v1.2.0")

    adopter = tmp_path / "adopter"
    (adopter / ".vendored" / "manifests").mkdir(parents=True)
    (adopter / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(adopter)], check=True)
    monkeypatch.chdir(adopter)

    def run(script, *args, env=None):
        result = subprocess.run(
            [sys.executable, str(script), *args], cwd=str(adopter),
            capture_output=True, text=True,
            env=dict(os.environ, **(env or {})))
        return result

    def calls():
        return log.read_text() if log.exists() else ""

    return {"adopter": adopter, "run": run, "calls": calls, "gv": gv,
            "tool": tool, "git_deps": git_deps, "next_sha": next_sha}


def version(adopter, name):
    path = adopter / ".vendored" / "manifests" / f"{name}.version"
    return path.read_text().strip() if path.exists() else None


def ok(result):
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_git_deps_is_never_run_and_stays_an_ordinary_vendor(world):
    a, run, calls = world["adopter"], world["run"], world["calls"]
    # A normal install of each vendor, git-deps among them.
    ok(run(INSTALL, world["git_deps"].url, "--version", "1.0.0"))
    ok(run(INSTALL, world["tool"].url, "--version", "1.0.0"))
    assert (a / ".vendored/pkg/git-deps/git-deps").is_file()
    assert version(a, "git-deps") == "1.0.0"
    assert calls() == ""

    # --list shows it.
    assert "git-deps" in ok(run(INSTALL, "--list"))

    # An override install, with an installed git-deps and one on PATH.
    out = ok(run(INSTALL, "tool", env={"GIT_DEPS_OVERRIDES": "tool=next"}))
    assert f"installing override next ({world['next_sha']})" in out
    assert version(a, "tool") == "next"
    assert calls() == ""

    # git-vendored registered at an older version; the installed
    # .vendored/install is this checkout's, and `all` hands over to v9.0.0
    # (also this checkout's), which updates every vendor.
    shutil.copy(INSTALL, a / ".vendored" / "install")
    (a / ".vendored/manifests/git-vendored.version").write_text("0.0.1\n")
    (a / ".vendored/manifests/git-vendored.registry").write_text(json.dumps(
        {"repo": world["gv"].url}))
    (a / ".vendored/configs/git-vendored.json").write_text("{}\n")
    out = ok(run(a / ".vendored" / "install", "all"))
    assert "handing the update over to git-vendored v9.0.0" in out
    assert version(a, "git-vendored") == "9.0.0"
    # `all` updated git-deps like any vendor, past its labelled 1.1.0.
    assert version(a, "git-deps") == "1.2.0"
    assert "git-deps: passed over" not in out  # 1.2.0 is the newest
    assert version(a, "tool") == "1.1.0"
    assert calls() == ""

    # Removable, as any vendor.
    out = ok(run(REMOVE, "git-deps", "--force"))
    assert "Removed vendor: git-deps" in out
    assert not (a / ".vendored/pkg/git-deps/git-deps").exists()
    assert not (a / ".vendored/manifests/git-deps.version").exists()
    assert calls() == ""


def test_labelled_git_deps_version_refused_without_running_it(world):
    a, run, calls = world["adopter"], world["run"], world["calls"]
    ok(run(INSTALL, world["git_deps"].url, "--version", "1.0.0"))
    result = run(INSTALL, "git-deps", "--version", "1.1.0")
    assert result.returncode == 1
    assert "git-deps 1.1.0 is ruled out by a label" in result.stdout
    assert version(a, "git-deps") == "1.0.0"
    assert calls() == ""


def test_handover_refuses_a_labelled_target_without_running_git_deps(world):
    a, run, calls = world["adopter"], world["run"], world["calls"]
    ok(run(INSTALL, world["git_deps"].url, "--version", "1.0.0"))
    gv = world["gv"]
    gv.write("git-deps.labels.json", json.dumps({
        "format": 1, "versions": {"v9.0.0": [
            {"name": "defect", "reason": "broken", "fixed_in": "9.0.1",
             "date": "2026-11-29", "commit": "0" * 40}]}}))
    gv.commit("labels")
    shutil.copy(INSTALL, a / ".vendored" / "install")
    (a / ".vendored/manifests/git-vendored.version").write_text("0.0.1\n")
    (a / ".vendored/manifests/git-vendored.registry").write_text(json.dumps(
        {"repo": gv.url}))
    before = subprocess.run(["git", "status", "--porcelain", "--ignored"],
                            cwd=str(a), capture_output=True, text=True).stdout
    result = run(a / ".vendored" / "install", "git-vendored", "--version",
                 "9.0.0")
    assert result.returncode == 1
    assert "cannot install version 9.0.0 (ruled out by a label)" in \
        result.stdout
    assert "defect: broken (fixed in 9.0.1)" in result.stdout
    assert "--allow-labelled" in result.stdout
    after = subprocess.run(["git", "status", "--porcelain", "--ignored"],
                           cwd=str(a), capture_output=True, text=True).stdout
    assert after == before
    assert calls() == ""
