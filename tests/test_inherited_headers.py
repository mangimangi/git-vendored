"""The installer's git commands carry only the credentials it chose.

actions/checkout leaves `http.https://github.com/.extraheader` with the
workflow's own token in the repository's local config. http.extraHeader is
multi-valued, so a git command run inside that checkout would send that
header next to the installer's own, and the host refuses two Authorization
headers. These tests run real git from inside a repository whose local config
carries such headers, against a loopback HTTP server that records every
Authorization header it is sent (127.0.0.1 only: nothing leaves the machine),
and against a file:// vendor.
"""

import base64
import http.server
import importlib.machinery
import importlib.util
import os
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


inst = _load("vendored_install_headers", ROOT / "templates" / "install")

SENTINEL = "sentinel-token-7c03"
INHERITED = "AUTHORIZATION: basic aW5oZXJpdGVkOnRva2Vu"


class _Recorder(http.server.BaseHTTPRequestHandler):
    seen = None

    def do_GET(self):
        self.seen.append(self.headers.get_all("Authorization") or [])
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    """A loopback HTTP server; yields (base URL, list of headers per request)."""
    seen = []
    handler = type("Handler", (_Recorder,), {"seen": seen})
    httpd = http.server.HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    # conftest allows git only file://; this test reaches loopback only.
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file:http")
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", seen
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
def checkout(vendor_repo, tmp_path, monkeypatch, server):
    """cwd: a repository whose local config carries inherited headers."""
    base, _ = server
    repo = tmp_path / "checkout"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    def config(key, value):
        subprocess.run(["git", "-C", str(repo), "config", "--add", key, value],
                       check=True)
    config("http.https://example.invalid/.extraheader", INHERITED)
    config(f"http.{base}/.extraheader", INHERITED)
    config(f"http.{base}/o/tool.git.extraheader", INHERITED)
    config("http.extraheader", INHERITED)
    monkeypatch.chdir(repo)
    # A caller's own GIT_CONFIG_* header is not sent either.
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "http.extraheader")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", INHERITED)
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS",
                       f"'http.extraheader'='{INHERITED}'")
    return repo


def _basic(token):
    return base64.b64encode(f"x-access-token:{token}".encode()).decode()


class TestVendorRead:
    def test_one_header_with_a_token(self, server, checkout):
        base, seen = server
        tags, detail = inst.ls_remote(f"{base}/o/tool.git", SENTINEL)
        assert tags is None
        assert seen
        for headers in seen:
            assert headers == [f"Basic {_basic(SENTINEL)}"]
        assert SENTINEL not in detail and _basic(SENTINEL) not in detail

    def test_no_header_without_a_token(self, server, checkout):
        base, seen = server
        assert inst.ls_remote_tags(f"{base}/o/tool.git", "") is None
        assert seen
        assert all(headers == [] for headers in seen)

    def test_clone_sends_one_header(self, server, checkout, capsys):
        base, seen = server
        with pytest.raises(SystemExit):
            with inst.fetch_vendor(f"{base}/o/tool.git", "v1.0.0", SENTINEL):
                pass  # pragma: no cover - the fetch fails before this
        assert seen
        assert all(h == [f"Basic {_basic(SENTINEL)}"] for h in seen)
        assert SENTINEL not in capsys.readouterr().out

    def test_unreadable_vendor_shows_gits_message(self, server, checkout,
                                                  capsys):
        base, _ = server
        url = f"{base}/o/tool.git"
        with pytest.raises(SystemExit) as exc_info:
            inst.list_tags(url, SENTINEL)
        assert exc_info.value.code == 1
        lines = capsys.readouterr().out.splitlines()
        assert lines[0] == f"::error::Cannot access repo: {url}"
        assert "not found" in lines[1]
        assert "CICD_READ_TOKEN" in lines[-1]
        text = "\n".join(lines)
        assert SENTINEL not in text and _basic(SENTINEL) not in text

    def test_file_vendor_read_inside_checkout(self, vendor_repo, checkout):
        repo = vendor_repo()
        commit = repo.commit("one")
        repo.tag("v1.0.0")
        assert inst.ls_remote_tags(repo.url, SENTINEL) == {"v1.0.0": commit}


class TestPush:
    def test_push_sends_only_the_write_token(self, server, checkout):
        base, seen = server
        subprocess.run(["git", "remote", "add", "origin",
                        f"{base}/o/tool.git"], check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", "commit", "-q",
                        "--allow-empty", "-m", "x"], check=True)
        result = inst.push_branch("HEAD", SENTINEL)
        assert result.returncode != 0
        assert seen
        assert all([v.lower() for v in h] ==
                   [f"basic {_basic(SENTINEL)}".lower()] for h in seen)
        assert SENTINEL not in result.stderr

    def test_push_url_falls_back_to_github(self, checkout):
        assert inst._push_url() == "https://github.com/"

    def test_push_url_is_origins(self, checkout):
        subprocess.run(["git", "remote", "add", "origin",
                        "https://example.invalid/o/r.git"], check=True)
        assert inst._push_url() == "https://example.invalid/o/r.git"


def test_token_never_in_argv_or_config(vendor_repo, checkout, monkeypatch):
    calls = []
    real_run = subprocess.run

    def spy(cmd, *args, **kwargs):
        calls.append(cmd)
        return real_run(cmd, *args, **kwargs)
    monkeypatch.setattr(inst.subprocess, "run", spy)
    repo = vendor_repo()
    repo.commit("one")
    repo.tag("v1.0.0")
    inst.ls_remote_tags(repo.url, SENTINEL)
    inst.push_branch("HEAD", SENTINEL)
    for cmd in calls:
        assert not any(SENTINEL in p or _basic(SENTINEL) in p for p in cmd)
    config = (checkout / ".git" / "config").read_text()
    assert SENTINEL not in config and _basic(SENTINEL) not in config
    assert os.environ.get("GIT_CONFIG_COUNT") == "1"


class TestHandover:
    """The handover's own git calls send only its header (gv-deff.1)."""

    def _installed(self, checkout, monkeypatch, repo):
        manifests = checkout / ".vendored" / "manifests"
        manifests.mkdir(parents=True)
        (manifests / "git-vendored.registry").write_text(
            '{"repo": "%s"}' % repo)
        installed = checkout / ".vendored" / "install"
        installed.write_text("# installed\n")
        monkeypatch.setattr(inst, "__file__", str(installed))
        monkeypatch.delenv(inst.HANDOVER_ENV, raising=False)

    def test_one_header_and_no_token_in_output(self, server, checkout,
                                               monkeypatch, capsys):
        base, seen = server
        self._installed(checkout, monkeypatch, f"{base}/o/git-vendored.git")
        monkeypatch.setenv("GH_TOKEN", SENTINEL)
        with pytest.raises(SystemExit) as exc_info:
            inst.handover(["all"])
        assert exc_info.value.code == 1
        assert seen
        for headers in seen:
            assert headers == [f"Basic {_basic(SENTINEL)}"]
        captured = capsys.readouterr()
        text = captured.out + captured.err
        assert "::error::git-vendored handover" in text
        assert SENTINEL not in text and _basic(SENTINEL) not in text

    def test_no_header_without_a_token(self, server, checkout, monkeypatch):
        base, seen = server
        self._installed(checkout, monkeypatch, f"{base}/o/git-vendored.git")
        with pytest.raises(SystemExit):
            inst.handover(["git-vendored"])
        assert seen
        assert all(headers == [] for headers in seen)
