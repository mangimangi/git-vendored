"""Tests for the vendored/check script."""

import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

# ── Import check script as module ──────────────────────────────────────────

ROOT = Path(__file__).parent.parent


def _import_check():
    filepath = str(ROOT / "templates" / "check")
    loader = importlib.machinery.SourceFileLoader("vendored_check", filepath)
    spec = importlib.util.spec_from_file_location("vendored_check", filepath, loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules["vendored_check"] = module
    spec.loader.exec_module(module)
    return module


check = _import_check()


# ── Fixtures ───────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _no_cicd_source_branch(monkeypatch):
    """git-cicd sets CICD_SOURCE_BRANCH for the test job itself; the check
    reads it first, so a test sees it only when it sets it."""
    monkeypatch.delenv("CICD_SOURCE_BRANCH", raising=False)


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


SAMPLE_CONFIG = {
    "vendors": {
        "git-vendored": {
            "repo": "mangimangi/git-vendored",
            "install_branch": "chore/install-git-vendored",
            "protected": [
                ".vendored/**",
                ".github/workflows/install-vendored.yml",
                ".github/workflows/check-vendor.yml"
            ],
            "allowed": [".vendored/config.json", ".vendored/.version"]
        },
        "pearls": {
            "repo": "mangimangi/pearls",
            "private": True,
            "install_branch": "chore/install-pearls",
            "protected": [".pearls/**"],
            "allowed": [
                ".pearls/issues.jsonl",
                ".vendored/configs/pearls.json",
                ".pearls/.prl-version",
                ".pearls/archive/*.jsonl"
            ]
        }
    }
}


# ── Tests: matches_any_pattern ─────────────────────────────────────────────

class TestMatchesAnyPattern:
    def test_exact_match(self):
        assert check.matches_any_pattern(".vendored/config.json", [".vendored/config.json"])

    def test_no_match(self):
        assert not check.matches_any_pattern("README.md", [".vendored/**"])

    def test_glob_star(self):
        assert check.matches_any_pattern(".vendored/install", [".vendored/*"])

    def test_double_star_nested(self):
        assert check.matches_any_pattern(".pearls/archive/old.jsonl", [".pearls/**"])

    def test_double_star_deep_nested(self):
        assert check.matches_any_pattern(".vendored/a/b/c.py", [".vendored/**"])

    def test_fnmatch_wildcard(self):
        assert check.matches_any_pattern(".pearls/archive/2024.jsonl", [".pearls/archive/*.jsonl"])

    def test_multiple_patterns(self):
        patterns = [".vendored/**", ".github/workflows/check-vendor.yml"]
        assert check.matches_any_pattern(".github/workflows/check-vendor.yml", patterns)
        assert check.matches_any_pattern(".vendored/install", patterns)
        assert not check.matches_any_pattern("src/main.py", patterns)


# ── Tests: check_vendor ────────────────────────────────────────────────────

class TestCheckVendor:
    def test_no_violations_unrelated_files(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            ["src/main.py", "README.md"], "feature/something"
        )
        assert violations == []

    def test_violation_protected_file(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/install", "README.md"], "feature/something"
        )
        assert ".vendored/install" in violations
        assert len(violations) == 1

    def test_allowed_file_not_violation(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/config.json", ".vendored/.version"], "feature/something"
        )
        assert violations == []

    def test_skip_on_install_branch(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/install", ".vendored/check"], "chore/install-git-vendored-v1.0"
        )
        assert violations == []

    def test_install_branch_only_skips_own_vendor(self, tmp_repo):
        """A pearls install branch should NOT skip git-vendored checks."""
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/install"], "chore/install-pearls-v2.0"
        )
        assert ".vendored/install" in violations

    def test_multi_vendor_install_branch_skips_every_vendor(self, tmp_repo):
        """The installer's own multi-vendor branch may change any vendor's files."""
        for name in ("git-vendored", "pearls"):
            vendor_config = SAMPLE_CONFIG["vendors"][name]
            protected = check.get_protected_files(name, vendor_config)
            violations = check.check_vendor(
                name, vendor_config, [".vendored/install"] + [
                    p for p in protected if "*" not in p],
                "chore/install-vendors",
            )
            assert violations == []

    def test_branch_merely_resembling_the_multi_vendor_branch_is_checked(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/install"], "feature/chore/install-vendors"
        )
        assert ".vendored/install" in violations

    def test_installer_and_check_agree_on_the_multi_vendor_branch(self):
        installer = (Path(__file__).parent.parent / "templates" / "install").read_text()
        assert f'MULTI_VENDOR_INSTALL_BRANCH = "{check.MULTI_VENDOR_INSTALL_BRANCH}"' in installer

    def test_pearls_allowed_files(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["pearls"]
        violations = check.check_vendor(
            "pearls", vendor_config,
            [".pearls/issues.jsonl", ".vendored/configs/pearls.json", ".pearls/.prl-version"],
            "feature/something"
        )
        assert violations == []

    def test_pearls_protected_file(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["pearls"]
        violations = check.check_vendor(
            "pearls", vendor_config,
            [".pearls/prl.py", ".pearls/merge-driver.py"],
            "feature/something"
        )
        assert ".pearls/prl.py" in violations
        assert ".pearls/merge-driver.py" in violations

    def test_pearls_archive_allowed(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["pearls"]
        violations = check.check_vendor(
            "pearls", vendor_config,
            [".pearls/archive/2024-01.jsonl"],
            "feature/something"
        )
        assert violations == []

    def test_workflow_file_protected(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".github/workflows/install-vendored.yml"],
            "feature/something"
        )
        assert ".github/workflows/install-vendored.yml" in violations

    def test_mixed_violations_and_allowed(self, tmp_repo):
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/config.json", ".vendored/install", ".vendored/check"],
            "feature/something"
        )
        assert ".vendored/config.json" not in violations
        assert ".vendored/install" in violations
        assert ".vendored/check" in violations

    def test_no_protected_patterns(self, tmp_repo):
        vendor_config = {"repo": "owner/repo", "protected": [], "allowed": []}
        violations = check.check_vendor(
            "empty", vendor_config,
            [".anything/file.py"], "feature/something"
        )
        assert violations == []


# ── Tests: manifest-based protection ──────────────────────────────────────

class TestManifestProtection:
    def test_manifest_files_are_protected(self, tmp_repo):
        """When a manifest exists, its listed files are protected."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "my-tool.files").write_text(
            ".my-tool/script.sh\n.my-tool/config.json\n"
        )
        vendor_config = {
            "repo": "owner/my-tool",
            "install_branch": "chore/install-my-tool",
            "protected": [".my-tool/**"],
        }
        violations = check.check_vendor(
            "my-tool", vendor_config,
            [".my-tool/script.sh"], "feature/something"
        )
        assert ".my-tool/script.sh" in violations

    def test_manifest_allows_unlisted_files(self, tmp_repo):
        """Files not in manifest are NOT protected, even if inside vendor dir."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "my-tool.files").write_text(
            ".my-tool/script.sh\n"
        )
        vendor_config = {
            "repo": "owner/my-tool",
            "install_branch": "chore/install-my-tool",
            "protected": [".my-tool/**"],
        }
        violations = check.check_vendor(
            "my-tool", vendor_config,
            [".my-tool/user-config.json"], "feature/something"
        )
        assert violations == []

    def test_manifest_protects_manifest_files_themselves(self, tmp_repo):
        """The manifest files (.files, .version) should be protected."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "my-tool.files").write_text(".my-tool/script.sh\n")

        vendor_config = {
            "repo": "owner/my-tool",
            "install_branch": "chore/install-my-tool",
            "protected": [".my-tool/**"],
        }
        violations = check.check_vendor(
            "my-tool", vendor_config,
            [".vendored/manifests/my-tool.files"], "feature/something"
        )
        assert ".vendored/manifests/my-tool.files" in violations

    def test_manifest_skips_on_install_branch(self, tmp_repo):
        """Install branch bypass works with manifest-based protection too."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "my-tool.files").write_text(".my-tool/script.sh\n")

        vendor_config = {
            "repo": "owner/my-tool",
            "install_branch": "chore/install-my-tool",
            "protected": [".my-tool/**"],
        }
        violations = check.check_vendor(
            "my-tool", vendor_config,
            [".my-tool/script.sh"], "chore/install-my-tool-v2.0"
        )
        assert violations == []

    def test_no_manifest_falls_back_to_config(self, tmp_repo):
        """Without a manifest, check uses config 'protected' patterns."""
        vendor_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        violations = check.check_vendor(
            "git-vendored", vendor_config,
            [".vendored/install"], "feature/something"
        )
        assert ".vendored/install" in violations

    def test_manifest_with_allowed_exceptions(self, tmp_repo):
        """Allowed list still applies even with manifest-based protection."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "my-tool.files").write_text(
            ".my-tool/script.sh\n.my-tool/config.json\n"
        )
        vendor_config = {
            "repo": "owner/my-tool",
            "install_branch": "chore/install-my-tool",
            "protected": [".my-tool/**"],
            "allowed": [".my-tool/config.json"],
        }
        violations = check.check_vendor(
            "my-tool", vendor_config,
            [".my-tool/config.json", ".my-tool/script.sh"], "feature/something"
        )
        # config.json is allowed, script.sh is not
        assert ".my-tool/config.json" not in violations
        assert ".my-tool/script.sh" in violations


# ── Tests: get_protected_files ────────────────────────────────────────────

class TestGetProtectedFiles:
    def test_returns_config_patterns_without_manifest(self, tmp_repo):
        vendor_config = {"protected": [".tool/**", ".github/workflows/tool.yml"]}
        result = check.get_protected_files("tool", vendor_config)
        assert result == [".tool/**", ".github/workflows/tool.yml"]

    def test_returns_manifest_files_with_manifest(self, tmp_repo):
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.files").write_text(
            ".tool/script.sh\n.tool/lib.py\n"
        )
        vendor_config = {"protected": [".tool/**"]}
        result = check.get_protected_files("tool", vendor_config)
        assert ".tool/script.sh" in result
        assert ".tool/lib.py" in result
        assert ".vendored/manifests/tool.files" in result
        assert ".vendored/manifests/tool.version" in result
        # Config patterns should NOT be in the result
        assert ".tool/**" not in result

    def test_protects_commit_file(self, tmp_repo):
        """The recorded commit of the installed version is protected."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.files").write_text(".tool/script.sh\n")
        result = check.get_protected_files("tool", {"protected": []})
        assert ".vendored/manifests/tool.commit" in result

    def test_protects_schema_file_when_present(self, tmp_repo):
        """Schema file is protected when it exists alongside manifest."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.files").write_text(".tool/script.sh\n")
        (manifests_dir / "tool.schema").write_text('{"vendor": "tool"}\n')

        vendor_config = {"protected": [".tool/**"]}
        result = check.get_protected_files("tool", vendor_config)
        assert ".vendored/manifests/tool.schema" in result

    def test_no_schema_protection_when_missing(self, tmp_repo):
        """Schema file is not in protected list when it doesn't exist."""
        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        (manifests_dir / "tool.files").write_text(".tool/script.sh\n")

        vendor_config = {"protected": [".tool/**"]}
        result = check.get_protected_files("tool", vendor_config)
        assert ".vendored/manifests/tool.schema" not in result


# ── Tests: load_config ─────────────────────────────────────────────────────

class TestLoadConfig:
    def test_loads_valid_config(self, make_config):
        make_config(SAMPLE_CONFIG)
        config = check.load_config()
        assert "vendors" in config
        assert "git-vendored" in config["vendors"]

    def test_missing_config_exits_clean(self, tmp_repo):
        with pytest.raises(SystemExit) as exc_info:
            check.load_config("/nonexistent/config.json")
        assert exc_info.value.code == 0

    def test_loads_per_vendor_configs(self, tmp_repo):
        """load_config() scans configs/ for per-vendor .json files (flat format)."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        gv_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        (configs_dir / "git-vendored.json").write_text(json.dumps(gv_config))
        config = check.load_config()
        assert "vendors" in config
        assert "git-vendored" in config["vendors"]
        assert config["vendors"]["git-vendored"]["repo"] == "mangimangi/git-vendored"

    def test_loads_per_vendor_configs_with_vendor_key(self, tmp_repo):
        """load_config() extracts registry from _vendor key."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        gv_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        vendor_file = {"_vendor": gv_config, "project_setting": True}
        (configs_dir / "git-vendored.json").write_text(json.dumps(vendor_file))
        config = check.load_config()
        assert config["vendors"]["git-vendored"]["repo"] == "mangimangi/git-vendored"
        # Project config should not leak into vendor registry
        assert "project_setting" not in config["vendors"]["git-vendored"]

    def test_prefers_registry_file_over_vendor_key(self, tmp_repo):
        """load_config() reads from .registry file when available."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        gv_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        vendor_file = {"_vendor": dict(gv_config, repo="old/repo")}
        (configs_dir / "git-vendored.json").write_text(json.dumps(vendor_file))

        manifests_dir = tmp_repo / ".vendored" / "manifests"
        manifests_dir.mkdir(parents=True)
        registry = dict(gv_config, repo="new/repo")
        (manifests_dir / "git-vendored.registry").write_text(json.dumps(registry))

        config = check.load_config()
        assert config["vendors"]["git-vendored"]["repo"] == "new/repo"

    def test_falls_back_to_vendor_key_without_registry(self, tmp_repo):
        """load_config() falls back to _vendor when no .registry file."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        gv_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        vendor_file = {"_vendor": gv_config}
        (configs_dir / "git-vendored.json").write_text(json.dumps(vendor_file))

        config = check.load_config()
        assert config["vendors"]["git-vendored"]["repo"] == "mangimangi/git-vendored"

    def test_empty_configs_dir_falls_back(self, tmp_repo, make_config):
        """Empty configs/ dir falls back to monolithic config.json."""
        make_config(SAMPLE_CONFIG)
        (tmp_repo / ".vendored" / "configs").mkdir(parents=True)
        config = check.load_config()
        assert "git-vendored" in config["vendors"]


    def test_skips_config_without_registry_or_repo(self, tmp_repo):
        """A config with no registry and no repo is the repo's own, not a vendor."""
        configs_dir = tmp_repo / ".vendored" / "configs"
        configs_dir.mkdir(parents=True)
        gv_config = SAMPLE_CONFIG["vendors"]["git-vendored"]
        (configs_dir / "git-vendored.json").write_text(json.dumps(gv_config))
        (configs_dir / "git-cicd.json").write_text(
            json.dumps({"jobs": {"test": {"steps": ["ci/test.sh"]}}}))
        config = check.load_config()
        assert list(config["vendors"]) == ["git-vendored"]

    def test_only_own_config_means_no_vendors(self, tmp_repo):
        assert check._extract_vendor_registry({"jobs": {}}, "git-cicd") is None

# ── Tests: get_branch_name ─────────────────────────────────────────────────

class TestGetBranchName:
    def test_github_head_ref(self, monkeypatch):
        monkeypatch.setenv("GITHUB_HEAD_REF", "feature/my-branch")
        assert check.get_branch_name() == "feature/my-branch"

    def test_fallback_to_git(self, monkeypatch):
        monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0, stdout="main\n"
            )
            branch = check.get_branch_name()
            assert branch == "main"


# ── Tests: get_staged_files ──────────────────────────────────────────────

class TestGetStagedFiles:
    def test_returns_staged_files(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout=".vendored/install\nREADME.md\n"
            )
            files = check.get_staged_files()
            assert files == [".vendored/install", "README.md"]
            mock_run.assert_called_once_with(
                ["git", "diff", "--cached", "--name-only"],
                capture_output=True, text=True
            )

    def test_empty_staging_area(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0, stdout="\n"
            )
            files = check.get_staged_files()
            assert files == []

    def test_git_failure_exits(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=1, stderr="fatal: not a git repo"
            )
            with pytest.raises(SystemExit) as exc_info:
                check.get_staged_files()
            assert exc_info.value.code == 1


# ── Tests: ** patterns with a suffix ──────────────────────────────────────

class TestDoubleStarSuffixPatterns:
    def test_suffix_matches_file_directly_under_prefix(self):
        """'docs/**/*.md' covers docs/a.md: ** may stand for no directory."""
        assert check.matches_any_pattern("docs/a.md", ["docs/**/*.md"])

    def test_suffix_matches_nested_basename(self):
        """'docs/**/x*.md' covers docs/a/xb.md through the basename."""
        assert check.matches_any_pattern("docs/a/xb.md", ["docs/**/x*.md"])

    def test_suffix_rejects_other_extension_nested(self):
        assert not check.matches_any_pattern("docs/a/b.txt", ["docs/**/*.md"])

    def test_suffix_rejects_other_extension_at_top(self):
        assert not check.matches_any_pattern("docs/b.txt", ["docs/**/*.md"])

    def test_trailing_slash_pattern_covers_everything_below(self):
        """'tools/**/' protects every file below tools/."""
        assert check.matches_any_pattern("tools/x", ["tools/**/"])

    def test_prefix_mismatch_is_not_a_match(self):
        assert not check.matches_any_pattern("other/a.md", ["docs/**/*.md"])


# ── Tests: get_changed_files ──────────────────────────────────────────────

class TestGetChangedFiles:
    def test_own_changes_that_differ_from_base(self):
        """Files in both the merge-base diff and the content diff count."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout="a\nb/c\nbehind\n", stderr=""),
                MagicMock(returncode=0, stdout="a\nb/c\nsame\n", stderr=""),
            ]
            assert check.get_changed_files("origin/main") == ["a", "b/c"]
            assert [c.args[0] for c in mock_run.call_args_list] == [
                ["git", "diff", "--name-only", "origin/main", "HEAD"],
                ["git", "diff", "--name-only", "origin/main...HEAD"],
            ]

    def test_falls_back_to_content_diff_without_merge_base(self):
        """Without a merge base, the diff of the two refs is used."""
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0, stdout="x\n", stderr=""),
                MagicMock(returncode=128, stdout="", stderr="no merge base"),
            ]
            assert check.get_changed_files("base") == ["x"]

    def test_bad_ref_exits_1(self, capsys):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=128, stdout="", stderr="fatal: bad revision 'nope'\n")
            with pytest.raises(SystemExit) as exc_info:
                check.get_changed_files("nope")
        assert exc_info.value.code == 1
        assert ("Failed to get changed files: fatal: bad revision 'nope'"
                in capsys.readouterr().out)

    def test_no_changes(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="\n", stderr="")
            assert check.get_changed_files("origin/main") == []


class TestGetBranchNameGitFailure:
    def test_git_failure_gives_empty_branch(self, monkeypatch):
        """A detached or broken checkout has no branch: nothing is skipped."""
        monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=128, stdout="")
            assert check.get_branch_name() == ""


# ── Tests: main (end to end in a real git repo) ───────────────────────────

def _git(repo, *args):
    import subprocess
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=str(repo), check=True, capture_output=True, text=True,
    )


@pytest.fixture
def git_repo(tmp_repo, monkeypatch):
    """A git repo on main with one manifest-protected vendor, then a branch."""
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    _git(tmp_repo, "init", "-q", "-b", "main")
    configs = tmp_repo / ".vendored" / "configs"
    configs.mkdir()
    (configs / "tool.json").write_text(json.dumps({"_vendor": {
        "repo": "o/tool",
        "install_branch": "chore/install-tool",
        "allowed": [".vendored/pkg/tool/settings.json"],
    }}))
    manifests = tmp_repo / ".vendored" / "manifests"
    manifests.mkdir()
    (manifests / "tool.files").write_text(
        ".vendored/pkg/tool/run\n.vendored/pkg/tool/settings.json\n")
    (manifests / "tool.version").write_text("1.0.0\n")
    pkg = tmp_repo / ".vendored" / "pkg" / "tool"
    pkg.mkdir(parents=True)
    (pkg / "run").write_text("v1\n")
    (pkg / "settings.json").write_text("{}\n")
    (tmp_repo / "README.md").write_text("hi\n")
    _git(tmp_repo, "add", "-A")
    _git(tmp_repo, "commit", "-q", "-m", "base")
    _git(tmp_repo, "checkout", "-q", "-b", "feature")
    return tmp_repo


def _run_main(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["check", *args])
    with pytest.raises(SystemExit) as exc_info:
        check.main()
    return exc_info.value.code


class TestMain:
    def test_no_vendors_configured(self, tmp_repo, make_config, monkeypatch, capsys):
        make_config({"vendors": {}})
        assert _run_main(monkeypatch) == 0
        assert "No vendors configured" in capsys.readouterr().out

    def test_protected_file_change_fails(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "edit vendor file")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in out
        assert "These files are managed by their respective vendor install workflows." in out
        assert "To update them, use the install-vendored workflow instead." in out

    def test_manifest_file_itself_is_protected(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/manifests/tool.version").write_text("9.9.9\n")
        _git(git_repo, "commit", "-q", "-am", "bump version by hand")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "- .vendored/manifests/tool.version" in capsys.readouterr().out

    def test_commit_file_is_protected(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/manifests/tool.commit").write_text("a" * 40 + "\n")
        _git(git_repo, "add", "-A")
        _git(git_repo, "commit", "-q", "-m", "record a commit by hand")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "- .vendored/manifests/tool.commit" in capsys.readouterr().out

    def test_allowed_and_unprotected_changes_pass(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/settings.json").write_text('{"a": 1}\n')
        (git_repo / "README.md").write_text("changed\n")
        _git(git_repo, "commit", "-q", "-am", "edit allowed + own files")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_install_branch_may_change_protected_files(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "install")
        monkeypatch.setenv("GITHUB_HEAD_REF", "chore/install-tool-v2")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_install_branch_read_from_git_when_head_ref_unset(self, git_repo, monkeypatch, capsys):
        _git(git_repo, "checkout", "-q", "-b", "chore/install-tool-v2")
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "install")
        assert _run_main(monkeypatch, "--base", "main") == 0

    def test_no_changes(self, git_repo, monkeypatch, capsys):
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No changed files" in capsys.readouterr().out

    def test_default_base_uses_github_base_ref(self, tmp_repo, make_config, monkeypatch):
        make_config(SAMPLE_CONFIG)
        monkeypatch.setenv("GITHUB_BASE_REF", "release")
        with patch.object(check, "get_changed_files", return_value=[]) as gcf:
            assert _run_main(monkeypatch) == 0
        gcf.assert_called_once_with("origin/release")

    def test_default_base_is_origin_main(self, tmp_repo, make_config, monkeypatch):
        make_config(SAMPLE_CONFIG)
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        with patch.object(check, "get_changed_files", return_value=[]) as gcf:
            assert _run_main(monkeypatch) == 0
        gcf.assert_called_once_with("origin/main")

    def test_staged_mode_checks_the_index(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "add", ".vendored/pkg/tool/run")
        assert _run_main(monkeypatch, "--staged") == 1
        assert "- .vendored/pkg/tool/run" in capsys.readouterr().out

    def test_staged_mode_ignores_unstaged_edits(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        assert _run_main(monkeypatch, "--staged") == 0
        assert "No changed files" in capsys.readouterr().out

    def test_unknown_base_exits_1(self, git_repo, monkeypatch, capsys):
        assert _run_main(monkeypatch, "--base", "no-such-ref") == 1
        assert "Failed to get changed files:" in capsys.readouterr().out


# ── Tests: CICD_SOURCE_BRANCH ─────────────────────────────────────────────

class TestCicdSourceBranch:
    def test_cicd_source_branch_is_read(self, monkeypatch):
        monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "feature/x")
        with patch("subprocess.run") as mock_run:
            assert check.get_branch_name() == "feature/x"
        mock_run.assert_not_called()

    def test_cicd_source_branch_wins_over_github_head_ref(self, monkeypatch):
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "chore/install-tool-v2")
        monkeypatch.setenv("GITHUB_HEAD_REF", "feature/other")
        assert check.get_branch_name() == "chore/install-tool-v2"

    def test_empty_cicd_source_branch_falls_back_to_github_head_ref(self, monkeypatch):
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "")
        monkeypatch.setenv("GITHUB_HEAD_REF", "feature/pr")
        assert check.get_branch_name() == "feature/pr"

    def test_empty_cicd_source_branch_and_head_ref_fall_back_to_git(self, monkeypatch):
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "")
        monkeypatch.setenv("GITHUB_HEAD_REF", "")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="local\n")
            assert check.get_branch_name() == "local"

    def test_install_branch_let_through_with_only_cicd_source_branch(
            self, git_repo, monkeypatch, capsys):
        """Under git-cicd no wrapper is needed: the install branch is let through."""
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "install")
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "chore/install-tool-v1.2.3")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_ordinary_cicd_source_branch_is_still_checked(
            self, git_repo, monkeypatch, capsys):
        """The checkout is on an install branch, but CICD_SOURCE_BRANCH says otherwise."""
        _git(git_repo, "checkout", "-q", "-b", "chore/install-tool-v2")
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "edit")
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "feature/sneaky")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "- .vendored/pkg/tool/run" in capsys.readouterr().out


# ── Tests: --base notes uncommitted / staged changes it did not read ──────

NOTE_PREFIX = "Note: "
NOTE_TAIL = ("not checked (only commits in main..HEAD are read); "
             "run with --staged to check staged files")


def _note_lines(out):
    return [line for line in out.splitlines() if line.startswith(NOTE_PREFIX)]


class TestBaseNotesUnreadChanges:
    def test_unstaged_edit_only(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        assert _run_main(monkeypatch, "--base", "main") == 0
        out = capsys.readouterr().out
        assert "No changed files" in out
        assert _note_lines(out) == [
            "Note: 1 uncommitted or staged file(s) " + NOTE_TAIL]

    def test_staged_only(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        (git_repo / "README.md").write_text("changed\n")
        _git(git_repo, "add", "-A")
        assert _run_main(monkeypatch, "--base", "main") == 0
        out = capsys.readouterr().out
        assert "No changed files" in out
        assert _note_lines(out) == [
            "Note: 2 uncommitted or staged file(s) " + NOTE_TAIL]

    def test_staged_and_unstaged_same_file_counted_once(self, git_repo, monkeypatch, capsys):
        (git_repo / "README.md").write_text("staged\n")
        _git(git_repo, "add", "README.md")
        (git_repo / "README.md").write_text("then edited again\n")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert _note_lines(capsys.readouterr().out) == [
            "Note: 1 uncommitted or staged file(s) " + NOTE_TAIL]

    def test_committed_violation_plus_uncommitted_file(self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "edit vendor file")
        # Uncommitted: another change to the committed file (in the range,
        # so not counted) and an edit outside it.
        (git_repo / ".vendored/pkg/tool/run").write_text("v3\n")
        (git_repo / "README.md").write_text("changed\n")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert _note_lines(out) == [
            "Note: 1 uncommitted or staged file(s) " + NOTE_TAIL]
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in out

    def test_committed_clean_change_plus_uncommitted_file_still_passes(
            self, git_repo, monkeypatch, capsys):
        """The note is not a violation: the exit code is unchanged."""
        (git_repo / "README.md").write_text("changed\n")
        _git(git_repo, "commit", "-q", "-am", "edit readme")
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        assert _run_main(monkeypatch, "--base", "main") == 0
        out = capsys.readouterr().out
        assert len(_note_lines(out)) == 1
        assert "No vendor file violations detected." in out

    def test_clean_tree_has_no_note(self, git_repo, monkeypatch, capsys):
        (git_repo / "README.md").write_text("changed\n")
        _git(git_repo, "commit", "-q", "-am", "edit readme")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert _note_lines(capsys.readouterr().out) == []

    def test_clean_tree_no_changes_has_no_note(self, git_repo, monkeypatch, capsys):
        assert _run_main(monkeypatch, "--base", "main") == 0
        out = capsys.readouterr().out
        assert "No changed files" in out
        assert _note_lines(out) == []

    def test_staged_mode_prints_no_note(self, git_repo, monkeypatch, capsys):
        (git_repo / "README.md").write_text("staged\n")
        _git(git_repo, "add", "README.md")
        (git_repo / ".vendored/pkg/tool/run").write_text("unstaged\n")
        assert _run_main(monkeypatch, "--staged") == 0
        assert _note_lines(capsys.readouterr().out) == []

    def test_note_names_the_default_base(self, git_repo, monkeypatch, capsys):
        monkeypatch.setenv("GITHUB_BASE_REF", "main")
        (git_repo / "README.md").write_text("changed\n")
        with patch.object(check, "get_changed_files", return_value=[]):
            assert _run_main(monkeypatch) == 0
        assert ("only commits in origin/main..HEAD are read"
                in capsys.readouterr().out)

    def test_git_failure_gives_no_note(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=128, stdout="")
            assert check.get_unread_local_files([]) == []


# ── Tests: content, not ancestry (squash-merged, rebuilt bases) ───────────

class TestJudgedByContent:
    """A protected file is judged by what the branch would change in the base."""

    def _squash_rebuilt(self, repo):
        """Reproduce a unit branch left behind by a squash-merged integration.

        main -> integration (an install commit changes a protected file)
        -> unit (based on integration). integration is squash-merged into
        main and deleted; integration is made anew from main. The unit branch
        still carries the pre-squash install commit.
        """
        _git(repo, "checkout", "-q", "main")
        _git(repo, "branch", "-q", "-D", "feature")
        _git(repo, "checkout", "-q", "-b", "integration")
        (repo / ".vendored/pkg/tool/run").write_text("v2\n")
        (repo / ".vendored/manifests/tool.version").write_text("2.0.0\n")
        _git(repo, "commit", "-q", "-am", "chore: install tool v2")
        _git(repo, "checkout", "-q", "-b", "unit")
        (repo / "README.md").write_text("unit work\n")
        _git(repo, "commit", "-q", "-am", "feat: unit work")
        # Squash-merge integration into main, delete it, rebuild it from main
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--squash", "integration")
        _git(repo, "commit", "-q", "-m", "integration (squashed)")
        _git(repo, "branch", "-q", "-D", "integration")
        _git(repo, "checkout", "-q", "-b", "integration")
        _git(repo, "checkout", "-q", "unit")

    def test_squash_rebuilt_base_with_same_content_passes(
            self, git_repo, monkeypatch, capsys):
        self._squash_rebuilt(git_repo)
        assert _run_main(monkeypatch, "--base", "integration") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_squash_rebuilt_base_from_unrelated_history_passes(
            self, git_repo, monkeypatch, capsys):
        """The rebuilt base shares no commit with the unit branch at all."""
        self._squash_rebuilt(git_repo)
        _git(git_repo, "checkout", "-q", "--orphan", "rebuilt", "integration")
        _git(git_repo, "commit", "-q", "-m", "rebuilt from another line")
        _git(git_repo, "checkout", "-q", "unit")
        assert _run_main(monkeypatch, "--base", "rebuilt") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_own_change_on_squash_rebuilt_base_still_fails(
            self, git_repo, monkeypatch, capsys):
        self._squash_rebuilt(git_repo)
        (git_repo / ".vendored/pkg/tool/run").write_text("hand edit\n")
        _git(git_repo, "commit", "-q", "-am", "edit vendor file")
        assert _run_main(monkeypatch, "--base", "integration") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in out
        assert "tool.version" not in out

    def test_own_change_differing_from_base_fails(
            self, git_repo, monkeypatch, capsys):
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "edit vendor file")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in out

    def test_branch_behind_base_is_not_flagged(
            self, git_repo, monkeypatch, capsys):
        """The base changed a protected file after the branch forked."""
        (git_repo / "README.md").write_text("feature\n")
        _git(git_repo, "commit", "-q", "-am", "feature work")
        _git(git_repo, "checkout", "-q", "main")
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "install tool v2 on main")
        _git(git_repo, "checkout", "-q", "feature")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_change_reverted_on_branch_is_not_flagged(
            self, git_repo, monkeypatch, capsys):
        """History touched the file but the branch leaves it as the base has it."""
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "edit vendor file")
        (git_repo / ".vendored/pkg/tool/run").write_text("v1\n")
        (git_repo / "README.md").write_text("changed\n")
        _git(git_repo, "commit", "-q", "-am", "revert it")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out


# ── Tests: a removal on chore/remove-<vendor> (gv-4842.3) ─────────────────

REMOVE_SCRIPT = ROOT / "templates" / "remove"


def _remove(repo, vendor):
    """Run `.vendored/remove <vendor> --force` (templates/remove) in repo."""
    import subprocess
    result = subprocess.run(
        [sys.executable, str(REMOVE_SCRIPT), vendor, "--force"],
        cwd=str(repo), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _write(repo, rel, content):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


@pytest.fixture
def two_vendors(tmp_repo, monkeypatch):
    """main with vendors tool and other (manifest-protected, one file shared
    by both), then the branch chore/remove-tool checked out."""
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    _git(tmp_repo, "init", "-q", "-b", "main")
    for vendor in ("tool", "other"):
        _write(tmp_repo, f".vendored/configs/{vendor}.json", json.dumps({
            "_vendor": {"repo": f"o/{vendor}",
                        "install_branch": f"chore/install-{vendor}"}}))
        _write(tmp_repo, f".vendored/pkg/{vendor}/run", f"{vendor} v1\n")
        _write(tmp_repo, f".vendored/manifests/{vendor}.files",
               f".vendored/pkg/{vendor}/run\n.github/shared.yml\n")
        _write(tmp_repo, f".vendored/manifests/{vendor}.version", "1.0.0\n")
    _write(tmp_repo, ".vendored/pkg/tool/lib.py", "x = 1\n")
    _write(tmp_repo, ".vendored/manifests/tool.files",
           ".vendored/pkg/tool/run\n.vendored/pkg/tool/lib.py\n"
           ".github/shared.yml\n")
    _write(tmp_repo, ".vendored/manifests/tool.commit", "a" * 40 + "\n")
    _write(tmp_repo, ".vendored/manifests/tool.registry",
           json.dumps({"repo": "o/tool", "install_branch": "chore/install-tool"}))
    _write(tmp_repo, ".github/shared.yml", "shared: 1\n")
    _write(tmp_repo, "README.md", "hi\n")
    _git(tmp_repo, "add", "-A")
    _git(tmp_repo, "commit", "-q", "-m", "base")
    _git(tmp_repo, "checkout", "-q", "-b", "chore/remove-tool")
    return tmp_repo


def _commit_removal(repo, vendor="tool"):
    out = _remove(repo, vendor)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"remove {vendor}")
    return out


class TestRemovalBranch:
    def test_full_removal_on_removal_branch_passes(
            self, two_vendors, monkeypatch, capsys):
        _commit_removal(two_vendors)
        assert not (two_vendors / ".vendored/configs/tool.json").exists()
        assert (two_vendors / ".github/shared.yml").exists()
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_removal_branch_with_a_suffix_passes(
            self, two_vendors, monkeypatch, capsys):
        _commit_removal(two_vendors)
        monkeypatch.setenv("GITHUB_HEAD_REF", "chore/remove-tool/cleanup")
        assert _run_main(monkeypatch, "--base", "main") == 0

    def test_removal_branch_read_from_ci_variable(
            self, two_vendors, monkeypatch, capsys):
        _git(two_vendors, "checkout", "-q", "-b", "ci-checkout")
        _commit_removal(two_vendors)
        monkeypatch.setenv("CICD_SOURCE_BRANCH", "chore/remove-tool")
        assert _run_main(monkeypatch, "--base", "main") == 0

    @pytest.mark.parametrize("branch", [
        "feature",
        "chore/install-tool",       # its install branch excuses no removal
        "chore/install-vendors",
        "chore/remove-other",       # another vendor's removal branch
        "chore/remove-to",          # a prefix of the vendor's name
        "chore/remove-toolbox",     # the vendor's name as a prefix
    ])
    def test_same_removal_on_another_branch_fails(
            self, two_vendors, monkeypatch, capsys, branch):
        _git(two_vendors, "checkout", "-q", "-b", branch)
        _commit_removal(two_vendors)
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n" in out
        for rel in (".vendored/pkg/tool/run", ".vendored/pkg/tool/lib.py",
                    ".vendored/manifests/tool.files",
                    ".vendored/manifests/tool.version",
                    ".vendored/manifests/tool.commit",
                    ".vendored/configs/tool.json"):
            assert f"    - {rel}\n" in out
        assert "other:" not in out
        assert ("To remove tool, commit what `.vendored/remove tool` leaves "
                "on a branch named chore/remove-tool.") in out

    def test_config_only_removal_on_another_branch_fails(
            self, two_vendors, monkeypatch, capsys):
        """Unregistering the vendor is itself the change another branch may
        not make, even with every file left in place."""
        _git(two_vendors, "checkout", "-q", "-b", "feature")
        _git(two_vendors, "rm", "-q", ".vendored/configs/tool.json",
             ".vendored/manifests/tool.registry")
        _git(two_vendors, "commit", "-q", "-m", "unregister")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "    - .vendored/configs/tool.json\n" in capsys.readouterr().out

    def test_partial_removal_names_what_is_left(
            self, two_vendors, monkeypatch, capsys):
        _remove(two_vendors, "tool")
        _git(two_vendors, "checkout", "main", "--",
             ".vendored/pkg/tool/lib.py", ".vendored/manifests/tool.version")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove most of tool")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n" in out
        assert "    - .vendored/pkg/tool/lib.py (not removed)\n" in out
        assert "    - .vendored/manifests/tool.version (not removed)\n" in out
        assert ".vendored/pkg/tool/run" not in out
        assert "other:" not in out

    def test_unregistered_config_left_is_named(
            self, two_vendors, monkeypatch, capsys):
        """A config file left without its registry: the vendor is gone from
        the head, but its config entry is not."""
        _remove(two_vendors, "tool")
        _write(two_vendors, ".vendored/configs/tool.json", "{}\n")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove tool, keep its config")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert ("    - .vendored/configs/tool.json (not removed)\n"
                in capsys.readouterr().out)

    def test_modified_protected_file_fails(
            self, two_vendors, monkeypatch, capsys):
        _remove(two_vendors, "tool")
        _write(two_vendors, ".vendored/pkg/tool/run", "tool v2\n")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove tool but edit run")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in out
        assert "run (not removed)" not in out

    def test_protected_change_to_another_vendor_fails(
            self, two_vendors, monkeypatch, capsys):
        _remove(two_vendors, "tool")
        _write(two_vendors, ".vendored/pkg/other/run", "other v2\n")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove tool, edit other")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "::error::Protected vendor files were modified!" in out
        assert "  other:\n    - .vendored/pkg/other/run\n" in out
        assert "  tool:" not in out
        assert "To update them, use the install-vendored workflow instead." in out
        assert "To remove" not in out

    def test_shared_file_left_unchanged_passes(
            self, two_vendors, monkeypatch, capsys):
        out = _commit_removal(two_vendors)
        assert "Kept (another vendor's manifest lists them):" in out
        assert (two_vendors / ".github/shared.yml").read_text() == "shared: 1\n"
        assert _run_main(monkeypatch, "--base", "main") == 0

    def test_shared_file_changed_fails(self, two_vendors, monkeypatch, capsys):
        _remove(two_vendors, "tool")
        _write(two_vendors, ".github/shared.yml", "shared: 2\n")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove tool, edit shared")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "  tool:\n    - .github/shared.yml\n" in out
        assert "  other:\n    - .github/shared.yml\n" in out

    def test_shared_file_deleted_fails_for_the_other_vendor(
            self, two_vendors, monkeypatch, capsys):
        _remove(two_vendors, "tool")
        (two_vendors / ".github/shared.yml").unlink()
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove tool and shared")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "  other:\n    - .github/shared.yml\n" in out
        assert "  tool:" not in out

    def test_registered_vendor_whose_manifest_was_deleted_fails(
            self, two_vendors, monkeypatch, capsys):
        """Keeping the config while deleting the manifest does not make the
        vendor's files unprotected: the base's manifest still counts."""
        _remove(two_vendors, "tool")
        _git(two_vendors, "checkout", "main", "--",
             ".vendored/configs/tool.json")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "remove tool, keep config")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "  tool:\n" in out
        assert "    - .vendored/pkg/tool/run\n" in out
        assert "    - .vendored/manifests/tool.files\n" in out

    def test_removing_the_only_vendor_is_still_checked(
            self, git_repo, monkeypatch, capsys):
        """With no vendor left at the head the check still reads the base."""
        _remove(git_repo, "tool")
        _git(git_repo, "add", "-A")
        _git(git_repo, "commit", "-q", "-m", "remove tool")
        assert not list((git_repo / ".vendored/configs").glob("*.json"))
        assert not (git_repo / ".vendored/config.json").exists()
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "  tool:\n" in capsys.readouterr().out
        _git(git_repo, "branch", "-q", "-m", "chore/remove-tool")
        assert _run_main(monkeypatch, "--base", "main") == 0

    def test_staged_removal_is_checked_against_head(
            self, two_vendors, monkeypatch, capsys):
        _remove(two_vendors, "tool")
        _git(two_vendors, "add", "-A")
        assert _run_main(monkeypatch, "--staged") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out
        _git(two_vendors, "branch", "-q", "-m", "feature")
        assert _run_main(monkeypatch, "--staged") == 1
        assert "    - .vendored/configs/tool.json\n" in capsys.readouterr().out

    def test_uncommitted_removal_is_not_read(
            self, two_vendors, monkeypatch, capsys):
        """Only commits are read: a removal still in the working tree leaves
        every file at HEAD, so on the removal branch it is named as left."""
        _remove(two_vendors, "tool")
        (two_vendors / "README.md").write_text("changed\n")
        _git(two_vendors, "commit", "-q", "-m", "readme", "README.md")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "    - .vendored/pkg/tool/run (not removed)\n" in out
        assert "    - .vendored/configs/tool.json (not removed)\n" in out


@pytest.fixture
def legacy_repo(tmp_repo, monkeypatch):
    """main with tool and other in config.json (no configs/ dir)."""
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
    _git(tmp_repo, "init", "-q", "-b", "main")
    _write(tmp_repo, ".vendored/config.json", json.dumps({"vendors": {
        "tool": {"repo": "o/tool", "install_branch": "chore/install-tool",
                 "allowed": [".vendored/config.json"]},
        "other": {"repo": "o/other", "install_branch": "chore/install-other"},
    }}, indent=2) + "\n")
    _write(tmp_repo, ".vendored/pkg/tool/run", "v1\n")
    _write(tmp_repo, ".vendored/manifests/tool.files", ".vendored/pkg/tool/run\n")
    _write(tmp_repo, ".vendored/manifests/tool.version", "1.0.0\n")
    _git(tmp_repo, "add", "-A")
    _git(tmp_repo, "commit", "-q", "-m", "base")
    _git(tmp_repo, "checkout", "-q", "-b", "chore/remove-tool")
    return tmp_repo


class TestLegacyConfigRemoval:
    def test_legacy_removal_on_removal_branch_passes(
            self, legacy_repo, monkeypatch, capsys):
        _commit_removal(legacy_repo)
        config = json.loads((legacy_repo / ".vendored/config.json").read_text())
        assert list(config["vendors"]) == ["other"]
        assert _run_main(monkeypatch, "--base", "main") == 0

    def test_legacy_removal_on_another_branch_names_config_json(
            self, legacy_repo, monkeypatch, capsys):
        """config.json is the vendor's config entry even though the vendor
        allowed edits to it."""
        _git(legacy_repo, "checkout", "-q", "-b", "feature")
        _commit_removal(legacy_repo)
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "    - .vendored/config.json\n" in out
        assert "    - .vendored/pkg/tool/run\n" in out

    def test_stale_legacy_entry_is_named(self, legacy_repo, monkeypatch, capsys):
        """Moved to configs/ without tool, config.json still listing it."""
        _remove(legacy_repo, "tool")
        _git(legacy_repo, "checkout", "main", "--", ".vendored/config.json")
        _write(legacy_repo, ".vendored/configs/other.json",
               json.dumps({"_vendor": {"repo": "o/other"}}))
        _git(legacy_repo, "add", "-A")
        _git(legacy_repo, "commit", "-q", "-m", "migrate, drop tool")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert ("    - .vendored/config.json (not removed)\n"
                in capsys.readouterr().out)


class TestRemovalBranchName:
    @pytest.mark.parametrize("branch,vendor,expected", [
        ("chore/remove-git-deps", "git-deps", True),
        ("chore/remove-git-deps/x", "git-deps", True),
        ("chore/remove-git", "git-deps", False),
        ("chore/remove-git-deps-old", "git-deps", False),
        ("chore/remove-git-deps", "git", False),
        ("", "git", False),
    ])
    def test_is_removal_branch(self, branch, vendor, expected):
        assert check.is_removal_branch(branch, vendor) is expected

    def test_check_and_remove_agree_on_the_branch(self):
        loader = importlib.machinery.SourceFileLoader(
            "vendored_remove_for_check", str(REMOVE_SCRIPT))
        spec = importlib.util.spec_from_file_location(
            "vendored_remove_for_check", str(REMOVE_SCRIPT), loader=loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        assert module.REMOVE_BRANCH_PREFIX == check.REMOVE_BRANCH_PREFIX


class TestReadAtRef:
    def test_get_protected_files_reads_a_manifest_at_a_ref(self, git_repo):
        _git(git_repo, "rm", "-q", "-r", ".vendored/manifests")
        _git(git_repo, "commit", "-q", "-m", "drop manifests")
        assert check.get_protected_files("tool", {}) == []
        assert check.get_protected_files("tool", {}, "main") == [
            ".vendored/pkg/tool/run", ".vendored/pkg/tool/settings.json",
            ".vendored/manifests/tool.files",
            ".vendored/manifests/tool.version",
            ".vendored/manifests/tool.commit",
            ".vendored/manifests/tool.registry",
            ".vendored/manifests/tool.deps",
            ".vendored/manifests/tool.post-installed"]

    def test_read_config_at_an_unknown_ref_is_none(self, git_repo):
        assert check.read_config(ref="no-such-ref") is None

    def test_no_config_here_or_at_the_base_exits_clean(
            self, tmp_repo, monkeypatch, capsys):
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert capsys.readouterr().out == "Config not found: .vendored/config.json\n"


class TestDoubleStarNamedFile:
    def test_named_file_matches_nested_basename(self):
        """Two ** in a pattern: the whole-path match fails, the basename
        after the first prefix matches the last suffix."""
        assert check.matches_any_pattern(".vendored/a/b.py",
                                         [".vendored/**/x/**/b.py"])


# ── Tests: exemptions read from the base (gv-38d8.6) ──────────────────────

TOOL_REGISTRY = {"repo": "o/tool", "install_branch": "chore/install-tool",
                 "allowed": [".vendored/pkg/tool/settings.json"]}


@pytest.fixture
def registered_tool(git_repo):
    """git_repo whose main also holds tool's .registry (the one in force),
    .deps and .post-installed; the branch feature checked out."""
    _git(git_repo, "checkout", "-q", "main")
    _write(git_repo, ".vendored/manifests/tool.registry",
           json.dumps(TOOL_REGISTRY))
    _write(git_repo, ".vendored/manifests/tool.deps", "other\n")
    _write(git_repo, ".vendored/manifests/tool.post-installed", "1.0.0\n")
    _git(git_repo, "add", "-A")
    _git(git_repo, "commit", "-q", "-m", "registry")
    _git(git_repo, "checkout", "-q", "-B", "feature")
    return git_repo


def _set_registry(repo, **fields):
    _write(repo, ".vendored/manifests/tool.registry",
           json.dumps(dict(TOOL_REGISTRY, **fields)))


class TestExemptionsFromTheBase:
    @pytest.mark.parametrize("name", ["registry", "deps", "post-installed"])
    def test_registry_deps_and_post_installed_are_protected(
            self, registered_tool, monkeypatch, capsys, name):
        _write(registered_tool, f".vendored/manifests/tool.{name}",
               '{"repo": "o/edited"}\n')
        _git(registered_tool, "commit", "-q", "-am", f"edit tool.{name}")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert f"    - .vendored/manifests/tool.{name}\n" in \
            capsys.readouterr().out

    def test_widening_allowed_does_not_excuse_its_own_edit(
            self, registered_tool, monkeypatch, capsys):
        _set_registry(registered_tool, allowed=[
            ".vendored/pkg/tool/settings.json", ".vendored/pkg/tool/run"])
        (registered_tool / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(registered_tool, "commit", "-q", "-am", "widen allowed, use it")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert ("  tool:\n    - .vendored/manifests/tool.registry\n"
                "    - .vendored/pkg/tool/run\n") in out

    def test_widening_allowed_in_the_config_block_is_not_read(
            self, git_repo, monkeypatch, capsys):
        """No .registry: the _vendor block in the config is the registry;
        the base's still decides what is allowed."""
        config = git_repo / ".vendored/configs/tool.json"
        raw = json.loads(config.read_text())
        raw["_vendor"]["allowed"].append(".vendored/pkg/tool/run")
        config.write_text(json.dumps(raw))
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "widen allowed, use it")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in \
            capsys.readouterr().out

    def test_install_branch_set_to_its_own_branch_is_still_checked(
            self, registered_tool, monkeypatch, capsys):
        _set_registry(registered_tool, install_branch="feature")
        (registered_tool / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(registered_tool, "commit", "-q", "-am", "claim the install branch")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "    - .vendored/manifests/tool.registry\n" in out
        assert "    - .vendored/pkg/tool/run\n" in out

    def test_install_branch_in_the_config_block_is_not_read(
            self, git_repo, monkeypatch, capsys):
        config = git_repo / ".vendored/configs/tool.json"
        raw = json.loads(config.read_text())
        raw["_vendor"]["install_branch"] = "feature"
        config.write_text(json.dumps(raw))
        (git_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(git_repo, "commit", "-q", "-am", "claim the install branch")
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert "    - .vendored/pkg/tool/run\n" in capsys.readouterr().out

    def test_staged_registry_change_is_judged_against_head(
            self, registered_tool, monkeypatch, capsys):
        """--staged: the base is HEAD, so the committed registry decides."""
        _set_registry(registered_tool, install_branch="feature",
                      allowed=[".vendored/pkg/tool/run"])
        (registered_tool / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(registered_tool, "add", "-A")
        assert _run_main(monkeypatch, "--staged") == 1
        out = capsys.readouterr().out
        assert "    - .vendored/manifests/tool.registry\n" in out
        assert "    - .vendored/pkg/tool/run\n" in out

    def test_install_branch_rewriting_the_registry_is_clean(
            self, registered_tool, monkeypatch, capsys):
        """An update on the base's install branch may rewrite the registry,
        even to a new install_branch and allowed list."""
        _git(registered_tool, "checkout", "-q", "-b", "chore/install-tool-v2")
        _set_registry(registered_tool, install_branch="chore/update-tool",
                      allowed=[".vendored/pkg/tool/run"])
        _write(registered_tool, ".vendored/manifests/tool.post-installed",
               "2.0.0\n")
        _write(registered_tool, ".vendored/manifests/tool.deps", "other\nx\n")
        (registered_tool / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(registered_tool, "commit", "-q", "-am", "install tool v2")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_new_install_branch_is_not_trusted_before_it_lands(
            self, registered_tool, monkeypatch, capsys):
        _git(registered_tool, "checkout", "-q", "-b", "chore/update-tool-v2")
        _set_registry(registered_tool, install_branch="chore/update-tool")
        (registered_tool / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(registered_tool, "commit", "-q", "-am", "install tool v2")
        assert _run_main(monkeypatch, "--base", "main") == 1

    def test_vendor_new_on_the_branch_uses_its_head_registry(
            self, git_repo, monkeypatch, capsys):
        _git(git_repo, "checkout", "-q", "-b", "chore/install-fresh-v1")
        _write(git_repo, ".vendored/configs/fresh.json", "{}\n")
        _write(git_repo, ".vendored/manifests/fresh.registry", json.dumps(
            {"repo": "o/fresh", "install_branch": "chore/install-fresh"}))
        _write(git_repo, ".vendored/manifests/fresh.files",
               ".vendored/pkg/fresh/run\n")
        _write(git_repo, ".vendored/manifests/fresh.version", "1.0.0\n")
        _write(git_repo, ".vendored/manifests/fresh.post-installed",
               "1.0.0\n")
        _write(git_repo, ".vendored/pkg/fresh/run", "fresh\n")
        _git(git_repo, "add", "-A")
        _git(git_repo, "commit", "-q", "-m", "install fresh")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_vendor_new_on_the_branch_uses_its_head_allowed(
            self, git_repo, monkeypatch, capsys):
        _write(git_repo, ".vendored/configs/fresh.json", "{}\n")
        _write(git_repo, ".vendored/manifests/fresh.registry", json.dumps(
            {"repo": "o/fresh", "install_branch": "chore/install-fresh",
             "allowed": [".vendored/pkg/fresh/conf"]}))
        _write(git_repo, ".vendored/manifests/fresh.files",
               ".vendored/pkg/fresh/run\n.vendored/pkg/fresh/conf\n")
        _write(git_repo, ".vendored/pkg/fresh/run", "fresh\n")
        _write(git_repo, ".vendored/pkg/fresh/conf", "c\n")
        _git(git_repo, "add", "-A")
        _git(git_repo, "commit", "-q", "-m", "add fresh by hand")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert "    - .vendored/pkg/fresh/run\n" in out
        assert "    - .vendored/manifests/fresh.registry\n" in out
        assert "fresh/conf" not in out

    def test_check_vendor_prefers_the_base_config(self, tmp_repo):
        head = {"install_branch": "feature", "allowed": ["a/**"],
                "protected": ["a/**"]}
        base = {"install_branch": "chore/install-x", "allowed": []}
        assert check.check_vendor("x", head, ["a/f"], "feature") == []
        assert check.check_vendor("x", head, ["a/f"], "feature",
                                  base_config=base) == ["a/f"]
        assert check.check_vendor("x", head, ["a/f"], "chore/install-x-v2",
                                  base_config=base) == []


class TestRemovalWithPostInstalled:
    def test_removal_deletes_post_installed_and_passes(
            self, two_vendors, monkeypatch, capsys):
        _git(two_vendors, "checkout", "-q", "main")
        _write(two_vendors, ".vendored/manifests/tool.post-installed",
               "1.0.0\n")
        _git(two_vendors, "add", "-A")
        _git(two_vendors, "commit", "-q", "-m", "post-installed")
        _git(two_vendors, "checkout", "-q", "-B", "chore/remove-tool")
        _commit_removal(two_vendors)
        assert not (two_vendors /
                    ".vendored/manifests/tool.post-installed").exists()
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out


# ── Tests: repository-owned registry fields may change (gv-8c5a) ──────────

CHECK_SCRIPT = ROOT / "templates" / "check"
INSTALL_SCRIPT = ROOT / "templates" / "install"
REGISTRY_PATH = ".vendored/manifests/tool.registry"
REGISTRY_NOTE = f"{REGISTRY_PATH} changes vendor-owned field"


@pytest.fixture
def check_repo(registered_tool):
    """registered_tool with this commit's check and installer installed as
    .vendored/check and .vendored/install on main (the branch feature
    checked out again), so the check runs as a command, as in a consumer."""
    import shutil
    _git(registered_tool, "checkout", "-q", "main")
    shutil.copy(CHECK_SCRIPT, registered_tool / ".vendored/check")
    shutil.copy(INSTALL_SCRIPT, registered_tool / ".vendored/install")
    _git(registered_tool, "add", "-A")
    _git(registered_tool, "commit", "-q", "-m", "install the check")
    _git(registered_tool, "checkout", "-q", "-B", "feature")
    return registered_tool


def _run_check(repo, branch="feature", *args):
    """`.vendored/check --base main` as a command, on <branch> as git-cicd
    names it. Returns (exit code, stdout)."""
    import subprocess
    env = dict(os.environ, CICD_SOURCE_BRANCH=branch, GITHUB_HEAD_REF=branch)
    env.pop("GITHUB_BASE_REF", None)
    result = subprocess.run(
        [sys.executable, ".vendored/check", "--base", "main", *args],
        cwd=str(repo), env=env, capture_output=True, text=True)
    return result.returncode, result.stdout


def _commit_registry(repo, registry, message="edit the registry"):
    _write(repo, REGISTRY_PATH, json.dumps(registry))
    _git(repo, "commit", "-q", "-am", message)


class TestRepositoryOwnedRegistryFields:
    def test_reproduced_before_the_fix(self, check_repo):
        """The reported case: an owner's branch flips automerge."""
        _commit_registry(check_repo, dict(TOOL_REGISTRY, automerge=True),
                         "set automerge")
        code, out = _run_check(check_repo, "owner/set-automerge")
        assert code == 0, out
        assert "No vendor file violations detected." in out

    @pytest.mark.parametrize("field,value", [
        ("automerge", True), ("private", True), ("dependency_mode", "warn")])
    def test_repository_owned_field_alone_is_clean(
            self, check_repo, field, value):
        _commit_registry(check_repo, dict(TOOL_REGISTRY, **{field: value}))
        code, out = _run_check(check_repo)
        assert code == 0, out
        assert "No vendor file violations detected." in out

    def test_repository_owned_field_removed_is_clean(self, check_repo):
        _git(check_repo, "checkout", "-q", "main")
        _commit_registry(check_repo, dict(TOOL_REGISTRY, automerge=True))
        _git(check_repo, "checkout", "-q", "-B", "feature")
        _commit_registry(check_repo, TOOL_REGISTRY, "drop automerge")
        code, out = _run_check(check_repo)
        assert code == 0, out

    @pytest.mark.parametrize("field,value", [
        ("allowed", [".vendored/pkg/tool/run"]),
        ("install_branch", "feature"),
        ("protected", [".vendored/pkg/**"]),
        ("repo", "o/other"),
        ("package", "p"),
    ])
    def test_vendor_owned_field_alone_is_a_violation(
            self, check_repo, field, value):
        _commit_registry(check_repo, dict(TOOL_REGISTRY, **{field: value}))
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"  tool:\n    - {REGISTRY_PATH}\n" in out
        assert f"{REGISTRY_NOTE}: {field}\n" in out
        assert ("Outside an install only the repository's own registry "
                "fields (automerge, dependency_mode, private) may change."
                in out)

    def test_vendor_owned_field_removed_is_a_violation(self, check_repo):
        registry = dict(TOOL_REGISTRY)
        del registry["allowed"]
        _commit_registry(check_repo, registry)
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"{REGISTRY_NOTE}: allowed\n" in out

    def test_automerge_with_allowed_names_allowed_only(self, check_repo):
        _commit_registry(check_repo, dict(
            TOOL_REGISTRY, automerge=True,
            allowed=[".vendored/pkg/tool/run"]))
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"{REGISTRY_NOTE}: allowed\n" in out
        assert "automerge (" not in out and ": automerge" not in out

    def test_several_vendor_owned_fields_are_all_named(self, check_repo):
        _commit_registry(check_repo, dict(
            TOOL_REGISTRY, repo="o/x", install_branch="feature"))
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"{REGISTRY_NOTE}s: install_branch, repo\n" in out

    def test_unknown_field_is_a_violation(self, check_repo):
        _commit_registry(check_repo, dict(TOOL_REGISTRY, mystery=1))
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert (f"{REGISTRY_NOTE}: mystery (unknown field, treated as "
                "vendor-owned)\n") in out

    @pytest.mark.parametrize("text", ['{"repo": ', '["o/tool"]'])
    def test_registry_not_a_json_object_is_a_violation(self, check_repo, text):
        _write(check_repo, REGISTRY_PATH, text)
        _git(check_repo, "commit", "-q", "-am", "break the registry")
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"  tool:\n    - {REGISTRY_PATH}\n" in out
        assert f"{REGISTRY_PATH} is not a valid JSON object\n" in out

    def test_registry_deleted_while_installed_is_a_violation(self, check_repo):
        _git(check_repo, "rm", "-q", REGISTRY_PATH)
        _git(check_repo, "commit", "-q", "-m", "delete the registry")
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"    - {REGISTRY_PATH}\n" in out
        assert (f"{REGISTRY_PATH} is deleted while tool stays installed\n"
                in out)

    def test_widening_allowed_and_editing_a_protected_file_reports_both(
            self, check_repo):
        _commit_registry(check_repo, dict(TOOL_REGISTRY, allowed=[
            ".vendored/pkg/tool/settings.json", ".vendored/pkg/tool/run"]))
        (check_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(check_repo, "commit", "-q", "-am", "use it")
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert (f"  tool:\n    - {REGISTRY_PATH}\n"
                "    - .vendored/pkg/tool/run\n") in out
        assert f"{REGISTRY_NOTE}: allowed\n" in out

    def test_automerge_does_not_excuse_a_protected_file(self, check_repo):
        _commit_registry(check_repo, dict(TOOL_REGISTRY, automerge=True))
        (check_repo / ".vendored/pkg/tool/run").write_text("v2\n")
        _git(check_repo, "commit", "-q", "-am", "edit a vendor file")
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert "  tool:\n    - .vendored/pkg/tool/run\n" in out
        assert REGISTRY_PATH not in out

    @pytest.mark.parametrize("name", ["deps", "post-installed"])
    def test_deps_and_post_installed_stay_protected(self, check_repo, name):
        _write(check_repo, f".vendored/manifests/tool.{name}", "changed\n")
        _git(check_repo, "commit", "-q", "-am", f"edit tool.{name}")
        code, out = _run_check(check_repo)
        assert code == 1, out
        assert f"    - .vendored/manifests/tool.{name}\n" in out

    def test_install_branch_rewriting_vendor_owned_fields_is_clean(
            self, check_repo):
        _git(check_repo, "checkout", "-q", "-b", "chore/install-tool-v2")
        _commit_registry(check_repo, dict(
            TOOL_REGISTRY, allowed=[], repo="o/moved", automerge=True))
        code, out = _run_check(check_repo, "chore/install-tool-v2")
        assert code == 0, out

    def test_staged_repository_owned_change_is_clean(self, check_repo):
        _write(check_repo, REGISTRY_PATH,
               json.dumps(dict(TOOL_REGISTRY, automerge=True)))
        _git(check_repo, "add", "-A")
        code, out = _run_check(check_repo, "feature", "--staged")
        assert code == 0, out

    def test_staged_vendor_owned_change_is_a_violation(self, check_repo):
        _write(check_repo, REGISTRY_PATH,
               json.dumps(dict(TOOL_REGISTRY, repo="o/x")))
        _git(check_repo, "add", "-A")
        code, out = _run_check(check_repo, "feature", "--staged")
        assert code == 1, out
        assert f"{REGISTRY_NOTE}: repo\n" in out

    def test_without_the_installer_the_check_fails_loudly(self, check_repo):
        _git(check_repo, "rm", "-q", ".vendored/install")
        _commit_registry(check_repo, dict(TOOL_REGISTRY, automerge=True),
                         "drop the installer, set automerge")
        code, out = _run_check(check_repo)
        assert code == 1
        assert "::error::cannot read the registry fields from the installer" \
            in out


class TestRegistryChangeInProcess:
    """The same rules through the module (counted by coverage)."""

    def test_repository_owned_change_is_clean(
            self, registered_tool, monkeypatch, capsys):
        _set_registry(registered_tool, automerge=True, private=True,
                      dependency_mode="warn")
        _git(registered_tool, "commit", "-q", "-am", "repository fields")
        assert _run_main(monkeypatch, "--base", "main") == 0
        assert "No vendor file violations detected." in capsys.readouterr().out

    def test_vendor_owned_change_names_the_field(
            self, registered_tool, monkeypatch, capsys):
        _set_registry(registered_tool, automerge=True, support="x", odd=2)
        _git(registered_tool, "commit", "-q", "-am", "vendor fields")
        assert _run_main(monkeypatch, "--base", "main") == 1
        out = capsys.readouterr().out
        assert (f"{REGISTRY_NOTE}s: odd (unknown field, treated as "
                "vendor-owned), support\n") in out

    def test_invalid_head_registry_still_registers_the_vendor(
            self, registered_tool, monkeypatch, capsys):
        _write(registered_tool, REGISTRY_PATH, "not json")
        _git(registered_tool, "commit", "-q", "-am", "break it")
        assert check.read_config()["vendors"]["tool"] == {}
        assert _run_main(monkeypatch, "--base", "main") == 1
        assert f"{REGISTRY_PATH} is not a valid JSON object\n" in \
            capsys.readouterr().out

    def test_invalid_base_registry_is_a_violation_when_changed(
            self, registered_tool):
        _git(registered_tool, "checkout", "-q", "main")
        _write(registered_tool, REGISTRY_PATH, "not json")
        _git(registered_tool, "commit", "-q", "-am", "broken at the base")
        _git(registered_tool, "checkout", "-q", "-B", "feature")
        _set_registry(registered_tool, automerge=True)
        _git(registered_tool, "commit", "-q", "-am", "repair it")
        assert check.registry_change("tool", "main", "HEAD") == (
            f"{REGISTRY_PATH} is not a valid JSON object at the base")

    def test_field_sets_are_the_installers(self, monkeypatch):
        monkeypatch.setattr(check, "_FIELD_SETS", None)
        vendor_owned, repo_owned = check.registry_field_sets()
        assert vendor_owned == {"repo", "package", "install_branch",
                                "protected", "allowed", "dogfood", "support"}
        assert repo_owned == {"private", "automerge", "dependency_mode"}

    def test_missing_installer_exits_1(self, monkeypatch, tmp_path, capsys):
        monkeypatch.setattr(check, "_FIELD_SETS", None)
        monkeypatch.setattr(check, "INSTALLER_PATH",
                            str(tmp_path / "no-installer"))
        with pytest.raises(SystemExit) as exc_info:
            check.registry_field_sets()
        assert exc_info.value.code == 1
        assert "cannot read the registry fields" in capsys.readouterr().out
