"""git-vendored reads VENDORED_OVERRIDES itself and installs at a ref.

The value is a list of `<name-or-source>=<ref>` pairs, or the path of a
JSON file holding an object of strings. A 40-hex ref is a commit; any other
is a tag, then a branch. Vendors are local repositories (file:// URLs);
nothing reaches the network.
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
INSTALL = ROOT / "templates" / "install"
ENV = "VENDORED_OVERRIDES"
OLD_ENV = "GIT_DEPS_OVERRIDES"


def _import_install():
    filepath = str(INSTALL)
    loader = importlib.machinery.SourceFileLoader("vendored_install_ov",
                                                  filepath)
    spec = importlib.util.spec_from_file_location("vendored_install_ov",
                                                  filepath, loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = filepath
    spec.loader.exec_module(module)
    return module


inst = _import_install()

VENDOR_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
echo "$VENDOR_REF $1" > "$VENDOR_INSTALL_DIR/ref.txt"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" "$VENDOR_INSTALL_DIR/ref.txt" \\
    > "$VENDOR_MANIFEST"
"""


@pytest.fixture(autouse=True)
def _fresh_run(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    inst._LABELS_READ.clear()
    inst._OVERRIDE_SHAS.clear()


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def make_tool(vendor_repo, name="tool"):
    """tool at v1.0.0, a branch `next` one commit on; (repo, next sha)."""
    repo = vendor_repo(name)
    repo.write("install.sh", VENDOR_INSTALL_SH)
    repo.write("tool.sh", "echo 1.0.0\n")
    repo.commit("1.0.0")
    repo.tag("v1.0.0")
    repo.git("checkout", "-q", "-b", "next")
    repo.write("tool.sh", "echo next\n")
    sha = repo.commit("next")
    repo.git("checkout", "-q", "main")
    return repo, sha


def _main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def porcelain(path):
    return subprocess.run(["git", "status", "--porcelain", "--ignored"],
                          cwd=str(path), capture_output=True, text=True).stdout


def manifest(adopter, name="tool", kind="version"):
    path = adopter / ".vendored" / "manifests" / f"{name}.{kind}"
    return path.read_text().strip() if path.exists() else None


# ── the value ─────────────────────────────────────────────────────────────

class TestParse:
    def test_empty_is_no_value(self):
        assert inst.parse_overrides("") == ({}, None)
        assert inst.parse_overrides("  ") == ({}, None)
        assert inst.parse_overrides(None) == ({}, None)

    def test_pairs_split_on_the_last_equals(self):
        overrides, why = inst.parse_overrides(
            " tool=next , https://h/x.git?a=b=v1.0.0,git:file:///r=abc ")
        assert why is None
        assert overrides == {"tool": "next", "https://h/x.git?a=b": "v1.0.0",
                             "git:file:///r": "abc"}

    @pytest.mark.parametrize("value, bad", [
        ("tool=next,other", "'other'"),
        ("=next", "'=next'"),
        ("tool=", "'tool='"),
        ("tool=next,", "''"),
    ])
    def test_malformed_pairs(self, value, bad):
        overrides, why = inst.parse_overrides(value)
        assert overrides is None
        assert why == (f"{ENV}: {bad} is not a <name-or-source>=<ref> pair")

    def test_json_file(self, tmp_path):
        path = tmp_path / "o.json"
        path.write_text(json.dumps({"tool": "next", " git:x ": " v1 "}))
        assert inst.parse_overrides(str(path)) == (
            {"tool": "next", "git:x": "v1"}, None)

    @pytest.mark.parametrize("content, why", [
        (None, "cannot read the file"),
        ("{not json", "is not valid JSON"),
        ("[1]", "does not hold a JSON object"),
        ('{"tool": 1}', "is not a non-empty name or source"),
        ('{"tool": ""}', "is not a non-empty name or source"),
        ('{"": "next"}', "is not a non-empty name or source"),
    ])
    def test_malformed_files(self, tmp_path, content, why):
        path = tmp_path / "o.json"
        if content is not None:
            path.write_text(content)
        overrides, reason = inst.parse_overrides(str(path))
        assert overrides is None
        assert why in reason and str(path) in reason

    def test_two_keys_naming_one_vendor_with_different_refs(self):
        found, why = inst.override_ref({"tool": "a", "git:file:///t": "b"},
                                       "tool", "file:///t")
        assert found is None and "name tool with different refs" in why
        found, why = inst.override_ref({"tool": "a", "git:file:///t": "a"},
                                       "tool", "file:///t")
        assert found == ("tool", "a") and why is None

    @pytest.mark.parametrize("key, hit", [
        ("tool", True), ("file:///v/tool", True), ("git:file:///v/tool", True),
        ("other", False), ("git:tool", True), ("file:///v/other", False),
    ])
    def test_matching(self, key, hit):
        assert inst.override_matches(key, "tool", "file:///v/tool") is hit

    def test_owner_repo_key_matches_the_github_url(self):
        assert inst.override_matches("o/tool", "x",
                                     "https://github.com/o/tool.git")

    @pytest.mark.parametrize("ref, recorded", [
        ("v1.2.3", "1.2.3"), ("v1.2", "1.2"), ("next", "next"),
        ("vnext", "vnext"), ("a" * 40, "a" * 40)])
    def test_recorded_version(self, ref, recorded):
        assert inst.override_version(ref) == recorded


# ── refs ──────────────────────────────────────────────────────────────────

class TestRefs:
    def test_branch(self, vendor_repo, adopter):
        repo, sha = make_tool(vendor_repo)
        assert inst.resolve_override_ref(repo.url, "next", "") == (sha, None)

    def test_lightweight_and_annotated_tags(self, vendor_repo, adopter):
        repo, sha = make_tool(vendor_repo)
        repo.tag("light", ref=sha)
        repo.tag("v2.0.0", annotated=True, ref=sha)
        assert repo.rev("v2.0.0") != sha  # the tag object, not the commit
        assert inst.resolve_override_ref(repo.url, "light", "") == (sha, None)
        assert inst.resolve_override_ref(repo.url, "v2.0.0", "") == (sha, None)

    def test_tag_wins_over_branch(self, vendor_repo, adopter):
        repo, sha = make_tool(vendor_repo)
        main = repo.rev("main")
        repo.tag("next", ref=main)
        assert inst.resolve_override_ref(repo.url, "next", "") == (main, None)

    def test_full_sha_confirmed_by_fetching(self, vendor_repo, adopter):
        repo, sha = make_tool(vendor_repo)
        assert inst.resolve_override_ref(repo.url, sha, "") == (sha, None)
        gone = "1" * 40
        found, why = inst.resolve_override_ref(repo.url, gone, "")
        assert found is None and f"has no commit {gone}" in why

    def test_short_sha_is_not_a_commit(self, vendor_repo, adopter):
        repo, sha = make_tool(vendor_repo)
        found, why = inst.resolve_override_ref(repo.url, sha[:12], "")
        assert found is None
        assert f"has no tag or branch {sha[:12]}" in why
        assert "full 40-character sha" in why

    def test_unreadable_source(self, tmp_path, adopter):
        url = (tmp_path / "missing").as_uri()
        found, why = inst.resolve_override_ref(url, "next", "")
        assert found is None and f"cannot list the refs of {url}" in why

    def test_looked_up_once_a_run(self, vendor_repo, adopter, monkeypatch):
        repo, sha = make_tool(vendor_repo)
        inst.resolve_override_ref(repo.url, "next", "")
        monkeypatch.setattr(inst.subprocess, "run", None)  # not called again
        assert inst.resolve_override_ref(repo.url, "next", "") == (sha, None)


# ── installs ──────────────────────────────────────────────────────────────

class TestInstall:
    @pytest.mark.parametrize("key", ["name", "url", "git-url"])
    def test_branch_installed_and_recorded(self, vendor_repo, adopter,
                                           monkeypatch, capsys, key):
        repo, sha = make_tool(vendor_repo)
        k = {"name": "tool", "url": repo.url, "git-url": f"git:{repo.url}"}
        monkeypatch.setenv(ENV, f"{k[key]}=next")
        _main(monkeypatch, repo.url)
        assert manifest(adopter) == "next"
        assert manifest(adopter, kind="commit") == sha
        pkg = adopter / ".vendored" / "pkg" / "tool"
        assert (pkg / "tool.sh").read_text() == "echo next\n"
        assert (pkg / "ref.txt").read_text() == "next next\n"
        out = capsys.readouterr().out
        assert (f"::warning::tool: installing override next ({sha}), "
                "not a release; labels not consulted") in out
        assert "passed over" not in out
        assert "new_version=next" in out
        assert "names no vendor" not in out

    def test_full_sha_installed(self, vendor_repo, adopter, monkeypatch):
        repo, sha = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        monkeypatch.setenv(ENV, f"tool={sha}")
        _main(monkeypatch, "tool")
        assert manifest(adopter) == sha
        assert manifest(adopter, kind="commit") == sha

    def test_tag_ref_records_the_bare_version(self, vendor_repo, adopter,
                                              monkeypatch, tmp_path):
        repo, sha = make_tool(vendor_repo)
        repo.tag("v1.1.0", annotated=True, ref=sha)
        path = tmp_path / "overrides.json"
        path.write_text(json.dumps({"tool": "v1.1.0"}))
        monkeypatch.setenv(ENV, str(path))
        _main(monkeypatch, repo.url)
        assert manifest(adopter) == "1.1.0"
        assert manifest(adopter, kind="commit") == sha
        pkg = adopter / ".vendored" / "pkg" / "tool"
        assert (pkg / "ref.txt").read_text() == "v1.1.0 1.1.0\n"

    def test_labels_not_consulted(self, vendor_repo, adopter, monkeypatch):
        repo, sha = make_tool(vendor_repo)
        repo.write("git-deps.labels.json", "{broken")
        repo.commit("unreadable labels")
        monkeypatch.setenv(ENV, "tool=next")
        _main(monkeypatch, repo.url)
        assert manifest(adopter, kind="commit") == sha

    def test_update_skips_only_when_ref_and_sha_are_recorded(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo, sha = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        monkeypatch.setenv(ENV, "tool=next")
        _main(monkeypatch, "tool")
        assert manifest(adopter) == "next"
        capsys.readouterr()
        _main(monkeypatch, "tool")
        assert (f"tool: already at override next ({sha}), skipping"
                in capsys.readouterr().out)
        repo.git("checkout", "-q", "next")
        repo.write("tool.sh", "echo next2\n")
        sha2 = repo.commit("next2")
        repo.git("checkout", "-q", "main")
        _main(monkeypatch, "tool")
        assert manifest(adopter, kind="commit") == sha2

    def test_other_vendor_in_the_run_resolves_as_usual(
            self, vendor_repo, adopter, monkeypatch, capsys):
        tool, sha = make_tool(vendor_repo)
        other, _ = make_tool(vendor_repo, "other")
        _main(monkeypatch, tool.url)
        _main(monkeypatch, other.url)
        monkeypatch.setenv(ENV, f"git:{tool.url}=next")
        _main(monkeypatch, "all")
        assert manifest(adopter) == "next"
        assert manifest(adopter, "other") == "1.0.0"

    def test_key_matching_nothing_is_said_once(self, vendor_repo, adopter,
                                               monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        monkeypatch.setenv(ENV, "nothing=next,tool=next")
        _main(monkeypatch, repo.url)
        out = capsys.readouterr().out
        assert out.count(f"{ENV}: nothing names no vendor of this run; "
                         "it is not used") == 1
        assert manifest(adopter) == "next"

    def test_only_unmatched_keys_install_as_usual(self, vendor_repo, adopter,
                                                  monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        monkeypatch.setenv(ENV, "nothing=next")
        _main(monkeypatch, repo.url)
        assert manifest(adopter) == "1.0.0"
        assert "nothing names no vendor" in capsys.readouterr().out

    @pytest.mark.parametrize("value", ["tool=next,other", "=next", "tool=",
                                       "/no/such/overrides.json"])
    def test_malformed_value_changes_nothing(self, vendor_repo, adopter,
                                             monkeypatch, capsys, value):
        repo, _ = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        before = porcelain(adopter)
        monkeypatch.setenv(ENV, value)
        for target in ("tool", "all"):
            with pytest.raises(SystemExit) as exc:
                _main(monkeypatch, target)
            assert exc.value.code == 1
            out = capsys.readouterr().out
            assert f"::error::{ENV}: " in out
            assert "Nothing was changed." in out
        assert porcelain(adopter) == before

    @pytest.mark.parametrize("content", ["{not json", '{"tool": 1}'])
    def test_malformed_file_changes_nothing(self, vendor_repo, adopter,
                                            monkeypatch, capsys, tmp_path,
                                            content):
        repo, _ = make_tool(vendor_repo)
        path = tmp_path / "o.json"
        path.write_text(content)
        monkeypatch.setenv(ENV, str(path))
        before = porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url)
        assert exc.value.code == 1
        assert str(path) in capsys.readouterr().out
        assert porcelain(adopter) == before

    @pytest.mark.parametrize("ref", ["gone", "1" * 40, "short"])
    def test_unknown_ref_stops_the_run_with_nothing_changed(
            self, vendor_repo, adopter, monkeypatch, capsys, ref):
        tool, sha = make_tool(vendor_repo)
        other, _ = make_tool(vendor_repo, "other")
        _main(monkeypatch, other.url)
        _main(monkeypatch, tool.url)
        if ref == "short":
            ref = sha[:10]
        before = porcelain(adopter)
        monkeypatch.setenv(ENV, f"tool={ref}")
        # other sorts first and has an update: the run stops before it.
        other.write("tool.sh", "echo 2\n")
        other.commit("2")
        other.tag("v2.0.0")
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert f"::error::{ENV}: tool={ref}: " in out
        assert porcelain(adopter) == before
        assert manifest(adopter, "other") == "1.0.0"

    def test_dependency_named_by_an_override(self, vendor_repo, adopter,
                                             monkeypatch, capsys):
        dep, sha = make_tool(vendor_repo, "dep")
        repo, _ = make_tool(vendor_repo)
        repo.write("deps.json", json.dumps({"dep": {"repo": dep.url}}))
        repo.commit("deps")
        repo.tag("v2.0.0")
        monkeypatch.setenv(ENV, "dep=next")
        _main(monkeypatch, repo.url, "--deps", "install")
        assert manifest(adopter, "dep") == "next"
        assert manifest(adopter, "dep", "commit") == sha

    def test_dependency_with_unknown_ref_stops(self, vendor_repo, adopter,
                                               monkeypatch, capsys):
        dep, _ = make_tool(vendor_repo, "dep")
        repo, _ = make_tool(vendor_repo)
        repo.write("deps.json", json.dumps({"dep": {"repo": dep.url}}))
        repo.commit("deps")
        repo.tag("v2.0.0")
        monkeypatch.setenv(ENV, "dep=gone")
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--deps", "install")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert f"::error::{ENV}: dep=gone: " in out
        assert "Nothing was installed." in out
        assert manifest(adopter, "dep") is None

    def test_private_vendor_without_token_stops(self, vendor_repo, adopter,
                                                monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        registry = adopter / ".vendored" / "manifests" / "tool.registry"
        data = json.loads(registry.read_text())
        data["private"] = True
        registry.write_text(json.dumps(data))
        monkeypatch.setenv(ENV, "tool=next")
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "tool")
        assert exc.value.code == 1
        assert "required for private vendor repos" in capsys.readouterr().out

    def test_run_vendors(self):
        class A:
            target, name, private = "o/x", None, False
        cfg = {"repo": "o/x"}
        assert inst._run_vendors(A, {}, None, None) == [
            ("x", {"repo": "o/x", "private": False})]
        A.target = "x"
        assert inst._run_vendors(A, {"x": cfg}, None, None) == [("x", cfg)]
        A.target = "nope"
        assert inst._run_vendors(A, {"x": cfg}, None, None) == []
        A.target = "git-vendored"
        assert inst._run_vendors(A, {}, None, cfg) == [("git-vendored", cfg)]
        A.target = "all"
        assert inst._run_vendors(A, {"x": cfg}, None, cfg) == [
            ("git-vendored", cfg), ("x", cfg)]
        A.target = "o/x"
        assert inst._run_vendors(A, {"x": cfg}, "x", None) == [("x", cfg)]

    def test_find_override_malformed(self, monkeypatch):
        monkeypatch.setenv(ENV, "tool=next,y")
        assert inst.find_override("tool", "file:///t", "") == (
            None, f"{ENV}: 'y' is not a <name-or-source>=<ref> pair")

    def test_fetch_commit_failure_is_returned(self, vendor_repo, adopter,
                                              tmp_path):
        repo, _ = make_tool(vendor_repo)
        result = inst._fetch_commit(repo.url, "1" * 40,
                                    str(tmp_path / "co"), "")
        assert result.returncode != 0

    def test_vendor_without_repo_is_skipped(self, monkeypatch, capsys):
        monkeypatch.setenv(ENV, "x=next")
        inst.prepare_overrides([("x", {})])  # nothing to look up: no error
        assert "x names no vendor of this run" in capsys.readouterr().out


# ── --pr ──────────────────────────────────────────────────────────────────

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


class TestPr:
    @pytest.mark.parametrize("in_ci", [False, True], ids=["local", "ci"])
    @pytest.mark.parametrize("token", [None, "CICD_WRITE_TOKEN", "VENDOR_PAT"],
                             ids=["no-token", "write-token", "vendor-pat"])
    def test_refused_early_while_set(self, vendor_repo, adopter, remote,
                                     gh_log, monkeypatch, capsys, in_ci,
                                     token):
        # The override refusal wins over the missing-token refusal (gv-1984).
        for name in ("GITHUB_ACTIONS", "CICD_WRITE_TOKEN", "VENDOR_PAT"):
            monkeypatch.delenv(name, raising=False)
        if in_ci:
            monkeypatch.setenv("GITHUB_ACTIONS", "true")
        if token:
            monkeypatch.setenv(token, "fake-write-token")
        repo, _ = make_tool(vendor_repo)
        monkeypatch.setenv(ENV, f"{repo.url}=next")
        before_refs, before_tree = remote(), porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--pr")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert f"::error::--pr is refused while {ENV} is set" in out
        assert "Nothing was changed." in out
        assert "needs a CICD_WRITE_TOKEN" not in out
        assert remote() == before_refs and porcelain(adopter) == before_tree
        assert not gh_log.exists()

    def test_not_refused_when_empty(self, vendor_repo, adopter, monkeypatch):
        monkeypatch.setenv(ENV, "")
        inst.refuse_pr_under_override()  # returns: an empty value is unset
        monkeypatch.setenv(ENV, " ")
        inst.refuse_pr_under_override()

    def test_backstop_refuses_an_overridden_result(self, adopter, capsys):
        with pytest.raises(SystemExit) as exc:
            inst.create_pull_request([{"vendor": "tool", "changed": True,
                                       "overridden": True}])
        assert exc.value.code == 1
        assert ("::error::No pull request: tool installed at a "
                f"{ENV} override") in capsys.readouterr().out


# ── the old name GIT_DEPS_OVERRIDES, read for one release ─────────────────

NOTICE = (f"git-vendored: {OLD_ENV} is the old name of {ENV}; it is still "
          f"read for this release: use {ENV} instead")


def naming_new(err):
    """The stderr lines that name the new variable."""
    return [line for line in err.splitlines() if ENV in line]


class TestOldName:
    def test_only_new(self, vendor_repo, adopter, monkeypatch, capsys):
        repo, sha = make_tool(vendor_repo)
        monkeypatch.setenv(ENV, "tool=next")
        _main(monkeypatch, repo.url)
        assert manifest(adopter, kind="commit") == sha
        assert naming_new(capsys.readouterr().err) == []

    def test_only_old_works_and_is_said_once(self, vendor_repo, adopter,
                                              monkeypatch, capsys):
        repo, sha = make_tool(vendor_repo)
        monkeypatch.setenv(OLD_ENV, "tool=next,nothing=next")
        _main(monkeypatch, repo.url)
        assert manifest(adopter) == "next"
        assert manifest(adopter, kind="commit") == sha
        out, err = capsys.readouterr()
        assert naming_new(err) == [NOTICE]
        assert (f"{OLD_ENV}: nothing names no vendor of this run; it is not "
                "used") in out

    def test_both_new_wins(self, vendor_repo, adopter, monkeypatch, capsys):
        repo, sha = make_tool(vendor_repo)
        monkeypatch.setenv(ENV, "tool=next")
        monkeypatch.setenv(OLD_ENV, "tool=v1.0.0")
        _main(monkeypatch, repo.url)
        assert manifest(adopter) == "next"
        assert manifest(adopter, kind="commit") == sha
        assert naming_new(capsys.readouterr().err) == []

    def test_empty_new_reads_old(self, monkeypatch, capsys):
        monkeypatch.setenv(ENV, " ")
        monkeypatch.setenv(OLD_ENV, "tool=next")
        assert inst.overrides_value() == (OLD_ENV, "tool=next")
        assert naming_new(capsys.readouterr().err) == [NOTICE]

    def test_neither(self, vendor_repo, adopter, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        assert manifest(adopter) == "1.0.0"
        assert inst.overrides_value() == (ENV, "")
        assert not inst.overrides_set()
        assert naming_new(capsys.readouterr().err) == []

    def test_malformed_old_value_names_it(self, vendor_repo, adopter,
                                          monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        monkeypatch.setenv(OLD_ENV, "tool=")
        with pytest.raises(SystemExit):
            _main(monkeypatch, repo.url)
        out, err = capsys.readouterr()
        assert f"::error::{OLD_ENV}: 'tool=' is not a" in out
        assert naming_new(err) == [NOTICE]

    def test_two_keys_old_name_named(self, monkeypatch):
        monkeypatch.setenv(OLD_ENV, "tool=a")
        assert inst.override_ref({"tool": "a", "file:///t": "b"}, "tool",
                                 "file:///t") == (
            None, f"{OLD_ENV}: tool, file:///t name tool with different refs")

    @pytest.mark.parametrize("names, shown", [
        ((OLD_ENV,), f"{OLD_ENV} is set"),
        ((ENV, OLD_ENV), f"{ENV} and {OLD_ENV} are set"),
    ], ids=["old", "both"])
    def test_pr_refused_naming_each_set(self, vendor_repo, adopter, remote,
                                        gh_log, monkeypatch, capsys, names,
                                        shown):
        repo, _ = make_tool(vendor_repo)
        for name in names:
            monkeypatch.setenv(name, f"{repo.url}=next")
        before_refs, before_tree = remote(), porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--pr")
        assert exc.value.code == 1
        out, err = capsys.readouterr()
        assert f"::error::--pr is refused while {shown}: an override" in out
        assert f"Unset {' and '.join(names)} to open a pull request." in out
        assert naming_new(err) == ([NOTICE] if len(names) == 1 else [])
        assert remote() == before_refs and porcelain(adopter) == before_tree
        assert not gh_log.exists()


# ── the override line survives the self-bootstrap re-exec ─────────────────
#
# gv-de3f: when the overridden vendor is git-vendored, its install.sh writes
# a new .vendored/install and the installer re-execs it (_maybe_reexec). The
# override line is printed before that, and os.execv drops Python's buffered
# stdout when it is a pipe or a file: it must be flushed first. These run the
# installer as a program with stdout piped and Python's buffering on.

OLD_INSTALLER = """#!/usr/bin/env python3
print("old installer ran: " + " ".join(__import__("sys").argv[1:]))
"""

GV_INSTALL_SH = """#!/bin/bash
set -euo pipefail
cp "$VENDOR_CHECKOUT/old-install" .vendored/install
printf '%s\\n' .vendored/install > "$VENDOR_MANIFEST"
"""


def _run_buffered(*args):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUNBUFFERED"}
    return subprocess.run([sys.executable, str(INSTALL), *args],
                          capture_output=True, text=True, env=env)


class TestOverrideLineBeforeReexec:
    def test_git_vendored_overriding_itself_prints_the_line_once(
            self, vendor_repo, adopter, monkeypatch):
        repo = vendor_repo("git-vendored")
        repo.write("install.sh", GV_INSTALL_SH)
        repo.write("old-install", OLD_INSTALLER)
        sha = repo.commit("older installer")
        (adopter / ".vendored" / "install").write_text(INSTALL.read_text())
        (adopter / ".vendored" / "config.json").write_text(json.dumps(
            {"vendors": {"git-vendored": {"repo": repo.url}}}))
        monkeypatch.setenv(ENV, f"git-vendored={sha}")
        result = _run_buffered("git-vendored")
        assert result.returncode == 0, result.stdout + result.stderr
        out = result.stdout
        assert "Coordinator updated on disk, re-executing" in out
        assert "old installer ran:" in out and "--post-install-only" in out
        line = (f"::warning::git-vendored: installing override {sha} ({sha}), "
                "not a release; labels not consulted")
        assert out.count(line) == 1
        assert out.count("installing override") == 1
        assert out.index(line) < out.index("old installer ran:")
        assert manifest(adopter, "git-vendored") == sha
        assert manifest(adopter, "git-vendored", "commit") == sha

    def test_other_vendor_overridden_prints_the_line_once(
            self, vendor_repo, adopter, monkeypatch):
        repo, sha = make_tool(vendor_repo)
        monkeypatch.setenv(ENV, "tool=next")
        result = _run_buffered(repo.url)
        assert result.returncode == 0, result.stdout + result.stderr
        out = result.stdout
        assert "re-executing" not in out
        assert out.count(f"tool: installing override next ({sha})") == 1
