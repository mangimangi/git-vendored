#!/bin/bash
# .vendored/pkg/git-vendored/update-vendored.sh - shipped by git-vendored:
# the step of the `update-vendored` job in .vendored/pkg/git-vendored/jobs.json
# (a git-cicd job a repository takes with an include line; see git-vendored's
# README, "The jobs git-vendored ships"). It installs or updates vendors with
# the repository's .vendored/install and opens a pull request. Run it from
# the repository's root. .vendored/install hands over to the target
# git-vendored first (it runs that version's installer with the same
# arguments), so the job works even when the installed version is defective.
#
# Inputs, as git-cicd hands a job's declared inputs to its step:
# CICD_INPUT_VENDOR (default all), CICD_INPUT_VERSION (default latest) and
# CICD_INPUT_PRIVATE ("true" adds --private). An input left empty gets its
# default. Each input is one element of an argv array, never part of a shell
# string, so a value is passed verbatim and never executed.
#
# There is no allow-labelled input and --allow-labelled is never passed: the
# update must never bring in a version a label (defect, eol) rules out.
# .vendored/install reads each vendor's labels itself, so `latest` passes
# over such versions and a run naming one (version=X.Y.Z) is refused.
#
# .vendored/install reads a public vendor with GITHUB_TOKEN, then GH_TOKEN,
# a private one with CICD_READ_TOKEN, CICD_WRITE_TOKEN, then VENDOR_PAT, and
# opens the pull request with CICD_WRITE_TOKEN, else VENDOR_PAT (README,
# "Tokens"). The first of CICD_WRITE_TOKEN and VENDOR_PAT that is non-empty
# becomes GH_TOKEN; otherwise GH_TOKEN and GITHUB_TOKEN are left as they
# are. VENDOR_PAT is the old name of CICD_WRITE_TOKEN: when it is the one
# used, one line on stderr says so and it is passed on as CICD_WRITE_TOKEN
# (so .vendored/install does not say it again). No token is printed.
set -euo pipefail

ARGS=(.vendored/install "${CICD_INPUT_VENDOR:-all}"
      --version "${CICD_INPUT_VERSION:-latest}" --pr --deps=install)
if [ "${CICD_INPUT_PRIVATE:-}" = "true" ]; then
    ARGS+=(--private)
fi
WRITE_TOKEN="${CICD_WRITE_TOKEN:-${VENDOR_PAT:-}}"
if [ -z "${CICD_WRITE_TOKEN:-}" ] && [ -n "${VENDOR_PAT:-}" ]; then
    echo "update-vendored: VENDOR_PAT is the old name of CICD_WRITE_TOKEN;" \
         "it is still read for this release: use CICD_WRITE_TOKEN instead" >&2
    export CICD_WRITE_TOKEN="$VENDOR_PAT"
fi
if [ -n "$WRITE_TOKEN" ]; then
    export GH_TOKEN="$WRITE_TOKEN"
fi
unset WRITE_TOKEN
exec python3 "${ARGS[@]}"
