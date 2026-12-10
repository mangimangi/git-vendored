"""Tests for the unified templates/install script."""

import contextlib
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

# ── Import install script as module ───────────────────────────────────────

ROOT = Path(__file__).parent.parent


def _import_install():
    filepath = str(ROOT / "templates" / "install")
    loader = importlib.machinery.SourceFileLoader("vendored_install", filepath)
    spec = importlib.util.spec_from_file_location("vendored_install", filepath, loader=loader)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = filepath
    sys.modules["vendored_install"] = module
    spec.loader.exec_module(module)
    return module


inst = _import_install()


# ── Fixtures ──────────────────────────────────────────────────────────────

def _fetched_repo(checkout):
    """The repo the fake fetch_vendor fetched into `checkout`."""
    return (Path(checkout) / ".fake-repo").read_text()


@pytest.fixture(autouse=True)
def fake_fetch(tmp_path_factory, monkeypatch):
    """Stand in for fetch_vendor: yields an empty checkout with an install.sh.

    Tests that stub resolve_version and the readers need no git; the real
    fetch is tested against local repositories in tests/test_git_install.py.
    Returns the list of (repo, tag, commit) fetched.
    """
    calls = []

    @contextlib.contextmanager
    def _fetch(repo, tag, token, commit=None, by_commit=False):
        calls.append((repo, tag, commit))
        checkout = tmp_path_factory.mktemp("checkout")
        (checkout / "install.sh").write_text("#!/bin/bash\n")
        (checkout / ".fake-repo").write_text(repo)
        yield str(checkout)

    monkeypatch.setattr(inst, "fetch_vendor", _fetch)
    return calls


@pytest.fixture
def tmp_repo(tmp_path, monkeypatch):
    """Create a temporary directory with .vendored/ and chdir into it."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".vendored").mkdir()
    return tmp_path


@pytest.fixture
def make_config(tmp_repo):
    """Write a .vendored/config.json."""
    def _make(config_dict):
        config_path = tmp_repo / ".vendored" / "config.json"
        config_path.write_text(json.dumps(config_dict, indent=2) + "\n")
        return str(config_path)
    return _make


SAMPLE_VENDOR = {
    "repo": "owner/tool",
    "install_branch": "chore/install-tool",
    "protected": [".tool/**"],
    "allowed": [".tool/config.json", ".tool/.version"]
}

PRIVATE_VENDOR = {
    "repo": "owner/private-tool",
    "private": True,
    "install_branch": "chore/install-private-tool",
    "protected": [".private-tool/**"],
    "allowed": [".private-tool/.version"]
}

EXISTING_VENDOR = {
    "repo": "owner/existing-tool",
    "install_branch": "chore/install-existing-tool",
    "protected": [".existing-tool/**"],
}


# ── Tests: load_config ────────────────────────────────────────────────────

class TestLoadConfig:
    def test_loads_valid_config(self, make_config):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        config = inst.load_config()
        assert "vendors" in config

    def test_missing_config_exits(self, tmp_repo):
        with pytest.raises(SystemExit) as exc_info:
            inst.load_config("/nonexistent/config.json")
        assert exc_info.value.code == 1

    def test_loads_per_vendor_configs(self, tmp_repo):
        """load_config() scans configs/ for per-vendor .json files (flat format)."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps(SAMPLE_VENDOR))
        (configs_dir / "other.json").write_text(json.dumps(EXISTING_VENDOR))
        config = inst.load_config()
        assert "vendors" in config
        assert "tool" in config["vendors"]
        assert "other" in config["vendors"]
        assert config["vendors"]["tool"]["repo"] == "owner/tool"

    def test_loads_per_vendor_configs_with_vendor_key(self, tmp_repo):
        """load_config() extracts registry from _vendor key."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        vendor_file = {"_vendor": SAMPLE_VENDOR, "custom_key": "value"}
        (configs_dir / "tool.json").write_text(json.dumps(vendor_file))
        config = inst.load_config()
        assert "vendors" in config
        assert "tool" in config["vendors"]
        assert config["vendors"]["tool"]["repo"] == "owner/tool"
        # Project config keys should NOT leak into the vendor registry
        assert "custom_key" not in config["vendors"]["tool"]

    def test_flat_configs_backwards_compat(self, tmp_repo):
        """Flat configs (no _vendor key) still load correctly."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps(SAMPLE_VENDOR))
        config = inst.load_config()
        assert config["vendors"]["tool"]["repo"] == "owner/tool"
        assert config["vendors"]["tool"]["install_branch"] == "chore/install-tool"

    def test_per_vendor_configs_take_priority(self, tmp_repo, make_config):
        """Per-vendor configs take priority over monolithic config.json."""
        make_config({"vendors": {"old": SAMPLE_VENDOR}})
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "new-tool.json").write_text(json.dumps(EXISTING_VENDOR))
        config = inst.load_config()
        assert "new-tool" in config["vendors"]
        assert "old" not in config["vendors"]

    def test_empty_configs_dir_falls_back(self, tmp_repo, make_config):
        """Empty configs/ dir falls back to monolithic config.json."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        (tmp_repo / ".vendored" / "configs").mkdir(parents=True)
        config = inst.load_config()
        assert "tool" in config["vendors"]

    def test_vendor_name_from_filename(self, tmp_repo):
        """Vendor name is derived from filename (e.g. pearls.json -> pearls)."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "my-vendor.json").write_text(json.dumps(SAMPLE_VENDOR))
        config = inst.load_config()
        assert "my-vendor" in config["vendors"]


# ── Tests: save_config ────────────────────────────────────────────────────

class TestSaveConfig:
    def test_saves_monolithic_config(self, tmp_repo, make_config):
        """save_config writes monolithic config.json when configs/ not in use."""
        make_config({"vendors": {}})
        config = {"vendors": {"tool": SAMPLE_VENDOR}}
        inst.save_config(config)
        loaded = json.loads((tmp_repo / ".vendored" / "config.json").read_text())
        assert "tool" in loaded["vendors"]

    def test_saves_per_vendor_configs(self, tmp_repo):
        """save_config writes individual config files and .registry files."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "existing.json").write_text(json.dumps({"_vendor": EXISTING_VENDOR}))
        config = {"vendors": {"tool": SAMPLE_VENDOR, "existing": EXISTING_VENDOR}}
        inst.save_config(config)
        assert (configs_dir / "tool.json").is_file()
        # Config file should not have _vendor (registry is in .registry)
        loaded = json.loads((configs_dir / "tool.json").read_text())
        assert "_vendor" not in loaded
        # Registry should be in .registry file
        registry_path = tmp_repo / ".vendored" / "manifests" / "tool.registry"
        assert registry_path.is_file()
        registry = json.loads(registry_path.read_text())
        assert registry["repo"] == "owner/tool"

    def test_save_vendor_config(self, tmp_repo):
        """save_vendor_config writes config and .registry file."""
        inst.save_vendor_config("tool", SAMPLE_VENDOR)
        filepath = tmp_repo / ".vendored" / "configs" / "tool.json"
        assert filepath.is_file()
        loaded = json.loads(filepath.read_text())
        # Config should not have _vendor or registry fields at top level
        assert "_vendor" not in loaded
        assert "repo" not in loaded
        # Registry should be in .registry file
        registry_path = tmp_repo / ".vendored" / "manifests" / "tool.registry"
        assert registry_path.is_file()
        registry = json.loads(registry_path.read_text())
        assert registry["repo"] == "owner/tool"

    def test_save_vendor_config_preserves_project_config(self, tmp_repo):
        """save_vendor_config preserves existing top-level project config keys."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        existing = {"_vendor": SAMPLE_VENDOR, "prefix": "gv", "docs": ["README.md"]}
        (configs_dir / "tool.json").write_text(json.dumps(existing))
        # Update registry
        new_registry = dict(SAMPLE_VENDOR, automerge=True)
        inst.save_vendor_config("tool", new_registry)
        loaded = json.loads((configs_dir / "tool.json").read_text())
        assert "_vendor" not in loaded
        assert loaded["prefix"] == "gv"
        assert loaded["docs"] == ["README.md"]
        # Registry should be in .registry file
        registry = json.loads((tmp_repo / ".vendored" / "manifests" / "tool.registry").read_text())
        assert registry["automerge"] is True

    def test_delete_vendor_config(self, tmp_repo):
        """delete_vendor_config removes the vendor's config file."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps(SAMPLE_VENDOR))
        inst.delete_vendor_config("tool")
        assert not (configs_dir / "tool.json").exists()

    def test_delete_vendor_config_noop_if_missing(self, tmp_repo):
        """delete_vendor_config is a no-op if file doesn't exist."""
        inst.delete_vendor_config("nonexistent")  # should not raise


# ── Tests: get_auth_token ─────────────────────────────────────────────────

class TestGetAuthToken:
    def test_public_uses_github_token(self, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token-123")
        monkeypatch.delenv("VENDOR_PAT", raising=False)
        token = inst.get_auth_token(SAMPLE_VENDOR)
        assert token == "gh-token-123"

    def test_public_falls_back_to_gh_token(self, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.setenv("GH_TOKEN", "gh-token-456")
        monkeypatch.delenv("VENDOR_PAT", raising=False)
        token = inst.get_auth_token(SAMPLE_VENDOR)
        assert token == "gh-token-456"

    def test_private_uses_vendor_pat(self, monkeypatch):
        monkeypatch.setenv("VENDOR_PAT", "pat-secret-789")
        token = inst.get_auth_token(PRIVATE_VENDOR)
        assert token == "pat-secret-789"

    def test_private_missing_pat_exits(self, monkeypatch):
        monkeypatch.delenv("VENDOR_PAT", raising=False)
        with pytest.raises(SystemExit) as exc_info:
            inst.get_auth_token(PRIVATE_VENDOR)
        assert exc_info.value.code == 1

    def test_no_config_returns_env_token(self, monkeypatch):
        """get_auth_token with no vendor_config (add path)."""
        monkeypatch.setenv("GH_TOKEN", "my-token")
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        token = inst.get_auth_token()
        assert token == "my-token"

    def test_private_flag_uses_vendor_pat(self, monkeypatch):
        """get_auth_token with private=True (new private vendor)."""
        monkeypatch.setenv("VENDOR_PAT", "pat-secret-new")
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token-123")
        token = inst.get_auth_token(private=True)
        assert token == "pat-secret-new"

    def test_private_flag_missing_pat_exits(self, monkeypatch):
        """get_auth_token with private=True but no VENDOR_PAT."""
        monkeypatch.delenv("VENDOR_PAT", raising=False)
        with pytest.raises(SystemExit) as exc_info:
            inst.get_auth_token(private=True)
        assert exc_info.value.code == 1


# ── Tests: get_current_version ────────────────────────────────────────────

class TestGetCurrentVersion:
    def test_reads_version_from_allowed(self, tmp_repo):
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / ".version").write_text("1.2.3\n")
        version = inst.get_current_version("tool", SAMPLE_VENDOR)
        assert version == "1.2.3"

    def test_reads_version_from_protected_dir(self, tmp_repo):
        vendor_config = {
            "protected": [".mytool/**"],
            "allowed": [".mytool/config.json"]
        }
        (tmp_repo / ".mytool").mkdir()
        (tmp_repo / ".mytool" / ".version").write_text("2.0.0\n")
        version = inst.get_current_version("mytool", vendor_config)
        assert version == "2.0.0"

    def test_returns_none_if_no_version_file(self, tmp_repo):
        version = inst.get_current_version("tool", SAMPLE_VENDOR)
        assert version is None

    def test_prefers_manifest_version(self, tmp_repo):
        """Manifest version takes priority over legacy version files."""
        (tmp_repo / ".vendored" / "manifests").mkdir(parents=True)
        (tmp_repo / ".vendored" / "manifests" / "tool.version").write_text("3.0.0\n")
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / ".version").write_text("1.0.0\n")
        version = inst.get_current_version("tool", SAMPLE_VENDOR)
        assert version == "3.0.0"


# ── Tests: Manifest helpers ───────────────────────────────────────────────

class TestManifestHelpers:
    def test_write_and_read_manifest(self, tmp_repo):
        files = [".tool/script.sh", ".tool/config.json"]
        inst.write_manifest("tool", files)
        result = inst.read_manifest("tool")
        assert sorted(result) == sorted(files)

    def test_read_missing_manifest_returns_none(self, tmp_repo):
        assert inst.read_manifest("nonexistent") is None

    def test_write_and_read_manifest_version(self, tmp_repo):
        inst.write_manifest_version("tool", "1.2.3")
        assert inst.read_manifest_version("tool") == "1.2.3"

    def test_read_missing_manifest_version_returns_none(self, tmp_repo):
        assert inst.read_manifest_version("nonexistent") is None

    def test_validate_manifest_passes(self, tmp_repo):
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "script.sh").write_text("#!/bin/bash")
        inst.validate_manifest([".tool/script.sh"])

    def test_validate_manifest_fails_for_missing_files(self, tmp_repo):
        with pytest.raises(SystemExit) as exc_info:
            inst.validate_manifest([".tool/nonexistent.sh"])
        assert exc_info.value.code == 1

    def test_manifest_creates_directory(self, tmp_repo):
        """write_manifest creates .vendored/manifests/ if it doesn't exist."""
        inst.write_manifest("tool", [".tool/script.sh"])
        assert (tmp_repo / ".vendored" / "manifests" / "tool.files").is_file()

    def test_manifest_files_sorted(self, tmp_repo):
        """Manifest files are written in sorted order."""
        files = [".tool/z.sh", ".tool/a.sh", ".tool/m.sh"]
        inst.write_manifest("tool", files)
        content = (tmp_repo / ".vendored" / "manifests" / "tool.files").read_text()
        lines = [l for l in content.strip().split("\n") if l]
        assert lines == sorted(files)


# ── Tests: SnapshotAndDiff (post-validation) ──────────────────────────────

class TestSnapshotAndDiff:
    def test_detects_new_config_entry(self):
        before = {"existing": EXISTING_VENDOR}
        after = {
            "existing": EXISTING_VENDOR,
            "new-tool": {"repo": "owner/new-tool", "protected": [".new-tool/**"], "install_branch": "chore/install-new-tool"},
        }
        key, entry = inst.find_new_entry(before, after)
        assert key == "new-tool"
        assert entry["repo"] == "owner/new-tool"

    def test_no_new_entry_fails(self):
        before = {"existing": EXISTING_VENDOR}
        after = {"existing": EXISTING_VENDOR}
        key, entry = inst.find_new_entry(before, after)
        assert key is None
        assert entry is None


# ── Tests: PostValidate ───────────────────────────────────────────────────

class TestPostValidate:
    def test_valid_entry_passes(self):
        entry = {
            "repo": "owner/tool",
            "protected": [".tool/**"],
            "install_branch": "chore/install-tool",
        }
        inst.validate_entry("tool", entry)

    def test_missing_repo_fails(self):
        entry = {"protected": [".tool/**"], "install_branch": "chore/install-tool"}
        with pytest.raises(SystemExit) as exc_info:
            inst.validate_entry("tool", entry)
        assert exc_info.value.code == 1

    def test_missing_protected_fails(self):
        entry = {"repo": "owner/tool", "install_branch": "chore/install-tool"}
        with pytest.raises(SystemExit) as exc_info:
            inst.validate_entry("tool", entry)
        assert exc_info.value.code == 1


# ── Tests: resolve_version (git tags) ────────────────────────────────────

SHA_A = "a" * 40
SHA_B = "b" * 40


def res(version, tag=None, commit=SHA_A):
    """A resolve_version result, for tests that stub it."""
    return inst.Resolved(version, tag or f"v{version}", commit)


class TestVendorGitUrl:
    def test_owner_repo_means_github(self):
        assert inst.vendor_git_url("owner/tool") == \
            "https://github.com/owner/tool.git"

    @pytest.mark.parametrize("url", [
        "https://git.example.com/team/tool.git",
        "ssh://git@example.com/team/tool.git",
        "git@example.com:team/tool.git",
        "file:///srv/git/tool",
        "/srv/git/tool",
    ])
    def test_urls_pass_through(self, url):
        assert inst.vendor_git_url(url) == url


class TestGitEnv:
    @pytest.fixture(autouse=True)
    def _no_ambient_git_config(self, monkeypatch):
        for key in list(os.environ):
            if key.startswith("GIT_CONFIG_"):
                monkeypatch.delenv(key)

    def test_token_only_in_git_config_env(self, capsys):
        env = inst._git_env("s3cret")
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_CONFIG_COUNT"] == "2"
        assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
        assert env["GIT_CONFIG_VALUE_0"] == ""
        assert env["GIT_CONFIG_KEY_1"] == "http.extraHeader"
        value = env["GIT_CONFIG_VALUE_1"]
        assert value.startswith("Authorization: Basic ")
        import base64
        decoded = base64.b64decode(value.split()[-1]).decode()
        assert decoded == "x-access-token:s3cret"
        assert "s3cret" not in value
        assert capsys.readouterr().out == ""

    def test_appends_after_ambient_git_config(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "a.b")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "1")
        env = inst._git_env("tok")
        assert env["GIT_CONFIG_COUNT"] == "4"
        assert env["GIT_CONFIG_KEY_0"] == "a.b"
        assert env["GIT_CONFIG_KEY_2"] == "http.extraHeader"
        assert env["GIT_CONFIG_VALUE_2"] == ""
        assert env["GIT_CONFIG_KEY_3"] == "http.extraHeader"

    def test_bad_ambient_count_starts_at_zero(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_COUNT", "x")
        env = inst._git_env("tok")
        assert env["GIT_CONFIG_COUNT"] == "2"
        assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"

    def test_no_token_resets_inherited_headers(self):
        env = inst._git_env("", "https://example.invalid/o/t")
        key = "http.https://example.invalid/o/t.extraHeader"
        assert env["GIT_CONFIG_COUNT"] == "1"
        assert env["GIT_CONFIG_KEY_0"] == key
        assert env["GIT_CONFIG_VALUE_0"] == ""
        assert "GIT_CONFIG_VALUE_1" not in env
        assert env["GIT_TERMINAL_PROMPT"] == "0"

    def test_drops_caller_git_config_parameters(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_PARAMETERS",
                           "'http.extraheader'='Authorization: x'")
        assert "GIT_CONFIG_PARAMETERS" not in inst._git_env("tok")

    @patch("vendored_install.subprocess.run")
    def test_ls_remote_token_not_in_argv(self, mock_run):
        mock_run.return_value = MagicMock(returncode=0, stdout="")
        inst.ls_remote_tags("owner/tool", "s3cret")
        cmd = mock_run.call_args[0][0]
        assert cmd == ["git", "ls-remote", "--tags",
                       "https://github.com/owner/tool.git"]
        assert not any("s3cret" in part for part in cmd)
        assert "Authorization: Basic" in \
            mock_run.call_args[1]["env"]["GIT_CONFIG_VALUE_1"]

    @patch("vendored_install.subprocess.run")
    def test_ls_remote_skips_unexpected_lines(self, mock_run):
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=f"garbage\n{SHA_A}\trefs/heads/main\n{SHA_B}\trefs/tags/v1.0.0\n")
        assert inst.ls_remote_tags("owner/tool", "") == {"v1.0.0": SHA_B}


class TestPickVersion:
    def test_latest_is_numeric_max(self):
        tags = {"v0.0.9": SHA_A, "v0.0.10": SHA_B}
        resolved, reason = inst.pick_version(tags, "latest")
        assert resolved == inst.Resolved("0.0.10", "v0.0.10", SHA_B)
        assert reason is None

    def test_empty_request_means_latest(self):
        resolved, _ = inst.pick_version({"1.0.0": SHA_A}, "")
        assert resolved == inst.Resolved("1.0.0", "1.0.0", SHA_A)

    def test_non_version_tags_ignored(self):
        tags = {"latest": SHA_B, "v2.0": SHA_A, "nightly-3": SHA_B,
                "v9.x": SHA_B, "v": SHA_B}
        resolved, _ = inst.pick_version(tags, "latest")
        assert resolved.tag == "v2.0"

    def test_component_series_separate(self):
        tags = {"v1.0.0": SHA_A, "sub/v9.9.9": SHA_B}
        root, _ = inst.pick_version(tags, "latest")
        assert root.version == "1.0.0"
        sub, _ = inst.pick_version(tags, "latest", prefix="sub/")
        assert sub == inst.Resolved("9.9.9", "sub/v9.9.9", SHA_B)
        explicit, _ = inst.pick_version(tags, "9.9.9", prefix="sub/")
        assert explicit.tag == "sub/v9.9.9"

    def test_v_tag_preferred_over_bare(self):
        tags = {"1.0.0": SHA_B, "v1.0.0": SHA_A}
        latest, _ = inst.pick_version(tags, "latest")
        assert latest.tag == "v1.0.0"
        explicit, _ = inst.pick_version(tags, "1.0.0")
        assert explicit == inst.Resolved("1.0.0", "v1.0.0", SHA_A)

    def test_v_tag_preferred_in_either_order(self):
        tags = {"v1.0.0": SHA_A, "1.0.0": SHA_B}
        latest, _ = inst.pick_version(tags, "latest")
        assert latest == inst.Resolved("1.0.0", "v1.0.0", SHA_A)

    def test_explicit_bare_tag(self):
        resolved, _ = inst.pick_version({"1.2.3": SHA_A}, "1.2.3")
        assert resolved == inst.Resolved("1.2.3", "1.2.3", SHA_A)

    def test_explicit_missing(self):
        assert inst.pick_version({"v1.0.0": SHA_A}, "2.0.0") == \
            (None, "no tag for 2.0.0")

    def test_no_version_tags(self):
        assert inst.pick_version({"latest": SHA_A}, "latest") == \
            (None, "no version tags found")


class TestResolveVersion:
    """resolve_version against a local git repository (file:// URL)."""

    def test_latest_from_tags(self, vendor_repo):
        repo = vendor_repo()
        repo.write("install.sh", "#!/bin/bash\n")
        repo.commit("one")
        repo.tag("v0.0.9")
        repo.commit("two")
        c10 = repo.tag("v0.0.10")
        repo.commit("three")
        repo.tag("latest")
        repo.tag("sub/v9.9.9")
        resolved = inst.resolve_version("tool", repo.url, "latest", "")
        assert resolved == inst.Resolved("0.0.10", "v0.0.10", c10)

    def test_component_prefix(self, vendor_repo):
        repo = vendor_repo()
        repo.commit("one")
        repo.tag("v1.0.0")
        c = repo.tag("sub/v9.9.9")
        resolved = inst.resolve_version("tool", repo.url, "latest", "",
                                        prefix="sub/")
        assert resolved == inst.Resolved("9.9.9", "sub/v9.9.9", c)

    def test_explicit_v_and_bare(self, vendor_repo):
        repo = vendor_repo()
        c1 = repo.commit("one")
        repo.tag("v1.0.0")
        c2 = repo.commit("two")
        repo.tag("2.0.0")
        assert inst.resolve_version("tool", repo.url, "1.0.0", "") == \
            inst.Resolved("1.0.0", "v1.0.0", c1)
        assert inst.resolve_version("tool", repo.url, "2.0.0", "") == \
            inst.Resolved("2.0.0", "2.0.0", c2)

    def test_annotated_tag_records_peeled_commit(self, vendor_repo):
        repo = vendor_repo()
        c = repo.commit("one")
        repo.tag("v1.0.0", annotated=True)
        tag_object = repo.rev("v1.0.0")
        assert tag_object != c
        resolved = inst.resolve_version("tool", repo.url, "latest", "")
        assert resolved.commit == c

    def test_missing_version_has_no_tag(self, vendor_repo, capsys):
        repo = vendor_repo()
        repo.commit("one")
        repo.tag("v1.0.0")
        with pytest.raises(SystemExit) as exc_info:
            inst.resolve_version("tool", repo.url, "3.0.0", "")
        assert exc_info.value.code == 1
        assert (f"::error::Version 3.0.0 of tool has no tag in {repo.url}"
                in capsys.readouterr().out)

    def test_no_version_tags(self, vendor_repo, capsys):
        repo = vendor_repo()
        repo.commit("one")
        repo.tag("latest")
        with pytest.raises(SystemExit) as exc_info:
            inst.resolve_version("tool", repo.url, "latest", "")
        assert exc_info.value.code == 1
        assert f"::error::{repo.url} has no version tags" in \
            capsys.readouterr().out

    def test_nonexistent_repo(self, vendor_repo, tmp_path, capsys):
        vendor_repo  # isolate git config
        url = (tmp_path / "missing").as_uri()
        with pytest.raises(SystemExit) as exc_info:
            inst.resolve_version("tool", url, "latest", "s3cret")
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert f"::error::Cannot access repo: {url}" in out
        assert "CICD_READ_TOKEN" in out
        assert "GH_TOKEN" not in out
        assert "s3cret" not in out


# ── Tests: install_existing_vendor (update path) ─────────────────────────

class TestInstallExistingVendor:
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_skip_when_current(self, mock_token, mock_resolve, mock_download, tmp_repo):
        mock_token.return_value = "token"
        mock_resolve.return_value = res("1.0.0")
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / ".version").write_text("1.0.0")

        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert result["changed"] is False
        assert result["old_version"] == "1.0.0"
        mock_download.assert_not_called()

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_installs_new_version(self, mock_token, mock_resolve, mock_download,
                                   mock_deps, tmp_repo):
        mock_token.return_value = "token"
        mock_resolve.return_value = res("2.0.0")
        mock_download.return_value = None  # v1 compat: no manifest
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / ".version").write_text("1.0.0")

        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert result["changed"] is True
        assert result["old_version"] == "1.0.0"
        assert result["new_version"] == "2.0.0"
        mock_download.assert_called_once()

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_fresh_install(self, mock_token, mock_resolve, mock_download,
                            mock_deps, tmp_repo):
        mock_token.return_value = "token"
        mock_resolve.return_value = res("1.0.0")
        mock_download.return_value = None

        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert result["changed"] is True
        assert result["old_version"] == "none"
        assert result["new_version"] == "1.0.0"

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_force_reinstall(self, mock_token, mock_resolve, mock_download,
                              mock_deps, tmp_repo):
        """--force should reinstall even when at target version."""
        mock_token.return_value = "token"
        mock_resolve.return_value = res("1.0.0")
        mock_download.return_value = None
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / ".version").write_text("1.0.0")

        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest", force=True)
        assert result["changed"] is True
        mock_download.assert_called_once()

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_manifest_stored_on_update(self, mock_token, mock_resolve, mock_download,
                                        mock_deps, tmp_repo):
        """When install.sh emits a manifest, it should be stored."""
        mock_token.return_value = "token"
        mock_resolve.return_value = res("2.0.0")
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "script.sh").write_text("#!/bin/bash")
        mock_download.return_value = [".tool/script.sh"]

        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert result["changed"] is True

        # Verify manifest was stored
        manifest = inst.read_manifest("tool")
        assert manifest == [".tool/script.sh"]
        assert inst.read_manifest_version("tool") == "2.0.0"

    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_skip_when_current_via_manifest(self, mock_token, mock_resolve, mock_download, tmp_repo):
        """Version from manifest storage used for skip check."""
        mock_token.return_value = "token"
        mock_resolve.return_value = res("1.0.0")
        inst.write_manifest_version("tool", "1.0.0")

        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert result["changed"] is False
        mock_download.assert_not_called()

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    def test_passes_vendor_name_and_config_to_download(self, mock_token, mock_resolve,
                                                        mock_download, mock_deps, tmp_repo):
        """install_existing_vendor passes vendor_name and vendor_config to download."""
        mock_token.return_value = "token"
        mock_resolve.return_value = res("2.0.0")
        mock_download.return_value = None

        inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        _, kwargs = mock_download.call_args
        assert kwargs["vendor_name"] == "tool"
        assert kwargs["vendor_config"] == SAMPLE_VENDOR


# ── Tests: recorded commit (.vendored/manifests/<vendor>.commit) ──────────

class TestRecordedCommit:
    def test_read_write_commit(self, tmp_repo):
        assert inst.read_manifest_commit("tool") is None
        inst.write_manifest_commit("tool", SHA_A)
        assert (tmp_repo / ".vendored/manifests/tool.commit").read_text() == \
            SHA_A + "\n"
        assert inst.read_manifest_commit("tool") == SHA_A

    @patch("vendored_install.download_schema", return_value=None)
    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token", return_value="")
    def test_commit_written_on_upgrade(self, mock_token, mock_resolve,
                                       mock_download, mock_deps, mock_schema,
                                       tmp_repo):
        mock_resolve.return_value = res("2.0.0", commit=SHA_B)
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "script.sh").write_text("x")
        mock_download.return_value = [".tool/script.sh"]
        inst.write_manifest_version("tool", "1.0.0")
        inst.write_manifest_commit("tool", SHA_A)
        inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert inst.read_manifest_commit("tool") == SHA_B
        assert inst.read_manifest_version("tool") == "2.0.0"

    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token", return_value="")
    def test_moved_tag_warns_and_skips(self, mock_token, mock_resolve,
                                       mock_download, tmp_repo, capsys):
        mock_resolve.return_value = res("1.0.0", commit=SHA_B)
        inst.write_manifest_version("tool", "1.0.0")
        inst.write_manifest_commit("tool", SHA_A)
        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert result["changed"] is False
        mock_download.assert_not_called()
        assert (f"::warning::tool: tag v1.0.0 now points at {SHA_B}, "
                f"recorded {SHA_A}") in capsys.readouterr().out
        assert inst.read_manifest_commit("tool") == SHA_A

    @patch("vendored_install.download_schema", return_value=None)
    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token", return_value="")
    def test_moved_tag_forced_records_new_commit(
            self, mock_token, mock_resolve, mock_download, mock_deps,
            mock_schema, tmp_repo, capsys):
        mock_resolve.return_value = res("1.0.0", commit=SHA_B)
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "script.sh").write_text("x")
        mock_download.return_value = [".tool/script.sh"]
        inst.write_manifest_version("tool", "1.0.0")
        inst.write_manifest_commit("tool", SHA_A)
        result = inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest",
                                              force=True)
        assert result["changed"] is True
        assert "::warning::tool: tag v1.0.0 now points at" in \
            capsys.readouterr().out
        assert inst.read_manifest_commit("tool") == SHA_B

    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token", return_value="")
    def test_no_warning_without_recorded_commit(self, mock_token, mock_resolve,
                                                mock_download, tmp_repo,
                                                capsys):
        mock_resolve.return_value = res("1.0.0", commit=SHA_B)
        inst.write_manifest_version("tool", "1.0.0")
        inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert "::warning::" not in capsys.readouterr().out

    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token", return_value="")
    def test_no_warning_when_commit_matches(self, mock_token, mock_resolve,
                                            mock_download, tmp_repo, capsys):
        mock_resolve.return_value = res("1.0.0", commit=SHA_A)
        inst.write_manifest_version("tool", "1.0.0")
        inst.write_manifest_commit("tool", SHA_A)
        inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        assert "::warning::" not in capsys.readouterr().out


# ── Tests: install_new_vendor (add path) ──────────────────────────────────

class TestInstallNewVendor:
    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.check_install_sh")
    def test_add_new_vendor(self, mock_install_sh,
                            mock_version, mock_download, mock_deps,
                            make_config, tmp_repo, capsys):
        mock_version.return_value = res("1.0.0")
        make_config({"vendors": {}})

        def fake_download(repo, version, token, **kwargs):
            config = inst.load_config()
            config["vendors"]["new-tool"] = {
                "repo": "owner/new-tool",
                "protected": [".new-tool/**"],
                "install_branch": "chore/install-new-tool",
            }
            inst.save_config(config)
            return None  # v1 compat: no manifest

        mock_download.side_effect = fake_download

        result = inst.install_new_vendor("owner/new-tool", "latest", "token")
        assert result["vendor"] == "new-tool"
        assert result["changed"] is True
        assert result["new_version"] == "1.0.0"

        out = capsys.readouterr().out
        assert "Added vendor: new-tool" in out

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.check_install_sh")
    def test_add_already_registered_fails(self, mock_install_sh,
                                           mock_version, mock_deps, make_config):
        mock_version.return_value = res("1.0.0")
        make_config({"vendors": {"existing": {"repo": "owner/existing-tool"}}})

        with pytest.raises(SystemExit) as exc_info:
            inst.install_new_vendor("owner/existing-tool", "latest", "token")
        assert exc_info.value.code == 1

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.check_install_sh")
    def test_add_with_custom_name(self, mock_install_sh,
                                   mock_version, mock_download, mock_deps,
                                   make_config, tmp_repo, capsys):
        mock_version.return_value = res("1.0.0")
        make_config({"vendors": {}})

        def fake_download(repo, version, token, **kwargs):
            config = inst.load_config()
            config["vendors"]["my-custom-name"] = {
                "repo": "owner/tool",
                "protected": [".tool/**"],
                "install_branch": "chore/install-tool",
            }
            inst.save_config(config)
            return None

        mock_download.side_effect = fake_download

        result = inst.install_new_vendor("owner/tool", "latest", "token", name="my-custom-name")
        out = capsys.readouterr().out
        assert "Added vendor: my-custom-name" in out

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.check_install_sh")
    def test_add_new_vendor_with_per_vendor_configs_active(
            self, mock_install_sh, mock_version, mock_download,
            mock_deps, make_config, tmp_repo, capsys):
        """install.sh writes to config.json but per-vendor configs are active."""
        mock_version.return_value = res("1.0.0")
        # Existing vendor in per-vendor config (makes load_config read from configs/)
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "existing.json").write_text(json.dumps(EXISTING_VENDOR))
        # Empty config.json (vendors key removed after migration)
        make_config({})

        new_entry = {
            "repo": "owner/new-tool",
            "protected": [".new-tool/**"],
            "install_branch": "chore/install-new-tool",
        }

        def fake_download(repo, version, token, **kwargs):
            # install.sh writes to monolithic config.json (as real install.sh would)
            config_path = tmp_repo / ".vendored" / "config.json"
            raw = json.loads(config_path.read_text())
            raw.setdefault("vendors", {})["new-tool"] = new_entry
            config_path.write_text(json.dumps(raw, indent=2) + "\n")
            return None

        mock_download.side_effect = fake_download

        result = inst.install_new_vendor("owner/new-tool", "latest", "token")
        assert result["vendor"] == "new-tool"
        assert result["changed"] is True

        # New entry should be migrated to per-vendor config (no _vendor) + .registry
        assert (configs_dir / "new-tool.json").is_file()
        migrated = json.loads((configs_dir / "new-tool.json").read_text())
        assert "_vendor" not in migrated
        # Registry should be in .registry file
        registry_path = tmp_repo / ".vendored" / "manifests" / "new-tool.registry"
        assert registry_path.is_file()
        registry = json.loads(registry_path.read_text())
        assert registry["repo"] == "owner/new-tool"

        # config.json should be cleaned up
        raw = json.loads((tmp_repo / ".vendored" / "config.json").read_text())
        assert "vendors" not in raw or "new-tool" not in raw.get("vendors", {})

        out = capsys.readouterr().out
        assert "Added vendor: new-tool" in out

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.check_install_sh")
    def test_add_with_manifest(self, mock_install_sh,
                                mock_version, mock_download, mock_deps,
                                make_config, tmp_repo, capsys):
        """When install.sh emits a manifest, it should be stored on add."""
        mock_version.return_value = res("1.0.0")
        make_config({"vendors": {}})

        (tmp_repo / ".new-tool").mkdir()
        (tmp_repo / ".new-tool" / "script.sh").write_text("#!/bin/bash")

        def fake_download(repo, version, token, **kwargs):
            config = inst.load_config()
            config["vendors"]["new-tool"] = {
                "repo": "owner/new-tool",
                "protected": [".new-tool/**"],
                "install_branch": "chore/install-new-tool",
            }
            inst.save_config(config)
            return [".new-tool/script.sh"]

        mock_download.side_effect = fake_download

        result = inst.install_new_vendor("owner/new-tool", "latest", "token")
        assert result["changed"] is True

        manifest = inst.read_manifest("new-tool")
        assert manifest == [".new-tool/script.sh"]
        assert inst.read_manifest_version("new-tool") == "1.0.0"
        assert inst.read_manifest_commit("new-tool") == SHA_A

        out = capsys.readouterr().out
        assert "manifest: 1 files" in out


# ── Tests: VENDOR_INSTALL_DIR ─────────────────────────────────────────────

DOGFOOD_VENDOR = {
    "repo": "mangimangi/git-vendored",
    "install_branch": "chore/install-git-vendored",
    "dogfood": True,
    "protected": [".vendored/**"],
}


class TestVendorInstallDir:
    @patch("vendored_install.subprocess.run")
    def test_sets_vendor_install_dir(self, mock_run, tmp_repo, monkeypatch):
        """VENDOR_INSTALL_DIR is set for non-dogfood vendors."""
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        inst.download_and_run_install(
            "owner/tool", "1.0.0", "token",
            vendor_name="tool", vendor_config=SAMPLE_VENDOR,
            checkout=str(tmp_repo)
        )
        # Find the bash call (the one running install.sh)
        bash_calls = [c for c in mock_run.call_args_list
                      if c[0][0][0] == "bash"]
        assert len(bash_calls) >= 1
        env = bash_calls[0][1].get("env", {})
        assert env.get("VENDOR_INSTALL_DIR") == ".vendored/pkg/tool"

    @patch("vendored_install.subprocess.run")
    def test_creates_pkg_directory(self, mock_run, tmp_repo, monkeypatch):
        """Framework creates .vendored/pkg/<vendor>/ before running install.sh."""
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        inst.download_and_run_install(
            "owner/tool", "1.0.0", "token",
            vendor_name="tool", vendor_config=SAMPLE_VENDOR,
            checkout=str(tmp_repo)
        )
        assert (tmp_repo / ".vendored" / "pkg" / "tool").is_dir()

    @patch("vendored_install.subprocess.run")
    def test_dogfood_no_install_dir(self, mock_run, tmp_repo, monkeypatch):
        """Dogfood vendors do NOT get VENDOR_INSTALL_DIR."""
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        inst.download_and_run_install(
            "mangimangi/git-vendored", "1.0.0", "token",
            vendor_name="git-vendored", vendor_config=DOGFOOD_VENDOR,
            checkout=str(tmp_repo)
        )
        bash_calls = [c for c in mock_run.call_args_list
                      if c[0][0][0] == "bash"]
        assert len(bash_calls) >= 1
        env = bash_calls[0][1].get("env", {})
        assert "VENDOR_INSTALL_DIR" not in env

    @patch("vendored_install.subprocess.run")
    def test_no_vendor_name_no_install_dir(self, mock_run, tmp_repo, monkeypatch):
        """When vendor_name is None (legacy call), no VENDOR_INSTALL_DIR."""
        mock_run.return_value = MagicMock(returncode=0, stdout="", stderr="")

        inst.download_and_run_install("owner/tool", "1.0.0", "token",
                                      checkout=str(tmp_repo))
        bash_calls = [c for c in mock_run.call_args_list
                      if c[0][0][0] == "bash"]
        assert len(bash_calls) >= 1
        env = bash_calls[0][1].get("env", {})
        assert "VENDOR_INSTALL_DIR" not in env


# ── Tests: output_result ──────────────────────────────────────────────────

class TestOutputResult:
    def test_single_result_format(self, make_config, capsys, monkeypatch):
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        inst.output_result({
            "vendor": "tool",
            "old_version": "1.0.0",
            "new_version": "2.0.0",
            "changed": True,
        })
        out = capsys.readouterr().out
        assert "vendor=tool" in out
        assert "old_version=1.0.0" in out
        assert "new_version=2.0.0" in out
        assert "changed=true" in out

    def test_output_results_single(self, make_config, capsys, monkeypatch):
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        results = [{
            "vendor": "tool",
            "old_version": "1.0.0",
            "new_version": "2.0.0",
            "changed": True,
        }]
        inst.output_results(results)
        out = capsys.readouterr().out
        assert "vendor=tool" in out

    def test_output_results_multiple(self, capsys, monkeypatch):
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        results = [
            {"vendor": "a", "old_version": "1.0", "new_version": "2.0", "changed": True},
            {"vendor": "b", "old_version": "1.0", "new_version": "1.0", "changed": False},
        ]
        inst.output_results(results)
        out = capsys.readouterr().out
        assert "changed_count=1" in out
        assert "results=" in out


# ── Tests: write_github_output ────────────────────────────────────────────

class TestWriteGithubOutput:
    def test_writes_to_github_output_file(self, tmp_repo, monkeypatch):
        output_file = tmp_repo / "github_output.txt"
        monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
        inst.write_github_output({"vendor": "tool", "changed": "true"})
        content = output_file.read_text()
        assert "vendor=tool\n" in content
        assert "changed=true\n" in content

    def test_no_file_when_env_unset(self, tmp_repo, monkeypatch):
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        output_file = tmp_repo / "github_output.txt"
        inst.write_github_output({"vendor": "tool"})
        assert not output_file.exists()

    def test_single_vendor_writes_github_output(self, make_config, tmp_repo, monkeypatch, capsys):
        output_file = tmp_repo / "github_output.txt"
        monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        inst.output_result({
            "vendor": "tool",
            "old_version": "1.0.0",
            "new_version": "2.0.0",
            "changed": True,
        })

        content = output_file.read_text()
        assert "vendor=tool\n" in content
        assert "install_branch=chore/install-tool\n" in content

    def test_multi_vendor_writes_github_output(self, tmp_repo, monkeypatch, capsys):
        output_file = tmp_repo / "github_output.txt"
        monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))

        results = [
            {"vendor": "a", "old_version": "1.0", "new_version": "2.0", "changed": True},
            {"vendor": "b", "old_version": "1.0", "new_version": "1.0", "changed": False},
        ]
        inst.output_results(results)

        content = output_file.read_text()
        assert "changed_count=1\n" in content
        assert "changed=true\n" in content

    def test_appends_to_existing_file(self, tmp_repo, monkeypatch):
        output_file = tmp_repo / "github_output.txt"
        output_file.write_text("existing=value\n")
        monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
        inst.write_github_output({"new_key": "new_value"})
        content = output_file.read_text()
        assert "existing=value\n" in content
        assert "new_key=new_value\n" in content


# ── Tests: get_pr_metadata ────────────────────────────────────────────────

class TestGetPrMetadata:
    def test_single_vendor_metadata(self, make_config):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        meta = inst.get_pr_metadata(results)
        assert meta["branch"] == "chore/install-tool-v2.0.0"
        assert meta["title"] == "chore: install tool v2.0.0"
        assert "1.0.0" in meta["body"]
        assert "2.0.0" in meta["body"]

    def test_single_vendor_automerge_true(self, make_config):
        vendor = dict(SAMPLE_VENDOR, automerge=True)
        make_config({"vendors": {"tool": vendor}})
        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        meta = inst.get_pr_metadata(results)
        assert meta["automerge"] is True

    def test_single_vendor_automerge_default(self, make_config):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        meta = inst.get_pr_metadata(results)
        assert meta["automerge"] is False

    def test_multi_vendor_metadata(self, make_config):
        make_config({"vendors": {"a": SAMPLE_VENDOR, "b": SAMPLE_VENDOR}})
        results = [
            {"vendor": "a", "old_version": "1.0", "new_version": "2.0", "changed": True},
            {"vendor": "b", "old_version": "1.0", "new_version": "3.0", "changed": True},
        ]
        meta = inst.get_pr_metadata(results)
        assert meta["branch"] == "chore/install-vendors"
        assert "a v2.0" in meta["title"]
        assert "b v3.0" in meta["title"]
        assert meta["automerge"] is False

    def test_multi_vendor_only_changed_in_title(self, make_config):
        make_config({"vendors": {"a": SAMPLE_VENDOR, "b": SAMPLE_VENDOR}})
        results = [
            {"vendor": "a", "old_version": "1.0", "new_version": "2.0", "changed": True},
            {"vendor": "b", "old_version": "1.0", "new_version": "1.0", "changed": False},
        ]
        meta = inst.get_pr_metadata(results)
        assert "a v2.0" in meta["title"]
        assert "b" not in meta["title"]

    def test_no_changes_returns_none(self, make_config):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "1.0.0", "changed": False}]
        assert inst.get_pr_metadata(results) is None

    def test_fallback_install_branch(self, make_config):
        vendor = {"repo": "owner/tool", "protected": [".tool/**"]}
        make_config({"vendors": {"tool": vendor}})
        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        meta = inst.get_pr_metadata(results)
        assert meta["branch"] == "chore/install-tool-v2.0.0"


# ── Tests: create_pull_request ────────────────────────────────────────────

class TestCreatePullRequest:
    def _mock_subprocess(self, pr_stdout="https://github.com/o/r/pull/1\n",
                         pr_returncode=0, pr_stderr="",
                         diff_returncode=1):
        def side_effect(cmd, **kwargs):
            if cmd[0] == "git" and cmd[1] == "diff":
                return MagicMock(returncode=diff_returncode)
            if cmd[0] == "gh" and cmd[1] == "pr" and cmd[2] == "create":
                return MagicMock(
                    returncode=pr_returncode,
                    stdout=pr_stdout, stderr=pr_stderr,
                )
            if cmd[0] == "gh" and cmd[1] == "pr" and cmd[2] == "merge":
                return MagicMock(returncode=0)
            return MagicMock(returncode=0)
        return side_effect

    @patch("vendored_install.subprocess.run")
    def test_creates_pr_single_vendor(self, mock_run, make_config, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess()

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        pr_url = inst.create_pull_request(results)
        assert pr_url == "https://github.com/o/r/pull/1"

        calls = [c[0][0] for c in mock_run.call_args_list]
        git_cmds = [c for c in calls if c[0] == "git"]
        assert ["git", "config", "user.name", "github-actions[bot]"] in git_cmds
        assert ["git", "add", "-A"] in git_cmds
        # Commit must bypass pre-commit hook (install script is the
        # authorized mechanism; multi-vendor branches wouldn't match
        # any single vendor's install_branch prefix).
        assert ["git", "commit", "--no-verify", "-m",
                "chore: install tool v2.0.0"] in git_cmds

    @patch("vendored_install.subprocess.run")
    def test_push_uses_force_with_lease(self, mock_run, make_config, monkeypatch):
        """Push uses --force-with-lease so stale ephemeral branches don't block."""
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess()

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        inst.create_pull_request(results)

        calls = [c[0][0] for c in mock_run.call_args_list]
        # Should fetch the remote branch first so --force-with-lease
        # has a valid baseline on fresh CI clones.
        fetch_cmds = [c for c in calls
                      if c[0] == "git" and "fetch" in c]
        assert ["git", "fetch", "origin",
                "chore/install-tool-v2.0.0"] in fetch_cmds
        push_cmds = [c for c in calls
                     if c[0] == "git" and "push" in c]
        assert len(push_cmds) == 1
        assert "--force-with-lease" in push_cmds[0]

    @patch("vendored_install.subprocess.run")
    def test_unstages_workflow_files(self, mock_run, make_config, monkeypatch):
        """Workflow files are unstaged so GITHUB_TOKEN without workflows perm works."""
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess()

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        inst.create_pull_request(results)

        calls = [c[0][0] for c in mock_run.call_args_list]
        reset_cmds = [c for c in calls
                      if c[0] == "git" and "reset" in c]
        assert len(reset_cmds) == 1
        assert reset_cmds[0] == ["git", "reset", "HEAD", "--",
                                  ".github/workflows/"]

    @patch("vendored_install.subprocess.run")
    def test_multi_vendor_commit_uses_no_verify(self, mock_run, make_config,
                                                 monkeypatch):
        """Multi-vendor PR commit bypasses pre-commit hook."""
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {
            "tool-a": {**SAMPLE_VENDOR, "install_branch": "chore/install-a"},
            "tool-b": {**SAMPLE_VENDOR, "install_branch": "chore/install-b"},
        }})
        mock_run.side_effect = self._mock_subprocess()

        results = [
            {"vendor": "tool-a", "old_version": "1.0.0",
             "new_version": "2.0.0", "changed": True},
            {"vendor": "tool-b", "old_version": "1.0.0",
             "new_version": "3.0.0", "changed": True},
        ]
        pr_url = inst.create_pull_request(results)
        assert pr_url == "https://github.com/o/r/pull/1"

        calls = [c[0][0] for c in mock_run.call_args_list]
        commit_cmds = [c for c in calls
                       if c[0] == "git" and "commit" in c]
        assert len(commit_cmds) == 1
        assert "--no-verify" in commit_cmds[0]

    @patch("vendored_install.subprocess.run")
    def test_no_changes_skips_pr(self, mock_run, make_config, capsys):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "1.0.0", "changed": False}]
        result = inst.create_pull_request(results)
        assert result is None
        out = capsys.readouterr().out
        assert "No vendor changes" in out
        mock_run.assert_not_called()

    @patch("vendored_install.subprocess.run")
    def test_no_staged_changes_returns_early(self, mock_run, make_config, monkeypatch, capsys):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess(diff_returncode=0)

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        result = inst.create_pull_request(results)
        assert result is None
        out = capsys.readouterr().out
        assert "No changes to commit" in out

    @patch("vendored_install.subprocess.run")
    def test_pr_already_exists(self, mock_run, make_config, monkeypatch, capsys):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess(
            pr_returncode=1, pr_stderr="already exists for pull request",
            pr_stdout="",
        )

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        result = inst.create_pull_request(results)
        assert result is None
        out = capsys.readouterr().out
        assert "PR already exists" in out

    @patch("vendored_install.subprocess.run")
    def test_pr_create_failure_exits(self, mock_run, make_config, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess(
            pr_returncode=1, pr_stderr="network error", pr_stdout="",
        )

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        with pytest.raises(SystemExit) as exc_info:
            inst.create_pull_request(results)
        assert exc_info.value.code == 1

    @patch("vendored_install.subprocess.run")
    def test_automerge_when_enabled(self, mock_run, make_config, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        vendor = dict(SAMPLE_VENDOR, automerge=True)
        make_config({"vendors": {"tool": vendor}})
        mock_run.side_effect = self._mock_subprocess()

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        inst.create_pull_request(results)

        merge_calls = [c for c in mock_run.call_args_list
                       if c[0][0][0:3] == ["gh", "pr", "merge"]]
        assert len(merge_calls) == 1

    @patch("vendored_install.subprocess.run")
    def test_no_automerge_by_default(self, mock_run, make_config, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess()

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        inst.create_pull_request(results)

        merge_calls = [c for c in mock_run.call_args_list
                       if c[0][0][0:3] == ["gh", "pr", "merge"]]
        assert len(merge_calls) == 0

    @pytest.mark.parametrize("vendor_pat, expected", [
        ("fake-vendor-pat", "fake-vendor-pat"),
        (None, "fake-repo-token"),
    ], ids=["with-vendor-pat", "without-vendor-pat"])
    @patch("vendored_install.subprocess.run")
    def test_pr_token_is_vendor_pat_else_github_token(
            self, mock_run, make_config, monkeypatch, vendor_pat, expected):
        """gh pr create gets VENDOR_PAT when set, otherwise GITHUB_TOKEN;
        a caller's GH_TOKEN is overridden either way."""
        monkeypatch.setenv("GITHUB_TOKEN", "fake-repo-token")
        monkeypatch.setenv("GH_TOKEN", "fake-caller-token")
        if vendor_pat:
            monkeypatch.setenv("VENDOR_PAT", vendor_pat)
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock_subprocess()

        results = [{"vendor": "tool", "old_version": "1.0.0",
                     "new_version": "2.0.0", "changed": True}]
        inst.create_pull_request(results)

        pr_create_calls = [c for c in mock_run.call_args_list
                           if c[0][0][0:3] == ["gh", "pr", "create"]]
        assert len(pr_create_calls) == 1
        env = pr_create_calls[0][1].get("env", {})
        assert env.get("GH_TOKEN") == expected


class TestPullRequestToken:
    """gv-895e: the PR is opened (and auto-merge requested) with VENDOR_PAT."""

    PAT = "fake-vendor-pat-456"
    RESULTS = [{"vendor": "tool", "old_version": "1.0.0",
                "new_version": "2.0.0", "changed": True}]

    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch, make_config):
        monkeypatch.setenv("GITHUB_TOKEN", "workflow-token")
        monkeypatch.setenv("GH_TOKEN", "caller-token")
        make_config({"vendors": {"tool": dict(SAMPLE_VENDOR, automerge=True)}})

    def _mock(self, pr_returncode=0, pr_stdout="https://github.com/o/r/pull/3\n",
              pr_stderr=""):
        def side_effect(cmd, **kwargs):
            if cmd[:2] == ["git", "diff"] and "--name-only" in cmd:
                return MagicMock(returncode=0, stdout="")
            if cmd[:2] == ["git", "diff"]:
                return MagicMock(returncode=1)
            if cmd[:3] == ["gh", "pr", "create"]:
                return MagicMock(returncode=pr_returncode, stdout=pr_stdout,
                                 stderr=pr_stderr)
            return MagicMock(returncode=0, stdout="", stderr="")
        return side_effect

    @staticmethod
    def _gh(mock_run, sub):
        return [c for c in mock_run.call_args_list
                if c[0][0][:3] == ["gh", "pr", sub]]

    @staticmethod
    def _body(call):
        cmd = call[0][0]
        return cmd[cmd.index("--body") + 1]

    @patch("vendored_install.subprocess.run")
    def test_vendor_pat_opens_pr_and_automerge(self, mock_run, monkeypatch,
                                               capsys):
        monkeypatch.setenv("VENDOR_PAT", self.PAT)
        mock_run.side_effect = self._mock()

        assert inst.create_pull_request(self.RESULTS) == \
            "https://github.com/o/r/pull/3"
        create = self._gh(mock_run, "create")
        merge = self._gh(mock_run, "merge")
        assert len(create) == 1 and len(merge) == 1
        assert create[0][1]["env"]["GH_TOKEN"] == self.PAT
        assert merge[0][1]["env"]["GH_TOKEN"] == self.PAT
        assert merge[0][0][0][3:] == ["https://github.com/o/r/pull/3",
                                      "--auto", "--squash"]
        assert "no checks will run" not in self._body(create[0])
        out = capsys.readouterr()
        assert self.PAT not in out.out + out.err

    @patch("vendored_install.subprocess.run")
    def test_without_vendor_pat_uses_workflow_token_and_notes_it(
            self, mock_run):
        mock_run.side_effect = self._mock()

        inst.create_pull_request(self.RESULTS)
        create = self._gh(mock_run, "create")
        merge = self._gh(mock_run, "merge")
        assert create[0][1]["env"]["GH_TOKEN"] == "workflow-token"
        assert merge[0][1]["env"]["GH_TOKEN"] == "workflow-token"
        body = self._body(create[0])
        assert body.endswith(inst.NO_CHECKS_NOTE)
        note = inst.NO_CHECKS_NOTE.strip()
        assert "\n" not in note
        assert "no checks will run" in note and "`CICD_WRITE_TOKEN`" in note
        assert "VENDOR_PAT" not in note

    @patch("vendored_install.subprocess.run")
    def test_no_token_leaves_callers_gh_token(self, mock_run, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN")
        mock_run.side_effect = self._mock()

        inst.create_pull_request(self.RESULTS)
        create = self._gh(mock_run, "create")
        assert create[0][1]["env"]["GH_TOKEN"] == "caller-token"

    @patch("vendored_install.subprocess.run")
    def test_failed_create_after_push_names_branch(self, mock_run, monkeypatch,
                                                   capsys):
        monkeypatch.setenv("VENDOR_PAT", self.PAT)
        mock_run.side_effect = self._mock(
            pr_returncode=1, pr_stdout="",
            pr_stderr=f"GraphQL: not permitted (createPullRequest) {self.PAT}")

        with pytest.raises(SystemExit) as exc:
            inst.create_pull_request(self.RESULTS)
        assert exc.value.code == 1
        pushes = [c[0][0] for c in mock_run.call_args_list
                  if "push" in c[0][0]]
        assert len(pushes) == 1
        assert not self._gh(mock_run, "merge")
        out = capsys.readouterr()
        assert self.PAT not in out.out + out.err
        assert "not permitted (createPullRequest) ***" in out.out
        assert "chore/install-tool-v2.0.0 was pushed but has no pull request" \
            in out.out
        assert "gh pr create --head chore/install-tool-v2.0.0 --base main" \
            in out.out
        assert "set a CICD_WRITE_TOKEN" not in out.out

    @patch("vendored_install.subprocess.run")
    def test_failed_create_with_workflow_token_suggests_vendor_pat(
            self, mock_run, capsys):
        mock_run.side_effect = self._mock(
            pr_returncode=1, pr_stdout="",
            pr_stderr="GitHub Actions is not permitted to create or approve "
                      "pull requests (createPullRequest)")

        with pytest.raises(SystemExit) as exc:
            inst.create_pull_request(self.RESULTS)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "chore/install-tool-v2.0.0" in out
        assert "set a CICD_WRITE_TOKEN secret" in out
        assert "VENDOR_PAT" not in out

    @patch("vendored_install.subprocess.run")
    def test_existing_pr_is_reused(self, mock_run, monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", self.PAT)
        mock_run.side_effect = self._mock(
            pr_returncode=1, pr_stdout="",
            pr_stderr="a pull request for branch already exists")

        assert inst.create_pull_request(self.RESULTS) is None
        assert "PR already exists for chore/install-tool-v2.0.0" in \
            capsys.readouterr().out


# ── Tests: registry files ─────────────────────────────────────────────────

class TestRegistryFiles:
    def test_write_and_read_registry(self, tmp_repo):
        """write_registry creates .registry file, read_registry reads it back."""
        registry = {"repo": "owner/tool", "install_branch": "chore/install-tool"}
        inst.write_registry("tool", registry)

        result = inst.read_registry("tool")
        assert result == registry

        # Verify file location
        registry_path = tmp_repo / ".vendored" / "manifests" / "tool.registry"
        assert registry_path.is_file()

    def test_read_registry_returns_none_when_missing(self, tmp_repo):
        """read_registry returns None when no .registry file exists."""
        result = inst.read_registry("nonexistent")
        assert result is None

    def test_load_config_prefers_registry_file(self, tmp_repo):
        """load_config reads from .registry file over _vendor in config."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        # Config has old _vendor data
        old_config = {"_vendor": {"repo": "owner/old-repo", "install_branch": "old"}}
        (configs_dir / "tool.json").write_text(json.dumps(old_config))

        # Registry has updated data
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        registry = {"repo": "owner/new-repo", "install_branch": "new"}
        (manifests_dir / "tool.registry").write_text(json.dumps(registry))

        config = inst.load_config()
        assert config["vendors"]["tool"]["repo"] == "owner/new-repo"

    def test_load_config_falls_back_to_vendor_key(self, tmp_repo):
        """load_config falls back to _vendor when no .registry file exists."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        old_config = {"_vendor": {"repo": "owner/tool", "install_branch": "chore/install-tool"}}
        (configs_dir / "tool.json").write_text(json.dumps(old_config))

        config = inst.load_config()
        assert config["vendors"]["tool"]["repo"] == "owner/tool"

    def test_load_config_falls_back_to_flat_keys(self, tmp_repo):
        """load_config falls back to flat keys when no .registry or _vendor."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        flat_config = {"repo": "owner/tool", "install_branch": "chore/install-tool"}
        (configs_dir / "tool.json").write_text(json.dumps(flat_config))

        config = inst.load_config()
        assert config["vendors"]["tool"]["repo"] == "owner/tool"

    def test_save_vendor_config_writes_registry(self, tmp_repo):
        """save_vendor_config writes .registry file alongside config."""
        inst.save_vendor_config("tool", SAMPLE_VENDOR)

        registry_path = tmp_repo / ".vendored" / "manifests" / "tool.registry"
        assert registry_path.is_file()
        registry = json.loads(registry_path.read_text())
        assert registry["repo"] == "owner/tool"

    def test_save_vendor_config_strips_vendor_from_config(self, tmp_repo):
        """save_vendor_config does not write _vendor to config file."""
        inst.save_vendor_config("tool", SAMPLE_VENDOR)

        config_path = tmp_repo / ".vendored" / "configs" / "tool.json"
        loaded = json.loads(config_path.read_text())
        assert "_vendor" not in loaded

    def test_registry_overwrite_on_update(self, tmp_repo):
        """write_registry overwrites existing .registry file."""
        old = {"repo": "owner/old", "install_branch": "old"}
        new = {"repo": "owner/new", "install_branch": "new"}
        inst.write_registry("tool", old)
        inst.write_registry("tool", new)

        result = inst.read_registry("tool")
        assert result["repo"] == "owner/new"


# ── Tests: config migration ───────────────────────────────────────────────

class TestMigrateConfig:
    def test_splits_vendors_into_configs_dir(self, tmp_repo, make_config):
        """migrate_config creates individual config files and .registry files."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR, "other": EXISTING_VENDOR}})
        raw = {"vendors": {"tool": SAMPLE_VENDOR, "other": EXISTING_VENDOR}}
        inst.migrate_config(raw)

        configs_dir = tmp_repo / ".vendored" / "configs"
        assert (configs_dir / "tool.json").is_file()
        assert (configs_dir / "other.json").is_file()

        # Config should not have _vendor (registry is in .registry)
        tool_config = json.loads((configs_dir / "tool.json").read_text())
        assert "_vendor" not in tool_config
        # Registry should be in .registry file
        registry_path = tmp_repo / ".vendored" / "manifests" / "tool.registry"
        assert registry_path.is_file()
        registry = json.loads(registry_path.read_text())
        assert registry["repo"] == "owner/tool"

    def test_removes_vendors_key_from_config(self, tmp_repo, make_config):
        """migrate_config removes vendors key from config.json."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        raw = {"vendors": {"tool": SAMPLE_VENDOR}}
        inst.migrate_config(raw)

        config = json.loads((tmp_repo / ".vendored" / "config.json").read_text())
        assert "vendors" not in config

    def test_idempotent(self, tmp_repo, make_config):
        """Running migration twice doesn't corrupt data."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        raw1 = {"vendors": {"tool": SAMPLE_VENDOR}}
        inst.migrate_config(raw1)

        # Second run — configs/ already has files, so _should_migrate_config is False
        assert not inst._should_migrate_config()

    def test_should_migrate_when_monolithic(self, tmp_repo, make_config):
        """_should_migrate_config returns True when vendors in config.json."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        assert inst._should_migrate_config() is True

    def test_should_not_migrate_when_configs_exist(self, tmp_repo, make_config):
        """_should_migrate_config returns False when configs/ has .json files."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps(SAMPLE_VENDOR))
        assert inst._should_migrate_config() is False

    def test_should_not_migrate_empty_vendors(self, tmp_repo, make_config):
        """_should_migrate_config returns False when vendors dict is empty."""
        make_config({"vendors": {}})
        assert inst._should_migrate_config() is False

    def test_should_not_migrate_no_config(self, tmp_repo):
        """_should_migrate_config returns False when config.json doesn't exist."""
        assert inst._should_migrate_config() is False

    def test_preserves_protected_field(self, tmp_repo, make_config):
        """Protected field is preserved in .registry file."""
        vendor = dict(SAMPLE_VENDOR, protected=[".tool/**"])
        make_config({"vendors": {"tool": vendor}})
        raw = {"vendors": {"tool": vendor}}
        inst.migrate_config(raw)

        registry_path = tmp_repo / ".vendored" / "manifests" / "tool.registry"
        assert registry_path.is_file()
        registry = json.loads(registry_path.read_text())
        assert registry["protected"] == [".tool/**"]

    def test_logs_migration(self, tmp_repo, make_config, capsys):
        """Migration logs to stderr for visibility."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        raw = {"vendors": {"tool": SAMPLE_VENDOR}}
        inst.migrate_config(raw)

        err = capsys.readouterr().err
        assert "Migrated config: tool" in err
        assert "migration complete" in err.lower()


# ── Tests: project config migration ──────────────────────────────────────

class TestMigrateProjectConfigs:
    def test_merges_legacy_project_config(self, tmp_repo):
        """Legacy .<vendor>/config.json is merged into configs/<vendor>.json."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        vendor_data = {"_vendor": SAMPLE_VENDOR}
        (configs_dir / "tool.json").write_text(json.dumps(vendor_data))

        # Legacy project config
        (tmp_repo / ".tool").mkdir()
        project = {"setting": "value", "flag": True}
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps(project))

        inst.migrate_project_configs()

        merged = json.loads((configs_dir / "tool.json").read_text())
        assert merged["_vendor"] == SAMPLE_VENDOR
        assert merged["setting"] == "value"
        assert merged["flag"] is True

    def test_does_not_overwrite_vendor_key(self, tmp_repo):
        """_vendor key is never overwritten by project config."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        vendor_data = {"_vendor": SAMPLE_VENDOR}
        (configs_dir / "tool.json").write_text(json.dumps(vendor_data))

        # Legacy config that happens to have a _vendor key
        (tmp_repo / ".tool").mkdir()
        project = {"_vendor": {"repo": "evil/override"}, "setting": "ok"}
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps(project))

        inst.migrate_project_configs()

        merged = json.loads((configs_dir / "tool.json").read_text())
        assert merged["_vendor"]["repo"] == "owner/tool"
        assert merged["setting"] == "ok"

    def test_removes_legacy_config_after_merge(self, tmp_repo):
        """Legacy config file is deleted after successful merge."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps({"x": 1}))

        inst.migrate_project_configs()

        assert not (tmp_repo / ".tool" / "config.json").exists()

    def test_idempotent(self, tmp_repo):
        """Running migration twice doesn't duplicate or corrupt."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps({"x": 1}))

        inst.migrate_project_configs()
        # Second run: legacy file is gone, no-op
        inst.migrate_project_configs()

        merged = json.loads((configs_dir / "tool.json").read_text())
        assert merged["x"] == 1
        assert merged["_vendor"] == SAMPLE_VENDOR

    def test_no_legacy_config_is_noop(self, tmp_repo):
        """No legacy config files means migration is a no-op."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        inst.migrate_project_configs()

        merged = json.loads((configs_dir / "tool.json").read_text())
        assert merged == {"_vendor": SAMPLE_VENDOR}

    def test_should_migrate_detects_legacy(self, tmp_repo):
        """_should_migrate_project_configs returns True when legacy configs exist."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text("{}")

        assert inst._should_migrate_project_configs() is True

    def test_should_migrate_false_when_no_legacy(self, tmp_repo):
        """_should_migrate_project_configs returns False when no legacy configs."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        assert inst._should_migrate_project_configs() is False

    def test_should_migrate_false_when_no_configs_dir(self, tmp_repo):
        """_should_migrate_project_configs returns False when no configs/ dir."""
        assert inst._should_migrate_project_configs() is False

    def test_logs_migration(self, tmp_repo, capsys):
        """Migration logs to stderr for visibility."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps({"x": 1}))

        inst.migrate_project_configs()

        err = capsys.readouterr().err
        assert "Merged project config" in err
        assert ".tool/config.json" in err

    def test_removes_empty_dotdir(self, tmp_repo):
        """Empty dot-directory is cleaned up after config migration."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        # Dot-directory with only config.json
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps({"x": 1}))

        inst.migrate_project_configs()

        assert not (tmp_repo / ".tool").exists()

    def test_preserves_non_empty_dotdir(self, tmp_repo):
        """Dot-directory with other files is NOT removed."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        # Dot-directory with config.json AND other files
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps({"x": 1}))
        (tmp_repo / ".tool" / "data.db").write_text("data")

        inst.migrate_project_configs()

        # config.json removed but dir preserved because of data.db
        assert not (tmp_repo / ".tool" / "config.json").exists()
        assert (tmp_repo / ".tool").exists()
        assert (tmp_repo / ".tool" / "data.db").exists()

    def test_preserves_dotdir_with_data_and_git_infra(self, tmp_repo):
        """Dot-directory with data files and git infrastructure is retained as data zone."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        # Simulate a vendor dot-dir with data files and git infrastructure
        dotdir = tmp_repo / ".tool"
        dotdir.mkdir()
        (dotdir / "config.json").write_text(json.dumps({"x": 1}))
        (dotdir / "issues.jsonl").write_text('{"id":"t-1"}\n')
        (dotdir / ".gitattributes").write_text("*.jsonl merge=custom\n")
        (dotdir / ".gitignore").write_text("*.lock\n")

        inst.migrate_project_configs()

        # config.json migrated away, but data + git infra preserved
        assert not (dotdir / "config.json").exists()
        assert dotdir.exists()
        assert (dotdir / "issues.jsonl").exists()
        assert (dotdir / ".gitattributes").exists()
        assert (dotdir / ".gitignore").exists()

    def test_logs_empty_dir_removal(self, tmp_repo, capsys):
        """Cleanup of empty dot-directory is logged."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text(json.dumps({"x": 1}))

        inst.migrate_project_configs()

        err = capsys.readouterr().err
        assert "Removed empty directory" in err


# ── Tests: CLI routing ────────────────────────────────────────────────────

class TestCLIRouting:
    def test_is_repo_spec(self):
        assert inst._is_repo_spec("owner/repo") is True
        assert inst._is_repo_spec("all") is False
        assert inst._is_repo_spec("my-tool") is False
        assert inst._is_repo_spec("--version") is False

    @patch("vendored_install.install_new_vendor")
    @patch("vendored_install.output_result")
    @patch("vendored_install.get_auth_token")
    def test_main_routes_repo_spec_to_add(self, mock_token, mock_output,
                                           mock_add, make_config):
        mock_token.return_value = "token"
        mock_add.return_value = {"vendor": "tool", "old_version": "none",
                                  "new_version": "1.0.0", "changed": True}
        make_config({"vendors": {}})

        with patch("sys.argv", ["install", "owner/tool"]):
            inst.main()
        mock_add.assert_called_once()

    @patch("vendored_install.install_existing_vendor")
    @patch("vendored_install.output_result")
    def test_main_routes_vendor_name_to_update(self, mock_output, mock_update, make_config):
        mock_update.return_value = {"vendor": "tool", "old_version": "1.0.0",
                                     "new_version": "2.0.0", "changed": True}
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        with patch("sys.argv", ["install", "tool"]):
            inst.main()
        mock_update.assert_called_once()

    @patch("vendored_install.install_existing_vendor")
    @patch("vendored_install.output_results")
    def test_main_routes_all_to_update_all(self, mock_output, mock_update, make_config):
        mock_update.return_value = {"vendor": "tool", "old_version": "1.0.0",
                                     "new_version": "2.0.0", "changed": True}
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        with patch("sys.argv", ["install", "all"]):
            inst.main()
        mock_update.assert_called_once()

    def test_main_unknown_vendor_exits(self, make_config):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        with patch("sys.argv", ["install", "nonexistent"]):
            with pytest.raises(SystemExit) as exc_info:
                inst.main()
            assert exc_info.value.code == 1


# ── Tests: Dependency Resolution ─────────────────────────────────────────

class TestDependencyResolution:
    def test_download_deps_returns_dict(self, tmp_path):
        """download_deps parses deps.json from the vendor checkout."""
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        (tmp_path / "deps.json").write_text(json.dumps(deps))
        assert inst.download_deps(str(tmp_path)) == deps

    def test_download_deps_returns_none_when_missing(self, tmp_path):
        """download_deps returns None when no deps.json exists."""
        assert inst.download_deps(str(tmp_path)) is None

    def test_check_deps_all_satisfied(self, tmp_repo):
        """check_deps returns all deps as satisfied when installed."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "git-semver.json").write_text(json.dumps({"_vendor": {"repo": "mangimangi/git-semver"}}))

        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        satisfied, missing = inst.check_deps(deps)
        assert len(satisfied) == 1
        assert len(missing) == 0
        assert satisfied[0][0] == "git-semver"

    def test_check_deps_missing(self, tmp_repo):
        """check_deps reports missing deps."""
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        satisfied, missing = inst.check_deps(deps)
        assert len(satisfied) == 0
        assert len(missing) == 1
        assert missing[0][0] == "git-semver"

    def test_check_deps_by_file_existence(self, tmp_repo):
        """check_deps finds dep satisfied via manifests/<dep>.version file."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "git-semver.version").write_text("1.0.0\n")

        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        satisfied, missing = inst.check_deps(deps)
        assert len(satisfied) == 1
        assert len(missing) == 0

    def test_resolve_deps_error_mode_exits(self, tmp_repo):
        """Missing deps in error mode triggers sys.exit(1)."""
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        with pytest.raises(SystemExit) as exc_info:
            inst.resolve_deps(deps, "token", "error")
        assert exc_info.value.code == 1

    def test_resolve_deps_warn_mode_continues(self, tmp_repo, capsys):
        """Missing deps in warn mode prints warning but doesn't exit."""
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        inst.resolve_deps(deps, "token", "warn")
        out = capsys.readouterr().out
        assert "Warning" in out
        assert "git-semver" in out

    def test_resolve_deps_skip_mode_noop(self, tmp_repo):
        """Skip mode does nothing, even with missing deps."""
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        # Should not raise
        inst.resolve_deps(deps, "token", "skip")

    def test_resolve_deps_no_deps_noop(self, tmp_repo):
        """No deps.json (None) is a no-op."""
        inst.resolve_deps(None, "token", "error")

    def test_deps_flag_parsed(self):
        """CLI --deps=warn is parsed correctly."""
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument("target")
        parser.add_argument("--version", default="latest")
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--pr", action="store_true")
        parser.add_argument("--name", default=None)
        parser.add_argument("--deps", default=None,
                            choices=["error", "warn", "install", "skip"])
        args = parser.parse_args(["owner/tool", "--deps=warn"])
        assert args.deps == "warn"

    def test_deps_config_default(self, tmp_repo):
        """dependency_mode from per-vendor config used when no CLI flag."""
        vendor_config = {"repo": "owner/tool", "dependency_mode": "warn"}
        mode = inst._get_dep_mode(None, vendor_config)
        assert mode == "warn"

    def test_deps_cli_overrides_config(self, tmp_repo):
        """CLI flag takes priority over config dependency_mode."""
        vendor_config = {"repo": "owner/tool", "dependency_mode": "warn"}
        mode = inst._get_dep_mode("skip", vendor_config)
        assert mode == "skip"

    def test_write_and_read_deps(self, tmp_repo):
        """write_deps creates .deps file, read_deps reads it back."""
        inst.write_deps("tool", ["git-semver", "other-dep"])
        result = inst.read_deps("tool")
        assert result == ["git-semver", "other-dep"]

        # Verify file location
        deps_path = tmp_repo / ".vendored" / "manifests" / "tool.deps"
        assert deps_path.is_file()

    def test_read_deps_returns_none_when_missing(self, tmp_repo):
        """read_deps returns None when no .deps file exists."""
        result = inst.read_deps("nonexistent")
        assert result is None

    @patch("vendored_install.download_deps")
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.subprocess.run")
    def test_deps_cached_after_install(self, mock_run, mock_download_install,
                                        mock_download_deps, tmp_repo):
        """After install_existing_vendor, .deps file exists."""
        # Set up vendor config
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        # Set up manifest for current version
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.version").write_text("1.0.0\n")

        # Set up dep vendor as installed
        (configs_dir / "git-semver.json").write_text(
            json.dumps({"_vendor": {"repo": "mangimangi/git-semver"}})
        )

        # Mock version resolution (git ls-remote --tags)
        mock_run.return_value = MagicMock(
            returncode=0, stdout=f"{SHA_A}\trefs/tags/v2.0.0\n", stderr="")

        # Mock deps.json download
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}
        mock_download_deps.return_value = deps

        # Mock install.sh
        mock_download_install.return_value = [".tool/script.sh"]
        (tmp_repo / ".tool").mkdir(exist_ok=True)
        (tmp_repo / ".tool" / "script.sh").write_text("#!/bin/bash")

        result = inst.install_existing_vendor(
            "tool", SAMPLE_VENDOR, "2.0.0", force=True
        )

        assert result["changed"] is True
        # .deps file should be written
        deps_file = manifests_dir / "tool.deps"
        assert deps_file.is_file()
        assert "git-semver" in deps_file.read_text()


# ── Tests: Schema Handling ────────────────────────────────────────────────

class TestSchemaHandling:
    def test_download_schema_returns_dict(self, tmp_path):
        """download_schema parses templates/config.schema from the checkout."""
        schema = {
            "vendor": "my-tool",
            "fields": {
                "prefix": {"required": True, "type": "string", "description": "Command prefix"}
            }
        }
        (tmp_path / "templates").mkdir()
        (tmp_path / "templates" / "config.schema").write_text(json.dumps(schema))
        assert inst.download_schema(str(tmp_path)) == schema

    def test_download_schema_returns_none_when_missing(self, tmp_path):
        """download_schema returns None when no schema exists."""
        assert inst.download_schema(str(tmp_path)) is None

    def test_write_schema(self, tmp_repo):
        """write_schema creates .schema file with JSON content."""
        schema = {
            "vendor": "tool",
            "fields": {
                "prefix": {"required": True, "type": "string", "description": "Prefix"}
            }
        }
        inst.write_schema("tool", schema)

        schema_path = tmp_repo / ".vendored" / "manifests" / "tool.schema"
        assert schema_path.is_file()
        loaded = json.loads(schema_path.read_text())
        assert loaded == schema

    def test_write_schema_creates_manifests_dir(self, tmp_repo):
        """write_schema creates manifests/ directory if needed."""
        # Remove manifests dir if it exists
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        if manifests_dir.exists():
            import shutil
            shutil.rmtree(manifests_dir)

        inst.write_schema("tool", {"vendor": "tool", "fields": {}})
        assert (manifests_dir / "tool.schema").is_file()

    def test_write_schema_overwrites_on_update(self, tmp_repo):
        """write_schema overwrites existing schema (framework-managed)."""
        old_schema = {"vendor": "tool", "fields": {"a": {"required": True, "type": "string"}}}
        new_schema = {"vendor": "tool", "fields": {"b": {"required": False, "type": "number"}}}

        inst.write_schema("tool", old_schema)
        inst.write_schema("tool", new_schema)

        schema_path = tmp_repo / ".vendored" / "manifests" / "tool.schema"
        loaded = json.loads(schema_path.read_text())
        assert loaded == new_schema

    @patch("vendored_install.download_schema")
    @patch("vendored_install.download_deps")
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.subprocess.run")
    def test_schema_installed_on_update(self, mock_run, mock_download_install,
                                         mock_download_deps, mock_download_schema,
                                         tmp_repo):
        """install_existing_vendor downloads and writes schema."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.version").write_text("1.0.0\n")

        mock_run.return_value = MagicMock(
            returncode=0, stdout=f"{SHA_A}\trefs/tags/v2.0.0\n", stderr="")
        mock_download_install.return_value = [".tool/script.sh"]
        mock_download_deps.return_value = None

        schema = {"vendor": "tool", "fields": {"prefix": {"required": True, "type": "string"}}}
        mock_download_schema.return_value = schema

        # Create the file so validate_manifest passes
        tool_dir = tmp_repo / ".tool"
        tool_dir.mkdir(parents=True)
        (tool_dir / "script.sh").write_text("#!/bin/bash")

        result = inst.install_existing_vendor(
            "tool", SAMPLE_VENDOR, "2.0.0", force=True
        )

        assert result["changed"] is True
        schema_path = manifests_dir / "tool.schema"
        assert schema_path.is_file()
        loaded = json.loads(schema_path.read_text())
        assert loaded == schema

    @patch("vendored_install.download_schema")
    @patch("vendored_install.download_deps")
    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install.subprocess.run")
    def test_no_schema_no_file(self, mock_run, mock_download_install,
                                mock_download_deps, mock_download_schema,
                                tmp_repo):
        """install_existing_vendor with no schema skips writing .schema file."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        (configs_dir / "tool.json").write_text(json.dumps({"_vendor": SAMPLE_VENDOR}))

        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.version").write_text("1.0.0\n")

        mock_run.return_value = MagicMock(
            returncode=0, stdout=f"{SHA_A}\trefs/tags/v2.0.0\n", stderr="")
        mock_download_install.return_value = [".tool/script.sh"]
        mock_download_deps.return_value = None
        mock_download_schema.return_value = None

        tool_dir = tmp_path = tmp_repo / ".tool"
        tool_dir.mkdir(parents=True)
        (tool_dir / "script.sh").write_text("#!/bin/bash")

        inst.install_existing_vendor(
            "tool", SAMPLE_VENDOR, "2.0.0", force=True
        )

        schema_path = manifests_dir / "tool.schema"
        assert not schema_path.exists()


# ── Tests: Auto-install mode and cycle detection ─────────────────────────

class TestAutoInstallAndCycleDetection:
    @patch("vendored_install.install_new_vendor")
    def test_resolve_deps_install_mode(self, mock_install_new, tmp_repo, capsys):
        """Missing dep in install mode triggers install_new_vendor call."""
        mock_install_new.return_value = {"changed": True}
        deps = {"git-semver": {"repo": "mangimangi/git-semver"}}

        inst.resolve_deps(deps, "token", "install")
        mock_install_new.assert_called_once()
        call_args = mock_install_new.call_args
        assert call_args[0][0] == "mangimangi/git-semver"
        assert call_args[0][1] == "latest"
        assert call_args[1]["name"] == "git-semver"

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_auto_install_recursive(self, mock_ver, mock_check_sh,
                                    tmp_repo, capsys):
        """dep A depends on dep B: installing A auto-installs B first."""
        dep_graph = {
            "owner/dep-a": {"dep-b": "owner/dep-b"},
            "owner/dep-b": None,
        }
        fake_deps, fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=fake_install):
            result = inst.install_new_vendor(
                "owner/dep-a", "latest", "token", deps_mode="install"
            )

        assert result["changed"] is True
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        for name in ["dep-a", "dep-b"]:
            assert (manifests_dir / f"{name}.version").is_file(), \
                f"{name} not installed"

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_circular_dependency_detected(self, mock_ver, mock_check_sh,
                                          tmp_repo):
        """Circular dep A -> B -> A detected via real recursive path."""
        dep_graph = {
            "owner/vendor-a": {"vendor-b": "owner/vendor-b"},
            "owner/vendor-b": {"vendor-a": "owner/vendor-a"},
        }
        fake_deps, fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=fake_install):
            with pytest.raises(SystemExit) as exc_info:
                inst.install_new_vendor(
                    "owner/vendor-a", "latest", "token", deps_mode="install"
                )
        assert exc_info.value.code == 1

    def test_self_dependency_detected(self, tmp_repo):
        """Vendor that depends on itself is detected as circular."""
        # install_new_vendor checks repo in installing_set
        installing_set = ["owner/tool"]
        with pytest.raises(SystemExit) as exc_info:
            inst.install_new_vendor("owner/tool", "latest", "token",
                                    installing_set=installing_set)
        assert exc_info.value.code == 1

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_installing_set_prevents_revisit(self, mock_ver, mock_check_sh,
                                             tmp_repo):
        """Same dep required by two vendors is only installed once via installing_set."""
        # Diamond: A -> B, A -> C, B -> D, C -> D. D should be installed once.
        install_calls = []
        dep_graph = {
            "owner/a": {"b": "owner/b", "c": "owner/c"},
            "owner/b": {"d": "owner/d"},
            "owner/c": {"d": "owner/d"},
            "owner/d": None,
        }
        fake_deps, orig_fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        def tracking_install(repo, version, token, vendor_name=None,
                             vendor_config=None, **kwargs):
            install_calls.append(repo)
            return orig_fake_install(repo, version, token,
                                     vendor_name=vendor_name,
                                     vendor_config=vendor_config, **kwargs)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=tracking_install):
            inst.install_new_vendor(
                "owner/a", "latest", "token", deps_mode="install"
            )

        d_count = install_calls.count("owner/d")
        assert d_count == 1, f"owner/d installed {d_count} times: {install_calls}"

    @patch("vendored_install.install_new_vendor")
    def test_auto_install_uses_latest_version(self, mock_install_new, tmp_repo):
        """Auto-installed deps use 'latest' version."""
        mock_install_new.return_value = {"changed": True}
        deps = {"dep": {"repo": "owner/dep"}}
        inst.resolve_deps(deps, "token", "install")
        call_args = mock_install_new.call_args
        assert call_args[0][1] == "latest"

    def test_workflow_template_has_deps_install(self):
        """install-vendored.yml contains --deps=install."""
        workflow_path = ROOT / "templates" / "github" / "workflows" / "install-vendored.yml"
        content = workflow_path.read_text()
        assert "--deps=install" in content

    @patch("vendored_install.install_new_vendor")
    def test_resolve_deps_install_passes_private_from_dep_info(
        self, mock_install_new, tmp_repo, monkeypatch
    ):
        """deps.json private field is passed to install_new_vendor."""
        monkeypatch.setenv("VENDOR_PAT", "pat-secret")
        mock_install_new.return_value = {"changed": True}
        deps = {"priv-dep": {"repo": "owner/priv-dep", "private": True}}

        inst.resolve_deps(deps, "public-token", "install", private=False)
        call_kwargs = mock_install_new.call_args[1]
        assert call_kwargs["private"] is True

    @patch("vendored_install.install_new_vendor")
    def test_resolve_deps_install_inherits_parent_private(
        self, mock_install_new, tmp_repo
    ):
        """When dep has no private field, inherits parent's private flag."""
        mock_install_new.return_value = {"changed": True}
        deps = {"dep": {"repo": "owner/dep"}}

        inst.resolve_deps(deps, "token", "install", private=True)
        call_kwargs = mock_install_new.call_args[1]
        assert call_kwargs["private"] is True

    @patch("vendored_install.install_new_vendor")
    def test_resolve_deps_install_dep_private_overrides_parent(
        self, mock_install_new, tmp_repo, monkeypatch
    ):
        """Per-dep private=false overrides parent's private=true."""
        monkeypatch.setenv("GH_TOKEN", "gh-token")
        mock_install_new.return_value = {"changed": True}
        deps = {"pub-dep": {"repo": "owner/pub-dep", "private": False}}

        inst.resolve_deps(deps, "parent-pat-token", "install", private=True)
        call_kwargs = mock_install_new.call_args[1]
        assert call_kwargs["private"] is False


# ── Tests: Recursive auto-install integration ────────────────────────────

def _make_fake_install_env(tmp_repo, dep_graph):
    """Set up mocks for integration-testing recursive install_new_vendor.

    dep_graph maps repo -> {dep_name: dep_repo, ...} (or None for no deps).
    Each repo gets a fake install.sh that registers itself via config files.
    Only external I/O is mocked; the actual install_new_vendor recursion
    through resolve_deps is exercised.
    """
    import base64 as b64

    manifests_dir = tmp_repo / ".vendored" / "manifests"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    # Create initial empty config.json (load_config needs it before any
    # per-vendor configs exist in configs/)
    config_path = tmp_repo / ".vendored" / "config.json"
    if not config_path.is_file():
        config_path.write_text(json.dumps({}, indent=2) + "\n")

    def fake_download_deps(checkout):
        deps = dep_graph.get(_fetched_repo(checkout))
        if not deps:
            return None
        return {name: {"repo": r} for name, r in deps.items()}

    def fake_download_and_run_install(repo, version, token,
                                       vendor_name=None, vendor_config=None, **kwargs):
        """Simulate install.sh: write config file and return manifest."""
        name = vendor_name or repo.split("/")[-1]
        # install.sh self-registers by writing to config.json
        config_path = tmp_repo / ".vendored" / "config.json"
        if config_path.is_file():
            raw = json.loads(config_path.read_text())
        else:
            raw = {}
        vendors = raw.setdefault("vendors", {})
        vendors[name] = {
            "repo": repo,
            "install_branch": f"chore/install-{name}",
            "protected": [f".vendored/pkg/{name}/**"],
        }
        config_path.write_text(json.dumps(raw, indent=2) + "\n")

        # Create a fake installed file
        pkg_dir = tmp_repo / ".vendored" / "pkg" / name
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "main.sh").write_text("#!/bin/bash\n")
        return [f".vendored/pkg/{name}/main.sh"]

    return fake_download_deps, fake_download_and_run_install


class TestRecursiveAutoInstallIntegration:
    """Integration tests for recursive dep chain auto-install.

    These tests do NOT mock install_new_vendor — instead they mock only
    the external I/O (GitHub API calls, install.sh execution) so the
    real install_new_vendor -> resolve_deps -> install_new_vendor
    recursion is exercised.
    """

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_linear_chain_a_depends_on_b(
        self, mock_ver, mock_check_sh, tmp_repo
    ):
        """A depends on B: installing A auto-installs B first."""
        dep_graph = {
            "owner/a": {"b": "owner/b"},
            "owner/b": None,
        }
        fake_deps, fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=fake_install):
            result = inst.install_new_vendor(
                "owner/a", "latest", "token", deps_mode="install"
            )

        assert result["changed"] is True
        # Both vendors should be registered (manifests + version written)
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        for name in ["a", "b"]:
            assert (manifests_dir / f"{name}.version").is_file(), \
                f"{name} not installed"
            assert (manifests_dir / f"{name}.files").is_file(), \
                f"{name} manifest missing"
        # Deps cached for A
        deps_file = manifests_dir / "a.deps"
        assert deps_file.is_file()
        assert "b" in deps_file.read_text()

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_three_level_chain_a_b_c(
        self, mock_ver, mock_check_sh, tmp_repo
    ):
        """A depends on B, B depends on C: all three get installed."""
        dep_graph = {
            "owner/a": {"b": "owner/b"},
            "owner/b": {"c": "owner/c"},
            "owner/c": None,
        }
        fake_deps, fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=fake_install):
            result = inst.install_new_vendor(
                "owner/a", "latest", "token", deps_mode="install"
            )

        assert result["changed"] is True
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        for name in ["a", "b", "c"]:
            assert (manifests_dir / f"{name}.version").is_file(), \
                f"{name} not installed"

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_diamond_deps_installed_once(
        self, mock_ver, mock_check_sh, tmp_repo
    ):
        """Diamond: A->B, A->C, B->D, C->D. D installed once, not twice."""
        install_calls = []
        dep_graph = {
            "owner/a": {"b": "owner/b", "c": "owner/c"},
            "owner/b": {"d": "owner/d"},
            "owner/c": {"d": "owner/d"},
            "owner/d": None,
        }
        fake_deps, orig_fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        def tracking_install(repo, version, token, vendor_name=None,
                             vendor_config=None, **kwargs):
            install_calls.append(repo)
            return orig_fake_install(repo, version, token,
                                     vendor_name=vendor_name,
                                     vendor_config=vendor_config, **kwargs)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=tracking_install):
            result = inst.install_new_vendor(
                "owner/a", "latest", "token", deps_mode="install"
            )

        assert result["changed"] is True
        # D should appear in install_calls only once (second time it's
        # already registered so check_deps sees it as satisfied)
        d_count = install_calls.count("owner/d")
        assert d_count == 1, f"owner/d installed {d_count} times: {install_calls}"

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_circular_chain_detected_in_real_recursion(
        self, mock_ver, mock_check_sh, tmp_repo
    ):
        """Circular A->B->A detected via installing_set in real recursion."""
        dep_graph = {
            "owner/a": {"b": "owner/b"},
            "owner/b": {"a": "owner/a"},
        }
        fake_deps, fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=fake_install):
            with pytest.raises(SystemExit) as exc_info:
                inst.install_new_vendor(
                    "owner/a", "latest", "token", deps_mode="install"
                )
            assert exc_info.value.code == 1

    @patch("vendored_install.check_install_sh")
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    def test_installing_set_threaded_through_chain(
        self, mock_ver, mock_check_sh, tmp_repo
    ):
        """installing_set accumulates repos across the recursive chain."""
        captured_sets = []
        dep_graph = {
            "owner/a": {"b": "owner/b"},
            "owner/b": {"c": "owner/c"},
            "owner/c": None,
        }
        fake_deps, orig_fake_install = _make_fake_install_env(tmp_repo, dep_graph)

        orig_install_new = inst.install_new_vendor

        def spy_install_new(repo, version, token, **kwargs):
            # Capture the installing_set at entry
            iset = kwargs.get("installing_set")
            if iset is not None:
                captured_sets.append((repo, list(iset)))
            return orig_install_new(repo, version, token, **kwargs)

        with patch("vendored_install.download_deps", side_effect=fake_deps), \
             patch("vendored_install.download_and_run_install", side_effect=orig_fake_install), \
             patch("vendored_install.install_new_vendor", side_effect=spy_install_new):
            spy_install_new("owner/a", "latest", "token",
                            deps_mode="install", installing_set=None)

        # B should see A already in installing_set, C should see A and B
        repos_seen = {repo: iset for repo, iset in captured_sets}
        if "owner/b" in repos_seen:
            assert "owner/a" in repos_seen["owner/b"]
        if "owner/c" in repos_seen:
            assert "owner/a" in repos_seen["owner/c"]
            assert "owner/b" in repos_seen["owner/c"]


# ── Tests: Topological sort ──────────────────────────────────────────────

class TestTopologicalSort:
    def test_topo_sort_no_deps(self, tmp_repo):
        """All vendors independent -> alphabetical order."""
        vendors = {"c-tool": {}, "a-tool": {}, "b-tool": {}}
        result = inst.topological_sort(vendors)
        assert result == ["a-tool", "b-tool", "c-tool"]

    def test_topo_sort_linear(self, tmp_repo):
        """A depends on B -> B before A."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "vendor-a.deps").write_text("vendor-b\n")

        vendors = {"vendor-a": {}, "vendor-b": {}}
        result = inst.topological_sort(vendors)
        assert result.index("vendor-b") < result.index("vendor-a")

    def test_topo_sort_diamond(self, tmp_repo):
        """A depends on B and C, B depends on D, C depends on D -> D first."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "a.deps").write_text("b\nc\n")
        (manifests_dir / "b.deps").write_text("d\n")
        (manifests_dir / "c.deps").write_text("d\n")

        vendors = {"a": {}, "b": {}, "c": {}, "d": {}}
        result = inst.topological_sort(vendors)
        assert result.index("d") < result.index("b")
        assert result.index("d") < result.index("c")
        assert result.index("b") < result.index("a")
        assert result.index("c") < result.index("a")

    def test_topo_sort_cycle_detected(self, tmp_repo):
        """A depends on B, B depends on A -> sys.exit(1)."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "a.deps").write_text("b\n")
        (manifests_dir / "b.deps").write_text("a\n")

        vendors = {"a": {}, "b": {}}
        with pytest.raises(SystemExit) as exc_info:
            inst.topological_sort(vendors)
        assert exc_info.value.code == 1

    def test_topo_sort_missing_dep_ignored(self, tmp_repo):
        """Dep not installed -> no edge, no crash."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "a.deps").write_text("not-installed\n")

        vendors = {"a": {}}
        result = inst.topological_sort(vendors)
        assert result == ["a"]

    def test_topo_sort_single_vendor(self, tmp_repo):
        """One vendor returns [vendor]."""
        vendors = {"only-one": {}}
        result = inst.topological_sort(vendors)
        assert result == ["only-one"]

    @patch("vendored_install.topological_sort")
    @patch("vendored_install.install_existing_vendor")
    @patch("vendored_install.output_results")
    def test_install_all_uses_topo_sort(self, mock_output, mock_update,
                                         mock_topo, make_config):
        """install all calls topological_sort."""
        mock_topo.return_value = ["tool"]
        mock_update.return_value = {"vendor": "tool", "old_version": "1.0.0",
                                     "new_version": "2.0.0", "changed": True}
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        with patch("sys.argv", ["install", "all"]):
            inst.main()
        mock_topo.assert_called_once()


# ── Tests: Self-bootstrap ────────────────────────────────────────────────

class TestFileHash:
    def test_returns_consistent_hash(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("hello world")
        assert inst._file_hash(str(f)) == inst._file_hash(str(f))

    def test_different_content_different_hash(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f2 = tmp_path / "b.txt"
        f1.write_text("hello")
        f2.write_text("world")
        assert inst._file_hash(str(f1)) != inst._file_hash(str(f2))

    def test_same_content_same_hash(self, tmp_path):
        f1 = tmp_path / "a.txt"
        f2 = tmp_path / "b.txt"
        f1.write_text("same content")
        f2.write_text("same content")
        assert inst._file_hash(str(f1)) == inst._file_hash(str(f2))


class TestMaybeReexec:
    def test_no_reexec_when_no_install_on_disk(self, tmp_repo):
        """No .vendored/install on disk → no re-exec."""
        # .vendored/install doesn't exist in tmp_repo
        inst._maybe_reexec()  # should return without error

    def test_no_reexec_when_hashes_match(self, tmp_repo, monkeypatch):
        """If on-disk coordinator matches running script, no re-exec."""
        content = "#!/usr/bin/env python3\n# same version"
        on_disk = tmp_repo / ".vendored" / "install"
        on_disk.write_text(content)

        # Patch __file__ to point to a different path with same content
        fake_script = tmp_repo / "fake_install"
        fake_script.write_text(content)
        monkeypatch.setattr(inst, "__file__", str(fake_script))

        # Should not call os.execv
        with patch("os.execv") as mock_execv:
            inst._maybe_reexec()
            mock_execv.assert_not_called()

    def test_reexec_when_hashes_differ(self, tmp_repo, monkeypatch):
        """If on-disk coordinator differs, should re-exec with --post-install-only."""
        on_disk = tmp_repo / ".vendored" / "install"
        on_disk.write_text("#!/usr/bin/env python3\n# NEW version")

        fake_script = tmp_repo / "fake_install"
        fake_script.write_text("#!/usr/bin/env python3\n# OLD version")
        monkeypatch.setattr(inst, "__file__", str(fake_script))

        monkeypatch.setattr("sys.argv", ["install", "git-vendored", "--pr"])

        with patch("os.execv") as mock_execv:
            inst._maybe_reexec()
            mock_execv.assert_called_once()
            call_args = mock_execv.call_args[0]
            argv = call_args[1]
            assert "--post-install-only" in argv
            assert str(on_disk) in argv[1]

    def _differing(self, tmp_repo, monkeypatch):
        on_disk = tmp_repo / ".vendored" / "install"
        on_disk.write_text("#!/usr/bin/env python3\n# OLD installed")
        running = tmp_repo / "running_install"
        running.write_text("#!/usr/bin/env python3\n# NEW, handed over")
        monkeypatch.setattr(inst, "__file__", str(running))
        monkeypatch.setattr("sys.argv", ["install", "all"])
        return on_disk

    def test_no_reexec_under_handover(self, tmp_repo, monkeypatch):
        """gv-27ec: the handed-over installer never re-execs the old one."""
        self._differing(tmp_repo, monkeypatch)
        monkeypatch.setenv(inst.HANDOVER_ENV, "0.2.1")
        with patch("os.execv") as mock_execv:
            inst._maybe_reexec()
            inst._maybe_reexec(None)
            mock_execv.assert_not_called()

    def test_no_reexec_when_the_install_left_it_unchanged(self, tmp_repo,
                                                          monkeypatch):
        """Another vendor's install did not write .vendored/install."""
        monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)
        self._differing(tmp_repo, monkeypatch)
        before = inst._coordinator_hash()
        with patch("os.execv") as mock_execv:
            inst._maybe_reexec(before)
            mock_execv.assert_not_called()

    def test_reexec_when_the_install_wrote_it(self, tmp_repo, monkeypatch):
        monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)
        on_disk = self._differing(tmp_repo, monkeypatch)
        before = inst._coordinator_hash()
        on_disk.write_text("#!/usr/bin/env python3\n# written by install.sh")
        with patch("os.execv") as mock_execv:
            inst._maybe_reexec(before)
            mock_execv.assert_called_once()

    def test_reexec_when_the_install_created_it(self, tmp_repo, monkeypatch):
        monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)
        on_disk = self._differing(tmp_repo, monkeypatch)
        on_disk.unlink()
        before = inst._coordinator_hash()
        assert before is None
        on_disk.write_text("#!/usr/bin/env python3\n# written by install.sh")
        with patch("os.execv") as mock_execv:
            inst._maybe_reexec(before)
            mock_execv.assert_called_once()

    def test_no_reexec_when_same_file(self, tmp_repo, monkeypatch):
        """If running script IS the on-disk file, no re-exec."""
        on_disk = tmp_repo / ".vendored" / "install"
        on_disk.write_text("#!/usr/bin/env python3\n# some content")

        # Point __file__ to the same path
        monkeypatch.setattr(inst, "__file__", str(on_disk))

        with patch("os.execv") as mock_execv:
            inst._maybe_reexec()
            mock_execv.assert_not_called()


class TestPostInstallOnly:
    def test_post_install_only_reads_from_disk(self, tmp_repo, make_config):
        """--post-install-only builds result from manifest version on disk."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        (manifests / "tool.version").write_text("2.0.0\n")

        with patch("sys.argv", ["install", "tool", "--post-install-only"]):
            with patch("vendored_install.output_result") as mock_output:
                with patch("vendored_install.create_pull_request"):
                    inst.main()
                result = mock_output.call_args[0][0]
                assert result["vendor"] == "tool"
                assert result["new_version"] == "2.0.0"
                assert result["changed"] is True

    def test_post_install_only_creates_pr_when_flagged(self, tmp_repo, make_config):
        """--post-install-only --pr should call create_pull_request."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        (manifests / "tool.version").write_text("2.0.0\n")

        with patch("sys.argv", ["install", "tool", "--post-install-only", "--pr"]):
            with patch("vendored_install.output_result"):
                with patch("vendored_install.create_pull_request") as mock_pr:
                    inst.main()
                    mock_pr.assert_called_once()

    def test_post_install_only_skips_download(self, tmp_repo, make_config):
        """--post-install-only must NOT call download_and_run_install."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        (manifests / "tool.version").write_text("2.0.0\n")

        with patch("sys.argv", ["install", "tool", "--post-install-only"]):
            with patch("vendored_install.output_result"):
                with patch("vendored_install.create_pull_request"):
                    with patch("vendored_install.download_and_run_install") as mock_dl:
                        inst.main()
                        mock_dl.assert_not_called()

    def test_post_install_only_unknown_vendor_exits(self, tmp_repo, make_config):
        """--post-install-only with unknown vendor exits with error."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        with patch("sys.argv", ["install", "unknown", "--post-install-only"]):
            with pytest.raises(SystemExit):
                inst.main()

    def test_post_install_only_no_version_exits(self, tmp_repo, make_config):
        """--post-install-only with no manifest version exits with error."""
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        with patch("sys.argv", ["install", "tool", "--post-install-only"]):
            with pytest.raises(SystemExit):
                inst.main()


    def test_post_install_only_aggregates_all_vendors(self, tmp_repo, make_config):
        """--post-install-only builds results for ALL vendors with manifest versions."""
        make_config({"vendors": {
            "tool": SAMPLE_VENDOR,
            "dep": {"repo": "owner/dep", "install_branch": "chore/install-dep",
                    "protected": [".dep/**"]},
        }})
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        (manifests / "tool.version").write_text("2.0.0\n")
        (manifests / "dep.version").write_text("1.0.0\n")

        with patch("sys.argv", ["install", "tool", "--post-install-only", "--pr"]):
            with patch("vendored_install.output_result") as mock_output:
                with patch("vendored_install.create_pull_request") as mock_pr:
                    inst.main()
                    # Both vendors should have results
                    assert mock_output.call_count == 2
                    vendors_in_results = {
                        call[0][0]["vendor"] for call in mock_output.call_args_list
                    }
                    assert vendors_in_results == {"tool", "dep"}
                    # PR should be called with both results
                    pr_results = mock_pr.call_args[0][0]
                    assert len(pr_results) == 2

    def test_post_install_only_skips_vendors_without_manifest(self, tmp_repo, make_config):
        """--post-install-only only includes vendors that have manifest versions."""
        make_config({"vendors": {
            "tool": SAMPLE_VENDOR,
            "other": {"repo": "owner/other", "install_branch": "chore/install-other",
                      "protected": [".other/**"]},
        }})
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True, exist_ok=True)
        (manifests / "tool.version").write_text("2.0.0\n")
        # "other" has no .version file

        with patch("sys.argv", ["install", "tool", "--post-install-only"]):
            with patch("vendored_install.output_result") as mock_output:
                with patch("vendored_install.create_pull_request"):
                    inst.main()
                    assert mock_output.call_count == 1
                    assert mock_output.call_args[0][0]["vendor"] == "tool"


class TestInstallExistingVendorBootstrap:
    """Test that install_existing_vendor triggers re-exec when coordinator changes."""

    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install._maybe_reexec")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    @patch("vendored_install.download_deps")
    def test_calls_maybe_reexec_after_install(self, mock_deps, mock_auth,
                                               mock_resolve, mock_reexec,
                                               mock_dl, tmp_repo, make_config):
        """install_existing_vendor calls _maybe_reexec after download_and_run_install."""
        mock_auth.return_value = "token"
        mock_resolve.return_value = res("2.0.0")
        mock_dl.return_value = None
        mock_deps.return_value = None
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest")
        mock_reexec.assert_called_once()

    @patch("vendored_install.download_and_run_install")
    @patch("vendored_install._maybe_reexec")
    @patch("vendored_install.resolve_version")
    @patch("vendored_install.get_auth_token")
    @patch("vendored_install.download_deps")
    def test_skips_reexec_when_post_install_only(self, mock_deps, mock_auth,
                                                   mock_resolve, mock_reexec,
                                                   mock_dl, tmp_repo, make_config):
        """install_existing_vendor skips _maybe_reexec when post_install_only=True."""
        mock_auth.return_value = "token"
        mock_resolve.return_value = res("2.0.0")
        mock_dl.return_value = None
        mock_deps.return_value = None
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest",
                                      post_install_only=True)
        mock_reexec.assert_not_called()


# ── Tests: run_post_install_hook ─────────────────────────────────────────

class TestRunPostInstallHook:
    def test_runs_hook_when_exists(self, tmp_repo):
        """Runs post-install.sh and writes version stamp."""
        install_dir = str(tmp_repo / ".vendored" / "pkg" / "tool")
        hooks_dir = tmp_repo / ".vendored" / "pkg" / "tool" / "hooks"
        hooks_dir.mkdir(parents=True)
        hook_script = hooks_dir / "post-install.sh"
        hook_script.write_text("#!/bin/bash\necho hook-ran\n")
        hook_script.chmod(0o755)

        # Create .git/ so the hook runs
        (tmp_repo / ".git").mkdir()
        (tmp_repo / ".vendored" / "manifests").mkdir(parents=True, exist_ok=True)

        inst.run_post_install_hook("tool", install_dir, "1.0.0")

        stamp = tmp_repo / ".vendored" / "manifests" / "tool.post-installed"
        assert stamp.exists()
        assert stamp.read_text().strip() == "1.0.0"

    def test_skips_when_no_hook(self, tmp_repo):
        """Skips silently when no post-install.sh exists."""
        install_dir = str(tmp_repo / ".vendored" / "pkg" / "tool")
        (tmp_repo / ".vendored" / "pkg" / "tool").mkdir(parents=True)
        (tmp_repo / ".git").mkdir()

        # Should not raise
        inst.run_post_install_hook("tool", install_dir, "1.0.0")

        stamp = tmp_repo / ".vendored" / "manifests" / "tool.post-installed"
        assert not stamp.exists()

    def test_skips_when_no_git(self, tmp_repo):
        """Skips when .git/ does not exist."""
        install_dir = str(tmp_repo / ".vendored" / "pkg" / "tool")
        hooks_dir = tmp_repo / ".vendored" / "pkg" / "tool" / "hooks"
        hooks_dir.mkdir(parents=True)
        (hooks_dir / "post-install.sh").write_text("#!/bin/bash\necho nope\n")

        inst.run_post_install_hook("tool", install_dir, "1.0.0")

        stamp = tmp_repo / ".vendored" / "manifests" / "tool.post-installed"
        assert not stamp.exists()

    def test_skips_when_no_install_dir(self, tmp_repo):
        """Skips for dogfood vendors (install_dir is None)."""
        inst.run_post_install_hook("tool", None, "1.0.0")

    def test_sets_env_vars(self, tmp_repo):
        """Sets VENDOR_NAME, VENDOR_PKG_DIR, PROJECT_DIR env vars."""
        install_dir = str(tmp_repo / ".vendored" / "pkg" / "tool")
        hooks_dir = tmp_repo / ".vendored" / "pkg" / "tool" / "hooks"
        hooks_dir.mkdir(parents=True)
        # Script that writes env vars to a file for verification
        env_out = tmp_repo / "env_output.txt"
        hook_script = hooks_dir / "post-install.sh"
        hook_script.write_text(
            f'#!/bin/bash\necho "$VENDOR_NAME|$VENDOR_PKG_DIR|$PROJECT_DIR" > {env_out}\n'
        )
        hook_script.chmod(0o755)

        (tmp_repo / ".git").mkdir()
        (tmp_repo / ".vendored" / "manifests").mkdir(parents=True, exist_ok=True)

        inst.run_post_install_hook("tool", install_dir, "1.0.0")

        parts = env_out.read_text().strip().split("|")
        assert parts[0] == "tool"
        assert parts[1] == os.path.abspath(install_dir)
        assert parts[2] == os.path.abspath(str(tmp_repo))

    def test_exits_on_hook_failure(self, tmp_repo):
        """Exits with error if post-install.sh fails."""
        install_dir = str(tmp_repo / ".vendored" / "pkg" / "tool")
        hooks_dir = tmp_repo / ".vendored" / "pkg" / "tool" / "hooks"
        hooks_dir.mkdir(parents=True)
        hook_script = hooks_dir / "post-install.sh"
        hook_script.write_text("#!/bin/bash\nexit 1\n")
        hook_script.chmod(0o755)

        (tmp_repo / ".git").mkdir()

        with pytest.raises(SystemExit):
            inst.run_post_install_hook("tool", install_dir, "1.0.0")


# ── Tests: list_vendors ──────────────────────────────────────────────────

class TestListVendors:
    def test_lists_vendors_alphabetically(self, tmp_repo, capsys):
        """Lists vendors sorted alphabetically when no deps."""
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True)
        (manifests / "beta.version").write_text("1.0.0\n")
        (manifests / "alpha.version").write_text("2.0.0\n")

        inst.list_vendors()
        output = capsys.readouterr().out.strip().split("\n")
        assert output == ["alpha", "beta"]

    def test_lists_vendors_in_dependency_order(self, tmp_repo, capsys):
        """Lists vendors respecting dependency order."""
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True)
        (manifests / "app.version").write_text("1.0.0\n")
        (manifests / "lib.version").write_text("1.0.0\n")
        # app depends on lib
        (manifests / "app.deps").write_text("lib\n")

        inst.list_vendors()
        output = capsys.readouterr().out.strip().split("\n")
        assert output == ["lib", "app"]

    def test_empty_manifests_dir(self, tmp_repo, capsys):
        """Outputs nothing when no vendors installed."""
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True)

        inst.list_vendors()
        assert capsys.readouterr().out == ""

    def test_no_manifests_dir(self, tmp_repo, capsys):
        """Outputs nothing when manifests dir doesn't exist."""
        inst.list_vendors()
        assert capsys.readouterr().out == ""


# ── Tests: gh API decoding edge cases ────────────────────────────────────

class TestCheckoutReaders:
    def test_download_deps_invalid_json_returns_none(self, tmp_path):
        """A deps.json that isn't valid JSON is treated as no deps."""
        (tmp_path / "deps.json").write_text("{not json")
        assert inst.download_deps(str(tmp_path)) is None

    def test_download_deps_missing_returns_none(self, tmp_path):
        assert inst.download_deps(str(tmp_path)) is None

    def test_download_deps_reads_checkout(self, tmp_path):
        (tmp_path / "deps.json").write_text('{"a": {"repo": "o/a"}}')
        assert inst.download_deps(str(tmp_path)) == {"a": {"repo": "o/a"}}

    def test_download_schema_invalid_json_returns_none(self, tmp_path):
        """A config.schema that isn't valid JSON is treated as no schema."""
        (tmp_path / "templates").mkdir()
        (tmp_path / "templates" / "config.schema").write_text("nope{")
        assert inst.download_schema(str(tmp_path)) is None

    def test_download_schema_reads_checkout(self, tmp_path):
        (tmp_path / "templates").mkdir()
        (tmp_path / "templates" / "config.schema").write_text('{"a": 1}')
        assert inst.download_schema(str(tmp_path)) == {"a": 1}

    def test_check_install_sh(self, tmp_path, capsys):
        with pytest.raises(SystemExit) as exc_info:
            inst.check_install_sh(str(tmp_path), "owner/tool")
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert "::error::Repo does not implement git-vendored: owner/tool" in out
        assert "Expected install.sh at repository root." in out
        (tmp_path / "install.sh").write_text("#!/bin/bash\n")
        inst.check_install_sh(str(tmp_path), "owner/tool")


# ── Tests: dependency mode and missing-repo deps ─────────────────────────

class TestDepModeAndMissingRepo:
    def test_dep_mode_defaults_to_error_without_config(self):
        assert inst._get_dep_mode(None, None) == "error"
        assert inst._get_dep_mode(None, {}) == "error"

    def test_install_mode_dep_without_repo_exits(self, tmp_repo, capsys):
        """deps.json entry with no repo can't be auto-installed."""
        with patch("vendored_install.install_new_vendor") as mock_new:
            with pytest.raises(SystemExit) as exc_info:
                inst.resolve_deps({"broken": {}}, "token", "install")
        assert exc_info.value.code == 1
        mock_new.assert_not_called()
        assert "Dependency 'broken' has no repo field" in capsys.readouterr().out


# ── Tests: get_current_version without any config ────────────────────────

class TestGetCurrentVersionNoConfig:
    def test_no_manifest_and_no_config_returns_none(self, tmp_repo):
        assert inst.get_current_version("ghost", None) is None


# ── Tests: download_and_run_install contract ─────────────────────────────

def _checkout_with(tmp_path, script):
    """A vendor checkout directory holding `script` as install.sh."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / "install.sh").write_text(script)
    return str(checkout)


class TestDownloadAndRunInstall:
    def test_runs_install_sh_from_checkout_in_repo(self, tmp_repo, tmp_path):
        """install.sh runs from the checkout, with cwd the adopting repo."""
        checkout = _checkout_with(tmp_path, '#!/bin/bash\npwd > where.txt\n')
        inst.download_and_run_install("owner/tool", "1.0.0", "token",
                                      vendor_name="tool", checkout=checkout,
                                      ref="v1.0.0")
        assert (tmp_repo / "where.txt").read_text().strip() == str(tmp_repo)
        assert sorted(os.listdir(checkout)) == ["install.sh"]

    def test_reads_manifest_written_by_install_sh(self, tmp_repo, tmp_path):
        """install.sh writing to $VENDOR_MANIFEST yields the manifest list."""
        script = (
            '#!/bin/bash\n'
            'printf "%s\\n" ".vendored/pkg/tool/a.sh" "" '
            '"  .vendored/pkg/tool/b.sh  " > "$VENDOR_MANIFEST"\n'
        )
        files = inst.download_and_run_install(
            "owner/tool", "1.0.0", "token", vendor_name="tool",
            checkout=_checkout_with(tmp_path, script))
        assert files == [".vendored/pkg/tool/a.sh", ".vendored/pkg/tool/b.sh"]

    def test_v2_env_contract(self, tmp_repo, tmp_path):
        """install.sh sees VENDOR_REPO/REF/INSTALL_DIR/LIB/CHECKOUT, GH_TOKEN and version arg."""
        lib = tmp_repo / ".vendored" / "lib"
        lib.mkdir()
        (lib / "vendor-helpers.sh").write_text("# helpers\n")
        out = tmp_repo / "env.txt"
        script = (
            '#!/bin/bash\n'
            'echo "$1|$VENDOR_REPO|$VENDOR_REF|$VENDOR_INSTALL_DIR|'
            '$VENDOR_LIB|$GH_TOKEN|$VENDOR_CHECKOUT" > ' + str(out) + '\n'
        )
        checkout = _checkout_with(tmp_path, script)
        inst.download_and_run_install("owner/tool", "1.0.0", "tok-1",
                                      vendor_name="tool", checkout=checkout,
                                      ref="1.0.0")
        parts = out.read_text().strip().split("|")
        assert parts == ["1.0.0", "owner/tool", "1.0.0", ".vendored/pkg/tool",
                         str(lib / "vendor-helpers.sh"), "tok-1",
                         os.path.abspath(checkout)]
        assert os.path.isabs(parts[-1])

    def test_ref_defaults_to_v_version(self, tmp_repo, tmp_path):
        out = tmp_repo / "ref.txt"
        checkout = _checkout_with(
            tmp_path, '#!/bin/bash\necho "$VENDOR_REF" > ' + str(out) + '\n')
        inst.download_and_run_install("owner/tool", "1.0.0", "",
                                      checkout=checkout)
        assert out.read_text().strip() == "v1.0.0"

    def test_install_sh_failure_exits_and_relays_stderr(self, tmp_repo,
                                                        tmp_path, capsys):
        script = '#!/bin/bash\necho progress\necho boom >&2\nexit 3\n'
        with pytest.raises(SystemExit) as exc_info:
            inst.download_and_run_install(
                "owner/tool", "1.0.0", "token", vendor_name="tool",
                checkout=_checkout_with(tmp_path, script))
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "progress" in captured.out
        assert "boom" in captured.err
        assert "install.sh failed for owner/tool (exit 3)" in captured.out


class TestPostInstallHookStderr:
    def test_hook_stderr_relayed(self, tmp_repo, capsys):
        install_dir = str(tmp_repo / ".vendored" / "pkg" / "tool")
        hooks_dir = tmp_repo / ".vendored" / "pkg" / "tool" / "hooks"
        hooks_dir.mkdir(parents=True)
        (hooks_dir / "post-install.sh").write_text(
            "#!/bin/bash\necho hook-warning >&2\n")
        (tmp_repo / ".git").mkdir()

        inst.run_post_install_hook("tool", install_dir, "1.0.0")
        assert "hook-warning" in capsys.readouterr().err
        stamp = tmp_repo / ".vendored" / "manifests" / "tool.post-installed"
        assert stamp.read_text().strip() == "1.0.0"


# ── Tests: install_new_vendor auto-registration ──────────────────────────

class TestInstallNewVendorAutoRegister:
    def _run(self, tmp_repo, manifest_files, schema=None, config_entry=None,
             name=None):
        (tmp_repo / ".vendored" / "config.json").write_text('{"vendors": {}}\n')

        def fake_install(repo, version, token, **kwargs):
            if config_entry is not None:
                inst.save_config({"vendors": {"tool": config_entry}})
            return manifest_files

        with patch("vendored_install.check_install_sh"), \
             patch("vendored_install.resolve_version", return_value=res("1.2.0")), \
             patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_and_run_install",
                   side_effect=fake_install), \
             patch("vendored_install.download_schema",
                   return_value=schema) as mock_schema:
            result = inst.install_new_vendor("owner/tool", "latest", "token",
                                             name=name)
        return result, mock_schema

    def test_registers_vendor_when_install_sh_writes_no_config(self, tmp_repo,
                                                                capsys):
        files = [".vendored/pkg/tool/bin/tool", "TOOL.md"]
        for f in files:
            p = tmp_repo / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x\n")
        result, _ = self._run(tmp_repo, files)

        assert result == {"vendor": "tool", "old_version": "none",
                          "new_version": "1.2.0", "changed": True}
        manifests = tmp_repo / ".vendored" / "manifests"
        registry = json.loads((manifests / "tool.registry").read_text())
        assert registry == {
            "repo": "owner/tool",
            "install_branch": "chore/install-tool",
            "protected": [".vendored/**", "TOOL.md"],
        }
        assert (tmp_repo / ".vendored" / "configs" / "tool.json").is_file()
        assert (manifests / "tool.files").read_text().split() == sorted(files)
        assert (manifests / "tool.version").read_text().strip() == "1.2.0"
        out = capsys.readouterr().out
        assert "manifest: 2 files" in out

    def test_no_manifest_defaults_protection_to_pkg_dir(self, tmp_repo):
        self._run(tmp_repo, None, name="mytool")
        registry = json.loads(
            (tmp_repo / ".vendored" / "manifests" / "mytool.registry").read_text())
        assert registry["protected"] == [".vendored/pkg/mytool/**"]
        assert registry["install_branch"] == "chore/install-mytool"
        assert registry["repo"] == "owner/tool"

    def test_schema_written_and_allowed_reported(self, tmp_repo, capsys):
        schema = {"vendor": "tool", "fields": {}}
        entry = {"repo": "owner/tool", "install_branch": "chore/install-tool",
                 "protected": [".tool/**"], "allowed": [".tool/config.json"]}
        _, mock_schema = self._run(tmp_repo, None, schema=schema,
                                   config_entry=entry)
        mock_schema.assert_called_once()
        written = json.loads(
            (tmp_repo / ".vendored" / "manifests" / "tool.schema").read_text())
        assert written == schema
        assert "allowed: .tool/config.json" in capsys.readouterr().out

    @patch("vendored_install.download_deps", return_value=None)
    @patch("vendored_install.resolve_version", return_value=res("1.0.0"))
    @patch("vendored_install.check_install_sh")
    def test_name_already_registered_exits(self, mock_sh,
                                           mock_ver, mock_deps,
                                           make_config, capsys):
        make_config({"vendors": {"tool": {"repo": "other/tool"}}})
        with patch("vendored_install.download_and_run_install") as mock_dl:
            with pytest.raises(SystemExit) as exc_info:
                inst.install_new_vendor("owner/tool", "latest", "token")
        assert exc_info.value.code == 1
        mock_dl.assert_not_called()
        assert "Vendor 'tool' is already registered." in capsys.readouterr().out


class TestInstallExistingVendorCycle:
    def test_repo_already_in_chain_exits(self, tmp_repo, capsys):
        with pytest.raises(SystemExit) as exc_info:
            inst.install_existing_vendor("tool", SAMPLE_VENDOR, "latest",
                                         installing_set=["owner/app", "owner/tool"])
        assert exc_info.value.code == 1
        assert ("Circular dependency detected: owner/app -> owner/tool -> owner/tool"
                in capsys.readouterr().out)


# ── Tests: PR push failure ───────────────────────────────────────────────

class TestCreatePullRequestPushFailure:
    @patch("vendored_install.subprocess.run")
    def test_push_failure_exits_without_creating_pr(self, mock_run, make_config,
                                                    monkeypatch, capsys):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        def side_effect(cmd, **kwargs):
            if cmd[:2] == ["git", "diff"]:
                return MagicMock(returncode=1)
            if cmd[:2] == ["git", "push"]:
                return MagicMock(returncode=128, stdout="out\n",
                                 stderr="rejected\n")
            return MagicMock(returncode=0, stdout="", stderr="")
        mock_run.side_effect = side_effect

        results = [{"vendor": "tool", "old_version": "1.0.0",
                    "new_version": "2.0.0", "changed": True}]
        with pytest.raises(SystemExit) as exc_info:
            inst.create_pull_request(results)
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert "git push failed (exit 128):" in out
        assert "stderr: rejected" in out
        assert not any(c[0][0][:2] == ["gh", "pr"] for c in mock_run.call_args_list)


# ── Tests: migration no-op and bad legacy config ─────────────────────────

class TestMigrationEdgeCases:
    def test_migrate_config_empty_vendors_is_noop(self, tmp_repo, make_config):
        make_config({"vendors": {}, "other": 1})
        raw = {"vendors": {}, "other": 1}
        inst.migrate_config(raw)
        assert raw == {"vendors": {}, "other": 1}
        assert not (tmp_repo / ".vendored" / "configs").exists()

    def test_migrate_project_configs_without_configs_dir(self, tmp_repo):
        inst.migrate_project_configs()  # no configs/ — nothing to do
        assert not (tmp_repo / ".vendored" / "configs").exists()

    def test_migrate_project_configs_with_empty_configs_dir(self, tmp_repo):
        (tmp_repo / ".vendored" / "configs").mkdir()
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text('{"a": 1}')
        inst.migrate_project_configs()
        assert (tmp_repo / ".tool" / "config.json").is_file()

    def test_unparseable_legacy_config_skipped(self, tmp_repo, capsys):
        configs = tmp_repo / ".vendored" / "configs"
        configs.mkdir()
        (configs / "tool.json").write_text('{"keep": true}\n')
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text("{broken")

        inst.migrate_project_configs()
        assert json.loads((configs / "tool.json").read_text()) == {"keep": True}
        assert (tmp_repo / ".tool" / "config.json").read_text() == "{broken"
        assert "could not parse .tool/config.json, skipping" in capsys.readouterr().err


# ── Tests: main() CLI paths ──────────────────────────────────────────────

class TestMainCLIPaths:
    def test_list_flag_lists_without_target(self, tmp_repo, capsys):
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir()
        (manifests / "tool.version").write_text("1.0.0\n")
        with patch("sys.argv", ["install", "--list"]):
            inst.main()
        assert capsys.readouterr().out.strip() == "tool"

    def test_missing_target_is_usage_error(self, tmp_repo, capsys):
        with patch("sys.argv", ["install"]):
            with pytest.raises(SystemExit) as exc_info:
                inst.main()
        assert exc_info.value.code == 2
        assert "target is required (unless using --list)" in capsys.readouterr().err

    def test_all_with_no_vendors_exits_cleanly(self, make_config, capsys):
        make_config({"vendors": {}})
        with patch("sys.argv", ["install", "all"]):
            with pytest.raises(SystemExit) as exc_info:
                inst.main()
        assert exc_info.value.code == 0
        assert "No vendors configured" in capsys.readouterr().out

    @patch("vendored_install.create_pull_request")
    @patch("vendored_install.install_existing_vendor")
    def test_all_with_pr_opens_pr_for_results(self, mock_update, mock_pr,
                                              make_config, capsys):
        r = {"vendor": "tool", "old_version": "1.0.0",
             "new_version": "2.0.0", "changed": True}
        mock_update.return_value = r
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        with patch("sys.argv", ["install", "all", "--pr"]):
            inst.main()
        mock_pr.assert_called_once_with([r], regen_failure=None)

    @patch("vendored_install.install_existing_vendor")
    def test_main_merges_legacy_project_config(self, mock_update, tmp_repo,
                                               capsys):
        configs = tmp_repo / ".vendored" / "configs"
        configs.mkdir()
        (configs / "tool.json").write_text(json.dumps(SAMPLE_VENDOR))
        (tmp_repo / ".tool").mkdir()
        (tmp_repo / ".tool" / "config.json").write_text('{"prefix": "t"}')
        mock_update.return_value = {"vendor": "tool", "old_version": "1.0.0",
                                    "new_version": "1.0.0", "changed": False}
        with patch("sys.argv", ["install", "tool"]):
            inst.main()
        assert json.loads((configs / "tool.json").read_text())["prefix"] == "t"
        assert not (tmp_repo / ".tool").exists()
        mock_update.assert_called_once()


# ── Tests: registry refresh on update (gv-05c2.2) ─────────────────────────

OLD_CICD_REGISTRY = {
    "repo": "mangimangi/git-cicd",
    "install_branch": "chore/install-git-cicd",
    "protected": [".vendored/pkg/git-cicd/**"],
    "allowed": [".vendored/configs/git-cicd.json",
                ".github/workflows/git-cicd.yml"],
}

NEW_CICD_VENDOR = {
    "repo": "mangimangi/git-cicd",
    "install_branch": "chore/install-git-cicd",
    "protected": [".vendored/pkg/git-cicd/**"],
    "allowed": [".vendored/configs/git-cicd.json",
                ".github/workflows/git-cicd-*.yml"],
}

CICD_PROJECT_CONFIG = '{\n  "jobs": {"test": {"steps": ["ci/test.sh"]}},\n  "needs_nothing": ["*.md"]\n}\n'

NEW_CICD_FILES = [".vendored/pkg/git-cicd/git-cicd",
                  ".github/workflows/git-cicd-open.yml"]


def _setup_cicd_repo(tmp_repo, registry=None, config_text=CICD_PROJECT_CONFIG):
    configs = tmp_repo / ".vendored" / "configs"
    configs.mkdir(parents=True, exist_ok=True)
    (configs / "git-cicd.json").write_text(config_text)
    manifests = tmp_repo / ".vendored" / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    if registry is not None:
        (manifests / "git-cicd.registry").write_text(
            json.dumps(registry, indent=2) + "\n")
    (manifests / "git-cicd.files").write_text(
        ".vendored/pkg/git-cicd/git-cicd\n.github/workflows/git-cicd.yml\n")
    (manifests / "git-cicd.version").write_text("0.0.2\n")


def _fake_install_sh(tmp_repo, vendor_block=NEW_CICD_VENDOR, files=NEW_CICD_FILES,
                     where="config"):
    """Side effect standing in for git-cicd's install.sh."""
    def _run(*args, **kwargs):
        for f in files:
            p = tmp_repo / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# generated\n")
        old = tmp_repo / ".github" / "workflows" / "git-cicd.yml"
        if old.exists():
            old.unlink()
        if vendor_block is not None:
            if where == "config":
                path = tmp_repo / ".vendored" / "configs" / "git-cicd.json"
                raw = json.loads(path.read_text())
                raw["_vendor"] = vendor_block
                path.write_text(json.dumps(raw, indent=2) + "\n")
            elif where == "legacy":
                path = tmp_repo / ".vendored" / "config.json"
                path.write_text(json.dumps(
                    {"vendors": {"git-cicd": vendor_block}}, indent=2) + "\n")
            else:
                path = tmp_repo / ".vendored" / "manifests" / "git-cicd.registry"
                path.write_text(json.dumps(vendor_block, indent=2) + "\n")
        return list(files)
    return _run


def _upgrade(tmp_repo, registry, **fake_kwargs):
    with patch("vendored_install.download_deps", return_value=None), \
         patch("vendored_install.download_schema", return_value=None), \
         patch("vendored_install.resolve_version", return_value=res("0.0.4")), \
         patch("vendored_install.get_auth_token", return_value="token"), \
         patch("vendored_install.download_and_run_install",
               side_effect=_fake_install_sh(tmp_repo, **fake_kwargs)):
        return inst.install_existing_vendor("git-cicd", registry, "latest")


def _registry(tmp_repo):
    return json.loads((tmp_repo / ".vendored" / "manifests" /
                       "git-cicd.registry").read_text())


class TestRegistryRefresh:
    def test_upgrade_replaces_allowed_and_protected(self, tmp_repo, capsys):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        result = _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY))
        assert result["changed"] is True
        reg = _registry(tmp_repo)
        assert reg["allowed"] == NEW_CICD_VENDOR["allowed"]
        assert reg["protected"] == NEW_CICD_VENDOR["protected"]
        out = capsys.readouterr().out
        assert "allowed: .vendored/configs/git-cicd.json, .github/workflows/git-cicd-*.yml" in out
        assert "protected: .vendored/pkg/git-cicd/**" in out

    def test_project_config_untouched_byte_for_byte(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY))
        text = (tmp_repo / ".vendored" / "configs" / "git-cicd.json").read_text()
        assert text == CICD_PROJECT_CONFIG

    def test_repo_owned_fields_survive(self, tmp_repo):
        old = dict(OLD_CICD_REGISTRY, private=True, automerge=True,
                   dependency_mode="warn")
        _setup_cicd_repo(tmp_repo, old)
        shipped = dict(NEW_CICD_VENDOR, private=False, automerge=False)
        _upgrade(tmp_repo, dict(old), vendor_block=shipped)
        reg = _registry(tmp_repo)
        assert reg["private"] is True
        assert reg["automerge"] is True
        assert reg["dependency_mode"] == "warn"
        assert reg["allowed"] == NEW_CICD_VENDOR["allowed"]

    def test_repo_owned_field_not_taken_from_shipped(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY),
                 vendor_block=dict(NEW_CICD_VENDOR, private=True))
        assert "private" not in _registry(tmp_repo)

    def test_vendor_owned_field_removed_when_not_shipped(self, tmp_repo):
        old = dict(OLD_CICD_REGISTRY, support={"issues": "x"})
        _setup_cicd_repo(tmp_repo, old)
        shipped = {k: v for k, v in NEW_CICD_VENDOR.items() if k != "allowed"}
        _upgrade(tmp_repo, dict(old), vendor_block=shipped)
        reg = _registry(tmp_repo)
        assert "allowed" not in reg
        assert "support" not in reg

    def test_repo_falls_back_to_existing(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        shipped = {k: v for k, v in NEW_CICD_VENDOR.items() if k != "repo"}
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), vendor_block=shipped)
        assert _registry(tmp_repo)["repo"] == "mangimangi/git-cicd"

    def test_no_shipped_registry_keeps_existing(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        before = (tmp_repo / ".vendored" / "manifests" /
                  "git-cicd.registry").read_bytes()
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), vendor_block=None)
        after = (tmp_repo / ".vendored" / "manifests" /
                 "git-cicd.registry").read_bytes()
        assert after == before

    def test_no_shipped_registry_writes_flat_registry_out(self, tmp_repo):
        """A registry that lived only as flat config keys is kept."""
        flat = dict(OLD_CICD_REGISTRY, jobs={})
        _setup_cicd_repo(tmp_repo, None, config_text=json.dumps(flat))
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), vendor_block=None)
        assert _registry(tmp_repo) == OLD_CICD_REGISTRY
        raw = json.loads((tmp_repo / ".vendored" / "configs" /
                          "git-cicd.json").read_text())
        assert raw == {"jobs": {}}

    def test_leftover_vendor_block_is_not_shipped(self, tmp_repo):
        """An unchanged _vendor block left from an old add is not shipped."""
        stale = dict(NEW_CICD_VENDOR, allowed=["stale"])
        config = json.dumps({"_vendor": stale, "jobs": {}}, indent=2) + "\n"
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY, config_text=config)
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), vendor_block=None)
        assert _registry(tmp_repo) == OLD_CICD_REGISTRY
        raw = json.loads((tmp_repo / ".vendored" / "configs" /
                          "git-cicd.json").read_text())
        assert raw == {"jobs": {}}

    def test_vendor_block_without_registry_file_is_used(self, tmp_repo):
        config = json.dumps({"_vendor": NEW_CICD_VENDOR, "jobs": {}}) + "\n"
        _setup_cicd_repo(tmp_repo, None, config_text=config)
        _upgrade(tmp_repo, dict(NEW_CICD_VENDOR), vendor_block=None)
        assert _registry(tmp_repo) == NEW_CICD_VENDOR

    def test_shipped_in_legacy_config_json(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), where="legacy")
        assert _registry(tmp_repo)["allowed"] == NEW_CICD_VENDOR["allowed"]
        legacy = json.loads((tmp_repo / ".vendored" / "config.json").read_text())
        assert "vendors" not in legacy

    def test_legacy_entry_kept_when_other_vendors_remain(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        legacy = tmp_repo / ".vendored" / "config.json"
        legacy.write_text(json.dumps({"vendors": {"other": {"repo": "o/o"}}}))

        def _run(*a, **k):
            legacy.write_text(json.dumps({"vendors": {
                "other": {"repo": "o/o"}, "git-cicd": NEW_CICD_VENDOR}}))
            return None
        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("0.0.4")), \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.download_and_run_install", side_effect=_run):
            inst.install_existing_vendor("git-cicd", dict(OLD_CICD_REGISTRY),
                                         "latest")
        assert json.loads(legacy.read_text()) == {
            "vendors": {"other": {"repo": "o/o"}}}
        assert _registry(tmp_repo)["allowed"] == NEW_CICD_VENDOR["allowed"]

    def test_legacy_entry_already_there_is_left(self, tmp_repo):
        """An entry the repo already had in config.json is not removed."""
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        legacy = tmp_repo / ".vendored" / "config.json"
        legacy.write_text(json.dumps({"vendors": {"git-cicd": OLD_CICD_REGISTRY}}))
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), where="legacy")
        assert "git-cicd" in json.loads(legacy.read_text())["vendors"]

    def test_legacy_change_without_vendor_entry_ignored(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        legacy = tmp_repo / ".vendored" / "config.json"

        def _run(*a, **k):
            legacy.write_text(json.dumps({"vendors": {"other": {}}}))
            return None
        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("0.0.4")), \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.download_and_run_install", side_effect=_run):
            inst.install_existing_vendor("git-cicd", dict(OLD_CICD_REGISTRY),
                                         "latest")
        assert _registry(tmp_repo) == OLD_CICD_REGISTRY
        assert json.loads(legacy.read_text()) == {"vendors": {"other": {}}}

    def test_legacy_entry_without_per_vendor_config_left(self, tmp_repo):
        """Without configs/<vendor>.json the legacy entry is the registration."""
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True)
        legacy = tmp_repo / ".vendored" / "config.json"

        def _run(*a, **k):
            legacy.write_text(json.dumps({"vendors": {"git-cicd": NEW_CICD_VENDOR}}))
            return None
        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("0.0.4")), \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.download_and_run_install", side_effect=_run):
            inst.install_existing_vendor("git-cicd", dict(OLD_CICD_REGISTRY),
                                         "latest")
        assert "git-cicd" in json.loads(legacy.read_text())["vendors"]
        assert _registry(tmp_repo)["allowed"] == NEW_CICD_VENDOR["allowed"]

    def test_shipped_as_registry_file(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY), where="registry")
        assert _registry(tmp_repo)["allowed"] == NEW_CICD_VENDOR["allowed"]

    def test_new_key_added_by_install_sh_kept(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        path = tmp_repo / ".vendored" / "configs" / "git-cicd.json"

        def _run(*a, **k):
            raw = json.loads(path.read_text())
            raw["jobs"] = {"overwritten": True}
            raw["new_default"] = 1
            raw["_vendor"] = NEW_CICD_VENDOR
            path.write_text(json.dumps(raw))
            return None
        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("0.0.4")), \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.download_and_run_install", side_effect=_run):
            inst.install_existing_vendor("git-cicd", dict(OLD_CICD_REGISTRY),
                                         "latest")
        raw = json.loads(path.read_text())
        assert raw["jobs"] == {"test": {"steps": ["ci/test.sh"]}}
        assert raw["new_default"] == 1
        assert "_vendor" not in raw

    def test_config_created_by_install_sh_stripped(self, tmp_repo):
        manifests = tmp_repo / ".vendored" / "manifests"
        manifests.mkdir(parents=True)
        (manifests / "git-cicd.registry").write_text(json.dumps(OLD_CICD_REGISTRY))
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY),
                 vendor_block=None, files=[".vendored/pkg/git-cicd/git-cicd"])
        # install.sh wrote no config: nothing created
        assert not (tmp_repo / ".vendored" / "configs" / "git-cicd.json").exists()

        path = tmp_repo / ".vendored" / "configs" / "git-cicd.json"

        def _run(*a, **k):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"_vendor": NEW_CICD_VENDOR, "jobs": {}}))
            return None
        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("0.0.5")), \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.download_and_run_install", side_effect=_run):
            inst.install_existing_vendor("git-cicd", dict(OLD_CICD_REGISTRY),
                                         "latest")
        assert json.loads(path.read_text()) == {"jobs": {}}
        assert _registry(tmp_repo)["allowed"] == NEW_CICD_VENDOR["allowed"]

    def test_config_deleted_by_install_sh_restored(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        path = tmp_repo / ".vendored" / "configs" / "git-cicd.json"

        def _run(*a, **k):
            path.unlink()
            return None
        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("0.0.4")), \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.download_and_run_install", side_effect=_run):
            inst.install_existing_vendor("git-cicd", dict(OLD_CICD_REGISTRY),
                                         "latest")
        assert path.read_text() == CICD_PROJECT_CONFIG

    def test_manifest_replaced_by_new_install(self, tmp_repo):
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY))
        assert inst.read_manifest("git-cicd") == sorted(NEW_CICD_FILES)
        assert inst.read_manifest_version("git-cicd") == "0.0.4"

    def test_check_accepts_regenerated_workflow_after_upgrade(self, tmp_repo):
        """After the upgrade, a regenerated workflow committed from an
        ordinary branch passes templates/check (and failed before)."""
        import subprocess

        def git(*args):
            subprocess.run(["git", *args], check=True, capture_output=True,
                           cwd=tmp_repo)

        def run_check():
            env = {k: v for k, v in os.environ.items()
                   if k not in ("GITHUB_HEAD_REF", "GITHUB_BASE_REF",
                                "CICD_SOURCE_BRANCH")}
            return subprocess.run(
                [sys.executable, str(ROOT / "templates" / "check"),
                 "--base", "main"],
                capture_output=True, text=True, cwd=tmp_repo, env=env)

        git("init", "-q", "-b", "main")
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "t")
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        # The old manifest already lists the new workflow (as medici's did).
        (tmp_repo / ".vendored" / "manifests" / "git-cicd.files").write_text(
            "\n".join(NEW_CICD_FILES) + "\n")
        git("add", "-A")
        git("commit", "-qm", "base")

        # Before the refresh: the regenerated workflow is rejected.
        git("checkout", "-qb", "feature/regen")
        wf = tmp_repo / ".github" / "workflows" / "git-cicd-open.yml"
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text("# regenerated\n")
        git("add", "-A")
        git("commit", "-qm", "regen")
        assert run_check().returncode == 1
        git("checkout", "-q", "main")
        git("branch", "-qD", "feature/regen")

        # Upgrade on main (as the merged install PR would).
        _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY))
        git("add", "-A")
        git("commit", "-qm", "install git-cicd v0.0.4")

        git("checkout", "-qb", "feature/regen")
        wf.write_text("# regenerated again\n")
        git("add", "-A")
        git("commit", "-qm", "regen")
        result = run_check()
        assert result.returncode == 0, result.stdout + result.stderr


class TestInstallBranchFromBeforeTheUpdate:
    """The pull request branch is named from the registry as it was before
    the update, which is what .vendored/check reads at the base (gv-38d8.6)."""

    MOVED = dict(NEW_CICD_VENDOR, install_branch="chore/update-git-cicd")

    @staticmethod
    def _git(tmp_repo, *args):
        import subprocess
        subprocess.run(["git", "-c", "user.name=t",
                        "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args],
                       check=True, capture_output=True, cwd=tmp_repo)

    def _run_check(self, tmp_repo):
        import subprocess
        env = {k: v for k, v in os.environ.items()
               if k not in ("GITHUB_HEAD_REF", "GITHUB_BASE_REF",
                            "CICD_SOURCE_BRANCH")}
        return subprocess.run(
            [sys.executable, str(ROOT / "templates" / "check"),
             "--base", "main"],
            capture_output=True, text=True, cwd=tmp_repo, env=env)

    def _base(self, tmp_repo):
        self._git(tmp_repo, "init", "-q", "-b", "main")
        _setup_cicd_repo(tmp_repo, OLD_CICD_REGISTRY)
        (tmp_repo / ".vendored/manifests/git-cicd.post-installed").write_text(
            "0.0.2\n")
        self._git(tmp_repo, "add", "-A")
        self._git(tmp_repo, "commit", "-qm", "base")

    @pytest.mark.parametrize("shipped", [NEW_CICD_VENDOR, MOVED],
                             ids=["same-branch", "moved-branch"])
    def test_update_rewriting_the_registry_is_clean_on_its_branch(
            self, tmp_repo, shipped):
        self._base(tmp_repo)
        result = _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY),
                          vendor_block=shipped)
        (tmp_repo / ".vendored/manifests/git-cicd.post-installed").write_text(
            "0.0.4\n")
        assert _registry(tmp_repo)["install_branch"] == \
            shipped["install_branch"]
        assert _registry(tmp_repo)["allowed"] == shipped["allowed"]
        meta = inst.get_pr_metadata([result])
        assert meta["branch"] == "chore/install-git-cicd-v0.0.4"
        self._git(tmp_repo, "checkout", "-qb", meta["branch"])
        self._git(tmp_repo, "add", "-A")
        self._git(tmp_repo, "commit", "-qm", meta["title"])
        check = self._run_check(tmp_repo)
        assert check.returncode == 0, check.stdout + check.stderr

    def test_github_output_names_the_branch_from_before(
            self, tmp_repo, monkeypatch):
        self._base(tmp_repo)
        output = tmp_repo / "github-output"
        monkeypatch.setenv("GITHUB_OUTPUT", str(output))
        result = _upgrade(tmp_repo, dict(OLD_CICD_REGISTRY),
                          vendor_block=self.MOVED)
        inst.output_result(result)
        assert "install_branch=chore/install-git-cicd\n" in output.read_text()

    def test_new_vendor_uses_the_registry_on_disk(self):
        vendors = {"x": {"install_branch": "chore/get-x"}}
        assert inst.install_branch_for({"vendor": "x"}, vendors) == \
            "chore/get-x"
        assert inst.install_branch_for({"vendor": "y"}, vendors) == \
            "chore/install-y"


# ── Tests: workflow files in --pr mode (gv-05c2.3) ───────────────────────

PAT = "ghp_secretTOKENvalue123"
WF_FILES = [".github/workflows/git-cicd-merge.yml",
            ".github/workflows/git-cicd-open.yml"]


class TestPullRequestWorkflowFiles:
    """create_pull_request carries workflow files when pushed with VENDOR_PAT."""

    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "gh-token")
        monkeypatch.delenv("VENDOR_PAT", raising=False)

    def _mock(self, push_results=None, workflow_files=WF_FILES,
              only_workflows=False):
        """subprocess.run stand-in tracking what is staged."""
        state = {"workflows_staged": True, "pushes": list(push_results or [])}

        def side_effect(cmd, **kwargs):
            if cmd[:2] == ["git", "diff"] and "--name-only" in cmd:
                return MagicMock(returncode=0,
                                 stdout="\n".join(workflow_files) + "\n")
            if cmd[:2] == ["git", "diff"]:
                # --cached --quiet: 1 = something staged
                other = not only_workflows
                staged = other or state["workflows_staged"]
                return MagicMock(returncode=1 if staged else 0)
            if cmd[:2] == ["git", "reset"] and ".github/workflows/" in cmd:
                state["workflows_staged"] = False
                return MagicMock(returncode=0)
            if "push" in cmd:
                if state["pushes"]:
                    return state["pushes"].pop(0)
                return MagicMock(returncode=0, stdout="", stderr="")
            if cmd[:3] == ["gh", "pr", "create"]:
                return MagicMock(returncode=0,
                                 stdout="https://github.com/o/r/pull/9\n",
                                 stderr="")
            return MagicMock(returncode=0, stdout="", stderr="")
        return side_effect

    def _calls(self, mock_run):
        return [c[0][0] for c in mock_run.call_args_list]

    def _body(self, mock_run):
        create = [c for c in self._calls(mock_run) if c[:3] == ["gh", "pr", "create"]]
        assert len(create) == 1
        return create[0][create[0].index("--body") + 1]

    def _results(self, vendor="git-cicd"):
        return [{"vendor": vendor, "old_version": "0.0.2",
                 "new_version": "0.0.4", "changed": True}]

    @patch("vendored_install.subprocess.run")
    def test_vendor_pat_keeps_workflow_files(self, mock_run, make_config,
                                             monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", PAT)
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        mock_run.side_effect = self._mock()

        assert inst.create_pull_request(self._results()) == \
            "https://github.com/o/r/pull/9"
        calls = self._calls(mock_run)
        assert not [c for c in calls if c[:2] == ["git", "reset"]]
        push = [c for c in mock_run.call_args_list if "push" in c[0][0]
                and "get-url" not in c[0][0]]
        assert len(push) == 1
        header = inst._auth_header(PAT)
        assert push[0][0][0] == ["git", "push", "--force-with-lease", "-u",
                                 "origin", "chore/install-git-cicd-v0.0.4"]
        env = push[0][1]["env"]
        key = "http.https://github.com/.extraHeader"
        assert [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"])
                for i in range(int(env["GIT_CONFIG_COUNT"]))][-2:] == \
            [(key, ""), (key, header)]
        assert "Workflow files not included" not in self._body(mock_run)
        out = capsys.readouterr()
        assert PAT not in out.out + out.err

    @patch("vendored_install.subprocess.run")
    def test_write_token_pushes_without_workflow_files(self, mock_run,
                                                       make_config,
                                                       monkeypatch):
        """gv-27ec: every push uses the write token, workflows or not.

        A push with the checkout's GITHUB_TOKEN to an install branch whose
        pull request already exists is made as github-actions[bot] and
        starts no checks on the new head.
        """
        monkeypatch.setenv("CICD_WRITE_TOKEN", PAT)
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock(workflow_files=[])

        inst.create_pull_request(self._results("tool"))
        push = [c for c in mock_run.call_args_list if "push" in c[0][0]
                and "get-url" not in c[0][0]]
        assert len(push) == 1
        env = push[0][1]["env"]
        assert env is not None
        values = [env[f"GIT_CONFIG_VALUE_{i}"]
                  for i in range(int(env["GIT_CONFIG_COUNT"]))]
        assert values[-1] == inst._auth_header(PAT)

    @patch("vendored_install.subprocess.run")
    def test_without_write_token_pushes_with_the_checkout(self, mock_run,
                                                          make_config,
                                                          monkeypatch):
        monkeypatch.delenv("CICD_WRITE_TOKEN", raising=False)
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock(workflow_files=[])

        inst.create_pull_request(self._results("tool"))
        push = [c for c in mock_run.call_args_list if "push" in c[0][0]
                and "get-url" not in c[0][0]]
        assert len(push) == 1
        assert push[0][1]["env"] is None

    def test_auth_header_is_basic_x_access_token(self):
        import base64
        header = inst._auth_header(PAT)
        assert header.startswith("AUTHORIZATION: basic ")
        assert base64.b64decode(header.split()[-1]).decode() == \
            f"x-access-token:{PAT}"

    @patch("vendored_install.subprocess.run")
    def test_without_vendor_pat_unstages_and_lists_git_cicd(self, mock_run,
                                                           make_config):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        mock_run.side_effect = self._mock()

        inst.create_pull_request(self._results())
        calls = self._calls(mock_run)
        assert ["git", "reset", "HEAD", "--", ".github/workflows/"] in calls
        push = [c for c in calls if "push" in c]
        assert push == [["git", "push", "--force-with-lease", "-u", "origin",
                         "chore/install-git-cicd-v0.0.4"]]
        body = self._body(mock_run)
        assert "### Workflow files not included" in body
        for path in WF_FILES:
            assert f"- `{path}`" in body
        assert "`.vendored/pkg/git-cicd/git-cicd generate`" in body

    @patch("vendored_install.subprocess.run")
    def test_without_vendor_pat_generic_instruction(self, mock_run, make_config):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        mock_run.side_effect = self._mock(
            workflow_files=[".github/workflows/tool.yml"])

        inst.create_pull_request(self._results("tool"))
        body = self._body(mock_run)
        assert "- `.github/workflows/tool.yml`" in body
        assert "`python3 .vendored/install tool --force`" in body
        assert "git-cicd generate" not in body

    @patch("vendored_install.subprocess.run")
    def test_multi_vendor_note_names_the_owner(self, mock_run, make_config,
                                               tmp_repo):
        make_config({"vendors": {
            "tool": SAMPLE_VENDOR,
            "other": dict(SAMPLE_VENDOR, install_branch="chore/install-other")}})
        inst.write_manifest("tool", [".github/workflows/tool.yml"])
        mock_run.side_effect = self._mock(
            workflow_files=[".github/workflows/tool.yml"])
        results = self._results("tool") + self._results("other")

        inst.create_pull_request(results)
        body = self._body(mock_run)
        assert "install tool --force" in body
        assert "install other --force" not in body

    @patch("vendored_install.subprocess.run")
    def test_refused_workflow_push_retries_without_them(self, mock_run,
                                                        make_config,
                                                        monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", PAT)
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        refused = MagicMock(
            returncode=1, stdout="",
            stderr=("! [remote rejected] (refusing to allow a Personal Access "
                    f"Token to create or update workflow without `workflow` scope) {PAT}"))
        mock_run.side_effect = self._mock(push_results=[refused])

        assert inst.create_pull_request(self._results()) == \
            "https://github.com/o/r/pull/9"
        calls = self._calls(mock_run)
        assert ["git", "reset", "--soft", "HEAD~1"] in calls
        assert ["git", "reset", "HEAD", "--", ".github/workflows/"] in calls
        commits = [c for c in calls if c[:2] == ["git", "commit"]]
        assert len(commits) == 2
        push = [c for c in calls if "push" in c]
        assert len(push) == 2
        assert push[1] == ["git", "push", "--force-with-lease", "-u", "origin",
                           "chore/install-git-cicd-v0.0.4"]
        # The retry, without the workflow files, is made with the token too.
        retry = [c for c in mock_run.call_args_list
                 if c[0][0][:2] == ["git", "push"]][1]
        env = retry[1]["env"]
        assert env[f"GIT_CONFIG_VALUE_{int(env['GIT_CONFIG_COUNT']) - 1}"] \
            == inst._auth_header(PAT)
        body = self._body(mock_run)
        assert "### Workflow files not included" in body
        assert "git-cicd generate" in body
        out = capsys.readouterr()
        assert "retrying without them" in out.out
        assert PAT not in out.out + out.err

    @patch("vendored_install.subprocess.run")
    def test_refused_with_only_workflow_changes_creates_no_pr(
            self, mock_run, make_config, monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", PAT)
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        refused = MagicMock(returncode=1, stdout="",
                            stderr="refusing to allow ... workflow")
        mock_run.side_effect = self._mock(push_results=[refused],
                                          only_workflows=True)

        assert inst.create_pull_request(self._results()) is None
        calls = self._calls(mock_run)
        assert not [c for c in calls if c[:3] == ["gh", "pr", "create"]]
        out = capsys.readouterr().out
        assert "Only workflow files changed" in out
        assert WF_FILES[0] in out

    @patch("vendored_install.subprocess.run")
    def test_only_workflow_changes_without_pat_says_so(self, mock_run,
                                                       make_config, capsys):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        mock_run.side_effect = self._mock(only_workflows=True)

        assert inst.create_pull_request(self._results()) is None
        out = capsys.readouterr().out
        assert "No changes to commit" in out
        assert "left out" in out and WF_FILES[1] in out

    @patch("vendored_install.subprocess.run")
    def test_retry_push_failure_exits(self, mock_run, make_config, monkeypatch,
                                      capsys):
        monkeypatch.setenv("VENDOR_PAT", PAT)
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        refused = MagicMock(returncode=1, stdout="", stderr="workflow scope")
        broken = MagicMock(returncode=1, stdout="", stderr="network down")
        mock_run.side_effect = self._mock(push_results=[refused, broken])

        with pytest.raises(SystemExit) as exc:
            inst.create_pull_request(self._results())
        assert exc.value.code == 1
        assert "network down" in capsys.readouterr().out

    @patch("vendored_install.subprocess.run")
    def test_other_push_failure_exits_and_scrubs_token(self, mock_run,
                                                       make_config,
                                                       monkeypatch, capsys):
        monkeypatch.setenv("VENDOR_PAT", PAT)
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        header = inst._auth_header(PAT).split()[-1]
        denied = MagicMock(returncode=128, stdout=f"x {header}",
                           stderr=f"remote: Permission denied for {PAT}")
        mock_run.side_effect = self._mock(push_results=[denied])

        with pytest.raises(SystemExit) as exc:
            inst.create_pull_request(self._results())
        assert exc.value.code == 1
        calls = self._calls(mock_run)
        assert len([c for c in calls if "push" in c]) == 1
        assert not [c for c in calls if c[:3] == ["gh", "pr", "create"]]
        out = capsys.readouterr()
        assert PAT not in out.out + out.err
        assert header not in out.out + out.err
        assert "Permission denied for ***" in out.out

    @patch("vendored_install.subprocess.run")
    def test_vendor_pat_without_workflow_changes_pushes_as_before(
            self, mock_run, make_config, monkeypatch):
        """VENDOR_PAT is only used for the push when workflow files changed."""
        monkeypatch.setenv("VENDOR_PAT", PAT)
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        mock_run.side_effect = self._mock(workflow_files=[])

        inst.create_pull_request(self._results())
        push = [c for c in self._calls(mock_run) if "push" in c]
        assert push == [["git", "push", "--force-with-lease", "-u", "origin",
                         "chore/install-git-cicd-v0.0.4"]]
        assert "Workflow files" not in self._body(mock_run)


# ── Tests: forgiving vendor argument (gv-05c2.4) ─────────────────────────

CICD_RESULT = {"vendor": "git-cicd", "old_version": "0.0.2",
               "new_version": "0.0.4", "changed": True}


class TestVendorArgument:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        for var in ("VENDORED_VENDOR", "VENDORED_VERSION", "VENDORED_PRIVATE"):
            monkeypatch.delenv(var, raising=False)

    def _run(self, argv):
        with patch("sys.argv", ["install", *argv]), \
             patch("vendored_install.install_existing_vendor",
                   return_value=dict(CICD_RESULT)) as update, \
             patch("vendored_install.install_new_vendor",
                   return_value=dict(CICD_RESULT)) as add, \
             patch("vendored_install.get_auth_token", return_value="t"), \
             patch("vendored_install.output_result"), \
             patch("vendored_install.subprocess.run") as run:
            inst.main()
        return update, add, run

    def test_padded_owner_repo_of_registered_vendor_updates(self, make_config,
                                                            capsys):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        update, add, _ = self._run([" mangimangi/git-cicd "])
        add.assert_not_called()
        update.assert_called_once()
        args, kwargs = update.call_args
        assert args[0] == "git-cicd"
        assert args[2] == "latest"
        assert "registered as vendor 'git-cicd'; updating it" in \
            capsys.readouterr().out

    def test_owner_repo_of_registered_vendor_updates(self, make_config):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        update, add, _ = self._run(["mangimangi/git-cicd", "--version", "0.0.4",
                                    "--force", "--deps", "install"])
        add.assert_not_called()
        args, kwargs = update.call_args
        assert args == ("git-cicd", NEW_CICD_VENDOR, "0.0.4", True)
        assert kwargs == {"deps_mode": "install", "allow_labelled": False}

    def test_owner_repo_registered_under_other_name_updates(self, make_config):
        make_config({"vendors": {"cicd": NEW_CICD_VENDOR}})
        update, add, _ = self._run(["mangimangi/git-cicd"])
        assert update.call_args[0][0] == "cicd"
        add.assert_not_called()

    def test_unregistered_owner_repo_adds(self, make_config):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        update, add, _ = self._run([" owner/new-tool", "--name", " nt "])
        update.assert_not_called()
        args, kwargs = add.call_args
        assert args[0] == "owner/new-tool"
        assert args[3] == "nt"

    def test_basename_registered_for_other_repo_fails(self, make_config, capsys):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        with pytest.raises(SystemExit) as exc:
            self._run(["someone/git-cicd"])
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "mangimangi/git-cicd" in out and "someone/git-cicd" in out

    def test_name_registered_for_other_repo_fails(self, make_config, capsys):
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        with pytest.raises(SystemExit):
            self._run(["owner/other", "--name", "tool"])
        out = capsys.readouterr().out
        assert "owner/tool" in out and "owner/other" in out

    def test_env_form(self, make_config, monkeypatch):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        monkeypatch.setenv("VENDORED_VENDOR", "git-cicd ")
        monkeypatch.setenv("VENDORED_VERSION", " 1.2.3")
        monkeypatch.setenv("VENDORED_PRIVATE", "true")
        update, add, _ = self._run([])
        args, _ = update.call_args
        assert args[0] == "git-cicd"
        assert args[2] == "1.2.3"

    def test_env_private_adds_with_private(self, make_config, monkeypatch):
        make_config({"vendors": {}})
        monkeypatch.setenv("VENDORED_VENDOR", "owner/tool")
        monkeypatch.setenv("VENDORED_PRIVATE", "Yes")
        _, add, _ = self._run([])
        assert add.call_args[1]["private"] is True

    @pytest.mark.parametrize("value", ["false", "0", "no", ""])
    def test_env_private_false_values(self, make_config, monkeypatch, value):
        make_config({"vendors": {}})
        monkeypatch.setenv("VENDORED_VENDOR", "owner/tool")
        monkeypatch.setenv("VENDORED_PRIVATE", value)
        _, add, _ = self._run([])
        assert add.call_args[1]["private"] is False

    def test_env_private_invalid_fails(self, make_config, monkeypatch, capsys):
        make_config({"vendors": {}})
        monkeypatch.setenv("VENDORED_VENDOR", "owner/tool")
        monkeypatch.setenv("VENDORED_PRIVATE", "maybe")
        with pytest.raises(SystemExit) as exc:
            self._run([])
        assert exc.value.code == 1
        assert "VENDORED_PRIVATE 'maybe'" in capsys.readouterr().out

    def test_args_override_env(self, make_config, monkeypatch):
        make_config({"vendors": {
            "git-cicd": NEW_CICD_VENDOR, "tool": SAMPLE_VENDOR}})
        monkeypatch.setenv("VENDORED_VENDOR", "git-cicd")
        monkeypatch.setenv("VENDORED_VERSION", "1.2.3")
        update, _, _ = self._run(["tool", "--version=2.0.0"])
        args, _ = update.call_args
        assert args[0] == "tool"
        assert args[2] == "2.0.0"

    def test_empty_env_version_means_latest(self, make_config, monkeypatch):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        monkeypatch.setenv("VENDORED_VERSION", "")
        update, _, _ = self._run(["git-cicd", "--version", "  "])
        assert update.call_args[0][2] == "latest"

    def test_no_target_anywhere_errors(self, make_config, capsys):
        make_config({"vendors": {}})
        with pytest.raises(SystemExit) as exc:
            self._run([])
        assert exc.value.code == 2
        assert "VENDORED_VENDOR" in capsys.readouterr().err

    @pytest.mark.parametrize("target, problem", [
        ("   ", "it is empty"),
        ("mangimangi/ git-cicd", "it contains whitespace"),
        ("git cicd", "it contains whitespace"),
        ("a/b/c", "exactly one '/'"),
        ("/repo", "owner part"),
        ("owner/", "repo part"),
    ])
    def test_malformed_targets_fail_before_network(self, make_config, capsys,
                                                   target, problem):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        with pytest.raises(SystemExit) as exc:
            update, add, run = self._run([target])
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert f"Invalid vendor argument {target!r}" in out
        assert problem in out
        assert "<vendor>" in out and "owner/repo" in out and "all" in out
        assert "GH_TOKEN" not in out

    def test_malformed_target_makes_no_gh_call(self, make_config):
        make_config({"vendors": {}})
        with patch("sys.argv", ["install", "owner/"]), \
             patch("vendored_install.subprocess.run") as run:
            with pytest.raises(SystemExit):
                inst.main()
        run.assert_not_called()

    def test_env_target_validated(self, make_config, monkeypatch, capsys):
        make_config({"vendors": {}})
        monkeypatch.setenv("VENDORED_VENDOR", "")
        with pytest.raises(SystemExit):
            self._run([])
        assert "Invalid vendor argument ''" in capsys.readouterr().out

    def test_list_unaffected_by_env(self, make_config, monkeypatch, capsys):
        make_config({"vendors": {}})
        monkeypatch.setenv("VENDORED_VENDOR", "bad target")
        with patch("sys.argv", ["install", "--list"]):
            inst.main()
        assert "Invalid" not in capsys.readouterr().out

    def test_unknown_vendor_lists_registered(self, make_config, capsys):
        make_config({"vendors": {"git-cicd": NEW_CICD_VENDOR}})
        with pytest.raises(SystemExit):
            self._run([" nope "])
        out = capsys.readouterr().out
        assert "Unknown vendor: nope" in out
        assert "Registered vendors: git-cicd" in out


# ── Tests: write and read tokens (gv-274f) ────────────────────────────────

class TestTokenNames:
    """CICD_WRITE_TOKEN proposes changes, CICD_READ_TOKEN reads private
    vendors; the deprecated VENDOR_PAT is read when the new names are unset."""

    @pytest.mark.parametrize("env, expected", [
        ({"CICD_READ_TOKEN": "r", "CICD_WRITE_TOKEN": "w", "VENDOR_PAT": "o"}, "r"),
        ({"CICD_WRITE_TOKEN": "w", "VENDOR_PAT": "o"}, "w"),
        ({"CICD_READ_TOKEN": "", "CICD_WRITE_TOKEN": "w", "VENDOR_PAT": "o"}, "w"),
        ({"VENDOR_PAT": "o"}, "o"),
        ({"CICD_READ_TOKEN": "", "CICD_WRITE_TOKEN": "", "VENDOR_PAT": "o"}, "o"),
        ({"CICD_READ_TOKEN": "r"}, "r"),
    ], ids=["read-first", "write-second", "empty-read", "old-last",
            "empty-new", "read-alone"])
    def test_private_vendor_read_order(self, monkeypatch, env, expected):
        monkeypatch.setenv("GITHUB_TOKEN", "workflow-token")
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        assert inst.read_token() == expected
        assert inst.get_auth_token(PRIVATE_VENDOR) == expected
        assert inst.get_auth_token(private=True) == expected

    def test_read_token_is_not_a_write_token(self, monkeypatch):
        monkeypatch.setenv("CICD_READ_TOKEN", "r")
        assert inst.write_token() == ""

    @pytest.mark.parametrize("env, expected", [
        ({"CICD_WRITE_TOKEN": "w", "VENDOR_PAT": "o"}, "w"),
        ({"VENDOR_PAT": "o"}, "o"),
        ({"CICD_WRITE_TOKEN": "", "VENDOR_PAT": "o"}, "o"),
        ({}, ""),
    ], ids=["new-name", "old-name", "empty-new", "none"])
    def test_write_token_order(self, monkeypatch, env, expected):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        assert inst.write_token() == expected

    def test_missing_private_token_names_new_secrets(self, capsys):
        with pytest.raises(SystemExit) as exc:
            inst.get_auth_token(PRIVATE_VENDOR)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "CICD_READ_TOKEN" in out and "CICD_WRITE_TOKEN" in out
        assert "VENDOR_PAT" not in out


class TestPullRequestWriteToken:
    """The push (with workflow files), the PR and auto-merge use
    CICD_WRITE_TOKEN, and VENDOR_PAT when only it is set."""

    WRITE = "fake-cicd-write-token-123"
    OLD = "fake-old-vendor-pat-456"

    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch, make_config):
        monkeypatch.setenv("GITHUB_TOKEN", "workflow-token")
        monkeypatch.setenv("GH_TOKEN", "caller-token")
        make_config({"vendors": {
            "git-cicd": dict(NEW_CICD_VENDOR, automerge=True)}})

    @staticmethod
    def _mock(cmd, **kwargs):
        if cmd[:2] == ["git", "diff"] and "--name-only" in cmd:
            return MagicMock(returncode=0, stdout="\n".join(WF_FILES) + "\n")
        if cmd[:2] == ["git", "diff"]:
            return MagicMock(returncode=1)
        if cmd[:3] == ["gh", "pr", "create"]:
            return MagicMock(returncode=0,
                             stdout="https://github.com/o/r/pull/5\n",
                             stderr="")
        return MagicMock(returncode=0, stdout="", stderr="")

    def _run(self, mock_run, capsys):
        mock_run.side_effect = self._mock
        results = [{"vendor": "git-cicd", "old_version": "0.0.2",
                    "new_version": "0.0.4", "changed": True}]
        assert inst.create_pull_request(results) == \
            "https://github.com/o/r/pull/5"
        calls = mock_run.call_args_list
        push = [c for c in calls if "push" in c[0][0]
                and "get-url" not in c[0][0]]
        create = [c for c in calls if c[0][0][:3] == ["gh", "pr", "create"]]
        merge = [c for c in calls if c[0][0][:3] == ["gh", "pr", "merge"]]
        assert len(push) == 1 and len(create) == 1 and len(merge) == 1
        out = capsys.readouterr()
        return push[0], create[0], merge[0], out.out + out.err

    @pytest.mark.parametrize("env, expected", [
        ({"CICD_WRITE_TOKEN": WRITE}, WRITE),
        ({"CICD_WRITE_TOKEN": WRITE, "VENDOR_PAT": OLD}, WRITE),
        ({"VENDOR_PAT": OLD}, OLD),
        ({"CICD_WRITE_TOKEN": "", "VENDOR_PAT": OLD}, OLD),
    ], ids=["write-token", "write-over-old", "old-alone", "empty-write"])
    @patch("vendored_install.subprocess.run")
    def test_push_pr_and_automerge_use_write_token(
            self, mock_run, monkeypatch, capsys, env, expected):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        push, create, merge, out = self._run(mock_run, capsys)
        header = inst._auth_header(expected)
        assert push[0][0] == ["git", "push", "--force-with-lease", "-u",
                              "origin", "chore/install-git-cicd-v0.0.4"]
        env = push[1]["env"]
        last = int(env["GIT_CONFIG_COUNT"]) - 1
        assert env[f"GIT_CONFIG_VALUE_{last}"] == header
        assert env[f"GIT_CONFIG_VALUE_{last - 1}"] == ""
        assert create[1]["env"]["GH_TOKEN"] == expected
        assert merge[1]["env"]["GH_TOKEN"] == expected
        cmd = create[0][0]
        assert "no checks will run" not in cmd[cmd.index("--body") + 1]
        assert self.WRITE not in out and self.OLD not in out

    @patch("vendored_install.subprocess.run")
    def test_read_token_does_not_open_the_pr(self, mock_run, monkeypatch,
                                             capsys):
        monkeypatch.setenv("CICD_READ_TOKEN", "fake-read-token")
        push, create, merge, out = self._run(mock_run, capsys)
        assert push[0][0][:2] == ["git", "push"]
        assert push[1]["env"] is None
        assert create[1]["env"]["GH_TOKEN"] == "workflow-token"
        assert merge[1]["env"]["GH_TOKEN"] == "workflow-token"
        assert "fake-read-token" not in out

    def test_workflow_files_note_names_write_token(self):
        note = inst.workflow_files_note(
            [{"vendor": "git-cicd", "changed": True}], WF_FILES)
        assert "`CICD_WRITE_TOKEN`" in note
        assert "VENDOR_PAT" not in note


class TestRequireWriteTokenInCI:
    """--pr under CI without a write token fails before anything changes."""

    def test_ci_without_write_token_fails_with_message(self, monkeypatch,
                                                      capsys):
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv("GITHUB_TOKEN", "fake-gt-value-789")
        monkeypatch.setenv("CICD_READ_TOKEN", "fake-read-token")
        with pytest.raises(SystemExit) as exc:
            inst.require_write_token_in_ci()
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "CICD_WRITE_TOKEN" in out
        assert "declare it in the git-cicd job" in out
        assert "--allow-workflow-token" in out
        assert "VENDOR_PAT" not in out
        assert "fake-gt-value-789" not in out and "fake-read-token" not in out

    @pytest.mark.parametrize("name", ["CICD_WRITE_TOKEN", "VENDOR_PAT"])
    def test_ci_with_write_token_passes(self, monkeypatch, name):
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv(name, "fake-token")
        inst.require_write_token_in_ci()

    def test_ci_with_flag_passes(self, monkeypatch):
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        inst.require_write_token_in_ci(allow_workflow_token=True)

    def test_outside_ci_passes(self, monkeypatch):
        inst.require_write_token_in_ci()
        monkeypatch.setenv("GITHUB_ACTIONS", "")
        inst.require_write_token_in_ci()

    @patch("vendored_install.subprocess.run")
    @patch("vendored_install.install_existing_vendor")
    def test_main_pr_in_ci_fails_before_changing_anything(
            self, mock_install, mock_run, tmp_repo, monkeypatch, capsys):
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv("GITHUB_TOKEN", "workflow-token")
        # A monolithic config.json would be migrated (files written) by main.
        config = {"vendors": {"tool": SAMPLE_VENDOR}}
        config_path = tmp_repo / ".vendored" / "config.json"
        config_path.write_text(json.dumps(config, indent=2) + "\n")
        before = sorted(p.relative_to(tmp_repo).as_posix()
                        for p in tmp_repo.rglob("*"))

        with patch("sys.argv", ["install", "tool", "--pr"]):
            with pytest.raises(SystemExit) as exc:
                inst.main()
        assert exc.value.code == 1
        mock_install.assert_not_called()
        mock_run.assert_not_called()
        after = sorted(p.relative_to(tmp_repo).as_posix()
                       for p in tmp_repo.rglob("*"))
        assert after == before
        assert json.loads(config_path.read_text()) == config
        out = capsys.readouterr().out
        assert out.startswith("::error::--pr needs a CICD_WRITE_TOKEN secret "
                              "in CI: without it the pull request would be "
                              "opened with the workflow's own token")
        assert "pass --allow-workflow-token. Nothing was changed." in out
        assert "GIT_DEPS_OVERRIDES" not in out

    @pytest.mark.parametrize("argv, env", [
        (["install", "tool", "--pr", "--allow-workflow-token"],
         {"GITHUB_ACTIONS": "true"}),
        (["install", "tool", "--pr"], {}),
        (["install", "tool", "--pr"],
         {"GITHUB_ACTIONS": "true", "CICD_WRITE_TOKEN": "fake-write"}),
    ], ids=["ci-with-flag", "outside-ci", "ci-with-write-token"])
    @patch("vendored_install.create_pull_request")
    @patch("vendored_install.output_result")
    @patch("vendored_install.install_existing_vendor")
    def test_main_pr_proceeds_as_before(self, mock_install, mock_output,
                                        mock_pr, make_config, monkeypatch,
                                        argv, env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        result = {"vendor": "tool", "old_version": "1.0.0",
                  "new_version": "2.0.0", "changed": True}
        mock_install.return_value = result
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})

        with patch("sys.argv", argv):
            inst.main()
        mock_install.assert_called_once()
        mock_pr.assert_called_once_with([result], regen_failure=None)

    @patch("vendored_install.install_existing_vendor")
    @patch("vendored_install.output_result")
    def test_main_without_pr_in_ci_is_unchanged(self, mock_output,
                                                mock_install, make_config,
                                                monkeypatch):
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        mock_install.return_value = {"vendor": "tool", "old_version": "1.0.0",
                                     "new_version": "2.0.0", "changed": True}
        make_config({"vendors": {"tool": SAMPLE_VENDOR}})
        with patch("sys.argv", ["install", "tool"]):
            inst.main()
        mock_install.assert_called_once()


# ── Tests: a config that is not a vendor's (gv-2668) ──────────────────────

JOB_CONFIG_TEXT = ('{\n  "jobs": {"test": {"steps": ["ci/test.sh"]}},\n'
                   '  "inputs": {"vendor": "all"}\n}\n')


def _repo_with_own_config(tmp_repo):
    """configs/ with one registered vendor (tool) and the repo's own config."""
    configs = tmp_repo / ".vendored" / "configs"
    configs.mkdir(parents=True, exist_ok=True)
    (configs / "tool.json").write_text('{"prefix": "t"}\n')
    (configs / "git-cicd.json").write_text(JOB_CONFIG_TEXT)
    manifests = tmp_repo / ".vendored" / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    (manifests / "tool.registry").write_text(json.dumps(SAMPLE_VENDOR) + "\n")
    (manifests / "tool.version").write_text("1.0.0\n")
    return configs / "git-cicd.json"


class TestUnregisteredConfig:
    def test_extract_returns_none_without_registry_or_repo(self, tmp_repo):
        assert inst._extract_vendor_registry({"jobs": {}}, "git-cicd") is None

    def test_extract_keeps_vendor_block_and_flat_repo(self, tmp_repo):
        assert inst._extract_vendor_registry(
            {"_vendor": {"repo": "o/r"}}, "x") == {"repo": "o/r"}
        assert inst._extract_vendor_registry({"repo": "o/r"}, "x") == {"repo": "o/r"}

    def test_load_config_skips_own_config(self, tmp_repo):
        _repo_with_own_config(tmp_repo)
        assert list(inst.load_config()["vendors"]) == ["tool"]

    def test_all_updates_vendor_and_leaves_own_config(self, tmp_repo, capsys):
        own = _repo_with_own_config(tmp_repo)
        before = own.read_bytes()

        def _run(*args, **kwargs):
            p = tmp_repo / ".tool" / "bin"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# v2\n")
            return [".tool/bin"]

        with patch("vendored_install.download_deps", return_value=None), \
             patch("vendored_install.download_schema", return_value=None), \
             patch("vendored_install.resolve_version", return_value=res("2.0.0")), \
             patch("vendored_install.get_auth_token", return_value=None), \
             patch("vendored_install._maybe_reexec"), \
             patch("vendored_install.download_and_run_install",
                   side_effect=_run) as mock_run, \
             patch("sys.argv", ["install", "all"]):
            inst.main()  # no SystemExit: exits 0

        mock_run.assert_called_once()
        assert mock_run.call_args.args[0] == "owner/tool"
        manifests = tmp_repo / ".vendored" / "manifests"
        assert (manifests / "tool.version").read_text().strip() == "2.0.0"
        assert own.read_bytes() == before
        assert not (manifests / "git-cicd.registry").exists()
        out = capsys.readouterr().out
        assert "vendor=tool" in out and "new_version=2.0.0" in out
        assert "git-cicd" not in out

    def test_naming_own_config_is_not_a_vendor(self, tmp_repo, capsys):
        own = _repo_with_own_config(tmp_repo)
        before = own.read_bytes()
        with patch("sys.argv", ["install", "git-cicd"]):
            with pytest.raises(SystemExit) as exc_info:
                inst.main()
        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert out.splitlines() == [
            "::error::'git-cicd' is not a registered vendor: "
            ".vendored/configs/git-cicd.json has no registry"]
        assert own.read_bytes() == before

    def test_legacy_project_config_not_merged_into_own_config(self, tmp_repo):
        own = _repo_with_own_config(tmp_repo)
        before = own.read_bytes()
        (tmp_repo / ".git-cicd").mkdir()
        (tmp_repo / ".git-cicd" / "config.json").write_text('{"a": 1}')
        inst.migrate_project_configs()
        assert own.read_bytes() == before
        assert (tmp_repo / ".git-cicd" / "config.json").exists()

    def test_registry_without_repo_is_an_error(self, tmp_repo, capsys):
        with pytest.raises(SystemExit) as exc_info:
            inst.install_existing_vendor("tool", {"protected": []}, "latest")
        assert exc_info.value.code == 1
        assert ("::error::Vendor 'tool' has no repo in its registry"
                in capsys.readouterr().out)
