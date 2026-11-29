"""Versions resolve through git-deps when it is present.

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


# ── answers ───────────────────────────────────────────────────────────────

class TestAnswers:
    def test_ok_uses_version_tag_sha_and_tolerates_unknown_fields(
            self, vendor_repo, adopter, git_deps_stub, capsys):
        repo, shas = make_tool(vendor_repo, versions=("1.0.0",))
        stub = git_deps_stub({"latest": ok("1.0.0", shas["1.0.0"],
                                           future_field={"x": 1})})
        got = inst.resolve_version("tool", repo.url, "latest", "")
        assert got == inst.Resolved("1.0.0", "v1.0.0", shas["1.0.0"])
        (call,) = stub.calls()
        assert call["argv"] == ["resolve", "--source", f"git:{repo.url}",
                                "--request", "latest", "--json"]
        assert "labels were not consulted" not in capsys.readouterr().out

    def test_requested_version_passed_as_request(self, vendor_repo, adopter,
                                                 git_deps_stub):
        repo, shas = make_tool(vendor_repo)
        stub = git_deps_stub({"1.0.0": ok("1.0.0", shas["1.0.0"])})
        got = inst.resolve_version("tool", repo.url, "1.0.0", "")
        assert got.version == "1.0.0"
        assert stub.calls()[0]["argv"][4] == "1.0.0"
        assert len(stub.calls()) == 1  # no passed-over lookup for a pin

    def test_latest_passes_over_a_labelled_newer_version(
            self, vendor_repo, adopter, git_deps_stub, capsys):
        repo, shas = make_tool(vendor_repo, versions=("1.0.0", "1.1.0", "1.2.0"))
        git_deps_stub({
            "latest": ok("1.0.0", shas["1.0.0"]),
            "1.2.0": finding("1.2.0", shas["1.2.0"],
                             ("defect", "crashes on start", "1.3.0")),
            "1.1.0": git_deps_answer("error", error="weird"),
        })
        got = inst.resolve_version("tool", repo.url, "latest", "")
        assert got.version == "1.0.0"
        out = capsys.readouterr().out
        assert ("tool: passed over 1.2.0 (newer than 1.0.0): defect: crashes "
                "on start (fixed in 1.3.0)") in out
        assert "tool: passed over 1.1.0 (newer than 1.0.0): ruled out by git-deps" in out
        assert out.index("1.2.0") < out.index("passed over 1.1.0")

    def test_passed_over_skipped_when_answer_is_not_a_version(
            self, vendor_repo, adopter, git_deps_stub, capsys):
        repo, shas = make_tool(vendor_repo)
        stub = git_deps_stub({"latest": git_deps_answer(
            "ok", "next", "next", shas["1.1.0"])})
        got = inst.resolve_version("tool", repo.url, "latest", "")
        assert got == inst.Resolved("next", "next", shas["1.1.0"])
        assert len(stub.calls()) == 1
        assert "passed over" not in capsys.readouterr().out

    def test_finding_by_name_is_refused_with_labels(self, vendor_repo, adopter,
                                                   git_deps_stub, capsys):
        repo, shas = make_tool(vendor_repo)
        git_deps_stub({"1.1.0": finding("1.1.0", shas["1.1.0"],
                                        ("defect", "bad", "1.2.0"))})
        with pytest.raises(inst.LabelledVersionRefused) as exc:
            inst.resolve_version("tool", repo.url, "1.1.0", "")
        assert (exc.value.vendor_name, exc.value.version) == ("tool", "1.1.0")
        out = capsys.readouterr().out
        assert "::error::tool 1.1.0 is ruled out by a label" in out
        assert "  defect: bad (fixed in 1.2.0)" in out
        assert "--version 1.1.0 --allow-labelled" in out

    def test_finding_for_latest_every_version_ruled_out(
            self, vendor_repo, adopter, git_deps_stub, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"latest": finding(None, None, ("eol", "", None))})
        for allow in (False, True):
            with pytest.raises(inst.LabelledVersionRefused) as exc:
                inst.resolve_version("tool", repo.url, "latest", "",
                                     allow_labelled=allow)
            assert exc.value.version == "latest"
            out = capsys.readouterr().out
            assert "Every version of tool is ruled out by a label" in out
            assert "  eol: (no reason given)" in out
            assert ("does not apply to latest" in out) == allow

    def test_finding_allowed_without_fields_is_refused(
            self, vendor_repo, adopter, git_deps_stub):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": finding(None, None, ("defect", "x", None))})
        with pytest.raises(inst.LabelledVersionRefused):
            inst.resolve_version("tool", repo.url, "1.1.0", "",
                                 allow_labelled=True)

    @pytest.mark.parametrize("status", ["unknown", "error"])
    def test_unknown_and_error_fail_and_install_nothing(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys,
            status):
        repo, _ = make_tool(vendor_repo)
        before = porcelain(adopter)
        git_deps_stub({"*": git_deps_answer(status, error="cannot read it",
                                            exit_code=3)})
        before = porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "cannot read it" in out
        assert "::error::" in out
        assert "labels were not consulted" not in out
        assert porcelain(adopter) == before
        assert not (adopter / ".vendored" / "manifests").exists()

    def test_error_without_message_names_status(self, vendor_repo, adopter,
                                                git_deps_stub, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": git_deps_answer("strange")})
        with pytest.raises(SystemExit):
            inst.resolve_version("tool", repo.url, "2.0.0", "")
        assert "version 2.0.0 of tool" in capsys.readouterr().out
        git_deps_stub({"*": git_deps_answer("unknown")})
        with pytest.raises(SystemExit):
            inst.resolve_version("tool", repo.url, "latest", "")

    def test_ok_without_fields_fails(self, vendor_repo, adopter, git_deps_stub,
                                     capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": git_deps_answer("ok", "1.0.0")})
        with pytest.raises(SystemExit):
            inst.resolve_version("tool", repo.url, "latest", "")
        assert "no version, tag or sha" in capsys.readouterr().out

    def test_label_text_non_dict(self):
        assert inst.label_text("plain") == "plain"
        assert inst.answer_labels(None) == []
        assert inst.answer_labels({"labels": "x"}) == []


# ── treated as absent ─────────────────────────────────────────────────────

class TestUnusable:
    @pytest.mark.parametrize("answer,why", [
        (dict(git_deps_answer(), format=2), "answered format 2"),
        ("not json at all", "did not print one JSON object"),
        ("[1, 2]", "did not print one JSON object"),
        ('{"format": 1}\n{"format": 1}', "did not print one JSON object"),
    ])
    def test_falls_back_with_reason(self, vendor_repo, adopter, git_deps_stub,
                                    capsys, answer, why):
        repo, shas = make_tool(vendor_repo)
        git_deps_stub({"*": answer})
        got = inst.resolve_version("tool", repo.url, "latest", "")
        assert got == inst.Resolved("1.1.0", "v1.1.0", shas["1.1.0"])
        out = capsys.readouterr().out
        assert "::warning::git-deps could not be used (" in out
        assert why in out
        assert "labels were not consulted" in out

    def test_not_executable(self, vendor_repo, adopter, git_deps_stub, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": ok("1.0.0", "0" * 40)}, mode=0o644)
        assert inst.resolve_version("tool", repo.url, "latest", "").version == "1.1.0"
        out = capsys.readouterr().out
        assert "cannot be run" in out and "labels were not consulted" in out

    def test_failing_without_output(self, vendor_repo, adopter, git_deps_stub,
                                    capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": "", "exit": 4})
        assert inst.resolve_version("tool", repo.url, "latest", "").version == "1.1.0"
        assert "exit 4" in capsys.readouterr().out


# ── absent ────────────────────────────────────────────────────────────────

class TestAbsent:
    def test_resolves_exactly_as_from_tags_and_warns_once(
            self, vendor_repo, adopter, no_git_deps, capsys):
        repo, shas = make_tool(vendor_repo)
        repo.tag("v1.1.0-rc1")
        repo.tag("latest")
        tags = inst.list_tags(repo.url, "")
        for request in ("latest", "1.0.0"):
            expected, _ = inst.pick_version(tags, request)
            assert inst.resolve_version("tool", repo.url, request, "") == expected
        out = capsys.readouterr().out
        assert out.count("labels were not consulted") == 1
        assert ("::warning::git-deps not found (no .vendored/pkg/git-deps/"
                "git-deps, no git-deps on PATH): labels were not consulted; "
                "resolving versions from tags alone") in out

    def test_install_without_git_deps(self, vendor_repo, adopter, no_git_deps,
                                      monkeypatch, capsys):
        repo, shas = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == "1.1.0\n"
        assert (manifests / "tool.commit").read_text() == shas["1.1.0"] + "\n"
        assert capsys.readouterr().out.count("labels were not consulted") == 1

    def test_prefixed_tags_resolve_from_tags(self, vendor_repo, adopter,
                                             git_deps_stub, capsys):
        repo, _ = make_tool(vendor_repo)
        repo.write("tool.sh", "component\n")
        sha = repo.commit("component")
        repo.tag("comp/v3.0.0")
        stub = git_deps_stub({"*": git_deps_answer("unknown")})
        got = inst.resolve_version("tool", repo.url, "latest", "", prefix="comp/")
        assert got == inst.Resolved("3.0.0", "comp/v3.0.0", sha)
        assert stub.calls() == []
        out = capsys.readouterr().out
        assert "labels are not consulted for prefixed tags" in out
        assert "labels were not consulted;" not in out


# ── the token ─────────────────────────────────────────────────────────────

class TestToken:
    def test_token_only_in_env_and_never_printed(self, vendor_repo, adopter,
                                                 git_deps_stub, capsys):
        repo, shas = make_tool(vendor_repo)
        basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        stub = git_deps_stub({
            "latest": ok("1.0.0", shas["1.0.0"]),
            "1.1.0": finding("1.1.0", shas["1.1.0"],
                             ("defect", f"leaks {TOKEN}", None)),
        })
        inst.resolve_version("tool", repo.url, "latest", TOKEN)
        for call in stub.calls():
            assert not any(TOKEN in a or basic in a for a in call["argv"])
            env = call["env"]
            assert env["GIT_TERMINAL_PROMPT"] == "0"
            n = int(env["GIT_CONFIG_COUNT"])
            keys = {env[f"GIT_CONFIG_KEY_{i}"] for i in range(n)}
            assert f"http.{repo.url}.extraHeader" in keys
            values = [env[f"GIT_CONFIG_VALUE_{i}"] for i in range(n)]
            assert f"Authorization: Basic {basic}" in values
        out = capsys.readouterr().out
        assert TOKEN not in out and "leaks ***" in out

    def test_error_text_scrubbed(self, vendor_repo, adopter, git_deps_stub,
                                 capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": git_deps_answer("unknown", error=f"fatal {TOKEN}")})
        with pytest.raises(SystemExit):
            inst.resolve_version("tool", repo.url, "latest", TOKEN)
        out = capsys.readouterr().out
        assert TOKEN not in out and "fatal ***" in out


# ── installs through git-deps ─────────────────────────────────────────────

class TestInstall:
    def test_add_and_update_use_git_deps_answer(self, vendor_repo, adopter,
                                                git_deps_stub, monkeypatch,
                                                capsys):
        repo, shas = make_tool(vendor_repo)
        stub = git_deps_stub({"latest": ok("1.0.0", shas["1.0.0"]),
                              "1.1.0": finding("1.1.0", shas["1.1.0"],
                                               ("defect", "bad", "1.2.0"))})
        _main(monkeypatch, repo.url)
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == "1.0.0\n"
        assert (adopter / ".vendored/pkg/tool/tool.sh").read_text() == "echo 1.0.0\n"
        _main(monkeypatch, "tool")
        out = capsys.readouterr().out
        assert "tool: already at v1.0.0, skipping" in out
        assert "passed over 1.1.0" in out
        assert len([c for c in stub.calls() if c["argv"][4] == "latest"]) == 2

    def test_auto_installed_dep_resolves_through_git_deps(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys):
        dep, dep_shas = make_tool(vendor_repo, "dep")
        repo, shas = make_tool(vendor_repo, versions=("1.0.0",))
        repo.write("deps.json", json.dumps({"dep": {"repo": dep.url}}))
        repo.commit("deps")
        sha = repo.tag("v2.0.0")
        stub = git_deps_stub({})
        stub.set({f"git:{repo.url} latest": ok("2.0.0", sha),
                  f"git:{dep.url} latest": ok("1.0.0", dep_shas["1.0.0"]),
                  f"git:{dep.url} 1.1.0": finding("1.1.0", dep_shas["1.1.0"],
                                                  ("defect", "dep bad", None))})
        _main(monkeypatch, repo.url, "--deps", "install")
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "dep.version").read_text() == "1.0.0\n"
        assert (manifests / "tool.version").read_text() == "2.0.0\n"
        assert f"git:{dep.url}" in [c["argv"][2] for c in stub.calls()]
        assert "dep: passed over 1.1.0 (newer than 1.0.0): defect: dep bad" in \
            capsys.readouterr().out


# ── the real git-deps v0.2.0 ──────────────────────────────────────────────

class TestRealGitDeps:
    def test_latest_resolves_past_a_labelled_newest_tag(
            self, vendor_repo, adopter, real_git_deps, monkeypatch, capsys):
        repo, shas = make_tool(vendor_repo)
        repo.write("git-deps.labels.json", labels_file(**{"v1.1.0": [
            ("defect", "no install works", "1.2.0", shas["1.1.0"])]}))
        repo.commit("label v1.1.0")
        monkeypatch.setenv("PATH", f"{real_git_deps.parent}{os.pathsep}"
                                   f"{os.environ['PATH']}")
        got = inst.resolve_version("tool", repo.url, "latest", "")
        assert got == inst.Resolved("1.0.0", "v1.0.0", shas["1.0.0"])
        out = capsys.readouterr().out
        assert ("tool: passed over 1.1.0 (newer than 1.0.0): defect: no "
                "install works (fixed in 1.2.0)") in out

        _main(monkeypatch, repo.url)
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == "1.0.0\n"
        assert (manifests / "tool.commit").read_text() == shas["1.0.0"] + "\n"

    def test_requested_version_without_tag_is_an_error(
            self, vendor_repo, adopter, real_git_deps, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        monkeypatch.setenv("PATH", f"{real_git_deps.parent}{os.pathsep}"
                                   f"{os.environ['PATH']}")
        with pytest.raises(SystemExit) as exc:
            inst.resolve_version("tool", repo.url, "9.9.9", "")
        assert exc.value.code == 1
        assert "::error::git-deps could not resolve version 9.9.9" in \
            capsys.readouterr().out


# ── a labelled version is refused unless named with --allow-labelled ──────

class TestLabelled:
    def _labelled_tool(self, vendor_repo, git_deps_stub, name="tool"):
        repo, shas = make_tool(vendor_repo, name)
        stub = git_deps_stub({
            "latest": ok("1.0.0", shas["1.0.0"]),
            "1.0.0": ok("1.0.0", shas["1.0.0"]),
            "1.1.0": finding("1.1.0", shas["1.1.0"],
                             ("defect", "no install works", "1.2.0")),
        })
        return repo, shas, stub

    def test_named_version_refused_and_tree_unchanged(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys):
        repo, _, _ = self._labelled_tool(vendor_repo, git_deps_stub)
        before = porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--version", "1.1.0")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "no install works (fixed in 1.2.0)" in out
        assert "--allow-labelled" in out
        assert porcelain(adopter) == before

    def test_env_version_is_a_named_version(self, vendor_repo, adopter,
                                            git_deps_stub, monkeypatch, capsys):
        repo, _, _ = self._labelled_tool(vendor_repo, git_deps_stub)
        monkeypatch.setenv("VENDORED_VERSION", "1.1.0")
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url)
        assert exc.value.code == 1
        assert "ruled out by a label" in capsys.readouterr().out

    def test_update_refused_by_name(self, vendor_repo, adopter, git_deps_stub,
                                    monkeypatch, capsys):
        repo, _, _ = self._labelled_tool(vendor_repo, git_deps_stub)
        _main(monkeypatch, repo.url)
        before = porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "tool", "--version", "1.1.0")
        assert exc.value.code == 1
        assert porcelain(adopter) == before
        version = adopter / ".vendored" / "manifests" / "tool.version"
        assert version.read_text() == "1.0.0\n"

    def test_allow_labelled_installs_and_warns(self, vendor_repo, adopter,
                                               git_deps_stub, monkeypatch,
                                               capsys):
        repo, shas, _ = self._labelled_tool(vendor_repo, git_deps_stub)
        _main(monkeypatch, repo.url, "--version", "1.1.0", "--allow-labelled")
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == "1.1.0\n"
        assert (manifests / "tool.commit").read_text() == shas["1.1.0"] + "\n"
        out = capsys.readouterr().out
        assert (f"::warning::{repo.url} 1.1.0 is ruled out by a label; "
                "installing it because --allow-labelled was given:") in out
        assert ("::warning::  defect: no install works (fixed in 1.2.0)"
                in out)

    def test_latest_never_installs_a_labelled_version(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"latest": finding(None, None,
                                         ("defect", "all bad", None))})
        before = porcelain(adopter)
        for extra in ([], ["--allow-labelled"]):
            with pytest.raises(SystemExit) as exc:
                _main(monkeypatch, repo.url, *extra)
            assert exc.value.code == 1
            assert "Every version of" in capsys.readouterr().out
        assert porcelain(adopter) == before

    def _two_vendors(self, vendor_repo, adopter, git_deps_stub, monkeypatch):
        """tool and other installed at 1.0.0; 1.1.0 of tool is labelled."""
        tool, tool_shas = make_tool(vendor_repo, "tool")
        other, other_shas = make_tool(vendor_repo, "other")
        stub = git_deps_stub({})
        stub.set({f"git:{tool.url} 1.0.0": ok("1.0.0", tool_shas["1.0.0"]),
                  f"git:{other.url} 1.0.0": ok("1.0.0", other_shas["1.0.0"])})
        _main(monkeypatch, tool.url, "--version", "1.0.0")
        _main(monkeypatch, other.url, "--version", "1.0.0")
        stub.set({
            f"git:{tool.url} 1.1.0": finding("1.1.0", tool_shas["1.1.0"],
                                             ("defect", "tool bad", "1.2.0")),
            f"git:{other.url} 1.1.0": ok("1.1.0", other_shas["1.1.0"]),
        })
        return tool, other

    def test_all_continues_past_a_refusal(self, vendor_repo, adopter,
                                          git_deps_stub, monkeypatch, capsys):
        self._two_vendors(vendor_repo, adopter, git_deps_stub, monkeypatch)
        capsys.readouterr()
        prs = []
        monkeypatch.setattr(inst, "create_pull_request",
                            lambda *a: prs.append(a))
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--version", "1.1.0")
        assert exc.value.code == 1
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "other.version").read_text() == "1.1.0\n"
        assert (manifests / "tool.version").read_text() == "1.0.0\n"
        out = capsys.readouterr().out
        assert ("::error::tool 1.1.0 was refused: a label rules it out "
                "(see above); it was not installed") in out
        assert "vendor=other" in out and "changed=true" in out
        assert prs == []

    def test_all_with_pr_opens_it_for_the_updated(self, vendor_repo, adopter,
                                                  git_deps_stub, monkeypatch,
                                                  capsys):
        self._two_vendors(vendor_repo, adopter, git_deps_stub, monkeypatch)
        prs = []
        monkeypatch.setattr(inst, "create_pull_request",
                            lambda *a: prs.append(a))
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--version", "1.1.0", "--pr")
        assert exc.value.code == 1
        ((results, skipped),) = prs
        assert [r["vendor"] for r in results] == ["other"]
        assert skipped == ["tool 1.1.0: refused, a git-deps label rules "
                           "it out"]
        assert "tool 1.1.0 was refused" in capsys.readouterr().out

    def test_all_every_vendor_refused(self, vendor_repo, adopter,
                                      git_deps_stub, monkeypatch, capsys):
        tool, other = self._two_vendors(vendor_repo, adopter, git_deps_stub,
                                        monkeypatch)
        git_deps_stub({"*": finding(None, None, ("defect", "x", None))})
        prs = []
        monkeypatch.setattr(inst, "create_pull_request",
                            lambda *a: prs.append(a))
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--pr")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "tool latest was refused" in out
        assert "other latest was refused" in out
        assert prs == [] and "results=" not in out

    def test_without_git_deps_a_labelled_version_installs_as_today(
            self, vendor_repo, adopter, no_git_deps, monkeypatch, capsys):
        repo, shas = make_tool(vendor_repo)
        repo.write("git-deps.labels.json", labels_file(**{"v1.1.0": [
            ("defect", "bad", "1.2.0", shas["1.1.0"])]}))
        repo.commit("labels")
        _main(monkeypatch, repo.url, "--version", "1.1.0", "--allow-labelled")
        version = adopter / ".vendored" / "manifests" / "tool.version"
        assert version.read_text() == "1.1.0\n"
        out = capsys.readouterr().out
        assert "labels were not consulted" in out
        assert "ruled out" not in out

    def test_dep_auto_installed_at_latest_follows_the_rule(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys):
        dep, _ = make_tool(vendor_repo, "dep")
        repo, _ = make_tool(vendor_repo, versions=("1.0.0",))
        repo.write("deps.json", json.dumps({"dep": {"repo": dep.url}}))
        repo.commit("deps")
        sha = repo.tag("v2.0.0")
        git_deps_stub({
            f"git:{repo.url} latest": ok("2.0.0", sha),
            f"git:{dep.url} latest": finding(None, None, ("eol", "old", None)),
        })
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--deps", "install",
                  "--allow-labelled")
        assert exc.value.code == 1
        assert f"Every version of {dep.url} is ruled out" in capsys.readouterr().out
        assert not (adopter / ".vendored" / "manifests" / "tool.version").exists()

    def test_real_git_deps_refuses_by_name(self, vendor_repo, adopter,
                                           real_git_deps, monkeypatch, capsys):
        repo, shas = make_tool(vendor_repo)
        repo.write("git-deps.labels.json", labels_file(**{"v1.1.0": [
            ("defect", "no install works", "1.2.0", shas["1.1.0"])]}))
        repo.commit("labels")
        monkeypatch.setenv("PATH", f"{real_git_deps.parent}{os.pathsep}"
                                   f"{os.environ['PATH']}")
        before = porcelain(adopter)
        with pytest.raises(SystemExit):
            _main(monkeypatch, repo.url, "--version", "1.1.0")
        out = capsys.readouterr().out
        assert "defect: no install works (fixed in 1.2.0)" in out
        assert porcelain(adopter) == before
        _main(monkeypatch, repo.url, "--version", "1.1.0", "--allow-labelled")
        version = adopter / ".vendored" / "manifests" / "tool.version"
        assert version.read_text() == "1.1.0\n"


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

    def test_answer_without_ref_or_sha_fails(self, vendor_repo, adopter,
                                             git_deps_stub, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": overridden("next", None)})
        with pytest.raises(SystemExit):
            inst.resolve_version("tool", repo.url, "latest", "")
        assert "no ref or sha" in capsys.readouterr().out

    def test_unknown_commit_fails_to_fetch(self, vendor_repo, adopter,
                                           git_deps_stub, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        git_deps_stub({"*": overridden("gone", "1" * 40)})
        with pytest.raises(SystemExit):
            _main(monkeypatch, repo.url)
        assert (f"::error::Failed to fetch {repo.url} at gone ({'1' * 40})"
                in capsys.readouterr().out)
        assert not (adopter / ".vendored" / "manifests").exists()

    def test_other_vendor_in_the_same_run_resolves_normally(
            self, vendor_repo, adopter, git_deps_stub, monkeypatch, capsys):
        tool, _, next_sha = self._next(vendor_repo)
        other, other_shas = make_tool(vendor_repo, "other")
        stub = git_deps_stub({})
        stub.set({"*": ok("1.0.0", other_shas["1.0.0"])})
        _main(monkeypatch, other.url)
        stub.set({f"git:{tool.url} latest": ok("1.0.0", tool.rev("v1.0.0"))})
        _main(monkeypatch, tool.url)
        stub.set({
            f"git:{tool.url} latest": overridden("next", next_sha),
            f"git:{other.url} latest": ok("1.0.0", other_shas["1.0.0"]),
            f"git:{other.url} 1.1.0": finding("1.1.0", other_shas["1.1.0"],
                                              ("defect", "other bad", None)),
        })
        capsys.readouterr()
        _main(monkeypatch, "all")
        manifests = adopter / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text() == "next\n"
        assert (manifests / "other.version").read_text() == "1.0.0\n"
        out = capsys.readouterr().out
        assert "other: passed over 1.1.0 (newer than 1.0.0): defect: other bad" in out
        assert "tool: installing override next" in out
        assert '"overridden": true' in out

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
