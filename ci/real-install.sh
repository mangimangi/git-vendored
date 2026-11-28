#!/bin/bash
# ci/real-install.sh - the step of git-vendored's own `real-install` job: a
# real install through git from inside the CI checkout, on every pull
# request, before anything is released. It is the only check that reaches
# the network; the unit tests read local repositories only.
#
# In a scratch repository made with mktemp under the checkout (removed on
# exit) it:
#   1. `git init`s it and copies the checkout's local http.*.extraheader
#      entries (actions/checkout leaves one with the workflow's token) into
#      its local config, so the scratch carries the checkout's authorization
#      header as a consumer's checkout does (v0.0.32 failed exactly there:
#      `Cannot access repo`). The values are never printed.
#   2. bootstraps the candidate, this commit's code:
#      VENDOR_CHECKOUT=<checkout> bash <checkout>/install.sh $(cat VERSION)
#   3. installs $VENDOR_SPEC at $INSTALL_VERSION through git
#      (`.vendored/install <spec> --version ...`), then updates it to
#      $UPDATE_VERSION through the update path (`.vendored/install <name>
#      --version ...`), with the candidate's installer.
#   4. after each: the manifest's version is the pinned one, every file in
#      its .files exists and its .commit is set; each step is committed, and
#      `.vendored/check --base <install commit>` passes on the update commit,
#      run as on the vendor's install branch (CICD_SOURCE_BRANCH and
#      GITHUB_HEAD_REF = chore/install-<name>).
#
# It runs once with no token (GH_TOKEN, GITHUB_TOKEN, CICD_READ_TOKEN,
# CICD_WRITE_TOKEN and VENDOR_PAT unset), then, when the job's declared
# CICD_WRITE_TOKEN is non-empty, once more in a fresh scratch with
# GH_TOKEN set from it (the token update-vendored hands .vendored/install).
# A pull request from a fork has no secret: then only the anonymous run
# happens, and the step says so. No token is printed (no set -x; it is only
# ever in the environment). No --pr, no push, no gh, no platform API call.
set -euo pipefail

VENDOR_SPEC="mangimangi/git-semver"
VENDOR_NAME="git-semver"
INSTALL_VERSION="0.1.2"
UPDATE_VERSION="0.2.0"

CHECKOUT="$(pwd)"
CANDIDATE="$(cat "$CHECKOUT/VERSION")"
TOKEN="${CICD_WRITE_TOKEN:-}"
unset GH_TOKEN GITHUB_TOKEN CICD_READ_TOKEN CICD_WRITE_TOKEN VENDOR_PAT

SCRATCHES=()
cleanup() {
    local dir
    for dir in "${SCRATCHES[@]+"${SCRATCHES[@]}"}"; do
        rm -rf "$dir"
    done
}
trap cleanup EXIT

fail() {
    echo "::error::real-install: $*" >&2
    exit 1
}

commit() {
    git add -A
    git -c user.name=real-install -c user.email=real-install@invalid \
        -c commit.gpgsign=false commit -q -m "$1"
}

# copy_extraheaders <scratch>: the checkout's local http.*.extraheader
# entries, added to the scratch's local config. Values are not printed.
copy_extraheaders() {
    local scratch="$1" entries key value count=0
    entries="$(git -C "$CHECKOUT" config --local --get-regexp \
        '^http\..*extraheader$' 2>/dev/null || true)"
    while read -r key value; do
        [ -n "$key" ] || continue
        git -C "$scratch" config --local --add "$key" "$value"
        count=$((count + 1))
    done <<< "$entries"
    echo "real-install: copied $count http extraheader entr$([ "$count" = 1 ] && echo y || echo ies) from the checkout"
}

# check_installed <version>: the vendor's manifests after an install.
check_installed() {
    local want="$1" manifest=".vendored/manifests/$VENDOR_NAME" have file
    [ -f "$manifest.version" ] || fail "$manifest.version is missing"
    have="$(cat "$manifest.version")"
    [ "$have" = "$want" ] || fail "$VENDOR_NAME is at $have, expected $want"
    [ -s "$manifest.commit" ] || fail "$manifest.commit is not set"
    [ -f "$manifest.files" ] || fail "$manifest.files is missing"
    while IFS= read -r file; do
        [ -z "$file" ] || [ -e "$file" ] || fail "$file (in $manifest.files) is missing"
    done < "$manifest.files"
    echo "real-install: $VENDOR_NAME $want installed, manifests complete"
}

# run_once <label> [token]: one full run in a fresh scratch repository.
run_once() {
    local label="$1" token="${2:-}" scratch status
    scratch="$(mktemp -d "$CHECKOUT/.real-install.XXXXXX")"
    SCRATCHES+=("$scratch")
    echo "real-install: $label run"
    # The subshell is not in an `||` list, so `set -e` holds inside it.
    set +e
    (
        set -e
        cd "$scratch"
        git init -q .
        copy_extraheaders "$scratch"
        if [ -n "$token" ]; then
            export GH_TOKEN="$token"
        fi
        VENDOR_CHECKOUT="$CHECKOUT" bash "$CHECKOUT/install.sh" "$CANDIDATE"
        commit "bootstrap git-vendored $CANDIDATE"
        python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION"
        check_installed "$INSTALL_VERSION"
        commit "install $VENDOR_NAME $INSTALL_VERSION"
        local base
        base="$(git rev-parse HEAD)"
        python3 .vendored/install "$VENDOR_NAME" --version "$UPDATE_VERSION"
        check_installed "$UPDATE_VERSION"
        commit "update $VENDOR_NAME $UPDATE_VERSION"
        CICD_SOURCE_BRANCH="chore/install-$VENDOR_NAME" \
            GITHUB_HEAD_REF="chore/install-$VENDOR_NAME" \
            python3 .vendored/check --base "$base"
    )
    status=$?
    set -e
    [ "$status" -eq 0 ] || fail "$label run failed (exit $status)"
    rm -rf "$scratch"
    echo "real-install: $label run passed"
}

run_once anonymous
if [ -n "$TOKEN" ]; then
    run_once "token (CICD_WRITE_TOKEN)" "$TOKEN"
else
    echo "real-install: no CICD_WRITE_TOKEN (a pull request from a fork has none): anonymous run only"
fi
unset TOKEN
echo "real-install: passed"
