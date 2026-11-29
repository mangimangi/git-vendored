#!/bin/bash
# NOTE: this repository's own copy of the step git-vendored ships as
# templates/remove-vendored.sh (installed at .vendored/pkg/git-vendored/remove-vendored.sh,
# its job in .vendored/pkg/git-vendored/jobs.json). This repository can
# include the shipped job only once a release that installs it is installed
# here; a later change makes that switch and removes this script. Until then
# a fix is made in both.
#
# ci/remove-vendored.sh - the step of git-vendored's own `remove-vendored`
# job (started by hand only): remove one vendor with the installed
# .vendored/remove and open the removal pull request. .vendored/remove
# commits the removal on chore/remove-<vendor>, pushes it and opens the pull
# request into the current branch; it never requests auto-merge.
#
# git-cicd hands the job's declared input to the step as CICD_INPUT_VENDOR
# (required). It is one element of an argv array, never part of a shell
# string, so a value is passed verbatim and never executed. An empty value is
# refused before anything runs.
#
# .vendored/remove reads its write token from CICD_WRITE_TOKEN (else the
# deprecated VENDOR_PAT) and runs gh with it. As in ci/update-vendored.sh, a
# non-empty CICD_WRITE_TOKEN also becomes GH_TOKEN; otherwise GH_TOKEN and
# GITHUB_TOKEN are left as they are. No token is printed.
set -euo pipefail

VENDOR="${CICD_INPUT_VENDOR:-}"
if [ -z "$VENDOR" ]; then
    echo "ci/remove-vendored.sh: the vendor input is required (the vendor to remove)" >&2
    exit 2
fi
ARGS=(.vendored/remove "$VENDOR" --pr)
if [ -n "${CICD_WRITE_TOKEN:-}" ]; then
    export GH_TOKEN="$CICD_WRITE_TOKEN"
fi
exec python3 "${ARGS[@]}"
