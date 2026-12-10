"""git-vendored reads a publisher's labels itself.

A vendor's labels are `release-labels.json` (format 1) at the root of its
default branch, read through git; for one release its old name
`git-deps.labels.json` (as git-semver writes it today) is read when the new
file is not there, said once on stderr. `defect`
and `eol` rule a version out. Vendors are local repositories (file://
URLs); nothing reaches the network.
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

from conftest import labels_file

ROOT = Path(__file__).parent.parent
INSTALL = ROOT / "templates" / "install"


def _import_install():
    filepath = str(INSTALL)
    loader = importlib.machinery.SourceFileLoader("vendored_install_lb",
                                                  filepath)
    spec = importlib.util.spec_from_file_location("vendored_install_lb",
                                                  filepath, loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = filepath
    spec.loader.exec_module(module)
    return module


inst = _import_install()

TOKEN = "s3cret-labels-token"

VENDOR_INSTALL_SH = """#!/bin/bash
set -euo pipefail
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$VENDOR_CHECKOUT/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" > "$VENDOR_MANIFEST"
"""


@pytest.fixture(autouse=True)
def _fresh_run():
    """Each test is a new run: no source's labels are read yet."""
    inst._LABELS_READ.clear()
    inst._LABELS_FROM.clear()


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    return path


def make_tool(vendor_repo, name="tool", versions=("1.0.0", "1.1.0", "1.2.0"),
              prefix=""):
    """A vendor with one tagged commit per version; returns (repo, {v: sha})."""
    repo = vendor_repo(name)
    repo.write("install.sh", VENDOR_INSTALL_SH)
    shas = {}
    for v in versions:
        repo.write("tool.sh", f"echo {v}\n")
        repo.commit(v)
        shas[v] = repo.tag(f"{prefix}v{v}")
    return repo, shas


LABELS, OLD_LABELS = "release-labels.json", "git-deps.labels.json"


def label(repo, labels, name=LABELS):
    """Commit a labels file: {tag: [(name, reason, fixed_in)]}."""
    repo.write(name, labels_file(**{
        tag: [(n, r, f, "0" * 40) for n, r, f in entries]
        for tag, entries in labels.items()}))
    repo.commit("labels")


def _main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def porcelain(path):
    return subprocess.run(["git", "status", "--porcelain", "--ignored"],
                          cwd=str(path), capture_output=True, text=True).stdout


def version(adopter, name="tool"):
    path = adopter / ".vendored" / "manifests" / f"{name}.version"
    return path.read_text().strip() if path.exists() else None


# ── reading the labels file ───────────────────────────────────────────────

class TestReadLabels:
    def test_reads_the_default_branch(self, vendor_repo, adopter):
        repo, _ = make_tool(vendor_repo)
        label(repo, {"v1.2.0": [("defect", "bad", "1.3.0")]})
        labels, why = inst.read_labels(repo.url, "")
        assert why is None
        assert labels["v1.2.0"][0]["name"] == "defect"
        assert labels["v1.2.0"][0]["fixed_in"] == "1.3.0"

    def test_no_file_is_no_labels(self, vendor_repo, adopter):
        repo, _ = make_tool(vendor_repo)
        assert inst.read_labels(repo.url, "") == ({}, None)

    def test_file_on_another_branch_is_not_read(self, vendor_repo, adopter):
        repo, _ = make_tool(vendor_repo)
        repo.git("checkout", "-q", "-b", "side")
        label(repo, {"v1.2.0": [("defect", "bad", None)]})
        repo.git("checkout", "-q", "main")
        assert inst.read_labels(repo.url, "") == ({}, None)

    def test_no_default_branch_is_no_labels(self, vendor_repo, adopter,
                                            tmp_path):
        bare = tmp_path / "tags-only.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        repo, _ = make_tool(vendor_repo)
        repo.git("push", "-q", bare.as_uri(), "refs/tags/*:refs/tags/*")
        assert inst.read_labels(bare.as_uri(), "") == ({}, None)

    def test_unreadable_source(self, tmp_path, adopter):
        url = (tmp_path / "missing").as_uri()
        labels, why = inst.read_labels(url, "")
        assert labels is None
        assert f"cannot fetch the default branch of {url}" in why

    def test_read_once_a_run(self, vendor_repo, adopter):
        repo, _ = make_tool(vendor_repo)
        assert inst.read_labels(repo.url, "") == ({}, None)
        label(repo, {"v1.2.0": [("defect", "bad", None)]})
        assert inst.read_labels(repo.url, "") == ({}, None)
        inst._LABELS_READ.clear()
        assert "v1.2.0" in inst.read_labels(repo.url, "")[0]

    def test_token_goes_to_git_scoped_and_never_printed(
            self, vendor_repo, adopter, monkeypatch):
        repo, _ = make_tool(vendor_repo)
        seen = []
        real = subprocess.run

        def spy(cmd, *args, **kwargs):
            seen.append((cmd, kwargs.get("env") or {}))
            return real(cmd, *args, **kwargs)
        monkeypatch.setattr(inst.subprocess, "run", spy)
        inst.read_labels(repo.url, TOKEN)
        basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
        for cmd, env in seen:
            assert not any(TOKEN in part or basic in part for part in cmd)
        fetch_env = next(env for cmd, env in seen if "fetch" in cmd)
        n = int(fetch_env["GIT_CONFIG_COUNT"])
        pairs = [(fetch_env[f"GIT_CONFIG_KEY_{i}"],
                  fetch_env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(n)]
        assert (f"http.{repo.url}.extraHeader",
                f"Authorization: Basic {basic}") in pairs

    def test_failure_reason_is_scrubbed(self, adopter, monkeypatch):
        failed = subprocess.CompletedProcess([], 128, "",
                                             f"fatal: denied {TOKEN}\n")
        listed = subprocess.CompletedProcess([], 128, "", "")
        answers = iter([subprocess.CompletedProcess([], 0, "", ""), failed,
                        listed])
        monkeypatch.setattr(inst.subprocess, "run",
                            lambda *a, **k: next(answers))
        labels, why = inst.read_labels("https://example.invalid/x.git", TOKEN)
        assert labels is None
        assert TOKEN not in why and "***" in why


class TestParseLabels:
    @pytest.mark.parametrize("text, why", [
        ("{not json", "is not valid JSON"),
        ("[1]", "is not a JSON object"),
        ('{"format": 2, "versions": {}}', "has format 2"),
        ('{"versions": {}}', "has format None"),
        ('{"format": true, "versions": {}}', "has format True"),
        ('{"format": 1, "versions": []}', '"versions" is not an object'),
        ('{"format": 1, "versions": {"v1": {}}}', "not a list of objects"),
        ('{"format": 1, "versions": {"v1": ["x"]}}', "not a list of objects"),
    ])
    def test_refused(self, text, why):
        labels, reason = inst.parse_labels(text)
        assert labels is None
        assert why in reason

    def test_unknown_keys_and_fields_are_ignored(self):
        text = json.dumps({"format": 1, "extra": {"x": 1}, "versions": {
            "v1.0.0": [{"name": "defect", "reason": "r", "new": True}]}})
        labels, why = inst.parse_labels(text)
        assert why is None
        assert labels["v1.0.0"][0]["new"] is True

    def test_no_versions_key_is_no_labels(self):
        assert inst.parse_labels('{"format": 1}') == ({}, None)

    def test_only_defect_and_eol_rule_out(self):
        labels = {"v1": [{"name": "defect"}, {"name": "slow"},
                         {"name": "eol"}, {"reason": "nameless"}]}
        assert [x["name"] for x in inst.ruling_labels(labels, "v1")] == \
            ["defect", "eol"]
        assert inst.ruling_labels(labels, "v2") == []

    def test_label_text(self):
        assert inst.label_text("plain") == "plain"
        assert inst.label_text({}) == "label: (no reason given)"
        assert inst.label_text({"name": "eol", "reason": "old",
                                "fixed_in": "2.0.0"}) == \
            "eol: old (fixed in 2.0.0)"


class TestChooseVersion:
    TAGS = {"v1.0.0": "a", "v1.1.0": "b", "v1.2.0": "c", "1.3.0": "d",
            "latest": "e", "sub/v9.0.0": "f"}

    def test_latest_skips_ruled_out_newest_first(self):
        labels = {"1.3.0": [{"name": "eol"}], "v1.2.0": [{"name": "defect"}]}
        choice = inst.choose_version(self.TAGS, labels, "latest")
        assert (choice.version, choice.tag, choice.commit) == \
            ("1.1.0", "v1.1.0", "b")
        assert [v for v, _ in choice.passed] == ["1.3.0", "1.2.0"]

    def test_named_labelled(self):
        labels = {"v1.0.0": [{"name": "defect"}]}
        choice = inst.choose_version(self.TAGS, labels, "1.0.0")
        assert choice.problem == "labelled"
        assert choice.ruling == [{"name": "defect"}]
        assert choice.tag == "v1.0.0"

    def test_prefixed_series_uses_the_full_tag(self):
        labels = {"sub/v9.0.0": [{"name": "defect"}], "v9.0.0": []}
        assert inst.choose_version(self.TAGS, labels, "latest",
                                   "sub/").problem == "all-labelled"
        assert inst.choose_version(self.TAGS, {}, "latest",
                                   "sub/").tag == "sub/v9.0.0"

    def test_problems(self):
        assert inst.choose_version(self.TAGS, {}, "7.0.0").problem == "no-tag"
        assert inst.choose_version({"x": "a"}, {}, "").problem == \
            "no-versions"


# ── resolution and installs ───────────────────────────────────────────────

class TestLatest:
    def test_two_newest_labelled_latest_picks_the_third(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo, shas = make_tool(vendor_repo)
        label(repo, {"v1.2.0": [("defect", "breaks installs", "1.3.0")],
                     "v1.1.0": [("eol", "unsupported", None)]})
        _main(monkeypatch, repo.url)
        assert version(adopter) == "1.0.0"
        commit = adopter / ".vendored" / "manifests" / "tool.commit"
        assert commit.read_text() == shas["1.0.0"] + "\n"
        out = capsys.readouterr().out
        assert (f"{repo.url}: passed over 1.2.0 (newer than 1.0.0): defect: "
                "breaks installs (fixed in 1.3.0)") in out
        assert (f"{repo.url}: passed over 1.1.0 (newer than 1.0.0): eol: "
                "unsupported") in out
        assert out.index("passed over 1.2.0") < out.index("passed over 1.1.0")
        assert "git-deps" not in out

    def test_no_file_installs_the_newest_tag(self, vendor_repo, adopter,
                                             monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        assert version(adopter) == "1.2.0"
        out = capsys.readouterr().out
        assert "passed over" not in out
        assert "labels were not consulted" not in out

    def test_unknown_label_name_rules_nothing_out(self, vendor_repo, adopter,
                                                  monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        label(repo, {"v1.2.0": [("slow", "a bit slow", None)]})
        _main(monkeypatch, repo.url)
        assert version(adopter) == "1.2.0"
        assert "passed over" not in capsys.readouterr().out

    def test_every_version_labelled_is_refused_flag_or_not(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        label(repo, {f"v{v}": [("defect", f"bad {v}", None)]
                     for v in ("1.0.0", "1.1.0", "1.2.0")})
        before = porcelain(adopter)
        for extra in ([], ["--allow-labelled"]):
            with pytest.raises(SystemExit) as exc:
                _main(monkeypatch, repo.url, *extra)
            assert exc.value.code == 1
            out = capsys.readouterr().out
            assert (f"::error::Every version of {repo.url} is ruled out by a "
                    "label") in out
            assert "  1.0.0: defect: bad 1.0.0" in out
            assert ("--allow-labelled does not apply to latest" in out) == \
                bool(extra)
        assert porcelain(adopter) == before

    def test_prefixed_tag_labelled_under_its_full_key(
            self, vendor_repo, adopter, capsys):
        repo, shas = make_tool(vendor_repo, versions=("1.0.0", "1.1.0"),
                               prefix="comp/")
        label(repo, {"comp/v1.1.0": [("defect", "bad", None)],
                     "v1.0.0": [("defect", "root series, not this", None)]})
        resolved = inst.resolve_version("tool", repo.url, "latest", "",
                                        prefix="comp/")
        assert (resolved.version, resolved.tag) == ("1.0.0", "comp/v1.0.0")
        out = capsys.readouterr().out
        assert "passed over 1.1.0 (newer than 1.0.0): defect: bad" in out
        assert "not consulted" not in out
        with pytest.raises(inst.LabelledVersionRefused):
            inst.resolve_version("tool", repo.url, "1.1.0", "",
                                 prefix="comp/")


class TestNamed:
    def _tool(self, vendor_repo):
        repo, shas = make_tool(vendor_repo)
        label(repo, {"v1.1.0": [("defect", "no install works", "1.2.0")]})
        return repo, shas

    def test_refused_with_exit_1_and_tree_unchanged(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo, _ = self._tool(vendor_repo)
        before = porcelain(adopter)
        fetched = []
        monkeypatch.setattr(inst, "fetch_vendor",
                            lambda *a, **k: fetched.append(a))
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url, "--version", "1.1.0")
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert (f"::error::{repo.url} 1.1.0 is ruled out by a label "
                f"(release-labels.json of {repo.url}):") in out
        assert "  defect: no install works (fixed in 1.2.0)" in out
        assert ("To install it anyway, name it with --version 1.1.0 "
                "--allow-labelled. Nothing was changed.") in out
        assert porcelain(adopter) == before
        assert fetched == []

    def test_env_version_is_a_named_version(self, vendor_repo, adopter,
                                            monkeypatch, capsys):
        repo, _ = self._tool(vendor_repo)
        monkeypatch.setenv("VENDORED_VERSION", "1.1.0")
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url)
        assert exc.value.code == 1
        assert "ruled out by a label" in capsys.readouterr().out

    def test_update_refused_by_name(self, vendor_repo, adopter, monkeypatch):
        repo, _ = self._tool(vendor_repo)
        _main(monkeypatch, repo.url, "--version", "1.0.0")
        before = porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "tool", "--version", "1.1.0")
        assert exc.value.code == 1
        assert porcelain(adopter) == before
        assert version(adopter) == "1.0.0"

    def test_allow_labelled_installs_with_warnings(self, vendor_repo, adopter,
                                                   monkeypatch, capsys):
        repo, shas = self._tool(vendor_repo)
        _main(monkeypatch, repo.url, "--version", "1.1.0", "--allow-labelled")
        assert version(adopter) == "1.1.0"
        commit = adopter / ".vendored" / "manifests" / "tool.commit"
        assert commit.read_text() == shas["1.1.0"] + "\n"
        out = capsys.readouterr().out
        assert (f"::warning::{repo.url} 1.1.0 is ruled out by a label; "
                "installing it because --allow-labelled was given:") in out
        assert ("::warning::  defect: no install works (fixed in 1.2.0)"
                in out)

    def test_unlabelled_named_version_installs(self, vendor_repo, adopter,
                                               monkeypatch, capsys):
        repo, _ = self._tool(vendor_repo)
        _main(monkeypatch, repo.url, "--version", "1.0.0")
        assert version(adopter) == "1.0.0"
        assert "ruled out" not in capsys.readouterr().out

    def test_named_version_without_tag(self, vendor_repo, adopter, capsys):
        repo, _ = self._tool(vendor_repo)
        with pytest.raises(inst.VendorUnreadable) as exc:
            inst.resolve_version("tool", repo.url, "9.9.9", "")
        assert exc.value.reason == f"version 9.9.9 has no tag in {repo.url}"

    def test_no_version_tags(self, vendor_repo, adopter, capsys):
        repo = vendor_repo("bare")
        repo.write("x", "x")
        repo.commit()
        with pytest.raises(inst.VendorUnreadable):
            inst.resolve_version("bare", repo.url, "latest", "")
        assert "has no version tags" in capsys.readouterr().out

    def test_labels_text_scrubbed_of_the_token(self, vendor_repo, adopter,
                                               capsys):
        repo, _ = make_tool(vendor_repo)
        label(repo, {"v1.2.0": [("defect", f"leaks {TOKEN}", None)],
                     "v1.1.0": [("defect", f"leaks {TOKEN}", None)]})
        inst.resolve_version("tool", repo.url, "latest", TOKEN)
        with pytest.raises(inst.LabelledVersionRefused):
            inst.resolve_version("tool", repo.url, "1.1.0", TOKEN)
        out = capsys.readouterr().out
        assert TOKEN not in out and "leaks ***" in out


class TestUnreadableLabels:
    @pytest.mark.parametrize("name", [LABELS, OLD_LABELS])
    @pytest.mark.parametrize("text, why", [
        ("{not json", "{name} is not valid JSON"),
        (json.dumps({"format": 2, "versions": {}}),
         "{name} has format 2; this installer reads format 1"),
    ])
    def test_not_installed_and_says_why(self, vendor_repo, adopter,
                                        monkeypatch, capsys, text, why, name):
        repo, _ = make_tool(vendor_repo)
        repo.write(name, text)
        repo.commit("labels")
        before = porcelain(adopter)
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, repo.url)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert (f"::error::Cannot read the labels of {repo.url} "
                f"({name}), so") in out
        assert why.format(name=name) in out
        assert porcelain(adopter) == before

    def test_unfetchable_names_both_files(self, tmp_path, monkeypatch,
                                          capsys):
        url = (tmp_path / "missing").as_uri()
        monkeypatch.setattr(inst, "list_tags", lambda *a: {})
        with pytest.raises(inst.VendorUnreadable):
            inst.resolve_version(url, url, "latest", "")
        assert ("(release-labels.json or git-deps.labels.json)"
                in capsys.readouterr().out)


# ── the old name git-deps.labels.json, read for one release ───────────────

NOTICE = ("git-vendored: git-deps.labels.json (read from {url}) is the old "
          "name of release-labels.json; it is still read for this release: "
          "use release-labels.json instead")


def naming_new(err):
    return [line for line in err.splitlines() if LABELS in line]


class TestOldLabelsName:
    def test_only_new(self, vendor_repo, adopter, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        label(repo, {"v1.2.0": [("defect", "bad", None)]})
        _main(monkeypatch, repo.url)
        assert version(adopter) == "1.1.0"
        assert naming_new(capsys.readouterr().err) == []

    def test_only_old_works_and_is_said_once(self, vendor_repo, adopter,
                                              monkeypatch, capsys):
        tool, _ = make_tool(vendor_repo, "tool")
        other, _ = make_tool(vendor_repo, "other")
        _main(monkeypatch, tool.url, "--version", "1.0.0")
        _main(monkeypatch, other.url, "--version", "1.0.0")
        label(tool, {"v1.2.0": [("defect", "bad", None)]}, OLD_LABELS)
        label(other, {"v1.2.0": [("eol", "old", None)]}, OLD_LABELS)
        capsys.readouterr()
        inst._OLD_NAMES_SAID.clear()  # a new process
        _main(monkeypatch, "all")
        assert version(adopter, "tool") == "1.1.0"
        assert version(adopter, "other") == "1.1.0"
        out, err = capsys.readouterr()
        assert len(naming_new(err)) == 1
        assert naming_new(err)[0] in (NOTICE.format(url=tool.url),
                                      NOTICE.format(url=other.url))
        assert f"passed over 1.2.0 (newer than 1.1.0): defect: bad" in out

    def test_old_name_in_refusal(self, vendor_repo, adopter, monkeypatch,
                                 capsys):
        repo, _ = make_tool(vendor_repo)
        label(repo, {"v1.1.0": [("defect", "bad", None)]}, OLD_LABELS)
        with pytest.raises(SystemExit):
            _main(monkeypatch, repo.url, "--version", "1.1.0")
        assert (f"(git-deps.labels.json of {repo.url}):"
                in capsys.readouterr().out)

    def test_both_new_wins_and_old_not_read(self, vendor_repo, adopter,
                                            monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        repo.write(OLD_LABELS, "{broken: not read")
        label(repo, {"v1.2.0": [("defect", "bad", None)]})
        calls = []
        real = subprocess.run

        def spy(cmd, *args, **kwargs):
            calls.append(cmd)
            return real(cmd, *args, **kwargs)
        monkeypatch.setattr(inst.subprocess, "run", spy)
        assert inst.read_labels(repo.url, "")[0]["v1.2.0"][0]["name"] == \
            "defect"
        shown = [c for c in calls if "show" in c]
        assert shown and all(f"FETCH_HEAD:{LABELS}" in c for c in shown)
        assert inst.labels_file_of(repo.url) == LABELS
        assert naming_new(capsys.readouterr().err) == []

    def test_neither(self, vendor_repo, adopter, monkeypatch, capsys):
        repo, _ = make_tool(vendor_repo)
        _main(monkeypatch, repo.url)
        assert version(adopter) == "1.2.0"
        assert naming_new(capsys.readouterr().err) == []


class TestAll:
    def _two(self, vendor_repo, monkeypatch):
        tool, _ = make_tool(vendor_repo, "tool")
        other, _ = make_tool(vendor_repo, "other")
        _main(monkeypatch, tool.url, "--version", "1.0.0")
        _main(monkeypatch, other.url, "--version", "1.0.0")
        label(tool, {"v1.1.0": [("defect", "tool bad", "1.2.0")]})
        return tool, other

    def test_continues_past_a_refused_vendor(self, vendor_repo, adopter,
                                             monkeypatch, capsys):
        self._two(vendor_repo, monkeypatch)
        capsys.readouterr()
        with pytest.raises(SystemExit) as exc:
            _main(monkeypatch, "all", "--version", "1.1.0")
        assert exc.value.code == 1
        assert version(adopter, "other") == "1.1.0"
        assert version(adopter, "tool") == "1.0.0"
        out = capsys.readouterr().out
        assert ("::error::tool 1.1.0 was refused: a label rules it out "
                "(see above); it was not installed") in out

    def test_pr_names_the_refused(self, vendor_repo, adopter, monkeypatch):
        self._two(vendor_repo, monkeypatch)
        prs = []
        monkeypatch.setattr(inst, "create_pull_request",
                            lambda *a, **k: prs.append(a))
        with pytest.raises(SystemExit):
            _main(monkeypatch, "all", "--version", "1.1.0", "--pr")
        ((results, skipped),) = prs
        assert [r["vendor"] for r in results] == ["other"]
        assert skipped == ["tool 1.1.0: refused, a publisher's label rules "
                           "it out"]

    def test_latest_passes_over_for_each_vendor(self, vendor_repo, adopter,
                                                monkeypatch, capsys):
        self._two(vendor_repo, monkeypatch)
        _main(monkeypatch, "all")
        assert version(adopter, "tool") == "1.2.0"
        assert version(adopter, "other") == "1.2.0"

    def test_dep_auto_installed_at_latest_follows_the_rule(
            self, vendor_repo, adopter, monkeypatch, capsys):
        dep, _ = make_tool(vendor_repo, "dep")
        label(dep, {"v1.2.0": [("eol", "old", None)]})
        repo, _ = make_tool(vendor_repo, versions=("1.0.0",))
        repo.write("deps.json", json.dumps({"dep": {"repo": dep.url}}))
        repo.commit("deps")
        repo.tag("v2.0.0")
        _main(monkeypatch, repo.url, "--deps", "install")
        assert version(adopter, "dep") == "1.1.0"
        assert "passed over 1.2.0" in capsys.readouterr().out
