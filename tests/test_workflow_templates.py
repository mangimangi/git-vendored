"""The workflow templates git-vendored ships (gv-38d8.7).

A workflow input is text a person types. Written into a ``run:`` script as a
``${{ inputs.X }}`` expression, GitHub substitutes it before the shell reads
the script, so the text is run as shell. The templates pass every input
through ``env:`` and use it as a quoted shell variable instead.

The first test scans every template in templates/github/workflows/ for an
inputs expression inside a ``run:`` block. The others run the
install-vendored step's ``run:`` body under bash, with its environment set as
GitHub would set it and a stub ``python3`` first on PATH that records the
arguments it was given: no network and no real installer.
"""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / "templates" / "github" / "workflows"
INSTALL_WORKFLOW = WORKFLOWS / "install-vendored.yml"


def _templates():
    return sorted(p for p in WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))


def _steps(workflow):
    data = yaml.safe_load(workflow.read_text())
    for job in (data.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            yield step


def test_there_are_templates_to_scan():
    names = [p.name for p in _templates()]
    assert "install-vendored.yml" in names
    assert "check-vendor.yml" in names


@pytest.mark.parametrize("workflow", _templates(), ids=lambda p: p.name)
def test_no_inputs_expression_inside_a_run_block(workflow):
    for step in _steps(workflow):
        run = step.get("run")
        if run is None:
            continue
        assert "${{ inputs." not in run and "${{inputs." not in run, (
            f"{workflow.name}: step {step.get('name')!r} puts a workflow input "
            "into its run: script as shell text; pass it through env: instead")


def _install_step():
    for step in _steps(INSTALL_WORKFLOW):
        if step.get("name") == "Run vendored install":
            return step
    raise AssertionError("install-vendored.yml has no 'Run vendored install' step")


def _input_env(step):
    """The step's env entries fed from an input, as {VAR: input name}."""
    found = {}
    for name, value in (step.get("env") or {}).items():
        text = str(value).strip()
        if text.startswith("${{") and "inputs." in text:
            found[name] = text.split("inputs.", 1)[1].split()[0].rstrip("}")
    return found


def test_every_input_reaches_the_step_through_env():
    assert set(_input_env(_install_step()).values()) == {"vendor", "version", "private"}


def _run_step(tmp_path, **inputs):
    """Run the step's script with the inputs given as GitHub would pass them.

    An input not given is the empty string, as GitHub renders an input a
    trigger did not supply (schedule, or workflow_call without it).
    """
    step = _install_step()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "argv"
    stub = bin_dir / "python3"
    stub.write_text(
        "#!/bin/bash\n"
        f"for a in \"$@\"; do printf '%s\\0' \"$a\"; done > {record}\n")
    stub.chmod(0o755)
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    for var, name in _input_env(step).items():
        env[var] = inputs.get(name, "")
    result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path,
                            env=env, capture_output=True, text=True)
    argv = record.read_text().split("\0")[:-1] if record.exists() else None
    return result, argv


def test_injection_text_reaches_install_as_one_argument(tmp_path):
    vendor = 'x"; echo INJECTED; "'
    result, argv = _run_step(tmp_path, vendor=vendor, version="1.2.3")
    assert result.returncode == 0, result.stderr
    assert "INJECTED" not in result.stdout
    assert "INJECTED" not in result.stderr
    assert argv == [".vendored/install", vendor, "--version", "1.2.3",
                    "--pr", "--deps=install"]


def test_injection_text_in_version_is_one_argument(tmp_path):
    version = "$(echo INJECTED)"
    result, argv = _run_step(tmp_path, vendor="git-semver", version=version)
    assert result.returncode == 0, result.stderr
    assert "INJECTED" not in result.stdout + result.stderr
    assert argv[3] == version


def test_private_true_adds_private(tmp_path):
    result, argv = _run_step(tmp_path, vendor="owner/repo", version="latest",
                             private="true")
    assert result.returncode == 0, result.stderr
    assert argv == [".vendored/install", "owner/repo", "--version", "latest",
                    "--pr", "--deps=install", "--private"]


def test_private_false_adds_nothing(tmp_path):
    result, argv = _run_step(tmp_path, vendor="git-semver", private="false")
    assert result.returncode == 0, result.stderr
    assert "--private" not in argv


def test_unset_inputs_give_all_and_latest(tmp_path):
    result, argv = _run_step(tmp_path)
    assert result.returncode == 0, result.stderr
    assert argv == [".vendored/install", "all", "--version", "latest",
                    "--pr", "--deps=install"]
