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
value with monkeypatch.

Network: every test runs with GIT_ALLOW_PROTOCOL=file, so git reads only
local repositories (the ``vendor_repo`` fixture's file:// URLs) and a test
that would reach a real host fails.

git-deps: the installer asks the git-deps installed in the repository it
runs in (.vendored/pkg/git-deps/git-deps, relative to the current directory),
else one on PATH. So no test may see the git-deps of this checkout or of the
machine: whether either exists must not change a result. Every test starts
with git-deps absent: in an empty current directory of its own, and with
every PATH directory that holds a git-deps removed from PATH (for the
installer in-process and for every program a test starts). A test that wants
a git-deps asks for one it controls: ``git_deps_stub`` (installed under the
directory it chdirs to, or in front of PATH) or ``real_git_deps``. The
``GIT_DEPS_TRIPWIRE`` test (tests/test_git_deps_control.py) runs the
resolution tests in a copy of the checkout with a git-deps planted at
.vendored/pkg/git-deps/git-deps and on PATH that fails loudly when called, so
a test that reaches an ambient git-deps fails.

CI marker: GITHUB_ACTIONS is set in CI, and the installer's --pr mode refuses
to run there without a write token. Each test starts without it, so a test
behaves the same locally and in CI; a test of the CI behaviour sets it.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TOKEN_ENV_VARS = ("CICD_WRITE_TOKEN", "CICD_READ_TOKEN", "VENDOR_PAT",
                  "GH_TOKEN", "GITHUB_TOKEN")


def clear_token_env():
    """Remove every token variable from os.environ."""
    for name in TOKEN_ENV_VARS:
        os.environ.pop(name, None)


clear_token_env()


@pytest.fixture(autouse=True)
def _no_ambient_tokens(monkeypatch):
    """Each test starts with no token variable set."""
    for name in TOKEN_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    # git may only read local repositories: a test that would reach a real
    # host (an owner/repo shorthand means github.com) fails instead.
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")


def path_without_git_deps(path, mirrors):
    """`path` (a PATH value) with no git-deps on it, and every other program.

    A directory that holds a git-deps is replaced by a mirror of it under
    `mirrors`: a symlink to each of its entries but git-deps, so python3,
    git and the rest stay on PATH.
    """
    dirs = []
    for d in path.split(os.pathsep):
        if not (d and os.path.lexists(os.path.join(d, "git-deps"))):
            dirs.append(d)
            continue
        mirror = mirrors / f"{len(dirs)}-{Path(d).name or 'root'}"
        mirror.mkdir()
        for entry in os.listdir(d):
            if entry != "git-deps":
                (mirror / entry).symlink_to(os.path.join(d, entry))
        dirs.append(str(mirror))
    return os.pathsep.join(dirs)


@pytest.fixture(scope="session")
def _path_without_git_deps(tmp_path_factory):
    """The session's PATH without git-deps (computed once)."""
    return path_without_git_deps(os.environ.get("PATH", ""),
                                 tmp_path_factory.mktemp("path-mirrors"))


@pytest.fixture(autouse=True)
def _no_ambient_git_deps(monkeypatch, tmp_path_factory, _path_without_git_deps):
    """Each test starts with git-deps absent, wherever the suite runs.

    The current directory is an empty one (so no installed
    .vendored/pkg/git-deps/git-deps of this checkout is found), and no PATH
    directory holds a git-deps. A test wanting one uses ``git_deps_stub`` or
    ``real_git_deps``, which run after this fixture.
    """
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))
    monkeypatch.setenv("PATH", _path_without_git_deps)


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


# ── git-deps: a stub, and the real one ────────────────────────────────────
#
# The installer asks `git-deps resolve --source git:<url> --request <r>
# --json` and reads its one JSON object. The stub prints the answer chosen
# for the call (by "<--source> <--request>", else by --request value, else
# "*"; a string is printed as
# given, so a test can print something that is not JSON), and records its
# argv and environment, one JSON line per call.

GIT_DEPS_STUB = """#!/usr/bin/env python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}) + "\\n")
with open(os.path.join(here, "answers.json")) as f:
    answers = json.load(f)
def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default
request = arg("--request", "latest")
source = arg("--source", "")
out = answers.get(f"{source} {request}", answers.get(request, answers.get("*")))
sys.stdout.write(out if isinstance(out, str) else json.dumps(out))
sys.exit(int(answers.get("exit", 0)))
"""


def git_deps_answer(status="ok", version=None, tag=None, sha=None, **fields):
    """A `resolve --json` object (format 1) with the given fields."""
    answer = {"format": 1, "name": None, "source": "git:x", "request": "latest",
              "version": version, "tag": tag, "sha": sha, "labels": [],
              "overridden": False, "override": None, "status": status,
              "error": None, "exit_code": 0}
    answer.update(fields)
    return answer


class GitDepsStub:
    """A stub git-deps at `path`; `answers` maps a request to its answer."""

    def __init__(self, path, answers, mode=0o755):
        self.path = path
        self.dir = path.parent
        self.dir.mkdir(parents=True, exist_ok=True)
        path.write_text(GIT_DEPS_STUB)
        path.chmod(mode)
        self.set(answers)

    def set(self, answers):
        (self.dir / "answers.json").write_text(json.dumps(answers))

    def calls(self):
        log = self.dir / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]


@pytest.fixture
def git_deps_stub(tmp_path, monkeypatch):
    """Factory: a stub git-deps installed in cwd's vendor dir or on PATH.

    where="installed" writes .vendored/pkg/git-deps/git-deps under the
    current directory (call it after chdir); where="path" puts it in a
    directory in front of PATH.
    """
    def _make(answers, where="installed", mode=0o755):
        if where == "installed":
            path = Path(os.getcwd()) / ".vendored" / "pkg" / "git-deps" / "git-deps"
        else:
            bindir = tmp_path / "git-deps-bin"
            path = bindir / "git-deps"
            monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
        return GitDepsStub(path, answers, mode)
    return _make


@pytest.fixture
def no_git_deps(monkeypatch):
    """git-deps is on no PATH (a git-deps on the machine is hidden)."""
    real = shutil.which

    def which(name, *args, **kwargs):
        if name == "git-deps":
            return None
        return real(name, *args, **kwargs)
    monkeypatch.setattr(shutil, "which", which)


GIT_DEPS_VERSION = "v0.2.0"
GIT_DEPS_URL = "https://github.com/mangimangi/git-deps"


@pytest.fixture(scope="session")
def real_git_deps(tmp_path_factory):
    """The real git-deps v0.2.0, cloned once; skipped when offline."""
    dest = tmp_path_factory.mktemp("real-git-deps") / "git-deps"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", **GIT_ISOLATION_ENV)
    env.pop("GIT_ALLOW_PROTOCOL", None)
    try:
        result = subprocess.run(
            ["git", "clone", "-q", "--depth", "1", "--branch", GIT_DEPS_VERSION,
             "-c", "advice.detachedHead=false", GIT_DEPS_URL, str(dest)],
            capture_output=True, text=True, env=env, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is None or result.returncode != 0:
        pytest.skip(f"git-deps {GIT_DEPS_VERSION} could not be fetched "
                    "(no network)")
    return dest / "git-deps"


def labels_file(**versions):
    """A git-deps.labels.json (format 1).

    {tag: [(name, reason, fixed_in, commit)]}, as git-semver writes it.
    """
    return json.dumps({"format": 1, "versions": {
        tag: [{"name": n, "reason": r, "date": "2026-11-28", "commit": c,
               "fixed_in": f} for n, r, f, c in labels]
        for tag, labels in versions.items()}})
