"""Finding git-deps, until the installer stops looking for it.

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
