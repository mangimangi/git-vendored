"""No test's result depends on a git-deps the suite did not ask for.

The installer asks the git-deps installed in the repository it runs in
(.vendored/pkg/git-deps/git-deps) or one on PATH. conftest.py starts every
test with git-deps absent (``_no_ambient_git_deps``); a test that wants one
uses ``git_deps_stub`` or ``real_git_deps``. This runs the suite's resolution
tests in a copy of this checkout with a tripwire git-deps planted at
.vendored/pkg/git-deps/git-deps and in front of PATH: the tripwire records
the test that called it and fails, so a test reaching an ambient git-deps is
named here even when the installer's fallback to tags would hide it.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Every test file that reaches version resolution (the installer's, the
# handover's or validate's).
RESOLUTION_TESTS = [
    "tests/test_install.py",
    "tests/test_installer.py",
    "tests/test_git_install.py",
    "tests/test_git_deps.py",
    "tests/test_handover.py",
    "tests/test_unregistered_git_vendored.py",
    "tests/test_inherited_headers.py",
    "tests/test_release_upgrade.py",
    "tests/test_validate.py",
    "tests/test_entrypoints.py",
]

TRIPWIRE = """#!/bin/sh
printf '%s|%s|%s\\n' "$PYTEST_CURRENT_TEST" "$0" "$*" >> '{log}'
echo "::error::tripwire git-deps ($0) called by $PYTEST_CURRENT_TEST:" \\
     "a test reached a git-deps it did not ask for" >&2
exit 97
"""


def plant(path, log):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TRIPWIRE.format(log=log))
    path.chmod(0o755)


def test_resolution_tests_never_call_an_ambient_git_deps(tmp_path):
    checkout = tmp_path / "checkout"
    shutil.copytree(ROOT, checkout, symlinks=True, ignore=shutil.ignore_patterns(
        "__pycache__", ".pytest_cache", ".coverage", ".coverage.*"))
    log = tmp_path / "tripwire.log"
    plant(checkout / ".vendored" / "pkg" / "git-deps" / "git-deps", log)
    bindir = tmp_path / "bin"
    plant(bindir / "git-deps", log)
    # The suite's own coverage does not measure this copy.
    env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}",
               COVERAGE_PROCESS_START="", GIT_VENDORED_ROOT="")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         *RESOLUTION_TESTS],
        cwd=str(checkout), env=env, capture_output=True, text=True)
    calls = log.read_text() if log.exists() else ""
    assert calls == "", f"tests called an ambient git-deps:\n{calls}"
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
