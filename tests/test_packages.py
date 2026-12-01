"""Package vendors: a package of a repository installed by name.

For package <name> of a repository the versions are the tags
`<name>/vX.Y.Z`, `latest` is the highest of that series, labels keyed by
that full tag rule its versions out, and an override keyed by the
repository's URL covers every package installed from it (gv-38d8.2). Each
test builds its scratch vendor repository (conftest.make_suite) and reads
it through a file:// URL; nothing reaches the network.
"""

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import labels_file, make_suite

ROOT = Path(__file__).parent.parent


def _import_install():
    filepath = str(ROOT / "templates" / "install")
    loader = importlib.machinery.SourceFileLoader("vendored_install_pkg",
                                                  filepath)
    spec = importlib.util.spec_from_file_location("vendored_install_pkg",
                                                  filepath, loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = filepath
    spec.loader.exec_module(module)
    return module


inst = _import_install()

# Root and both packages at 1.0.0, 1.1.0; then each series moves on
# separately: root to 2.0.0, a stays at 1.1.0, b to 1.2.0 and 3.0.0.
SERIES = ("1.0.0", "1.1.0", {"": "2.0.0", "b": "1.2.0"}, {"b": "3.0.0"})


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    monkeypatch.delenv("GIT_DEPS_OVERRIDES", raising=False)
    monkeypatch.delenv("VENDORED_OVERRIDES", raising=False)
    return path


def _main(monkeypatch, *args):
    inst._LABELS_READ.clear()
    inst._OVERRIDE_SHAS.clear()
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def manifest(adopter, name, kind):
    path = adopter / ".vendored" / "manifests" / f"{name}.{kind}"
    return path.read_text().strip() if path.exists() else None


def label(repo, labels):
    """Commit a labels file: {tag: [(name, reason, fixed_in)]}."""
    repo.write("git-deps.labels.json", labels_file(**{
        tag: [(n, r, f, "0" * 40) for n, r, f in entries]
        for tag, entries in labels.items()}))
    repo.commit("labels")


# ── the tag series ────────────────────────────────────────────────────────

class TestSeries:
    def test_latest_of_each_series(self, vendor_repo, adopter, monkeypatch):
        repo = make_suite(vendor_repo, versions=SERIES)
        _main(monkeypatch, repo.url)
        _main(monkeypatch, f"{repo.url}:a")
        _main(monkeypatch, f"{repo.url}:b")
        assert manifest(adopter, "suite", "version") == "2.0.0"
        assert manifest(adopter, "a", "version") == "1.1.0"
        assert manifest(adopter, "b", "version") == "3.0.0"
        assert manifest(adopter, "b", "commit") == repo.rev("b/v3.0.0")

    def test_choose_version_reads_one_series(self):
        tags = {"v2.0.0": "r", "a/v1.1.0": "a1", "a/v1.0.0": "a0",
                "b/v3.0.0": "b3", "a/sub/v9.0.0": "x"}
        assert inst.choose_version(tags, {}, "latest", "a/").tag == "a/v1.1.0"
        assert inst.choose_version(tags, {}, "latest").tag == "v2.0.0"
        assert inst.choose_version(tags, {}, "latest", "b/").tag == "b/v3.0.0"

    @pytest.mark.parametrize("requested", ["1.0.0", "v1.0.0"])
    def test_named_version_with_and_without_v(self, vendor_repo, adopter,
                                              monkeypatch, capsys, requested):
        repo = make_suite(vendor_repo, versions=SERIES)
        _main(monkeypatch, f"{repo.url}:b", "--version", requested)
        assert manifest(adopter, "b", "version") == "1.0.0"
        assert manifest(adopter, "b", "commit") == repo.rev("b/v1.0.0")
        assert f"Adding {repo.url}:b b/v1.0.0..." in capsys.readouterr().out

    def test_named_version_with_v_for_root(self, vendor_repo, adopter,
                                           monkeypatch):
        repo = make_suite(vendor_repo, versions=SERIES)
        _main(monkeypatch, repo.url, "--version", "v1.1.0")
        assert manifest(adopter, "suite", "version") == "1.1.0"

    def test_version_of_another_series_is_not_found(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo = make_suite(vendor_repo, versions=SERIES)
        with pytest.raises(SystemExit):
            _main(monkeypatch, f"{repo.url}:a", "--version", "3.0.0")
        out = capsys.readouterr().out
        assert "Version 3.0.0 of a has no tag (a/v3.0.0) in" in out
        assert manifest(adopter, "a", "version") is None

    def test_package_without_tags(self, vendor_repo, adopter, monkeypatch,
                                  capsys):
        repo = make_suite(vendor_repo, versions=SERIES)
        with pytest.raises(SystemExit):
            _main(monkeypatch, f"{repo.url}:c")
        assert "has no version tags (expected tags like c/v1.0.0)" in \
            capsys.readouterr().out

    def test_update_and_messages_print_the_full_tag(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo = make_suite(vendor_repo, versions=SERIES)
        _main(monkeypatch, f"{repo.url}:b", "--version", "1.2.0")
        capsys.readouterr()
        _main(monkeypatch, "b")
        out = capsys.readouterr().out
        assert "b: 1.2.0 -> 3.0.0" in out
        assert manifest(adopter, "b", "version") == "3.0.0"
        _main(monkeypatch, "b")
        assert "b: already at b/v3.0.0, skipping" in capsys.readouterr().out

    def test_pr_metadata_of_a_package(self, vendor_repo, adopter,
                                      monkeypatch):
        repo = make_suite(vendor_repo, versions=SERIES)
        _main(monkeypatch, f"{repo.url}:b")
        meta = inst.get_pr_metadata([{"vendor": "b", "old_version": "none",
                                      "new_version": "3.0.0",
                                      "changed": True}])
        assert meta["branch"] == "chore/install-b-v3.0.0"
        assert meta["title"] == "chore: install b v3.0.0"


# ── labels ────────────────────────────────────────────────────────────────

class TestLabels:
    def test_labelled_in_one_package_only(self, vendor_repo, adopter,
                                          monkeypatch, capsys):
        repo = make_suite(vendor_repo, versions=("1.0.0", "1.1.0"))
        label(repo, {"a/v1.1.0": [("defect", "broken", "1.2.0")]})
        _main(monkeypatch, repo.url)
        _main(monkeypatch, f"{repo.url}:a")
        _main(monkeypatch, f"{repo.url}:b")
        assert manifest(adopter, "suite", "version") == "1.1.0"
        assert manifest(adopter, "a", "version") == "1.0.0"
        assert manifest(adopter, "b", "version") == "1.1.0"
        assert ("a: passed over a/v1.1.0 (newer than a/v1.0.0): defect: "
                "broken (fixed in 1.2.0)") in capsys.readouterr().out

    def test_root_label_never_applies_to_a_package(
            self, vendor_repo, adopter, monkeypatch):
        repo = make_suite(vendor_repo, versions=("1.0.0", "1.1.0"))
        label(repo, {"v1.1.0": [("defect", "root only", None)]})
        _main(monkeypatch, repo.url)
        _main(monkeypatch, f"{repo.url}:a")
        assert manifest(adopter, "suite", "version") == "1.0.0"
        assert manifest(adopter, "a", "version") == "1.1.0"

    def test_named_labelled_package_version_is_refused(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo = make_suite(vendor_repo, versions=("1.0.0", "1.1.0"))
        label(repo, {"a/v1.1.0": [("defect", "broken", None)]})
        with pytest.raises(SystemExit) as exc_info:
            _main(monkeypatch, f"{repo.url}:a", "--version", "1.1.0")
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert "::error::a a/v1.1.0 is ruled out by a label" in out
        assert manifest(adopter, "a", "version") is None
        _main(monkeypatch, f"{repo.url}:a", "--version", "1.1.0",
              "--allow-labelled")
        assert "::warning::a a/v1.1.0 is ruled out by a label" in \
            capsys.readouterr().out
        assert manifest(adopter, "a", "version") == "1.1.0"

    def test_every_package_version_labelled(self, vendor_repo, adopter,
                                            monkeypatch, capsys):
        repo = make_suite(vendor_repo, packages=("a",), versions=("1.0.0",))
        label(repo, {"a/v1.0.0": [("eol", "gone", None)]})
        with pytest.raises(SystemExit):
            _main(monkeypatch, f"{repo.url}:a")
        out = capsys.readouterr().out
        assert "Every version of a is ruled out" in out
        assert "  a/v1.0.0: eol: gone" in out


# ── overrides ─────────────────────────────────────────────────────────────

class TestOverrides:
    def _registered(self, vendor_repo, adopter, monkeypatch):
        repo = make_suite(vendor_repo, versions=("1.0.0",))
        _main(monkeypatch, f"{repo.url}:a")
        _main(monkeypatch, f"{repo.url}:b")
        repo.write("a/tool.sh", "echo next\n")
        sha = repo.commit("unreleased")
        return repo, sha

    def test_repository_url_covers_both_packages(self, vendor_repo, adopter,
                                                 monkeypatch, capsys):
        repo, sha = self._registered(vendor_repo, adopter, monkeypatch)
        capsys.readouterr()
        monkeypatch.setenv("GIT_DEPS_OVERRIDES", f"{repo.url}={sha}")
        _main(monkeypatch, "all")
        out = capsys.readouterr().out
        for p in ("a", "b"):
            assert f"{p}: installing override {sha} ({sha})" in out
            assert manifest(adopter, p, "commit") == sha
            assert manifest(adopter, p, "version") == sha

    def test_vendor_name_covers_one(self, vendor_repo, adopter, monkeypatch,
                                    capsys):
        repo, sha = self._registered(vendor_repo, adopter, monkeypatch)
        capsys.readouterr()
        monkeypatch.setenv("GIT_DEPS_OVERRIDES", f"a={sha}")
        _main(monkeypatch, "all")
        out = capsys.readouterr().out
        assert "a: installing override" in out
        assert "b: installing override" not in out
        assert manifest(adopter, "a", "commit") == sha
        assert manifest(adopter, "b", "commit") == repo.rev("b/v1.0.0")

    def test_package_address_key_covers_one(self, vendor_repo, adopter,
                                            monkeypatch, capsys):
        repo, sha = self._registered(vendor_repo, adopter, monkeypatch)
        capsys.readouterr()
        monkeypatch.setenv("GIT_DEPS_OVERRIDES", f"git:{repo.url}:b={sha}")
        _main(monkeypatch, "all")
        out = capsys.readouterr().out
        assert "b: installing override" in out
        assert "a: installing override" not in out

    def test_package_tag_records_the_bare_version(self, vendor_repo, adopter,
                                                  monkeypatch):
        repo = make_suite(vendor_repo, versions=("1.0.0", "1.1.0"))
        monkeypatch.setenv("GIT_DEPS_OVERRIDES", "a=a/v1.0.0")
        _main(monkeypatch, f"{repo.url}:a")
        assert manifest(adopter, "a", "version") == "1.0.0"
        assert manifest(adopter, "a", "commit") == repo.rev("a/v1.0.0")

    def test_override_version(self):
        assert inst.override_version("a/v1.2.3", "a") == "1.2.3"
        assert inst.override_version("a/v1.2.3") == "a/v1.2.3"
        assert inst.override_version("b/v1.2.3", "a") == "b/v1.2.3"
        assert inst.override_version("a/main", "a") == "a/main"
        assert inst.override_version("v1.2.3", "a") == "1.2.3"

    def test_override_matches(self):
        url = "https://github.com/o/suite.git"
        assert inst.override_matches("o/suite", "a", url, "a")
        assert inst.override_matches("o/suite", "suite", url)
        assert inst.override_matches("o/suite:a", "a", url, "a")
        assert not inst.override_matches("o/suite:a", "b", url, "b")
        assert not inst.override_matches("o/suite:a", "suite", url)
        assert inst.override_matches("a", "a", url, "a")
        assert not inst.override_matches("b", "a", url, "a")
