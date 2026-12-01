"""Suite-wide test setup.

Coverage of subprocess runs: ci/test.sh exports COVERAGE_PROCESS_START and
GIT_VENDORED_ROOT, and the .pth hook ci/setup.sh installs starts coverage in
any Python process that inherits them. A test that passes its own ``env=``
dict to subprocess would drop them, so that child's run would silently not be
counted. This wraps ``subprocess.Popen`` (which ``run``, ``call`` and
``check_output`` all use) to copy those variables into such an env when the
test did not set them itself.

Tokens: no test may read a token from the ambient environment. In CI the
job's environment holds real secrets (CICD_WRITE_TOKEN, CICD_READ_TOKEN,
VENDOR_PAT), and a failed assertion that compares against one prints part of
it, which GitHub does not mask. So CICD_WRITE_TOKEN, CICD_READ_TOKEN,
VENDOR_PAT, GH_TOKEN and GITHUB_TOKEN are removed from os.environ when
this file is imported (before collection and any session fixture), and again
before every test by an autouse fixture; a test that needs one sets a fake
value with monkeypatch. The override variables (VENDORED_OVERRIDES and its
old name GIT_DEPS_OVERRIDES) are unset the same way, and the installer's
once-per-process old-name notice is reset, as for a new process.

Network: every test runs with GIT_ALLOW_PROTOCOL=file, so git reads only
local repositories (the ``vendor_repo`` fixture's file:// URLs) and a test
that would reach a real host fails.

Current directory: every test starts in an empty directory of its own, so
nothing of this checkout (its .vendored/, its manifests) is read by a test
that did not set it up.

CI marker: GITHUB_ACTIONS is set in CI, and the installer's --pr mode refuses
to run there without a write token. Each test starts without it, so a test
behaves the same locally and in CI; a test of the CI behaviour sets it.
"""

import importlib.machinery
import json
import os
import subprocess
import sys
import weakref
from pathlib import Path

import pytest

TOKEN_ENV_VARS = ("CICD_WRITE_TOKEN", "CICD_READ_TOKEN", "VENDOR_PAT",
                  "GH_TOKEN", "GITHUB_TOKEN")
OVERRIDE_ENV_VARS = ("VENDORED_OVERRIDES", "GIT_DEPS_OVERRIDES")


def clear_token_env():
    """Remove every token variable from os.environ."""
    for name in TOKEN_ENV_VARS:
        os.environ.pop(name, None)


clear_token_env()

# The scripts the tests load with SourceFileLoader (not in sys.modules), so
# the per-test reset below reaches every loaded copy.
_LOADED_SCRIPTS = weakref.WeakSet()
_original_exec_module = importlib.machinery.SourceFileLoader.exec_module


def _exec_module(self, module):
    _LOADED_SCRIPTS.add(module)
    return _original_exec_module(self, module)


importlib.machinery.SourceFileLoader.exec_module = _exec_module


@pytest.fixture(autouse=True)
def _no_ambient_tokens(monkeypatch):
    """Each test starts with no token variable set."""
    for name in TOKEN_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    # No override from the caller's shell, under either name.
    for name in OVERRIDE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    # The old-name notice is said once per process: each test starts as a
    # new process would, in every loaded copy of the installer.
    for module in list(_LOADED_SCRIPTS) + list(sys.modules.values()):
        said = getattr(module, "_OLD_NAMES_SAID", None)
        if isinstance(said, set):
            said.clear()
    # git may only read local repositories: a test that would reach a real
    # host (an owner/repo shorthand means github.com) fails instead.
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")


@pytest.fixture(autouse=True)
def _empty_cwd(monkeypatch, tmp_path_factory):
    """Each test starts in an empty current directory of its own."""
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))


COVERAGE_ENV_VARS = ("COVERAGE_PROCESS_START", "GIT_VENDORED_ROOT", "COVERAGE_RCFILE")


def with_coverage_env(env):
    """Return ``env`` with the coverage variables from os.environ added."""
    if env is None:
        return None
    merged = dict(env)
    for name in COVERAGE_ENV_VARS:
        if name in os.environ and name not in merged:
            merged[name] = os.environ[name]
    return merged


_original_popen_init = subprocess.Popen.__init__


def _popen_init(self, *args, **kwargs):
    if kwargs.get("env") is not None:
        kwargs["env"] = with_coverage_env(kwargs["env"])
    _original_popen_init(self, *args, **kwargs)


subprocess.Popen.__init__ = _popen_init


# ── Local git repositories used as vendors ────────────────────────────────

GIT_ISOLATION_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


class VendorRepo:
    """A local git repository used as a vendor, addressed by a file:// URL.

    Nothing reaches the network: the installer, validate and the tests read
    it with git the way they would read a vendor on any host.
    """

    def __init__(self, path):
        self.path = path
        self.url = path.as_uri()
        path.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        env = dict(os.environ, **GIT_ISOLATION_ENV)
        result = subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t",
             "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
            cwd=str(self.path), capture_output=True, text=True, env=env,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def write(self, relpath, content, mode=None):
        target = self.path / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)
        if mode is not None:
            target.chmod(mode)
        return target

    def remove(self, relpath):
        self.git("rm", "-q", "-r", relpath)

    def commit(self, message="change"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.rev("HEAD")

    def tag(self, name, annotated=False, ref="HEAD"):
        """Tag `ref`; returns the commit the tag points at."""
        if annotated:
            self.git("tag", "-a", name, "-m", name, ref)
        else:
            self.git("tag", name, ref)
        return self.rev(f"{name}^{{commit}}")

    def move_tag(self, name, ref="HEAD"):
        self.git("tag", "-f", name, ref)
        return self.rev(f"{name}^{{commit}}")

    def rev(self, ref):
        return self.git("rev-parse", ref)


@pytest.fixture
def vendor_repo(tmp_path_factory, monkeypatch):
    """Factory for local git vendor repositories (file:// URLs).

    Also isolates every git command the test runs from the user's and the
    system's git config.
    """
    for key, value in GIT_ISOLATION_ENV.items():
        monkeypatch.setenv(key, value)
    base = tmp_path_factory.mktemp("vendors")

    def _make(name="tool"):
        return VendorRepo(base / name)
    return _make


def labels_file(**versions):
    """A git-deps.labels.json (format 1).

    {tag: [(name, reason, fixed_in, commit)]}, as git-semver writes it.
    """
    return json.dumps({"format": 1, "versions": {
        tag: [{"name": n, "reason": r, "date": "2026-11-28", "commit": c,
               "fixed_in": f} for n, r, f, c in labels]
        for tag, labels in versions.items()}})


# ── A repository with packages ────────────────────────────────────────────

# One installer for the root and each package: it copies tool.sh from the
# directory of the package it was run for, so the installed file shows
# which ran, and records VENDOR_REF and VENDOR_PACKAGE.
PACKAGE_INSTALL_SH = """#!/bin/bash
set -euo pipefail
here="$VENDOR_CHECKOUT${VENDOR_PACKAGE:+/$VENDOR_PACKAGE}"
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$here/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s|%s\\n' "$VENDOR_REF" "${VENDOR_PACKAGE-unset}" \\
    > "$VENDOR_INSTALL_DIR/env.txt"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" "$VENDOR_INSTALL_DIR/env.txt" \\
    > "$VENDOR_MANIFEST"
"""


def make_suite(vendor_repo, packages=("a", "b"), versions=("1.0.0",),
               root=True, name="suite"):
    """A repository with packages and, when `root`, a root vendor.

    Each package <p> has <p>/install.sh and <p>/tool.sh; the root has
    install.sh and tool.sh. `versions` is a sequence of commits, each
    either a version (every series is tagged at it) or a dict
    {series: version} ("" for the root) tagging only those series. Returns
    the VendorRepo.
    """
    repo = vendor_repo(name)
    series = ([""] if root else []) + list(packages)
    for step in versions:
        tagged = step if isinstance(step, dict) else {s: step for s in series}
        for s in series:
            where = f"{s}/" if s else ""
            repo.write(f"{where}install.sh", PACKAGE_INSTALL_SH)
            version = tagged.get(s)
            if version is not None:
                repo.write(f"{where}tool.sh", f"echo {s or 'root'} {version}\n")
        repo.commit(str(step))
        for s, version in tagged.items():
            repo.tag(f"{s}/v{version}" if s else f"v{version}")
    return repo
