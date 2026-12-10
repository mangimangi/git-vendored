"""The suite-wide token guard in conftest.py (gv-895e).

No test may read a real token from the ambient environment: in CI it holds
the repository's CICD_WRITE_TOKEN, CICD_READ_TOKEN or VENDOR_PAT, and a
failed comparison against it prints part of the value in a public log. These tests fail if the guard is removed.
"""

import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import conftest

TESTS_DIR = Path(__file__).resolve().parent


def test_test_body_sees_no_token():
    for name in conftest.TOKEN_ENV_VARS:
        assert name not in os.environ, f"{name} leaked into a test body"


def test_guard_covers_all_token_variables():
    assert set(conftest.TOKEN_ENV_VARS) == {
        "CICD_WRITE_TOKEN", "CICD_READ_TOKEN", "VENDOR_PAT", "GH_TOKEN",
        "GITHUB_TOKEN"}


def test_test_body_is_not_in_ci():
    assert "GITHUB_ACTIONS" not in os.environ


def test_outer_vendor_pat_is_not_seen_by_a_test(tmp_path):
    """Run a test under this conftest with tokens in the outer environment."""
    shutil.copy(TESTS_DIR / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_inner.py").write_text(
        "import os\n"
        "def test_inner():\n"
        "    for name in ('CICD_WRITE_TOKEN', 'CICD_READ_TOKEN', 'VENDOR_PAT',\n"
        "                 'GH_TOKEN', 'GITHUB_TOKEN'):\n"
        "        assert name not in os.environ, name\n"
    )
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PYTEST_")}
    env.update(CICD_WRITE_TOKEN="outer-fake-write",
               CICD_READ_TOKEN="outer-fake-read",
               VENDOR_PAT="outer-fake-pat", GH_TOKEN="outer-fake-gh",
               GITHUB_TOKEN="outer-fake-gt",
               # The inner run measures nothing: keep coverage out of it.
               COVERAGE_PROCESS_START="")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_test_body_sees_no_override():
    for name in conftest.OVERRIDE_ENV_VARS:
        assert name not in os.environ, f"{name} leaked into a test body"
    assert set(conftest.OVERRIDE_ENV_VARS) == {"VENDORED_OVERRIDES",
                                               "GIT_DEPS_OVERRIDES"}


# ── the old token name VENDOR_PAT, read for one release (gv-38d8.4) ───────
#
# Every value here is a fake one the test sets itself.

def _load_install():
    path = str(TESTS_DIR.parent / "templates" / "install")
    loader = importlib.machinery.SourceFileLoader("vendored_install_tg", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


inst = _load_install()


def notice(new):
    return (f"git-vendored: VENDOR_PAT is the old name of {new}; it is "
            f"still read for this release: use {new} instead")


def naming(err, new):
    return [line for line in err.splitlines() if new in line]


def test_notice_reset_for_each_test_one():
    inst.old_name_notice("A", "B")
    assert ("A", "B") in inst._OLD_NAMES_SAID


def test_notice_reset_for_each_test_two():
    assert inst._OLD_NAMES_SAID == set()


class TestOldTokenName:
    def test_only_new(self, monkeypatch, capsys):
        monkeypatch.setenv("CICD_READ_TOKEN", "fake-r")
        assert inst.get_auth_token(private=True) == "fake-r"
        assert capsys.readouterr().err == ""

    def test_only_old_works_and_is_said_once(self, monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", "fake-o")
        for _ in range(3):
            assert inst.get_auth_token(private=True) == "fake-o"
            assert inst.read_token() == "fake-o"
        assert naming(capsys.readouterr().err, "CICD_READ_TOKEN") == [
            notice("CICD_READ_TOKEN")]

    def test_only_old_as_write_token_names_the_write_token(self, monkeypatch,
                                                            capsys):
        monkeypatch.setenv("VENDOR_PAT", "fake-o")
        assert inst.write_token() == "fake-o"
        assert inst.write_token() == "fake-o"
        assert capsys.readouterr().err.splitlines() == [
            notice("CICD_WRITE_TOKEN")]

    @pytest.mark.parametrize("new", ["CICD_READ_TOKEN", "CICD_WRITE_TOKEN"])
    def test_both_new_wins(self, monkeypatch, capsys, new):
        monkeypatch.setenv("VENDOR_PAT", "fake-o")
        monkeypatch.setenv(new, "fake-n")
        assert inst.get_auth_token(private=True) == "fake-n"
        assert capsys.readouterr().err == ""

    def test_neither(self, capsys):
        with pytest.raises(inst.VendorUnreadable):
            inst.get_auth_token(private=True)
        assert inst.write_token() == ""
        assert capsys.readouterr().err == ""

    def test_public_vendor_never_reads_it(self, monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", "fake-o")
        assert inst.get_auth_token() == ""
        monkeypatch.setenv("GH_TOKEN", "fake-gh")
        assert inst.get_auth_token() == "fake-gh"
        monkeypatch.setenv("GITHUB_TOKEN", "fake-gt")
        assert inst.get_auth_token() == "fake-gt"
        assert capsys.readouterr().err == ""
