"""An install, update or removal regenerates git-cicd's workflows (gv-5bd7).

When git-cicd is installed (`.vendored/pkg/git-cicd/git-cicd` and
`.vendored/configs/git-cicd.json`), `.vendored/install` and
`.vendored/remove` run `git-cicd generate` from the repository's root after
the run's installs or the removal, before the commit `--pr` makes, and that
commit carries what it wrote or removed. Without git-cicd nothing is run and
nothing is said. A failing generate is printed, the pull request is still
opened with a section saying why, and the run exits non-zero.

Each test builds its own scratch repository with a fake git-cicd program
that records its arguments and working directory and writes, removes or
fails as the test says. Vendors are local repositories (file:// URLs), git
is real; `gh` is replaced at the boundary the other tests replace.
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest


ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "templates" / "install"
REMOVE = ROOT / "templates" / "remove"


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(path)
    loader.exec_module(module)
    return module


inst = _load("vendored_install_regenerate", INSTALL)
rem = _load("vendored_remove_regenerate", REMOVE)

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t",
       "-c", "commit.gpgsign=false"]
TOKEN = "fake-regenerate-write-token"
PR_URL = "https://github.com/o/r/pull/11"
WORKFLOW = ".github/workflows/git-cicd-manual-tool.yml"
OLD_WORKFLOW = ".github/workflows/git-cicd-old.yml"
FAIL_MESSAGE = ("include .vendored/pkg/tool/jobs.json: job tool asks for "
                "secret NEW_SECRET, which the include does not allow")

# The fake git-cicd: records "<cwd>|<args>" in $FAKE_CICD_LOG, then, by
# $FAKE_CICD_MODE, writes WORKFLOW from what the vendor installed, removes
# OLD_WORKFLOW, changes nothing, or fails (with or without a message).
FAKE_CICD = f"""#!/bin/bash
printf '%s|%s\\n' "$PWD" "$*" >> "$FAKE_CICD_LOG"
case "${{FAKE_CICD_MODE:-write}}" in
    write)
        mkdir -p .github/workflows
        cat .vendored/pkg/*/tool.sh > {WORKFLOW} 2>/dev/null || true ;;
    remove) rm -f {OLD_WORKFLOW} ;;
    same) ;;
    fail) echo "{FAIL_MESSAGE}" >&2; exit 2 ;;
    silent) exit 3 ;;
esac
"""

INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" > "$VENDOR_MANIFEST"
"""

# git-cicd as a vendor: its installer installs the program and runs its
# generate, as git-cicd's install.sh does.
CICD_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/git-cicd" "$VENDOR_INSTALL_DIR/git-cicd"
chmod +x "$VENDOR_INSTALL_DIR/git-cicd"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/git-cicd" "$VENDOR_INSTALL_DIR/tool.sh" \\
    > "$VENDOR_MANIFEST"
"$VENDOR_INSTALL_DIR/git-cicd" generate
"""


def git(*args):
    return subprocess.run([*GIT, *args], capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture(autouse=True)
def _fresh_run(monkeypatch, tmp_path):
    inst._LABELS_READ.clear()
    for name in (inst.HANDOVER_ENV, "VENDORED_PRIVATE", "VENDORED_VENDOR",
                 "VENDORED_VERSION", inst.NO_REGENERATE_ENV,
                 "GITHUB_HEAD_REF", "CICD_SOURCE_BRANCH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FAKE_CICD_LOG", str(tmp_path / "cicd.log"))
    monkeypatch.setenv("FAKE_CICD_MODE", "write")


@pytest.fixture
def adopter(tmp_path, monkeypatch, vendor_repo):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def with_git_cicd(adopter, config=True):
    """The fake program (and, when `config`, git-cicd's config) in place."""
    program = adopter / inst.GIT_CICD_PROGRAM
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(FAKE_CICD)
    program.chmod(0o755)
    if config:
        (adopter / inst.GIT_CICD_CONFIG).parent.mkdir(parents=True,
                                                     exist_ok=True)
        (adopter / inst.GIT_CICD_CONFIG).write_text('{"jobs": {}}\n')


def calls(tmp_path):
    log = tmp_path / "cicd.log"
    return log.read_text().splitlines() if log.exists() else []


def make_vendor(vendor_repo, name, versions=("1.0.0", "1.1.0")):
    repo = vendor_repo(name)
    repo.write("install.sh", INSTALL_SH)
    for v in versions:
        repo.write("tool.sh", f"echo {name} {v}\n")
        repo.commit(v)
        repo.tag(f"v{v}")
    return repo


def make_cicd_vendor(vendor_repo, versions=("1.0.0", "1.1.0")):
    repo = vendor_repo("git-cicd")
    repo.write("install.sh", CICD_INSTALL_SH)
    repo.write("git-cicd", FAKE_CICD)
    for v in versions:
        repo.write("tool.sh", f"echo git-cicd {v}\n")
        repo.commit(v)
        repo.tag(f"v{v}")
    return repo


def install(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def base_commit(tmp_path):
    """Commit everything and push it to a scratch bare origin."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    git("remote", "add", "origin", str(origin))
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("push", "-q", "origin", "main")
    return origin


def pushed(origin, branch, path):
    """`path` on `branch` of the origin, or None when it is not there."""
    result = subprocess.run(["git", "--git-dir", str(origin), "show",
                             f"{branch}:{path}"], capture_output=True,
                            text=True)
    return result.stdout if result.returncode == 0 else None


def gh_double(monkeypatch, module):
    """Replace `gh`; returns the recorded calls."""
    recorded = []
    real = module.subprocess.run

    def run(cmd, *args, **kwargs):
        if cmd[0] == "gh":
            recorded.append(cmd)
            return MagicMock(returncode=0, stderr="", stdout=PR_URL + "\n")
        return real(cmd, *args, **kwargs)
    monkeypatch.setattr(module.subprocess, "run", run)
    return recorded


def body_of(recorded):
    (create,) = [c for c in recorded if c[:3] == ["gh", "pr", "create"]]
    return create[create.index("--body") + 1]


# ── install and update ────────────────────────────────────────────────────

class TestInstall:
    def test_an_install_runs_generate_once_from_the_root(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url, "--version", "1.0.0")
        assert calls(tmp_path) == [f"{adopter}|generate"]
        assert (adopter / WORKFLOW).read_text() == "echo tool 1.0.0\n"
        out = capsys.readouterr().out
        assert f"git-cicd generate: workflows changed: {WORKFLOW}" in out

    def test_an_unchanged_workflow_is_said(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        monkeypatch.setenv("FAKE_CICD_MODE", "same")
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        assert calls(tmp_path) == [f"{adopter}|generate"]
        assert "git-cicd generate: no workflow changed" in \
            capsys.readouterr().out

    def test_a_removed_workflow_is_said(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        (adopter / OLD_WORKFLOW).parent.mkdir(parents=True)
        (adopter / OLD_WORKFLOW).write_text("old\n")
        (adopter / ".github" / "workflows" / "sub").mkdir()
        monkeypatch.setenv("FAKE_CICD_MODE", "remove")
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        assert not (adopter / OLD_WORKFLOW).exists()
        assert f"git-cicd generate: workflows changed: {OLD_WORKFLOW}" in \
            capsys.readouterr().out

    def test_an_update_of_several_vendors_runs_it_once_into_the_commit(
            self, vendor_repo, adopter, monkeypatch, tmp_path):
        with_git_cicd(adopter)
        alpha = make_vendor(vendor_repo, "alpha")
        beta = make_vendor(vendor_repo, "beta")
        install(monkeypatch, alpha.url, "--version", "1.0.0")
        install(monkeypatch, beta.url, "--version", "1.0.0")
        origin = base_commit(tmp_path)
        (tmp_path / "cicd.log").unlink()
        monkeypatch.setenv("CICD_WRITE_TOKEN", TOKEN)
        recorded = gh_double(monkeypatch, inst)
        install(monkeypatch, "all", "--pr")
        assert calls(tmp_path) == [f"{adopter}|generate"]
        branch = inst.MULTI_VENDOR_INSTALL_BRANCH
        assert pushed(origin, branch, WORKFLOW) == \
            "echo alpha 1.1.0\necho beta 1.1.0\n"
        assert pushed(origin, branch, ".vendored/pkg/beta/tool.sh") == \
            "echo beta 1.1.0\n"
        assert "Workflows not regenerated" not in body_of(recorded)

    def test_without_git_cicd_nothing_is_run_or_said(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        assert calls(tmp_path) == []
        assert "git-cicd" not in capsys.readouterr().out

    def test_without_git_cicds_config_nothing_is_run(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter, config=False)
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        assert calls(tmp_path) == []
        assert "git-cicd generate" not in capsys.readouterr().out

    def test_nothing_changed_nothing_is_run(
            self, vendor_repo, adopter, monkeypatch, tmp_path):
        with_git_cicd(adopter)
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        (tmp_path / "cicd.log").unlink()
        install(monkeypatch, "tool")       # already at 1.1.0
        install(monkeypatch, "all")
        assert calls(tmp_path) == []

    def test_the_test_switch_runs_nothing(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        monkeypatch.setenv(inst.NO_REGENERATE_ENV, "1")
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        assert calls(tmp_path) == []
        assert (f"git-cicd generate: not run ({inst.NO_REGENERATE_ENV} is "
                "set, for a test)") in capsys.readouterr().out

    def test_a_post_install_only_reexec_runs_it(
            self, vendor_repo, adopter, monkeypatch, tmp_path):
        with_git_cicd(adopter)
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        (tmp_path / "cicd.log").unlink()
        install(monkeypatch, "tool", "--post-install-only")
        assert calls(tmp_path) == [f"{adopter}|generate"]


class TestGitCicdItself:
    def test_git_cicd_installed_last_is_not_run_again(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        (adopter / inst.GIT_CICD_CONFIG).parent.mkdir(parents=True)
        (adopter / inst.GIT_CICD_CONFIG).write_text('{"jobs": {}}\n')
        repo = make_cicd_vendor(vendor_repo)
        install(monkeypatch, repo.url)
        # Once: by git-cicd's own installer.
        assert calls(tmp_path) == [f"{adopter}|generate"]
        assert "git-cicd generate: not run again" in capsys.readouterr().out

    def test_a_vendor_after_git_cicd_gets_it_run(
            self, vendor_repo, adopter, monkeypatch, tmp_path):
        (adopter / inst.GIT_CICD_CONFIG).parent.mkdir(parents=True)
        (adopter / inst.GIT_CICD_CONFIG).write_text('{"jobs": {}}\n')
        cicd = make_cicd_vendor(vendor_repo)
        zeta = make_vendor(vendor_repo, "zeta")
        install(monkeypatch, cicd.url, "--version", "1.0.0")
        install(monkeypatch, zeta.url, "--version", "1.0.0")
        (tmp_path / "cicd.log").unlink()
        install(monkeypatch, "all")
        # git-cicd's installer, then once after zeta, the last to change,
        # with the git-cicd installed now.
        assert calls(tmp_path) == [f"{adopter}|generate"] * 2
        assert (adopter / WORKFLOW).read_text() == \
            "echo git-cicd 1.1.0\necho zeta 1.1.0\n"


class TestInstallFailure:
    def test_failing_generate_opens_the_pr_and_says_why(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url, "--version", "1.0.0")
        origin = base_commit(tmp_path)
        monkeypatch.setenv("FAKE_CICD_MODE", "fail")
        monkeypatch.setenv("CICD_WRITE_TOKEN", TOKEN)
        recorded = gh_double(monkeypatch, inst)
        with pytest.raises(SystemExit) as exc:
            install(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        err = capsys.readouterr().err
        assert FAIL_MESSAGE in err
        assert ("::error::The workflows could not be regenerated: "
                f"{inst.GIT_CICD_PROGRAM} generate failed: {FAIL_MESSAGE}"
                ) in err
        assert pushed(origin, "chore/install-tool-v1.1.0",
                      ".vendored/pkg/tool/tool.sh") == "echo tool 1.1.0\n"
        body = body_of(recorded)
        assert "### Workflows not regenerated" in body
        assert FAIL_MESSAGE in body

    def test_failing_generate_without_pr_exits_non_zero(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        monkeypatch.setenv("FAKE_CICD_MODE", "silent")
        repo = make_vendor(vendor_repo, "tool")
        with pytest.raises(SystemExit) as exc:
            install(monkeypatch, repo.url)
        assert exc.value.code == 1
        assert (adopter / ".vendored/pkg/tool/tool.sh").exists()
        assert "generate failed: exit 3" in capsys.readouterr().err

    def test_failing_generate_in_an_all_run_with_a_skipped_vendor(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        alpha = make_vendor(vendor_repo, "alpha")
        beta = make_vendor(vendor_repo, "beta")
        install(monkeypatch, alpha.url, "--version", "1.0.0")
        install(monkeypatch, beta.url, "--version", "1.0.0")
        registry = adopter / ".vendored/manifests/beta.registry"
        reg = json.loads(registry.read_text())
        reg["repo"] = (tmp_path / "no-such-beta").as_uri()
        registry.write_text(json.dumps(reg))
        base_commit(tmp_path)
        monkeypatch.setenv("FAKE_CICD_MODE", "fail")
        monkeypatch.setenv("CICD_WRITE_TOKEN", TOKEN)
        recorded = gh_double(monkeypatch, inst)
        with pytest.raises(SystemExit) as exc:
            install(monkeypatch, "all", "--pr")
        assert exc.value.code == 1
        body = body_of(recorded)
        assert "- beta: could not be read" in body
        assert "### Workflows not regenerated" in body

    def test_failing_generate_in_a_post_install_only_reexec(
            self, vendor_repo, adopter, monkeypatch, tmp_path):
        with_git_cicd(adopter)
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        monkeypatch.setenv("FAKE_CICD_MODE", "fail")
        with pytest.raises(SystemExit) as exc:
            install(monkeypatch, "tool", "--post-install-only")
        assert exc.value.code == 1


# ── removal ───────────────────────────────────────────────────────────────

@pytest.fixture
def installed(vendor_repo, adopter, monkeypatch, tmp_path):
    """git-cicd (fake) and vendor tool installed, committed, pushed."""
    with_git_cicd(adopter)
    repo = make_vendor(vendor_repo, "tool")
    install(monkeypatch, repo.url)
    (adopter / OLD_WORKFLOW).write_text("old\n")
    origin = base_commit(tmp_path)
    (tmp_path / "cicd.log").unlink()
    monkeypatch.setattr("builtins.input", lambda *_: "y")
    return origin


def remove(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["remove", *args])
    rem.main()


class TestRemove:
    def test_a_removal_runs_generate_once(
            self, installed, adopter, monkeypatch, tmp_path, capsys):
        monkeypatch.setenv("FAKE_CICD_MODE", "remove")
        remove(monkeypatch, "tool", "--force")
        assert calls(tmp_path) == [f"{adopter}|generate"]
        assert not (adopter / OLD_WORKFLOW).exists()
        assert f"git-cicd generate: workflows changed: {OLD_WORKFLOW}" in \
            capsys.readouterr().out

    def test_a_removal_pr_carries_the_change(
            self, installed, adopter, monkeypatch, tmp_path):
        monkeypatch.setenv("FAKE_CICD_MODE", "remove")
        monkeypatch.setenv("CICD_WRITE_TOKEN", TOKEN)
        recorded = gh_double(monkeypatch, rem)
        remove(monkeypatch, "tool", "--pr")
        assert calls(tmp_path) == [f"{adopter}|generate"]
        branch = "chore/remove-tool"
        assert pushed(installed, branch, OLD_WORKFLOW) is None
        assert pushed(installed, branch, ".vendored/pkg/tool/tool.sh") is None
        assert pushed(installed, "main", OLD_WORKFLOW) == "old\n"
        assert "Workflows not regenerated" not in body_of(recorded)

    def test_without_git_cicd_a_removal_runs_nothing(
            self, vendor_repo, adopter, monkeypatch, tmp_path, capsys):
        repo = make_vendor(vendor_repo, "tool")
        install(monkeypatch, repo.url)
        remove(monkeypatch, "tool", "--force")
        assert calls(tmp_path) == []
        assert "git-cicd" not in capsys.readouterr().out

    def test_failing_generate_still_opens_the_removal_pr(
            self, installed, adopter, monkeypatch, tmp_path, capsys):
        monkeypatch.setenv("FAKE_CICD_MODE", "fail")
        monkeypatch.setenv("CICD_WRITE_TOKEN", TOKEN)
        recorded = gh_double(monkeypatch, rem)
        with pytest.raises(SystemExit) as exc:
            remove(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        assert pushed(installed, "chore/remove-tool",
                      ".vendored/pkg/tool/tool.sh") is None
        body = body_of(recorded)
        assert "### Workflows not regenerated" in body
        assert FAIL_MESSAGE in body
        err = capsys.readouterr().err
        assert FAIL_MESSAGE in err
        assert "::error::The workflows could not be regenerated" in err

    def test_failing_generate_without_pr_exits_non_zero(
            self, installed, adopter, monkeypatch):
        monkeypatch.setenv("FAKE_CICD_MODE", "fail")
        with pytest.raises(SystemExit) as exc:
            remove(monkeypatch, "tool", "--force")
        assert exc.value.code == 1
        assert not (adopter / ".vendored/pkg/tool/tool.sh").exists()


# ── the shared helper, in each script's copy ──────────────────────────────

@pytest.mark.parametrize("module", [inst, rem], ids=["install", "remove"])
class TestRegenerateWorkflows:
    def test_without_git_cicd_nothing(self, module, adopter, tmp_path,
                                      capsys):
        assert module.regenerate_workflows() is None
        assert calls(tmp_path) == []
        assert capsys.readouterr().out == ""

    def test_the_test_switch(self, module, adopter, monkeypatch, tmp_path,
                             capsys):
        with_git_cicd(adopter)
        monkeypatch.setenv(module.NO_REGENERATE_ENV, "yes")
        assert module.regenerate_workflows() is None
        assert calls(tmp_path) == []
        assert "not run (GIT_VENDORED_NO_REGENERATE is set, for a test)" in \
            capsys.readouterr().out

    def test_no_change(self, module, adopter, monkeypatch, tmp_path, capsys):
        with_git_cicd(adopter)
        monkeypatch.setenv("FAKE_CICD_MODE", "same")
        assert module.regenerate_workflows() is None
        assert calls(tmp_path) == [f"{adopter}|generate"]
        assert "git-cicd generate: no workflow changed" in \
            capsys.readouterr().out

    def test_a_failure_without_output(self, module, adopter, monkeypatch,
                                      capsys):
        with_git_cicd(adopter)
        monkeypatch.setenv("FAKE_CICD_MODE", "silent")
        assert module.regenerate_workflows() == "exit 3"
        assert "generate failed: exit 3" in capsys.readouterr().err

    def test_a_program_that_cannot_run(self, module, adopter, capsys):
        with_git_cicd(adopter)
        (adopter / module.GIT_CICD_PROGRAM).chmod(0o644)
        assert "Permission denied" in module.regenerate_workflows()
        assert "::error::The workflows could not be regenerated" in \
            capsys.readouterr().err
