#!/bin/bash
# ci/real-install.sh - the step of git-vendored's own `real-install` job: a
# real install through git from inside the CI checkout, on every pull
# request, before anything is released. It is the only check that reaches
# the network; the unit tests read local repositories only.
#
# Each case runs in its own scratch repository made with mktemp under the
# checkout (removed on exit). Every case first:
#   1. `git init`s it and copies the checkout's local http.*.extraheader
#      entries (actions/checkout leaves one with the workflow's token) into
#      its local config, so the scratch carries the checkout's authorization
#      header as a consumer's checkout does (v0.0.32 failed exactly there:
#      `Cannot access repo`). The values are never printed.
#   2. bootstraps the candidate, this commit's code:
#      VENDOR_CHECKOUT=<checkout> bash <checkout>/install.sh $(cat VERSION)
#
# The cases:
#   absent   - git-deps is not installed. Installs $VENDOR_SPEC at
#              $INSTALL_VERSION through git (`.vendored/install <spec>
#              --version ...`), then updates it to $UPDATE_VERSION through
#              the update path (`.vendored/install <name> --version ...`).
#              After each: the manifest's version is the pinned one, every
#              file in its .files exists and its .commit is set; each step is
#              committed, and `.vendored/check --base <install commit>`
#              passes on the update commit, run as on the vendor's install
#              branch (CICD_SOURCE_BRANCH and GITHUB_HEAD_REF =
#              chore/install-<name>). The install prints the one line saying
#              labels were not consulted.
#   present  - git-deps $GIT_DEPS_VERSION installed with the candidate's
#              installer. `.vendored/install git-vendored --version
#              $LABELLED_VERSION` (labelled `defect` in git-vendored's
#              git-deps.labels.json, fixed in $FIXED_IN) is refused through
#              the handover: it exits non-zero, prints the label and `fixed
#              in $FIXED_IN`, and leaves `git status --porcelain` unchanged.
#              Then `.vendored/install git-vendored` (latest) installs the
#              version `git-deps resolve` answers for git-vendored, never
#              0.0.32 or 0.0.33 (the labelled history).
#   override - git-deps installed, and GIT_DEPS_OVERRIDES set to override
#              git-vendored ($GV_URL, the URL the installer asks git-deps
#              about) to the commit at the head of its main branch (read
#              with `git ls-remote`). The candidate's installer, run from the
#              checkout (so no handover to an older installer), refuses
#              `git-vendored --pr` before changing anything, then installs
#              git-vendored at that commit: the manifest's version and
#              .commit are the sha, and the override line is printed.
#              That install writes main's .vendored/install, so the
#              candidate re-execs it (--post-install-only): the line,
#              printed before, must be flushed first or it is lost when
#              stdout is a file, as here (gv-de3f).
#              git-vendored is the overridden vendor because its install.sh
#              installs from VENDOR_CHECKOUT; git-semver's downloads files at
#              tag v<version>, so it cannot install an unreleased commit.
#
# The cases run once with no token (GH_TOKEN, GITHUB_TOKEN, CICD_READ_TOKEN,
# CICD_WRITE_TOKEN and VENDOR_PAT unset), then, when the job's declared
# CICD_WRITE_TOKEN is non-empty, once more, each in a fresh scratch, with
# GH_TOKEN set from it (the token update-vendored hands .vendored/install).
# A pull request from a fork has no secret: then only the anonymous run
# happens, and the step says so. No token is printed (no set -x; it is only
# ever in the environment). No pull request is opened, nothing is pushed, no
# gh, no platform API call.
set -euo pipefail

VENDOR_SPEC="mangimangi/git-semver"
VENDOR_NAME="git-semver"
INSTALL_VERSION="0.1.2"
UPDATE_VERSION="0.2.0"
GIT_DEPS_SPEC="mangimangi/git-deps"
GIT_DEPS_VERSION="0.2.0"
GIT_DEPS=".vendored/pkg/git-deps/git-deps"
GV_URL="https://github.com/mangimangi/git-vendored.git"
LABELLED_VERSION="0.0.33"
FIXED_IN="0.0.34"
NOT_CONSULTED="labels were not consulted"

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

# run_logged <log> <cmd...>: run a command, its output shown and kept in
# <log>; its exit status is returned.
run_logged() {
    local log="$1" status
    shift
    set +e
    "$@" > "$log" 2>&1
    status=$?
    set -e
    cat "$log"
    return "$status"
}

# expect_in <log> <text>: <text> was printed.
expect_in() {
    grep -qF -- "$2" "$1" || fail "expected in the output: $2"
}

bootstrap() {
    git init -q .
    copy_extraheaders "$PWD"
    VENDOR_CHECKOUT="$CHECKOUT" bash "$CHECKOUT/install.sh" "$CANDIDATE"
    commit "bootstrap git-vendored $CANDIDATE"
}

install_git_deps() {
    python3 .vendored/install "$GIT_DEPS_SPEC" --version "$GIT_DEPS_VERSION"
    [ -x "$GIT_DEPS" ] || fail "$GIT_DEPS is not installed"
    commit "install git-deps $GIT_DEPS_VERSION"
}

case_absent() {
    local base log="$SCRATCH_LOG"
    bootstrap
    run_logged "$log" python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION" \
        || fail "install of $VENDOR_SPEC $INSTALL_VERSION failed"
    expect_in "$log" "$NOT_CONSULTED"
    check_installed "$INSTALL_VERSION"
    commit "install $VENDOR_NAME $INSTALL_VERSION"
    base="$(git rev-parse HEAD)"
    python3 .vendored/install "$VENDOR_NAME" --version "$UPDATE_VERSION"
    check_installed "$UPDATE_VERSION"
    commit "update $VENDOR_NAME $UPDATE_VERSION"
    CICD_SOURCE_BRANCH="chore/install-$VENDOR_NAME" \
        GITHUB_HEAD_REF="chore/install-$VENDOR_NAME" \
        python3 .vendored/check --base "$base"
}

case_present() {
    local before have want log="$SCRATCH_LOG"
    bootstrap
    install_git_deps
    before="$(git status --porcelain)"
    if run_logged "$log" python3 .vendored/install git-vendored --version "$LABELLED_VERSION"; then
        fail "git-vendored $LABELLED_VERSION (labelled) was not refused"
    fi
    expect_in "$log" "defect: "
    expect_in "$log" "fixed in $FIXED_IN"
    [ "$(git status --porcelain)" = "$before" ] \
        || fail "the refused install changed the working tree"
    echo "real-install: git-vendored $LABELLED_VERSION refused, nothing changed"
    python3 .vendored/install git-vendored
    have="$(cat .vendored/manifests/git-vendored.version)"
    case "$have" in
        0.0.32|0.0.33) fail "latest installed the labelled git-vendored $have" ;;
    esac
    want="$("$GIT_DEPS" resolve --source "git:$GV_URL" --json \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)["version"])')"
    [ "$have" = "$want" ] || fail "git-vendored is at $have, git-deps resolves $want"
    echo "real-install: latest git-vendored is $have, past the labelled history"
}

case_override() {
    local sha before have log="$SCRATCH_LOG"
    bootstrap
    install_git_deps
    sha="$(git ls-remote "$GV_URL" refs/heads/main)"
    sha="${sha%%[[:space:]]*}"
    [ -n "$sha" ] || fail "cannot read the head of $GV_URL main"
    export GIT_DEPS_OVERRIDES="$GV_URL=$sha"
    before="$(git status --porcelain)"
    if run_logged "$log" python3 "$CHECKOUT/templates/install" git-vendored --pr; then
        fail "--pr under an override was not refused"
    fi
    expect_in "$log" "--pr is refused while GIT_DEPS_OVERRIDES is set"
    [ "$(git status --porcelain)" = "$before" ] \
        || fail "the refused --pr changed the working tree"
    run_logged "$log" python3 "$CHECKOUT/templates/install" git-vendored \
        || fail "install of git-vendored at the override failed"
    unset GIT_DEPS_OVERRIDES
    expect_in "$log" "installing override $sha ($sha)"
    have="$(cat .vendored/manifests/git-vendored.version)"
    [ "$have" = "$sha" ] || fail "git-vendored's version is $have, expected the override $sha"
    have="$(cat .vendored/manifests/git-vendored.commit)"
    [ "$have" = "$sha" ] || fail "git-vendored's commit is $have, expected $sha"
    echo "real-install: git-vendored installed at override $sha"
}

# run_case <case> <label> [token]: one case in a fresh scratch repository.
run_case() {
    local name="$1" label="$2" token="${3:-}" scratch status
    scratch="$(mktemp -d "$CHECKOUT/.real-install.XXXXXX")"
    SCRATCHES+=("$scratch")
    echo "real-install: $label run, git-deps $name"
    # The subshell is not in an `||` list, so `set -e` holds inside it.
    set +e
    (
        set -e
        cd "$scratch"
        # Inside .git: kept out of `git status`, removed with the scratch.
        SCRATCH_LOG=".git/real-install.log"
        if [ -n "$token" ]; then
            export GH_TOKEN="$token"
        fi
        "case_$name"
    )
    status=$?
    set -e
    [ "$status" -eq 0 ] || fail "$label run, git-deps $name, failed (exit $status)"
    rm -rf "$scratch"
    echo "real-install: $label run, git-deps $name, passed"
}

# run_once <label> [token]: the three cases.
run_once() {
    local name
    for name in absent present override; do
        run_case "$name" "$@"
    done
    echo "real-install: $1 run passed"
}

run_once anonymous
if [ -n "$TOKEN" ]; then
    run_once "token (CICD_WRITE_TOKEN)" "$TOKEN"
else
    echo "real-install: no CICD_WRITE_TOKEN (a pull request from a fork has none): anonymous run only"
fi
unset TOKEN
echo "real-install: passed"
