#!/bin/bash
# .vendored/pkg/git-vendored/remove-vendored.sh - shipped by git-vendored:
# the step of the `remove-vendored` job in .vendored/pkg/git-vendored/jobs.json
# (a git-cicd job a repository takes with an include line; see git-vendored's
# README, "The jobs git-vendored ships"). It removes one vendor with the
# repository's .vendored/remove and opens the removal pull request. Run it
# from the repository's root. .vendored/remove commits the removal on
# chore/remove-<vendor>, pushes it and opens the pull request into the
# current branch; it never requests auto-merge.
#
# Input, as git-cicd hands a job's declared input to its step:
# CICD_INPUT_VENDOR (required). It is one element of an argv array, never
# part of a shell string, so a value is passed verbatim and never executed.
# An empty value is refused before anything runs.
#
# .vendored/remove reads its write token from CICD_WRITE_TOKEN (else the
# deprecated VENDOR_PAT) and runs gh with it. A non-empty CICD_WRITE_TOKEN
# also becomes GH_TOKEN; otherwise GH_TOKEN and GITHUB_TOKEN are left as they
# are. No token is printed.
set -euo pipefail

VENDOR="${CICD_INPUT_VENDOR:-}"
if [ -z "$VENDOR" ]; then
    echo "remove-vendored.sh: the vendor input is required (the vendor to remove)" >&2
    exit 2
fi
ARGS=(.vendored/remove "$VENDOR" --pr)
if [ -n "${CICD_WRITE_TOKEN:-}" ]; then
    export GH_TOKEN="$CICD_WRITE_TOKEN"
fi
exec python3 "${ARGS[@]}"
