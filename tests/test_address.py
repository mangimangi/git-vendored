"""A vendor's address and the registry's `package` field (gv-38d8.1).

`owner/repo:package` (or `<url>:package`) names one package of a
repository; `owner/repo` (or a URL) names the repository's root vendor. The
package is what follows a colon after the last `/`. A registry stores the
two parts as `repo` and `package`. Vendors are local repositories (file://
URLs); nothing reaches the network.
"""

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def _import(path, name):
    filepath = str(ROOT / path)
    loader = importlib.machinery.SourceFileLoader(name, filepath)
    spec = importlib.util.spec_from_file_location(name, filepath,
                                                  loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = filepath
    spec.loader.exec_module(module)
    return module


inst = _import("templates/install", "vendored_install_addr")
fb = _import("templates/feedback", "vendored_feedback_addr")

# One installer for the root and each package: it copies the file of the
# directory it sits in, so whichever ran is visible in the installed file.
INSTALL_SH = """#!/bin/bash
set -euo pipefail
here="$VENDOR_CHECKOUT${VENDOR_PACKAGE:+/$VENDOR_PACKAGE}"
mkdir -p "$VENDOR_INSTALL_DIR"
cp "$here/tool.sh" "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s\\n' "$VENDOR_INSTALL_DIR/tool.sh" > "$VENDOR_MANIFEST"
"""


# ── the parser ────────────────────────────────────────────────────────────

class TestParseAddress:
    @pytest.mark.parametrize("repo", [
        "owner/repo",
        "https://github.com/owner/repo.git",
        "https://host:8443/owner/repo",
        "ssh://git@host/owner/repo.git",
        "ssh://git@host:2222/owner/repo",
        "git@github.com:owner/repo",
        "git@github.com:owner/repo.git",
        "file:///srv/git/repo",
    ])
    def test_without_package(self, repo):
        assert inst.parse_address(repo) == (repo, None)

    @pytest.mark.parametrize("repo", [
        "owner/repo",
        "https://github.com/owner/repo.git",
        "https://host:8443/owner/repo",
        "ssh://git@host/owner/repo.git",
        "ssh://git@host:2222/owner/repo",
        "git@github.com:owner/repo",
        "git@github.com:owner/repo.git",
        "file:///srv/git/repo",
    ])
    def test_with_package(self, repo):
        assert inst.parse_address(f"{repo}:git-semver") == (repo, "git-semver")

    def test_scp_colon_alone_is_not_a_package(self):
        assert inst.parse_address("git@github.com:owner/repo") == \
            ("git@github.com:owner/repo", None)

    def test_no_slash_at_all_has_no_package(self):
        assert inst.parse_address("git@host:repo") == ("git@host:repo", None)
        assert inst.parse_address("tool") == ("tool", None)

    @pytest.mark.parametrize("package", ["a", "A1", "pkg.name", "p_k-g",
                                         "0tool"])
    def test_valid_package_names(self, package):
        assert inst.parse_address(f"o/r:{package}") == ("o/r", package)

    @pytest.mark.parametrize("address", ["o/r:", "o/r:-x", "o/r:.x",
                                         "o/r:a:b", "o/r:a b", "o/r:a$"])
    def test_invalid_package_names(self, address):
        with pytest.raises(inst.AddressError) as exc_info:
            inst.parse_address(address)
        assert address in str(exc_info.value)

    def test_format_address(self):
        assert inst.format_address("o/r") == "o/r"
        assert inst.format_address("o/r", None) == "o/r"
        assert inst.format_address("o/r", "p") == "o/r:p"

    def test_vendor_name_for_package(self):
        assert inst.vendor_name_for("owner/repo", "git-semver") == "git-semver"
        assert inst.vendor_name_for("owner/repo") == "repo"
        assert inst.vendor_name_for("owner/repo", None) == "repo"


class TestValidateTarget:
    @pytest.mark.parametrize("target", ["owner/repo:pkg",
                                        "https://host/owner/repo.git:pkg",
                                        "git@github.com:owner/repo:pkg"])
    def test_package_addresses_are_valid(self, target):
        assert inst.validate_target(target) is None
        assert inst._is_repo_spec(target)

    def test_bad_package_name_is_named(self):
        why = inst.validate_target("owner/repo:-bad")
        assert "'-bad'" in why and "owner/repo:-bad" in why

    def test_owner_repo_checks_apply_to_the_repo_part(self):
        assert inst.validate_target("a/b/c:pkg") == \
            "owner/repo must contain exactly one '/'"


# ── matching registered vendors ───────────────────────────────────────────

class TestRegisteredVendorForRepo:
    VENDORS = {
        "repo": {"repo": "o/repo"},
        "a": {"repo": "o/repo", "package": "a"},
    }

    def test_matches_the_pair(self):
        assert inst.registered_vendor_for_repo("o/repo", self.VENDORS) == "repo"
        assert inst.registered_vendor_for_repo(
            "o/repo", self.VENDORS, package="a") == "a"

    def test_another_package_is_not_registered(self):
        assert inst.registered_vendor_for_repo(
            "o/repo", self.VENDORS, package="b") is None

    def test_same_package_under_another_name_is_refused(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            inst.registered_vendor_for_repo("o/repo", self.VENDORS,
                                            name="other", package="a")
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert "Vendor 'a' is already registered for o/repo:a" in out
        assert "'other'" in out

    def test_default_name_taken_by_another_package(self, capsys):
        vendors = {"a": {"repo": "o/other", "package": "a"}}
        with pytest.raises(SystemExit):
            inst.registered_vendor_for_repo("o/repo", vendors, package="a")
        assert ("Vendor 'a' is already registered for o/other:a, not "
                "o/repo:a.") in capsys.readouterr().out

    def test_run_vendors_for_a_new_package(self):
        class Args:
            target = "o/repo:b"
            name = None
            private = False
        assert inst._run_vendors(Args, {}, None, None) == \
            [("b", {"repo": "o/repo", "private": False, "package": "b"})]

    def test_a_package_of_git_vendored_is_not_git_vendored(self, tmp_path,
                                                            monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".vendored").mkdir()
        (tmp_path / ".vendored" / "install").write_text("")
        vendors = {"x": {"repo": "mangimangi/git-vendored", "package": "x"}}
        assert inst.unregistered_git_vendored(vendors) is not None
        vendors = {"gv": {"repo": "mangimangi/git-vendored"}}
        assert inst.unregistered_git_vendored(vendors) is None


# ── the registry keeps `package` ──────────────────────────────────────────

def _snapshot_and_ship(tmp_path, monkeypatch, old, shipped):
    monkeypatch.chdir(tmp_path)
    inst.write_registry("v", old)
    snapshot = inst.snapshot_vendor_state("v")
    if shipped is not None:
        (tmp_path / ".vendored" / "configs").mkdir(parents=True,
                                                   exist_ok=True)
        (tmp_path / ".vendored" / "configs" / "v.json").write_text(
            json.dumps({"_vendor": shipped}))
    return inst.refresh_registry("v", old, snapshot)


class TestRefreshRegistry:
    OLD = {"repo": "o/repo", "package": "a", "install_branch": "chore/install-a",
           "protected": [".vendored/pkg/a/**"], "automerge": True}

    def test_nothing_shipped_keeps_package(self, tmp_path, monkeypatch):
        reg = _snapshot_and_ship(tmp_path, monkeypatch, self.OLD, None)
        assert reg["package"] == "a"
        assert inst.read_registry("v")["package"] == "a"

    def test_block_without_repo_keeps_repo_and_package(self, tmp_path,
                                                       monkeypatch):
        reg = _snapshot_and_ship(tmp_path, monkeypatch, self.OLD,
                                 {"protected": [".vendored/pkg/a/**", "x"]})
        assert (reg["repo"], reg["package"]) == ("o/repo", "a")
        assert reg["protected"] == [".vendored/pkg/a/**", "x"]
        assert reg["automerge"] is True

    def test_block_with_same_repo_keeps_package(self, tmp_path, monkeypatch):
        reg = _snapshot_and_ship(tmp_path, monkeypatch, self.OLD,
                                 {"repo": "o/repo", "protected": ["p"]})
        assert reg["package"] == "a"

    def test_block_moving_to_a_package_of_another_repo(self, tmp_path,
                                                       monkeypatch):
        old = {"repo": "o/tool", "protected": ["p"]}
        reg = _snapshot_and_ship(tmp_path, monkeypatch, old,
                                 {"repo": "o/suite", "package": "tool",
                                  "protected": ["p"]})
        assert (reg["repo"], reg["package"]) == ("o/suite", "tool")
        assert inst.read_registry("v")["package"] == "tool"

    def test_block_changing_package(self, tmp_path, monkeypatch):
        reg = _snapshot_and_ship(tmp_path, monkeypatch, self.OLD,
                                 {"repo": "o/repo", "package": "b",
                                  "protected": ["p"]})
        assert reg["package"] == "b"

    def test_block_moving_to_another_repo_root(self, tmp_path, monkeypatch):
        reg = _snapshot_and_ship(tmp_path, monkeypatch, self.OLD,
                                 {"repo": "o/new", "protected": ["p"]})
        assert reg["repo"] == "o/new"
        assert "package" not in reg

    def test_root_vendor_has_no_package_key(self, tmp_path, monkeypatch):
        reg = _snapshot_and_ship(tmp_path, monkeypatch, {"repo": "o/r"},
                                 {"repo": "o/r", "protected": ["p"]})
        assert "package" not in reg

    def test_save_vendor_config_writes_package(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        inst.save_vendor_config("a", {"repo": "o/r", "package": "a",
                                      "protected": ["p"]})
        assert inst.read_registry("a") == {"repo": "o/r", "package": "a",
                                           "protected": ["p"]}
        assert inst.load_config()["vendors"]["a"]["package"] == "a"

    def test_migrate_config_keeps_package(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".vendored").mkdir()
        raw = {"vendors": {"a": {"repo": "o/r", "package": "a",
                                 "protected": ["p"], "own": 1}}}
        (tmp_path / ".vendored" / "config.json").write_text(json.dumps(raw))
        inst.migrate_config(raw)
        assert inst.read_registry("a")["package"] == "a"


# ── end to end: two packages of one repository ────────────────────────────

def make_suite(vendor_repo, packages=("a", "b"), versions=("1.0.0",),
               root=True):
    """A repository with packages (each <name>/install.sh, tags <name>/vX)
    and, when `root`, a root vendor (install.sh, tags vX)."""
    repo = vendor_repo("suite")
    for v in versions:
        if root:
            repo.write("install.sh", INSTALL_SH)
            repo.write("tool.sh", f"echo root {v}\n")
        for p in packages:
            repo.write(f"{p}/install.sh", INSTALL_SH)
            repo.write(f"{p}/tool.sh", f"echo {p} {v}\n")
        repo.commit(v)
        if root:
            repo.tag(f"v{v}")
        for p in packages:
            repo.tag(f"{p}/v{v}")
    return repo


@pytest.fixture
def adopter(tmp_path, monkeypatch):
    path = tmp_path / "adopter"
    (path / ".vendored").mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    inst._LABELS_READ.clear()
    return path


def _main(monkeypatch, *args):
    inst._LABELS_READ.clear()
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


class TestTwoPackages:
    def test_both_registered(self, vendor_repo, adopter, monkeypatch, capsys):
        repo = make_suite(vendor_repo)
        _main(monkeypatch, f"{repo.url}:a")
        _main(monkeypatch, f"{repo.url}:b")
        manifests = adopter / ".vendored" / "manifests"
        for p in ("a", "b"):
            reg = json.loads((manifests / f"{p}.registry").read_text())
            assert reg["repo"] == repo.url
            assert reg["package"] == p
            assert reg["install_branch"] == f"chore/install-{p}"
        out = capsys.readouterr().out
        assert f"Added vendor: a\n  repo: {repo.url}\n  package: a" in out

    def test_package_beside_root_vendor(self, vendor_repo, adopter,
                                        monkeypatch):
        repo = make_suite(vendor_repo, packages=("a",))
        _main(monkeypatch, repo.url)
        _main(monkeypatch, f"{repo.url}:a")
        manifests = adopter / ".vendored" / "manifests"
        assert "package" not in json.loads(
            (manifests / "suite.registry").read_text())
        assert json.loads((manifests / "a.registry").read_text())[
            "package"] == "a"

    def test_same_package_twice_is_refused(self, vendor_repo, adopter,
                                           monkeypatch, capsys):
        repo = make_suite(vendor_repo)
        _main(monkeypatch, f"{repo.url}:a")
        capsys.readouterr()
        with pytest.raises(SystemExit) as exc_info:
            _main(monkeypatch, f"{repo.url}:a", "--name", "again")
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert f"Vendor 'a' is already registered for {repo.url}:a" in out
        assert "'again'" in out
        assert not (adopter / ".vendored" / "manifests"
                    / "again.registry").exists()

    def test_add_path_refuses_a_registered_pair(self, vendor_repo, adopter,
                                                capsys):
        """The add path's own check, for a pair registered meanwhile."""
        repo = make_suite(vendor_repo)
        inst.save_vendor_config("first", {"repo": repo.url, "package": "a",
                                          "protected": ["p"]})
        resolved = inst.Resolved("1.0.0", "a/v1.0.0", "0" * 40)
        with pytest.raises(SystemExit):
            inst._add_from_checkout(repo.url, resolved, "", "second", None,
                                    [], False, str(repo.path), package="a")
        assert (f"Vendor 'first' already registered for {repo.url}:a; it "
                "cannot be added again as 'second'.") in \
            capsys.readouterr().out

    def test_address_of_registered_package_updates_it(
            self, vendor_repo, adopter, monkeypatch, capsys):
        repo = make_suite(vendor_repo)
        _main(monkeypatch, f"{repo.url}:a")
        capsys.readouterr()
        _main(monkeypatch, f"{repo.url}:a")
        out = capsys.readouterr().out
        assert f"{repo.url}:a is registered as vendor 'a'; updating it" in out

    def test_registry_keeps_package_after_update(self, vendor_repo, adopter,
                                                 monkeypatch):
        repo = make_suite(vendor_repo, versions=("1.0.0", "1.1.0"))
        _main(monkeypatch, f"{repo.url}:a", "--version", "1.0.0")
        _main(monkeypatch, "a")
        reg = json.loads((adopter / ".vendored" / "manifests"
                          / "a.registry").read_text())
        assert reg["package"] == "a"
        assert reg["repo"] == repo.url

    def test_invalid_package_is_refused(self, adopter, monkeypatch, capsys):
        with pytest.raises(SystemExit) as exc_info:
            _main(monkeypatch, "owner/repo:-x")
        assert exc_info.value.code == 1
        assert "is not a package name" in capsys.readouterr().out


# ── feedback ──────────────────────────────────────────────────────────────

class TestFeedback:
    def test_prints_a_package_vendor(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        manifests = tmp_path / ".vendored" / "manifests"
        manifests.mkdir(parents=True)
        (tmp_path / ".vendored" / "configs").mkdir()
        (tmp_path / ".vendored" / "configs" / "git-semver.json").write_text("{}")
        (manifests / "git-semver.registry").write_text(json.dumps(
            {"repo": "mangimangi/git-cicd", "package": "git-semver"}))
        (manifests / "git-semver.version").write_text("0.6.0\n")
        monkeypatch.setattr(sys, "argv", ["feedback"])
        fb.main()
        out = capsys.readouterr().out
        assert "    repo:    mangimangi/git-cicd\n" in out
        assert "    package: git-semver\n" in out
        assert "    version: 0.6.0" in out

    def test_root_vendor_prints_no_package(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        fb.print_vendor_feedback("t", {"repo": "o/t"})
        assert "package" not in capsys.readouterr().out

    def test_fields_copy_includes_package(self):
        assert fb.REGISTRY_FIELDS == inst.REGISTRY_FIELDS
