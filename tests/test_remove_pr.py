"""`.vendored/remove <vendor> --pr` (gv-bab6).

Local repositories with a local bare origin; git is real. The pull request
call (gh) is replaced at the boundary install's tests use: subprocess.run
for a command starting with "gh" returns what the test says.
"""

import ast
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).parent.parent
REMOVE = ROOT / "templates" / "remove"
INSTALL = ROOT / "templates" / "install"
CHECK = ROOT / "templates" / "check"


def _import(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, str(path),
                                                  loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


rem = _import("vendored_remove_pr", REMOVE)

TOKEN = "fake-remove-write-token-bab6"
BRANCH = "chore/remove-tool"
COMMIT = "a" * 40


def git(repo, *args, check=True):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=str(repo), capture_output=True, text=True, check=check,
    ).stdout.strip()


def write(repo, rel, content):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """main with vendors tool (a workflow file in its manifest, one file
    shared with other) and other, pushed to a bare origin; cwd is it."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GITHUB_HEAD_REF", "GITHUB_BASE_REF", "CICD_SOURCE_BRANCH",
                 "GIT_DEPS_OVERRIDES"):
        monkeypatch.delenv(name, raising=False)
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    for vendor in ("tool", "other"):
        write(work, f".vendored/configs/{vendor}.json", json.dumps({
            "_vendor": {"repo": f"o/{vendor}",
                        "install_branch": f"chore/install-{vendor}"}}))
        write(work, f".vendored/pkg/{vendor}/run", f"{vendor} v1\n")
        write(work, f".vendored/manifests/{vendor}.files",
              f".vendored/pkg/{vendor}/run\n.github/shared.yml\n")
        write(work, f".vendored/manifests/{vendor}.version", "1.0.0\n")
    write(work, ".vendored/manifests/tool.files",
          ".vendored/pkg/tool/run\n.github/workflows/tool.yml\n"
          ".github/shared.yml\n")
    write(work, ".vendored/manifests/tool.version", "1.2.3\n")
    write(work, ".vendored/manifests/tool.commit", COMMIT + "\n")
    write(work, ".github/workflows/tool.yml", "on: push\n")
    write(work, ".github/shared.yml", "shared: 1\n")
    write(work, "README.md", "hi\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "base")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(work, "remote", "add", "origin", str(bare))
    git(work, "push", "-q", "origin", "main")
    monkeypatch.chdir(work)
    monkeypatch.setenv("CICD_WRITE_TOKEN", TOKEN)
    return work


@pytest.fixture
def gh(monkeypatch):
    """gh calls are recorded; each answers with gh.answer."""
    calls = _Calls()
    real = rem.subprocess.run

    def run(cmd, *args, **kwargs):
        if cmd[0] == "gh":
            calls.append({"cmd": cmd, "env": kwargs.get("env")})
            return calls.answer
        return real(cmd, *args, **kwargs)
    calls.answer = MagicMock(returncode=0, stderr="",
                             stdout="https://github.com/o/r/pull/7\n")
    monkeypatch.setattr(rem.subprocess, "run", run)
    return calls


class _Calls(list):
    answer = None


def run_main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["remove", *args])
    monkeypatch.setattr("builtins.input", _no_prompt)
    rem.main()


def _no_prompt(*_):
    raise AssertionError("--pr must not prompt")


def origin_of(repo):
    return repo.parent / "origin.git"


def state(repo):
    return (git(repo, "rev-parse", "HEAD"),
            git(repo, "symbolic-ref", "-q", "--short", "HEAD", check=False),
            git(repo, "status", "--porcelain"))


def origin_refs(repo):
    return subprocess.run(["git", "--git-dir", str(origin_of(repo)),
                           "for-each-ref"], capture_output=True,
                          text=True).stdout


def pushed_files(repo, branch=BRANCH):
    return subprocess.run(
        ["git", "--git-dir", str(origin_of(repo)), "ls-tree", "-r", "--name-only",
         branch], capture_output=True, text=True, check=True).stdout.split()


def all_output(capsys):
    out = capsys.readouterr()
    return out.out + out.err


# ── the removal is proposed ───────────────────────────────────────────────

class TestProposes:
    def test_branch_commit_push_and_call(self, repo, gh, monkeypatch,
                                         capsys):
        start = git(repo, "rev-parse", "HEAD")
        run_main(monkeypatch, "tool", "--pr")
        out = all_output(capsys)
        # One commit on chore/remove-tool, on top of the starting commit.
        pushed = subprocess.run(
            ["git", "--git-dir", str(origin_of(repo)), "rev-list",
             f"main..{BRANCH}"], capture_output=True, text=True,
            check=True).stdout.split()
        assert len(pushed) == 1
        assert git(repo, "rev-parse", f"{BRANCH}~1") == start
        assert git(repo, "log", "-1", "--format=%s", BRANCH) == \
            "chore: remove tool"
        assert git(repo, "log", "-1", "--format=%an <%ae>", BRANCH) == \
            f"{rem.BOT_NAME} <{rem.BOT_EMAIL}>"
        files = pushed_files(repo)
        assert ".vendored/pkg/tool/run" not in files
        assert ".github/workflows/tool.yml" not in files
        assert ".vendored/manifests/tool.files" not in files
        assert ".github/shared.yml" in files       # other's manifest lists it
        assert ".vendored/pkg/other/run" in files
        # The call: into the starting branch, with the write token.
        (call,) = gh
        cmd = call["cmd"]
        assert cmd[:3] == ["gh", "pr", "create"]
        assert cmd[cmd.index("--head") + 1] == BRANCH
        assert cmd[cmd.index("--base") + 1] == "main"
        assert cmd[cmd.index("--title") + 1] == "chore: remove tool"
        assert call["env"]["GH_TOKEN"] == TOKEN
        body = cmd[cmd.index("--body") + 1]
        assert "**tool**" in body
        assert "`1.2.3`" in body and COMMIT in body
        assert "**Files removed:** 5" in body
        assert "`.github/shared.yml`" in body       # kept, and said so
        assert f"accepts this removal on this branch, `{BRANCH}`" in body
        assert "Auto-merge was not requested" in body
        assert "Workflow files not included" not in body
        # Back where it started, clean; the URL said.
        assert state(repo) == (start, "main", "")
        assert "Created PR: https://github.com/o/r/pull/7" in out
        assert TOKEN not in out
        assert TOKEN not in (repo / ".git" / "config").read_text()

    def test_pushed_branch_passes_the_vendor_check(self, repo, gh,
                                                   monkeypatch, capsys):
        run_main(monkeypatch, "tool", "--pr")
        git(repo, "checkout", "-q", BRANCH)
        env = {k: v for k, v in os.environ.items()
               if k not in ("CICD_SOURCE_BRANCH", "GITHUB_HEAD_REF")}
        result = subprocess.run(
            [sys.executable, str(CHECK), "--base", "main"], cwd=str(repo),
            capture_output=True, text=True, env=env)
        assert result.returncode == 0, result.stdout + result.stderr
        result = subprocess.run(
            [sys.executable, str(CHECK), "--base", "main"], cwd=str(repo),
            capture_output=True, text=True,
            env={**env, "CICD_SOURCE_BRANCH": "chore/elsewhere"})
        assert result.returncode != 0

    def test_removal_with_post_installed_passes_the_vendor_check(
            self, repo, gh, monkeypatch, capsys):
        """The installer's .post-installed stamp is removed with the vendor,
        so the check finds nothing left (gv-38d8.6)."""
        write(repo, ".vendored/manifests/tool.post-installed", "1.2.3\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "post-installed")
        git(repo, "push", "-q", "origin", "main")
        run_main(monkeypatch, "tool", "--pr")
        assert ".vendored/manifests/tool.post-installed" not in \
            pushed_files(repo)
        git(repo, "checkout", "-q", BRANCH)
        env = {k: v for k, v in os.environ.items()
               if k not in ("CICD_SOURCE_BRANCH", "GITHUB_HEAD_REF")}
        result = subprocess.run(
            [sys.executable, str(CHECK), "--base", "main"], cwd=str(repo),
            capture_output=True, text=True, env=env)
        assert result.returncode == 0, result.stdout + result.stderr

    def test_base_is_the_starting_branch(self, repo, gh, monkeypatch):
        git(repo, "checkout", "-q", "-b", "plan/x")
        run_main(monkeypatch, "tool", "--pr")
        cmd = gh[0]["cmd"]
        assert cmd[cmd.index("--base") + 1] == "plan/x"
        assert git(repo, "symbolic-ref", "--short", "HEAD") == "plan/x"

    def test_never_requests_auto_merge(self, repo, gh, monkeypatch):
        write(repo, ".vendored/manifests/tool.registry", json.dumps(
            {"repo": "o/tool", "install_branch": "chore/install-tool",
             "automerge": True}))
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "automerge")
        git(repo, "push", "-q", "origin", "main")
        run_main(monkeypatch, "tool", "--pr")
        assert [c["cmd"][:3] for c in gh] == [["gh", "pr", "create"]]

    def test_vendor_pat_is_read(self, repo, gh, monkeypatch, capsys):
        monkeypatch.delenv("CICD_WRITE_TOKEN")
        monkeypatch.setenv("VENDOR_PAT", "old-pat-value")
        run_main(monkeypatch, "tool", "--pr")
        assert gh[0]["env"]["GH_TOKEN"] == "old-pat-value"
        out, err = capsys.readouterr()
        assert "old-pat-value" not in out + err
        assert [line for line in err.splitlines()
                if "CICD_WRITE_TOKEN" in line] == [
            "git-vendored: VENDOR_PAT is the old name of CICD_WRITE_TOKEN; it "
            "is still read for this release: use CICD_WRITE_TOKEN instead"]

    def test_vendor_pat_said_once_a_run(self, monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", "old-pat-value")
        assert rem.write_token() == rem.write_token() == "old-pat-value"
        assert len(capsys.readouterr().err.splitlines()) == 1

    def test_configured_identity_is_used(self, repo, gh, monkeypatch):
        git(repo, "config", "user.email", "owner@example.invalid")
        git(repo, "config", "user.name", "Owner")
        run_main(monkeypatch, "tool", "--pr")
        assert git(repo, "log", "-1", "--format=%ae", BRANCH) == \
            "owner@example.invalid"

    def test_version_and_commit_unknown_when_not_recorded(self, repo, gh,
                                                          monkeypatch):
        (repo / ".vendored/manifests/tool.commit").unlink()
        git(repo, "commit", "-q", "-am", "no commit file")
        git(repo, "push", "-q", "origin", "main")
        run_main(monkeypatch, "tool", "--pr")
        cmd = gh[0]["cmd"]
        assert "(commit `unknown`)" in cmd[cmd.index("--body") + 1]

    def test_without_pr_nothing_is_committed(self, repo, gh, monkeypatch,
                                             capsys):
        start = git(repo, "rev-parse", "HEAD")
        monkeypatch.setattr(sys, "argv", ["remove", "tool", "--force"])
        rem.main()
        assert git(repo, "rev-parse", "HEAD") == start
        assert git(repo, "status", "--porcelain")
        assert not gh
        assert "Commit this on a branch named chore/remove-tool" in \
            capsys.readouterr().out


# ── refusals: nothing changes ─────────────────────────────────────────────

def _dirty(repo, monkeypatch):
    write(repo, "README.md", "changed\n")


def _untracked(repo, monkeypatch):
    write(repo, "new.txt", "x\n")


def _on_origin(repo, monkeypatch):
    git(repo, "push", "-q", "origin", f"main:refs/heads/{BRANCH}")


def _local_branch(repo, monkeypatch):
    git(repo, "branch", BRANCH)


def _no_token(repo, monkeypatch):
    monkeypatch.delenv("CICD_WRITE_TOKEN")


def _override(repo, monkeypatch):
    monkeypatch.setenv("VENDORED_OVERRIDES", "tool=main")


def _old_override(repo, monkeypatch):
    monkeypatch.setenv("GIT_DEPS_OVERRIDES", "tool=main")


def _both_overrides(repo, monkeypatch):
    monkeypatch.setenv("VENDORED_OVERRIDES", "tool=main")
    monkeypatch.setenv("GIT_DEPS_OVERRIDES", "tool=main")


def _detached(repo, monkeypatch):
    git(repo, "checkout", "-q", "--detach")


def _no_origin(repo, monkeypatch):
    git(repo, "remote", "remove", "origin")


def _unreadable_origin(repo, monkeypatch):
    git(repo, "remote", "set-url", "origin", str(origin_of(repo)) + "-missing")


REFUSALS = {
    "dirty": (_dirty, "needs a clean working tree"),
    "untracked": (_untracked, "needs a clean working tree"),
    "on-origin": (_on_origin, f"The branch {BRANCH} exists already on origin"),
    "local-branch": (_local_branch,
                     f"The branch {BRANCH} exists already in this repository"),
    "no-token": (_no_token, "--pr needs a write token: set CICD_WRITE_TOKEN"),
    "override": (_override, "--pr is refused while VENDORED_OVERRIDES is set"),
    "old-override": (_old_override,
                     "--pr is refused while GIT_DEPS_OVERRIDES is set"),
    "both-overrides": (_both_overrides, "--pr is refused while "
                       "VENDORED_OVERRIDES and GIT_DEPS_OVERRIDES are set"),
    "detached": (_detached, "HEAD is detached"),
    "no-origin": (_no_origin, "cannot read origin"),
    "unreadable-origin": (_unreadable_origin, "cannot read origin"),
}


class TestRefusals:
    @pytest.mark.parametrize("name", sorted(REFUSALS))
    def test_refused_with_nothing_changed(self, repo, gh, monkeypatch,
                                          capsys, name):
        make, message = REFUSALS[name]
        make(repo, monkeypatch)
        before, refs = state(repo), origin_refs(repo)
        with pytest.raises(SystemExit) as exc:
            run_main(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        out = all_output(capsys)
        assert message in out
        assert "Nothing was changed." in out
        assert state(repo) == before and origin_refs(repo) == refs
        assert not gh
        assert TOKEN not in out

    def test_clean_tree_check_says_the_changes(self, repo, gh, monkeypatch,
                                               capsys):
        _dirty(repo, monkeypatch)
        with pytest.raises(SystemExit):
            run_main(monkeypatch, "tool", "--pr")
        assert " M README.md" in capsys.readouterr().out
        assert git(repo, "status", "--porcelain") == "M README.md"

    def test_unknown_vendor(self, repo, gh, monkeypatch, capsys):
        before = state(repo)
        with pytest.raises(SystemExit) as exc:
            run_main(monkeypatch, "nope", "--pr")
        assert exc.value.code == 1
        assert "::error::Unknown vendor: nope" in capsys.readouterr().out
        assert state(repo) == before and not gh

    def test_no_manifest(self, repo, gh, monkeypatch, capsys):
        (repo / ".vendored/manifests/tool.files").unlink()
        git(repo, "commit", "-q", "-am", "drop manifest")
        before = state(repo)
        with pytest.raises(SystemExit) as exc:
            run_main(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        assert "No manifest found for vendor 'tool'" in \
            capsys.readouterr().out
        assert state(repo) == before and not gh

    def test_status_unreadable(self, repo, gh, monkeypatch, capsys):
        real = rem.subprocess.run

        def run(cmd, *args, **kwargs):
            if cmd[:2] == ["git", "status"]:
                return MagicMock(returncode=128, stdout="",
                                 stderr="fatal: broken")
            return real(cmd, *args, **kwargs)
        monkeypatch.setattr(rem.subprocess, "run", run)
        with pytest.raises(SystemExit):
            run_main(monkeypatch, "tool", "--pr")
        assert "cannot read the working tree's status: fatal: broken" in \
            capsys.readouterr().out


# ── failures after the branch is made: the start is restored ──────────────

def _reject_pushes(repo, script):
    hook = origin_of(repo) / "hooks" / "pre-receive"
    hook.write_text("#!/bin/bash\n" + script)
    hook.chmod(0o755)


class TestFailuresRestore:
    def test_failed_push(self, repo, gh, monkeypatch, capsys):
        _reject_pushes(repo, f'echo "rejected {TOKEN} here" >&2\nexit 1\n')
        before, refs = state(repo), origin_refs(repo)
        with pytest.raises(SystemExit) as exc:
            run_main(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        out = all_output(capsys)
        assert "git push failed" in out
        assert "rejected *** here" in out
        assert TOKEN not in out
        assert state(repo) == before and origin_refs(repo) == refs
        assert git(repo, "branch", "--list", BRANCH) == ""
        assert (repo / ".vendored/pkg/tool/run").is_file()
        assert not gh

    def test_failed_pull_request_call(self, repo, gh, monkeypatch, capsys):
        gh.answer = MagicMock(returncode=1, stdout="",
                              stderr=f"HTTP 403 for {TOKEN}")
        before = state(repo)
        with pytest.raises(SystemExit) as exc:
            run_main(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        out = all_output(capsys)
        assert "Failed to create PR: HTTP 403 for ***" in out
        assert (f"gh pr create --head {BRANCH} --base main --fill") in out
        assert TOKEN not in out
        assert state(repo) == before
        assert git(repo, "branch", "--list", BRANCH) == ""
        assert (repo / ".github/workflows/tool.yml").is_file()

    @pytest.mark.parametrize("step", ["checkout", "commit"])
    def test_failed_git_step(self, repo, gh, monkeypatch, capsys, step):
        real = rem.subprocess.run

        def run(cmd, *args, **kwargs):
            if step in cmd and cmd[0] == "git" and (
                    step != "checkout" or "-b" in cmd):
                return MagicMock(returncode=1, stdout="", stderr="no")
            return real(cmd, *args, **kwargs)
        before = state(repo)
        monkeypatch.setattr(rem.subprocess, "run", run)
        with pytest.raises(SystemExit) as exc:
            run_main(monkeypatch, "tool", "--pr")
        assert exc.value.code == 1
        assert "::error::Could not" in capsys.readouterr().out
        assert state(repo) == before

    def test_workflow_refusal_leaves_them_out(self, repo, gh, monkeypatch,
                                              capsys):
        # Refuses a push whose new commit removes a workflow file, as a
        # token without workflow permission is refused.
        _reject_pushes(repo, (
            "while read old new ref; do\n"
            "  if git diff --name-only \"$new~1\" \"$new\" | "
            "grep -q '^.github/workflows/'; then\n"
            "    echo 'refusing to allow a token to update workflow' >&2\n"
            "    exit 1\n"
            "  fi\n"
            "done\n"))
        before = state(repo)
        run_main(monkeypatch, "tool", "--pr")
        out = all_output(capsys)
        assert "retrying without them" in out
        files = pushed_files(repo)
        assert ".github/workflows/tool.yml" in files
        assert ".vendored/pkg/tool/run" not in files
        body = gh[0]["cmd"][gh[0]["cmd"].index("--body") + 1]
        assert "### Workflow files not included" in body
        assert "- `.github/workflows/tool.yml`" in body
        assert "`git rm .github/workflows/tool.yml`" in body
        assert state(repo) == before

    def test_failed_second_commit_restores(self, repo, gh, monkeypatch,
                                           capsys):
        _reject_pushes(repo, "echo 'workflow scope needed' >&2\nexit 1\n")
        real = rem.subprocess.run
        commits = []

        def run(cmd, *args, **kwargs):
            if cmd[0] == "git" and "commit" in cmd:
                commits.append(cmd)
                if len(commits) == 2:
                    return MagicMock(returncode=1, stdout="", stderr="no")
            return real(cmd, *args, **kwargs)
        before = state(repo)
        monkeypatch.setattr(rem.subprocess, "run", run)
        with pytest.raises(SystemExit):
            run_main(monkeypatch, "tool", "--pr")
        assert "Could not commit the removal" in capsys.readouterr().out
        assert state(repo) == before


# ── the code shared with install ──────────────────────────────────────────

SHARED = ("WRITE_TOKEN_ENV", "LEGACY_TOKEN_ENV", "OVERRIDES_ENV",
          "OLD_OVERRIDES_ENV", "_OLD_NAMES_SAID", "old_name_notice",
          "_legacy_token", "overrides_names_set", "overrides_value",
          "WORKFLOWS_DIR", "write_token", "overrides_set",
          "staged_workflow_files", "unstage_workflow_files", "_auth_env",
          "_auth_header", "_scrub", "_push_url", "push_branch", "_gh_env",
          "open_pull_request", "GIT_CICD_PROGRAM", "GIT_CICD_CONFIG",
          "NO_REGENERATE_ENV", "git_cicd_installed", "workflow_snapshot",
          "regenerate_workflows", "regeneration_note")


def _definitions(path):
    source = path.read_text()
    found = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef):
            found[node.name] = ast.get_source_segment(source, node)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            found[node.targets[0].id] = ast.get_source_segment(source, node)
    return found


class TestSharedWithInstall:
    @pytest.mark.parametrize("name", SHARED)
    def test_same_as_install(self, name):
        assert _definitions(REMOVE)[name] == _definitions(INSTALL)[name], (
            f"{name} in templates/remove differs from templates/install's")

    def test_remove_does_not_import_install(self):
        source = REMOVE.read_text()
        assert "templates/install" not in "".join(
            line for line in source.splitlines()
            if line.lstrip().startswith(("import", "from")))
        assert "SourceFileLoader" not in source


class TestSharedHelpers:
    def test_auth_env_with_a_malformed_count(self):
        env = rem._auth_env({"GIT_CONFIG_COUNT": "x",
                             "GIT_CONFIG_PARAMETERS": "'a.b=c'"},
                            "", rem._auth_header("t"))
        assert env["GIT_CONFIG_COUNT"] == "2"
        assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
        assert env["GIT_CONFIG_VALUE_0"] == ""
        assert "GIT_CONFIG_PARAMETERS" not in env

    def test_push_url_without_origin(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        subprocess.run(["git", "init", "-q"], check=True)
        assert rem._push_url() == "https://github.com/"
