#!/bin/bash
# NOTE: this repository's own copy of the step git-vendored ships as
# templates/update-vendored.sh (installed at .vendored/pkg/git-vendored/update-vendored.sh,
# its job in .vendored/pkg/git-vendored/jobs.json). This repository can
# include the shipped job only once a release that installs it is installed
# here; a later change makes that switch and removes this script. Until then
# a fix is made in both.
#
# ci/update-vendored.sh - the step of git-vendored's own `update-vendored`
# job: install or update vendors with the installed .vendored/install and
# open a pull request. The installed .vendored/install hands over to the
# target git-vendored first (it runs that version's installer with the same
# arguments), so the job works even when the installed version is defective.
#
# git-cicd hands the job's declared inputs to the step as CICD_INPUT_
# variables: CICD_INPUT_VENDOR (default all), CICD_INPUT_VERSION (default
# latest) and CICD_INPUT_PRIVATE ("true" adds --private). The job is started,
# never scheduled (by the workspace's roll-out or by hand); an input left
# empty gets its default. Each input is one element of an argv array, never part of a shell
# string, so a value is passed verbatim and never executed.
#
# Labels: there is no allow-labelled input and --allow-labelled is never
# passed. The update job must never bring in a version a label (defect, eol)
# rules out: .vendored/install reads each vendor's git-deps.labels.json
# itself, so `latest` passes over such versions and a run naming one
# (version=X.Y.Z) is refused.
#
# .vendored/install reads its token from GH_TOKEN/GITHUB_TOKEN (and its write
# token from CICD_WRITE_TOKEN, else the deprecated VENDOR_PAT). The first of
# the CICD_WRITE_TOKEN and VENDOR_PAT secrets that is non-empty becomes
# GH_TOKEN; otherwise GH_TOKEN and GITHUB_TOKEN are left as they are. No
# token is printed.
set -euo pipefail

ARGS=(.vendored/install "${CICD_INPUT_VENDOR:-all}"
      --version "${CICD_INPUT_VERSION:-latest}" --pr --deps=install)
if [ "${CICD_INPUT_PRIVATE:-}" = "true" ]; then
    ARGS+=(--private)
fi
WRITE_TOKEN="${CICD_WRITE_TOKEN:-${VENDOR_PAT:-}}"
if [ -n "$WRITE_TOKEN" ]; then
    export GH_TOKEN="$WRITE_TOKEN"
fi
unset WRITE_TOKEN
exec python3 "${ARGS[@]}"
