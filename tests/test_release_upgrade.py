"""`all` from an installed release brings git-vendored itself to the target.

gv-27ec: in a repository with git-vendored 0.1.0 installed and registered,
`all` handed over to 0.2.0, which installed the first other vendor and then
re-executed the old .vendored/install (it differed from the running,
handed-over installer): git-vendored stayed at 0.1.0 and was reported as
changed. Here git-vendored is a local repository with three releases: the
released v0.1.0 (its handover as 0.1.0 has it) and v0.2.0 (the defect), read
from this repository's tags, and the new one, this commit's code. Each run
installs an old release in a scratch repository with its own install.sh,
installs one other vendor, registers git-vendored (or not), and runs
`.vendored/install all` as a program, as the update job does.

Nothing reaches the network: the releases' default repository
(mangimangi/git-vendored) is rewritten to the local repository's file:// URL,
the only change made to the released code.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GIT_ISOLATION_ENV

ROOT = Path(__file__).resolve().parent.parent
OLD, MIDDLE, NEW = "0.1.0", "0.2.0", "0.2.1"
DEFAULT_REPO = '"mangimangi/git-vendored"'
# What install.sh reads from a git-vendored checkout.
RELEASE_FILES = [
    "install.sh", "git-host.requires.json", "templates/install",
    "templates/check", "templates/remove", "templates/audit",
    "templates/feedback", "templates/config.json",
    "templates/lib/vendor-helpers.sh", "templates/update-vendored.sh",
    "templates/remove-vendored.sh", "templates/jobs.json",
]

TOOL_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" > "$VENDOR_MANIFEST"
"""


def _released(tag, path):
    """`path` at `tag` in this repository, or None if that release lacks it.

    Fails when the tag itself is missing.
    """
    found = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify",
                            "--quiet", f"{tag}^{{commit}}"],
                           capture_output=True)
    if found.returncode != 0:
        pytest.fail(f"tag {tag} is not in this repository (a checkout "
                    "without tags? CI checks out with fetch-depth: 0)")
    result = subprocess.run(["git", "-C", str(ROOT), "show", f"{tag}:{path}"],
                            capture_output=True)
    return result.stdout if result.returncode == 0 else None


def _release_files(tag):
    """{path: bytes} of git-vendored at `tag`, or this commit's for None."""
    files = {}
    for path in RELEASE_FILES:
        if tag is None:
            content = (ROOT / path).read_bytes() \
                if (ROOT / path).exists() else None
        else:
            content = _released(tag, path)
        if content is not None:
            files[path] = content
    assert "templates/install" in files and "install.sh" in files
    return files


def _make_releases(base, versions):
    """git-vendored tagged at each of `versions` (NEW is this commit's)."""
    from conftest import VendorRepo
    repo = VendorRepo(base / "git-vendored")
    repo.installers = {}
    for version in versions:
        tag = None if version == NEW else f"v{version}"
        for path, content in _release_files(tag).items():
            if path == "templates/install":
                text = content.decode()
                assert DEFAULT_REPO in text
                content = text.replace(
                    DEFAULT_REPO, json.dumps(repo.url)).encode()
                repo.installers[version] = content
            repo.write(path, content)
        repo.commit(f"release {version}")
        repo.tag(f"v{version}")
    repo.commits = {v: repo.rev(f"v{v}^{{commit}}") for v in versions}
    return repo


@pytest.fixture(scope="module")
def isolated_git():
    saved = {k: os.environ.get(k) for k in GIT_ISOLATION_ENV}
    os.environ.update(GIT_ISOLATION_ENV)
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@pytest.fixture(scope="module")
def releases(tmp_path_factory, isolated_git):
    """git-vendored with v0.1.0, v0.2.0 and v0.2.1 (this commit's code)."""
    return _make_releases(tmp_path_factory.mktemp("gv"), (OLD, MIDDLE, NEW))


@pytest.fixture(scope="module")
def released_only(tmp_path_factory, isolated_git):
    """git-vendored with v0.1.0 and v0.2.0 only: latest is the defect."""
    return _make_releases(tmp_path_factory.mktemp("gv"), (OLD, MIDDLE))


@pytest.fixture
def tool(vendor_repo):
    """A vendor to make the two-vendor `all`; versions 1.0.0 and 2.0.0."""
    def _make(name):
        repo = vendor_repo(name)
        repo.write("install.sh", TOOL_INSTALL_SH)
        for version in ("1.0.0", "2.0.0"):
            repo.write("tool.sh", f"echo {version}\n")
            repo.commit(version)
            repo.tag(f"v{version}")
        return repo
    return _make


def _env():
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_VENDORED_HANDOVER", "GIT_DEPS_OVERRIDES",
                        "GH_TOKEN", "GITHUB_TOKEN", "CICD_READ_TOKEN",
                        "CICD_WRITE_TOKEN", "VENDOR_PAT", "GITHUB_ACTIONS",
                        "CI", "VENDORED_VENDOR", "VENDORED_VERSION")}
    env.update(GIT_ISOLATION_ENV)
    return env


def _run(cwd, *cmd, env=None, check=True):
    result = subprocess.run(list(cmd), cwd=str(cwd), capture_output=True,
                            text=True, env=env or _env())
    if check:
        assert result.returncode == 0, result.stdout + result.stderr
    return result


def _commit(cwd, message):
    _run(cwd, "git", "add", "-A")
    _run(cwd, "git", "-c", "user.name=t", "-c", "user.email=t@t",
         "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty",
         "-m", message)


def _scratch(tmp_path, releases, installed, tool_repo, registered):
    """A repository with git-vendored `installed` and the tool at 1.0.0."""
    path = tmp_path / "scratch"
    path.mkdir()
    _run(path, "git", "init", "-q", "-b", "main")
    _commit(path, "init")
    checkout = tmp_path / "checkout"
    _run(tmp_path, "git", "clone", "-q", "--branch", f"v{installed}",
         releases.url, str(checkout))
    env = dict(_env(), VENDOR_CHECKOUT=str(checkout))
    _run(path, "bash", str(checkout / "install.sh"), installed, env=env)
    _run(path, sys.executable, ".vendored/install", tool_repo.url,
         "--version", "1.0.0")
    if registered:
        # As the planning session's reproduction: the installed release
        # registers itself, without handing over.
        env = dict(_env(), GIT_VENDORED_HANDOVER=installed)
        _run(path, sys.executable, ".vendored/install", "git-vendored",
             "--version", installed, env=env)
        assert (path / ".vendored/manifests/git-vendored.registry").is_file()
    else:
        assert not (path /
                    ".vendored/manifests/git-vendored.registry").exists()
    assert (path / ".vendored/manifests/git-vendored.version").read_text() \
        .strip() == installed
    _commit(path, "base")
    return path


def _outputs(stdout):
    """The results printed for `all` (results=<json>), by vendor."""
    for line in stdout.splitlines():
        if line.startswith("results="):
            return {r["vendor"]: r for r in json.loads(line[len("results="):])}
    raise AssertionError("no results= line in:\n" + stdout)


@pytest.mark.parametrize("tool_name", ["aaa-tool", "zzz-tool"])
@pytest.mark.parametrize("registered", [True, False],
                         ids=["registered", "unregistered"])
@pytest.mark.parametrize("installed", [OLD, MIDDLE])
def test_all_ends_at_the_new_release(releases, tool, tmp_path, installed,
                                     registered, tool_name):
    tool_repo = tool(tool_name)
    path = _scratch(tmp_path, releases, installed, tool_repo, registered)
    result = _run(path, sys.executable, ".vendored/install", "all")
    out = result.stdout
    assert f"git-vendored {installed} -> {NEW}: handing the update over" \
        in out
    # The handed-over installer runs to the end: it never re-executes the
    # older .vendored/install.
    assert "Coordinator updated on disk" not in out
    manifests = path / ".vendored" / "manifests"
    version = (manifests / "git-vendored.version").read_text().strip()
    assert version == NEW
    assert (manifests / "git-vendored.commit").read_text().strip() == \
        releases.commits[NEW]
    assert (path / ".vendored/install").read_bytes() == \
        releases.installers[NEW]
    for name in ("check", "remove", "audit", "feedback"):
        assert (path / ".vendored" / name).read_bytes() == \
            (ROOT / "templates" / name).read_bytes()
    assert (manifests / "git-vendored.registry").is_file()
    # The other vendor, installed by the new release's code.
    assert (manifests / f"{tool_name}.version").read_text().strip() == "2.0.0"
    assert (path / f".vendored/pkg/{tool_name}/tool.sh").read_text() == \
        "echo 2.0.0\n"
    # The result reported for git-vendored is the version on disk.
    results = _outputs(out)
    assert results["git-vendored"]["new_version"] == version
    assert results["git-vendored"]["changed"] is True
    assert results[tool_name]["new_version"] == "2.0.0"
    # Run again: everything is current.
    _commit(path, "updated")
    again = _run(path, sys.executable, ".vendored/install", "all").stdout
    assert "handing the update over" not in again
    assert f"git-vendored: already at v{NEW}, skipping" in again
    assert f"{tool_name}: already at v2.0.0, skipping" in again


def test_the_defect_reproduces_with_the_middle_release_as_target(
        released_only, tool, tmp_path):
    """The 0.2.0 handover from a registered 0.1.0 (the defect itself).

    The target here is v0.2.0, the latest of these releases: it re-executes the old
    installer after the first vendor, so git-vendored stays at 0.1.0 and is
    reported as changed. Shows the test setup reproduces gv-27ec.
    """
    path = _scratch(tmp_path, released_only, OLD, tool("aaa-tool"), True)
    out = _run(path, sys.executable, ".vendored/install", "all").stdout
    assert f"git-vendored {OLD} -> {MIDDLE}: handing" in out
    assert "Coordinator updated on disk, re-executing" in out
    manifests = path / ".vendored" / "manifests"
    assert (manifests / "git-vendored.version").read_text().strip() == OLD
