"""`all` covers a git-vendored that is installed but not registered.

install.sh does not self-register, so a repository bootstrapped with it has
no .vendored/manifests/git-vendored.registry and no
.vendored/configs/git-vendored.json; load_config does not list it. `all`
(and `git-vendored` by name) treats it as registered: it updates it, first,
and registers it.

git-vendored here is a local repository holding this commit's code, tagged
v9.0.0 and addressed by a file:// URL: nothing reaches the network.
"""

import importlib.machinery
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "templates" / "install"


def _load():
    loader = importlib.machinery.SourceFileLoader("vendored_install_unreg",
                                                  str(INSTALL))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(INSTALL)
    loader.exec_module(module)
    return module


inst = _load()

PLACEHOLDER = "# git-vendored 0.0.1\n"


@pytest.fixture
def gv(vendor_repo, monkeypatch):
    """git-vendored at v9.0.0 (this commit's code); the registry names it."""
    repo = vendor_repo("git-vendored")
    shutil.copy(ROOT / "install.sh", repo.path / "install.sh")
    shutil.copy(ROOT / "git-host.requires.json",
                repo.path / "git-host.requires.json")
    shutil.copytree(ROOT / "templates", repo.path / "templates",
                    ignore=shutil.ignore_patterns("__pycache__"))
    repo.commit("release")
    repo.tag("v9.0.0")
    monkeypatch.setattr(inst, "GIT_VENDORED_REGISTRY",
                        dict(inst.GIT_VENDORED_REGISTRY, repo=repo.url))
    return repo


@pytest.fixture
def bootstrapped(tmp_path, monkeypatch):
    """cwd: git-vendored 0.0.1 installed by install.sh, not registered."""
    path = tmp_path / "repo"
    manifests = path / ".vendored" / "manifests"
    manifests.mkdir(parents=True)
    (path / ".vendored" / "config.json").write_text('{"vendors": {}}\n')
    (path / ".vendored" / "install").write_text(PLACEHOLDER)
    (manifests / "git-vendored.version").write_text("0.0.1\n")
    (manifests / "git-vendored.files").write_text(".vendored/install\n")
    monkeypatch.chdir(path)
    return path


def run_main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["install", *args])
    inst.main()


def assert_registered(path, repo):
    registry = json.loads(
        (path / ".vendored/manifests/git-vendored.registry").read_text())
    assert registry["repo"] == repo
    assert registry["install_branch"] == "chore/install-git-vendored"
    assert ".vendored/**" in registry["protected"]
    assert registry["allowed"] == [".vendored/config.json"]
    assert (path / ".vendored/configs/git-vendored.json").is_file()
    vendors = inst.load_config()["vendors"]
    assert vendors["git-vendored"]["repo"] == repo


class TestAll:
    def test_updates_and_registers(self, gv, bootstrapped, monkeypatch,
                                   capsys):
        run_main(monkeypatch, "all")
        out = capsys.readouterr().out
        assert "git-vendored is installed but not registered" in out
        assert "git-vendored: 0.0.1 -> 9.0.0" in out
        manifests = bootstrapped / ".vendored" / "manifests"
        assert (manifests / "git-vendored.version").read_text() == "9.0.0\n"
        assert (bootstrapped / ".vendored/install").read_text() == \
            INSTALL.read_text()
        assert json.loads(
            (bootstrapped / ".vendored/configs/git-vendored.json").read_text()
        ) == {}
        assert_registered(bootstrapped, gv.url)
        # An upgrade adds none of the workflows a current install dropped.
        workflows = bootstrapped / ".github" / "workflows"
        assert not (workflows / "install-vendored.yml").exists()
        assert not (workflows / "check-vendor.yml").exists()

    def test_first_before_the_others(self, gv, vendor_repo, bootstrapped,
                                     monkeypatch, capsys):
        # A vendor whose name sorts before git-vendored.
        other = vendor_repo("aaa")
        other.commit("one")
        other.tag("v1.0.0")
        (bootstrapped / ".vendored/configs").mkdir()
        (bootstrapped / ".vendored/configs/aaa.json").write_text(
            json.dumps({"_vendor": {"repo": other.url}}))
        (bootstrapped / ".vendored/manifests/aaa.version").write_text(
            "1.0.0\n")
        run_main(monkeypatch, "all")
        out = capsys.readouterr().out
        assert out.index("git-vendored: 0.0.1 -> 9.0.0") < \
            out.index("aaa: already at v1.0.0")
        assert "changed_count=1" in out

    def test_at_target_registered_not_reinstalled(self, gv, bootstrapped,
                                                  monkeypatch, capsys):
        (bootstrapped / ".vendored/manifests/git-vendored.version").write_text(
            "9.0.0\n")
        config = bootstrapped / ".vendored/configs/git-vendored.json"
        config.parent.mkdir()
        config.write_text('{"own": 1}\n')
        run_main(monkeypatch, "all")
        assert "git-vendored: already at v9.0.0, skipping" in \
            capsys.readouterr().out
        assert (bootstrapped / ".vendored/install").read_text() == PLACEHOLDER
        assert config.read_text() == '{"own": 1}\n'
        assert_registered(bootstrapped, gv.url)

    def test_post_install_only_includes_it_once_registered(
            self, gv, bootstrapped, monkeypatch, capsys):
        (bootstrapped / ".vendored/manifests/git-vendored.version").write_text(
            "9.0.0\n")
        run_main(monkeypatch, "all")
        capsys.readouterr()
        run_main(monkeypatch, "all", "--post-install-only")
        assert "vendor=git-vendored" in capsys.readouterr().out

    def test_only_the_version_manifest(self, gv, bootstrapped, monkeypatch):
        (bootstrapped / ".vendored/install").unlink()
        run_main(monkeypatch, "all")
        assert_registered(bootstrapped, gv.url)

    def test_not_installed(self, bootstrapped, monkeypatch, capsys):
        (bootstrapped / ".vendored/install").unlink()
        (bootstrapped / ".vendored/manifests/git-vendored.version").unlink()
        with pytest.raises(SystemExit) as exc_info:
            run_main(monkeypatch, "all")
        assert exc_info.value.code == 0
        assert "No vendors configured" in capsys.readouterr().out
        assert not (bootstrapped /
                    ".vendored/manifests/git-vendored.registry").exists()


class TestByName:
    def test_updates_and_registers(self, gv, bootstrapped, monkeypatch,
                                   capsys):
        run_main(monkeypatch, "git-vendored")
        out = capsys.readouterr().out
        assert "Unknown vendor" not in out
        assert "new_version=9.0.0" in out
        assert_registered(bootstrapped, gv.url)


class TestRegistered:
    def test_registered_under_its_key_unchanged(self, gv, bootstrapped,
                                                monkeypatch, capsys):
        manifests = bootstrapped / ".vendored/manifests"
        (manifests / "git-vendored.registry").write_text(
            json.dumps({"repo": gv.url, "install_branch": "mine"}))
        (bootstrapped / ".vendored/configs").mkdir()
        (bootstrapped / ".vendored/configs/git-vendored.json").write_text("{}")
        (manifests / "git-vendored.version").write_text("9.0.0\n")
        run_main(monkeypatch, "all")
        out = capsys.readouterr().out
        assert "not registered" not in out
        assert json.loads((manifests / "git-vendored.registry").read_text()) \
            == {"repo": gv.url, "install_branch": "mine"}

    def test_key_taken_by_another_repo_not_overwritten(
            self, gv, vendor_repo, bootstrapped, monkeypatch, capsys):
        other = vendor_repo("not-git-vendored")
        other.commit("one")
        other.tag("v0.0.1")
        (bootstrapped / ".vendored/configs").mkdir()
        (bootstrapped / ".vendored/configs/git-vendored.json").write_text(
            json.dumps({"_vendor": {"repo": other.url}}))
        run_main(monkeypatch, "all")
        assert "not registered" not in capsys.readouterr().out
        assert inst.load_config()["vendors"]["git-vendored"]["repo"] == \
            other.url
        with pytest.raises(SystemExit) as exc_info:
            run_main(monkeypatch, gv.url)
        assert exc_info.value.code == 1
        assert "already registered for" in capsys.readouterr().out

    def test_registered_under_another_name(self, bootstrapped):
        vendors = {"gv": {"repo": "https://github.com/mangimangi/"
                                  "Git-Vendored.git/"}}
        assert inst.unregistered_git_vendored(vendors) is None
        assert inst.unregistered_git_vendored({"x": {}}) == \
            inst.GIT_VENDORED_REGISTRY

    def test_repo_key(self):
        assert inst._repo_key("mangimangi/git-vendored") == \
            inst._repo_key("https://github.com/mangimangi/git-vendored")
        assert inst._repo_key(None) == ""
