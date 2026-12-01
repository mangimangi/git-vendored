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
#      and checks the files it ships for git-cicd to include are installed
#      and listed in its manifest: .vendored/pkg/git-vendored/jobs.json and
#      the step scripts update-vendored.sh and remove-vendored.sh
#      (executable).
#
# No case installs git-deps for the candidate to use: labels and overrides
# are the candidate's own. The cases:
#   install  - installs $VENDOR_SPEC at $INSTALL_VERSION through git
#              (`.vendored/install <spec> --version ...`), then updates it to
#              $UPDATE_VERSION through the update path (`.vendored/install
#              <name> --version ...`). After each: the manifest's version is
#              the pinned one, every file in its .files exists and its
#              .commit is set; each step is committed, and `.vendored/check
#              --base <install commit>` passes on the update commit, run as
#              on the vendor's install branch (CICD_SOURCE_BRANCH and
#              GITHUB_HEAD_REF = chore/install-<name>). Nothing printed
#              names git-deps or says labels were not consulted.
#   labelled - with no git-deps anywhere, `.vendored/install git-vendored
#              --version $LABELLED_VERSION` (labelled `defect` in
#              git-vendored's git-deps.labels.json, fixed in $FIXED_IN) is
#              refused through the handover: it exits non-zero, prints the
#              label and `fixed in $FIXED_IN`, and leaves `git status
#              --porcelain` unchanged. Then `.vendored/install git-vendored`
#              (latest) installs the version this script computes from the
#              tags and labels read through git (release-labels.json,
#              else git-deps.labels.json, as the installer reads them; the newest
#              vX.Y.Z no `defect` or `eol` label rules out), never 0.0.32 or
#              0.0.33 (the labelled history).
#   override - with no git-deps anywhere, VENDORED_OVERRIDES set to
#              override git-vendored ($GV_URL, by its source URL) to the
#              commit at the head of its main branch (read with `git
#              ls-remote`). The candidate's installer, run from the checkout
#              (so no handover to an older installer), refuses
#              `git-vendored --pr` before changing anything, then installs
#              git-vendored at that commit: the manifest's version and
#              .commit are the sha, and the override line is printed.
#              The new name is used here (this commit's code reads it); the
#              cases below keep the old GIT_DEPS_OVERRIDES, which a released
#              git-vendored's handover reads, so they prove it still works.
#              That install writes main's .vendored/install, so the
#              candidate re-execs it (--post-install-only): the line,
#              printed before, must be flushed first or it is lost when
#              stdout is a file, as here (gv-de3f).
#              git-vendored is the overridden vendor because its install.sh
#              installs from VENDOR_CHECKOUT; git-semver's downloads files at
#              tag v<version>, so it cannot install an unreleased commit.
#   legacy   - a repository as 0.2.3 left it: git-vendored $LEGACY_RELEASE
#              bootstrapped from its release and registered, git-deps
#              $GIT_DEPS_VERSION installed from its release (0.2.3 honours
#              an override only through git-deps) and $VENDOR_SPEC at
#              $INSTALL_VERSION. `.vendored/install all` with
#              GIT_DEPS_OVERRIDES setting git-vendored to the commit under
#              test upgrades it to the candidate. Then the installed git-deps
#              and one first on PATH are replaced by tripwires, and the
#              candidate installs again (`.vendored/install $VENDOR_NAME
#              --version $UPDATE_VERSION`, then `all` under the override):
#              both succeed and the tripwire is never run. That second
#              `all` finds git-vendored already at the override ("already
#              at override <sha> (<sha>), skipping"), so only its manifests
#              are checked: results= lists only the vendors a run changed.
#   remove   - the candidate bootstrapped, $VENDOR_SPEC installed and
#              committed, then on branch chore/remove-$VENDOR_NAME
#              `.vendored/remove $VENDOR_NAME --force` (which names that
#              branch) and a commit: `.vendored/check --base <install
#              commit>` passes as on chore/remove-$VENDOR_NAME and fails as
#              on any other branch. Then, back on the starting branch with
#              $VENDOR_NAME installed, `.vendored/remove $VENDOR_NAME --pr`
#              against a scratch bare origin, gh (the pull request call,
#              the only part replaced) a stub: the pushed branch is one
#              commit on the install commit and passes `.vendored/check`
#              there, the call is gh pr create from the branch into the
#              starting branch with the write token, the checkout is back
#              on the starting branch and clean, and the (fake) token is
#              never printed.
#   upgrade  - the update job's path, from an installed release to this
#              commit (gv-27ec). The newest released git-vendored (the
#              highest v<X.Y.Z> tag of $GV_URL) is bootstrapped with its own
#              install.sh and registered (GIT_VENDORED_HANDOVER=<it>
#              .vendored/install git-vendored --version <it>), git-deps is
#              installed (it sorts before git-vendored), and
#              `.vendored/install all` runs with GIT_DEPS_OVERRIDES setting
#              git-vendored to the commit under test (the checkout's HEAD):
#              the released installer hands over to it. git-vendored must
#              end at that commit (version and .commit the sha,
#              .vendored/install this checkout's templates/install), and the
#              version reported for it must be the manifest's.
#   first    - from the first release with the handover, $FIRST_RELEASE,
#              registered, with git-semver $INSTALL_VERSION installed (it
#              sorts before git-vendored), `.vendored/install all` without
#              git-deps must end at the newest release: version, .commit
#              (the tag's commit) and the reported version. Until a release
#              with the gv-27ec fix exists the newest is $KNOWN_STUCK, which
#              leaves git-vendored at $FIRST_RELEASE: then the case asserts
#              exactly that known result and says so, so it cannot pass for
#              another reason.
#   unreadable - one unreadable vendor does not stop `all` (gv-b54a). The
#              newest release, registered as in `upgrade`, with git-deps,
#              $VENDOR_SPEC at $INSTALL_VERSION (a real vendor with an
#              update) and $UNREADABLE_NAME, registered with a URL that
#              cannot be read ($UNREADABLE_URL). `.vendored/install all`
#              with git-vendored overridden to the commit under test must
#              exit non-zero, update git-vendored to that commit and
#              $VENDOR_NAME past $INSTALL_VERSION, and name
#              $UNREADABLE_NAME with the hint on marking a private vendor.
#   package, package-labelled, package-override, package-bare - package
#              vendors (gv-38d8.5), each from a scratch vendor repository
#              the case builds with `git init` inside its scratch and reads
#              by its file:// URL (no network): packages a and b, each with
#              <p>/install.sh (installing with the helpers' fetch_file) and
#              tags <p>/v1.0.0, <p>/v1.1.0, and a root vendor beside them.
#              package: add of a (`<url>:a`), update, remove, manifests and
#              `.vendored/check` after each; package-labelled: a/v1.1.0
#              labelled `defect` in release-labels.json is refused for a
#              only (b and the root install 1.1.0); package-override:
#              VENDORED_OVERRIDES keyed by the repository's URL installs a
#              and b at one commit; package-bare: `<url>` of a repository
#              with packages only fails listing `<url>:a` and `<url>:b`.
#              Each is described at its function below.
#
# The cases run once with no token (GH_TOKEN, GITHUB_TOKEN, CICD_READ_TOKEN,
# CICD_WRITE_TOKEN and VENDOR_PAT unset), then, when the job's declared
# CICD_WRITE_TOKEN is non-empty, once more, each in a fresh scratch, with
# GH_TOKEN set from it (the token update-vendored hands .vendored/install).
# A pull request from a fork has no secret: then only the anonymous run
# happens, and the step says so. No token is printed (no set -x; it is only
# ever in the environment). No pull request is opened, nothing is pushed
# (but to the remove case's scratch origin), no real gh (the remove case's
# is a stub), no platform API call.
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
# Never printed by the candidate: it reads labels itself.
NOT_CONSULTED="labels were not consulted"
# The release a repository with git-deps is upgraded from (legacy).
LEGACY_RELEASE="0.2.3"
FIRST_RELEASE="0.1.0"
# The newest release without the gv-27ec fix: from a registered
# $FIRST_RELEASE, `all` to it leaves git-vendored at $FIRST_RELEASE.
KNOWN_STUCK="0.2.0"
GV_MANIFEST=".vendored/manifests/git-vendored"
# What the bootstrap installs for git-cicd to include (gv-2792): the two
# step scripts, then the jobs file.
SHIPPED=(.vendored/pkg/git-vendored/update-vendored.sh
         .vendored/pkg/git-vendored/remove-vendored.sh
         .vendored/pkg/git-vendored/jobs.json)
# A vendor whose repository does not exist: reading it fails as reading a
# private one without its token does ("not found").
UNREADABLE_NAME="no-such-vendor"
UNREADABLE_URL="https://github.com/mangimangi/git-vendored-real-install-no-such-repo.git"
# remove --pr: the write token it is given (fake: the push goes to a scratch
# bare origin, the pull request call to a stub) and the URL the stub answers.
FAKE_WRITE_TOKEN="real-install-fake-write-token"
FAKE_PR_URL="https://real-install.invalid/o/r/pull/1"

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

# expect_not_in <log> <text>: <text> was not printed.
expect_not_in() {
    ! grep -qF -- "$2" "$1" || fail "not expected in the output: $2"
}

bootstrap() {
    git init -q .
    copy_extraheaders "$PWD"
    VENDOR_CHECKOUT="$CHECKOUT" bash "$CHECKOUT/install.sh" "$CANDIDATE"
    check_shipped
    commit "bootstrap git-vendored $CANDIDATE"
}

# check_shipped: the git-cicd jobs git-vendored ships and their step scripts
# are installed (the scripts executable) and listed in its manifest.
check_shipped() {
    local f
    for f in "${SHIPPED[@]}"; do
        [ -f "$f" ] || fail "the bootstrap did not install $f"
        grep -qxF -- "$f" "$GV_MANIFEST.files" 2>/dev/null \
            || fail "$f is not listed in $GV_MANIFEST.files"
    done
    for f in "${SHIPPED[@]:0:2}"; do
        [ -x "$f" ] || fail "the bootstrap installed $f not executable"
    done
}

# newest_release: the highest v<X.Y.Z> tag of git-vendored, without the v.
newest_release() {
    git ls-remote --tags --refs "$GV_URL" | python3 -c '
import re, sys
found = [tuple(map(int, m.groups())) for m in (
    re.fullmatch(r"\S+\s+refs/tags/v(\d+)\.(\d+)\.(\d+)", line.strip())
    for line in sys.stdin) if m]
print(".".join(map(str, max(found))) if found else "")
'
}

# tag_commit <version>: the commit git-vendored's tag v<version> names.
tag_commit() {
    local line
    line="$(git ls-remote --tags "$GV_URL" "refs/tags/v$1^{}" "refs/tags/v$1" | tail -n 1)"
    echo "${line%%[[:space:]]*}"
}

# expected_latest: the newest v<X.Y.Z> of git-vendored no `defect` or `eol`
# label in its release-labels.json, else git-deps.labels.json (read from its
# default branch through git), rules out, without the v.
expected_latest() {
    local dir=".git/gv-labels"
    rm -rf "$dir"
    git init -q "$dir"
    git -C "$dir" fetch -q --depth 1 "$GV_URL" HEAD \
        || fail "cannot fetch the default branch of $GV_URL"
    git -C "$dir" show FETCH_HEAD:release-labels.json > "$dir.json" 2>/dev/null \
        || git -C "$dir" show FETCH_HEAD:git-deps.labels.json > "$dir.json" 2>/dev/null \
        || echo '{"format": 1, "versions": {}}' > "$dir.json"
    git ls-remote --tags --refs "$GV_URL" | python3 -c '
import json, re, sys
labels = json.load(open(sys.argv[1])).get("versions", {})
found = []
for line in sys.stdin:
    m = re.fullmatch(r"\S+\s+refs/tags/v(\d+)\.(\d+)\.(\d+)", line.strip())
    if not m:
        continue
    version = ".".join(m.groups())
    if not any(isinstance(l, dict) and l.get("name") in ("defect", "eol")
               for l in labels.get("v" + version, [])):
        found.append(tuple(map(int, m.groups())))
print(".".join(map(str, max(found))) if found else "")
' "$dir.json"
}

# plant_tripwires: the installed git-deps and one first on PATH replaced by
# a program that records it was run (in .git/git-deps-ran) and fails.
plant_tripwires() {
    local marker="$PWD/.git/git-deps-ran" bin="$PWD/.git/tripwire-bin" script
    script="#!/bin/sh
echo \"\$0 \$*\" >> '$marker'
echo '::error::real-install: git-deps was run' >&2
exit 97"
    mkdir -p "$bin" "$(dirname "$GIT_DEPS")"
    printf '%s\n' "$script" > "$GIT_DEPS"
    printf '%s\n' "$script" > "$bin/git-deps"
    chmod +x "$GIT_DEPS" "$bin/git-deps"
    PATH="$bin:$PATH"
    export PATH
}

# bootstrap_release <version>: git-vendored <version> as released, installed
# with its own install.sh, then registered by that release without a
# handover (as every tool repository has it).
bootstrap_release() {
    local version="$1" release=".git/gv-release"
    git init -q .
    copy_extraheaders "$PWD"
    git clone -q --depth 1 --branch "v$version" -c advice.detachedHead=false \
        "$GV_URL" "$release" || fail "cannot clone git-vendored v$version"
    VENDOR_CHECKOUT="$PWD/$release" bash "$release/install.sh" "$version"
    rm -rf "$release"
    GIT_VENDORED_HANDOVER="$version" python3 .vendored/install git-vendored --version "$version"
    [ -f "$GV_MANIFEST.registry" ] || fail "git-vendored $version did not register itself"
    [ "$(cat "$GV_MANIFEST.version")" = "$version" ] \
        || fail "git-vendored is not at $version after its bootstrap"
    commit "bootstrap and register git-vendored $version"
}

# reported_version <log>: the new_version the installer printed for
# git-vendored (results=<json> for several vendors, else key=value lines).
reported_version() {
    python3 -c '
import json, sys
lines = open(sys.argv[1]).read().splitlines()
found, vendor = "", None
for line in lines:
    key, _, value = line.partition("=")
    if key == "results":
        for r in json.loads(value):
            if r.get("vendor") == "git-vendored":
                found = str(r.get("new_version"))
    elif key == "vendor":
        vendor = value
    elif key == "new_version" and vendor == "git-vendored":
        found = value
print(found)
' "$1"
}

# expect_gv <version> <commit> <log>: git-vendored's manifests, and the
# version reported for it, after an update that changed it (results= lists
# only changed vendors: upgrade, unreadable and legacy's first `all` start
# from a release, so git-vendored changes; after a run that finds it
# current, use expect_gv_unchanged). An empty <commit> is not checked (a
# release bootstrapped with install.sh records none).
expect_gv() {
    local have
    have="$(cat "$GV_MANIFEST.version" 2>/dev/null || true)"
    [ "$have" = "$1" ] || fail "git-vendored is at '$have', expected $1"
    if [ -n "$2" ]; then
        have="$(cat "$GV_MANIFEST.commit" 2>/dev/null || true)"
        [ "$have" = "$2" ] || fail "git-vendored's commit is '$have', expected $2"
    fi
    have="$(reported_version "$3")"
    [ "$have" = "$1" ] || fail "git-vendored was reported at '$have', its manifest says $1"
}

# expect_gv_unchanged <version> <commit> <log>: after an update that found
# git-vendored already there: its manifests, the installer's "already at"
# line, and no new version reported for it (results= lists only the
# vendors an update changed, so an unchanged git-vendored is not in it).
expect_gv_unchanged() {
    local have
    have="$(cat "$GV_MANIFEST.version" 2>/dev/null || true)"
    [ "$have" = "$1" ] || fail "git-vendored is at '$have', expected $1"
    have="$(cat "$GV_MANIFEST.commit" 2>/dev/null || true)"
    [ "$have" = "$2" ] || fail "git-vendored's commit is '$have', expected $2"
    expect_in "$3" "git-vendored: already at override $1 ($2), skipping"
    have="$(reported_version "$3")"
    [ -z "$have" ] || fail "git-vendored was reported at '$have' by an update that found it current"
}

install_git_deps() {
    python3 .vendored/install "$GIT_DEPS_SPEC" --version "$GIT_DEPS_VERSION"
    [ -x "$GIT_DEPS" ] || fail "$GIT_DEPS is not installed"
    commit "install git-deps $GIT_DEPS_VERSION"
}

case_install() {
    local base log="$SCRATCH_LOG"
    bootstrap
    run_logged "$log" python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION" \
        || fail "install of $VENDOR_SPEC $INSTALL_VERSION failed"
    expect_not_in "$log" "$NOT_CONSULTED"
    expect_not_in "$log" "git-deps not found"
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

case_labelled() {
    local before have want log="$SCRATCH_LOG"
    bootstrap
    [ ! -e "$GIT_DEPS" ] || fail "git-deps is installed"
    before="$(git status --porcelain)"
    if run_logged "$log" python3 .vendored/install git-vendored --version "$LABELLED_VERSION"; then
        fail "git-vendored $LABELLED_VERSION (labelled) was not refused"
    fi
    expect_in "$log" "defect: "
    expect_in "$log" "fixed in $FIXED_IN"
    [ "$(git status --porcelain)" = "$before" ] \
        || fail "the refused install changed the working tree"
    echo "real-install: git-vendored $LABELLED_VERSION refused, nothing changed"
    want="$(expected_latest)"
    [ -n "$want" ] || fail "no release of $GV_URL is free of labels"
    python3 .vendored/install git-vendored
    have="$(cat .vendored/manifests/git-vendored.version)"
    case "$have" in
        0.0.32|0.0.33) fail "latest installed the labelled git-vendored $have" ;;
    esac
    [ "$have" = "$want" ] || fail "git-vendored is at $have, its tags and labels give $want"
    echo "real-install: latest git-vendored is $have, past the labelled history"
}

case_override() {
    local sha before have log="$SCRATCH_LOG"
    bootstrap
    [ ! -e "$GIT_DEPS" ] || fail "git-deps is installed"
    sha="$(git ls-remote "$GV_URL" refs/heads/main)"
    sha="${sha%%[[:space:]]*}"
    [ -n "$sha" ] || fail "cannot read the head of $GV_URL main"
    export VENDORED_OVERRIDES="$GV_URL=$sha"
    before="$(git status --porcelain)"
    if run_logged "$log" python3 "$CHECKOUT/templates/install" git-vendored --pr; then
        fail "--pr under an override was not refused"
    fi
    expect_in "$log" "--pr is refused while VENDORED_OVERRIDES is set"
    [ "$(git status --porcelain)" = "$before" ] \
        || fail "the refused --pr changed the working tree"
    run_logged "$log" python3 "$CHECKOUT/templates/install" git-vendored \
        || fail "install of git-vendored at the override failed"
    unset VENDORED_OVERRIDES
    expect_in "$log" "installing override $sha ($sha)"
    have="$(cat .vendored/manifests/git-vendored.version)"
    [ "$have" = "$sha" ] || fail "git-vendored's version is $have, expected the override $sha"
    have="$(cat .vendored/manifests/git-vendored.commit)"
    [ "$have" = "$sha" ] || fail "git-vendored's commit is $have, expected $sha"
    echo "real-install: git-vendored installed at override $sha"
}

case_legacy() {
    local sha log="$SCRATCH_LOG"
    bootstrap_release "$LEGACY_RELEASE"
    install_git_deps
    python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION"
    check_installed "$INSTALL_VERSION"
    commit "install $VENDOR_NAME $INSTALL_VERSION"
    sha="$(git -C "$CHECKOUT" rev-parse HEAD)"
    GIT_DEPS_OVERRIDES="$GV_URL=$sha" run_logged "$log" python3 .vendored/install all \
        || fail "all from git-vendored $LEGACY_RELEASE with git-deps to $sha failed"
    expect_gv "$sha" "$sha" "$log"
    cmp -s .vendored/install "$CHECKOUT/templates/install" \
        || fail ".vendored/install is not the installer under test"
    echo "real-install: git-vendored $LEGACY_RELEASE with git-deps $GIT_DEPS_VERSION upgraded to $sha"
    plant_tripwires
    run_logged "$log" python3 .vendored/install "$VENDOR_NAME" --version "$UPDATE_VERSION" \
        || fail "the upgraded installer could not install $VENDOR_NAME $UPDATE_VERSION"
    check_installed "$UPDATE_VERSION"
    GIT_DEPS_OVERRIDES="$GV_URL=$sha" run_logged "$log" python3 .vendored/install all \
        || fail "all under the override after the upgrade failed"
    expect_gv_unchanged "$sha" "$sha" "$log"
    [ ! -e .git/git-deps-ran ] \
        || fail "the upgraded installer ran git-deps: $(cat .git/git-deps-ran)"
    echo "real-install: the upgraded installer installed again and never ran git-deps"
}

case_remove() {
    local base start log="$SCRATCH_LOG" branch="chore/remove-$VENDOR_NAME"
    bootstrap
    start="$(git symbolic-ref --short HEAD)"
    python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION"
    check_installed "$INSTALL_VERSION"
    commit "install $VENDOR_NAME $INSTALL_VERSION"
    base="$(git rev-parse HEAD)"
    git checkout -q -b "$branch"
    run_logged "$log" python3 .vendored/remove "$VENDOR_NAME" --force \
        || fail ".vendored/remove $VENDOR_NAME failed"
    expect_in "$log" "$branch"
    [ ! -e ".vendored/manifests/$VENDOR_NAME.files" ] \
        || fail "$VENDOR_NAME's manifest is still there after its removal"
    commit "remove $VENDOR_NAME"
    CICD_SOURCE_BRANCH="$branch" GITHUB_HEAD_REF="$branch" \
        run_logged "$log" python3 .vendored/check --base "$base" \
        || fail "the removal of $VENDOR_NAME on $branch failed the vendor check"
    if CICD_SOURCE_BRANCH="chore/not-a-removal" GITHUB_HEAD_REF="chore/not-a-removal" \
        run_logged "$log" python3 .vendored/check --base "$base"; then
        fail "the removal of $VENDOR_NAME passed the vendor check on another branch"
    fi
    echo "real-install: $VENDOR_NAME removed on $branch, the vendor check passed there and only there"
    remove_with_pr "$start" "$base" "$branch"
}

# remove_with_pr <start> <base> <branch>: back on <start> with the vendor
# installed, `.vendored/remove $VENDOR_NAME --pr` against a scratch bare
# origin, with gh (the pull request call) replaced by a stub that records
# its arguments: nothing else is replaced. The pushed branch holds one
# commit on <base>, the call is into <start>, the checkout is back on <start>
# and clean, the fake write token is never printed, and the pushed branch
# passes .vendored/check.
remove_with_pr() {
    local start="$1" base="$2" branch="$3" log="$SCRATCH_LOG"
    local origin="$PWD/.git/real-install-origin.git" bin="$PWD/.git/real-install-bin"
    local gh_log="$PWD/.git/real-install-gh.log" now
    git checkout -q -f "$start"
    git branch -q -D "$branch"
    git init -q --bare "$origin"
    git remote add origin "$origin"
    git push -q origin "$start"
    mkdir -p "$bin"
    cat > "$bin/gh" <<GH
#!/bin/bash
printf '%s\n' "\$@" > "$gh_log"
[ "\${GH_TOKEN:-}" = "$FAKE_WRITE_TOKEN" ] && echo "GH_TOKEN=the write token" >> "$gh_log"
echo "$FAKE_PR_URL"
GH
    chmod +x "$bin/gh"
    PATH="$bin:$PATH" CICD_WRITE_TOKEN="$FAKE_WRITE_TOKEN" \
        run_logged "$log" python3 .vendored/remove "$VENDOR_NAME" --pr \
        || fail ".vendored/remove $VENDOR_NAME --pr failed"
    expect_in "$log" "Created PR: $FAKE_PR_URL"
    expect_not_in "$log" "$FAKE_WRITE_TOKEN"
    [ -f "$gh_log" ] || fail ".vendored/remove --pr made no pull request call"
    grep -qx -- "pr" "$gh_log" && grep -qx -- "create" "$gh_log" \
        || fail "the pull request call was not gh pr create"
    grep -A1 -x -- "--base" "$gh_log" | tail -n1 | grep -qx -- "$start" \
        || fail "the pull request is not into $start"
    grep -A1 -x -- "--head" "$gh_log" | tail -n1 | grep -qx -- "$branch" \
        || fail "the pull request is not from $branch"
    grep -qx "GH_TOKEN=the write token" "$gh_log" \
        || fail "the pull request call was not made with the write token"
    now="$(git symbolic-ref --short HEAD)"
    [ "$now" = "$start" ] || fail ".vendored/remove --pr left the checkout on '$now', not $start"
    [ -z "$(git status --porcelain)" ] || fail ".vendored/remove --pr left the working tree changed"
    [ "$(git --git-dir "$origin" rev-parse "refs/heads/$branch~1")" = "$base" ] \
        || fail "the pushed $branch is not one commit on $start"
    git fetch -q origin "$branch"
    git checkout -q --detach FETCH_HEAD
    [ ! -e ".vendored/manifests/$VENDOR_NAME.files" ] \
        || fail "$VENDOR_NAME's manifest is still on the pushed $branch"
    CICD_SOURCE_BRANCH="$branch" GITHUB_HEAD_REF="$branch" \
        run_logged "$log" python3 .vendored/check --base "$base" \
        || fail "the pushed $branch failed the vendor check"
    echo "real-install: .vendored/remove $VENDOR_NAME --pr pushed $branch to a scratch origin (one commit, the vendor check passes), proposed it into $start, back on $start"
}

case_upgrade() {
    local released sha log="$SCRATCH_LOG"
    released="$(newest_release)"
    [ -n "$released" ] || fail "cannot read the releases of $GV_URL"
    bootstrap_release "$released"
    install_git_deps
    sha="$(git -C "$CHECKOUT" rev-parse HEAD)"
    GIT_DEPS_OVERRIDES="$GV_URL=$sha" run_logged "$log" python3 .vendored/install all \
        || fail "all from git-vendored $released to $sha failed"
    expect_in "$log" "handing over to override $sha ($sha)"
    expect_gv "$sha" "$sha" "$log"
    cmp -s .vendored/install "$CHECKOUT/templates/install" \
        || fail ".vendored/install is not the installer under test"
    echo "real-install: all from registered git-vendored $released ended at $sha"
}

case_first() {
    local newest log="$SCRATCH_LOG"
    newest="$(newest_release)"
    [ -n "$newest" ] || fail "cannot read the releases of $GV_URL"
    bootstrap_release "$FIRST_RELEASE"
    python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION"
    check_installed "$INSTALL_VERSION"
    commit "install $VENDOR_NAME $INSTALL_VERSION"
    run_logged "$log" python3 .vendored/install all \
        || fail "all from git-vendored $FIRST_RELEASE failed"
    if [ "$newest" = "$KNOWN_STUCK" ]; then
        # The known defect (gv-27ec), until a release with the fix exists.
        expect_in "$log" "Coordinator updated on disk, re-executing"
        expect_gv "$FIRST_RELEASE" "" "$log"
        echo "real-install: known result: the newest release, $KNOWN_STUCK, leaves a registered $FIRST_RELEASE at $FIRST_RELEASE (gv-27ec; fixed in the next release)"
        return 0
    fi
    expect_gv "$newest" "$(tag_commit "$newest")" "$log"
    echo "real-install: all from registered git-vendored $FIRST_RELEASE ended at $newest"
}

case_unreadable() {
    local released sha have log="$SCRATCH_LOG"
    released="$(newest_release)"
    [ -n "$released" ] || fail "cannot read the releases of $GV_URL"
    bootstrap_release "$released"
    install_git_deps
    python3 .vendored/install "$VENDOR_SPEC" --version "$INSTALL_VERSION"
    check_installed "$INSTALL_VERSION"
    mkdir -p .vendored/configs .vendored/manifests
    echo '{}' > ".vendored/configs/$UNREADABLE_NAME.json"
    printf '{"repo": "%s", "install_branch": "chore/install-%s", "protected": [".vendored/pkg/%s/**"]}\n' \
        "$UNREADABLE_URL" "$UNREADABLE_NAME" "$UNREADABLE_NAME" \
        > ".vendored/manifests/$UNREADABLE_NAME.registry"
    commit "install $VENDOR_NAME $INSTALL_VERSION, register $UNREADABLE_NAME"
    sha="$(git -C "$CHECKOUT" rev-parse HEAD)"
    if GIT_DEPS_OVERRIDES="$GV_URL=$sha" run_logged "$log" python3 .vendored/install all; then
        fail "all with the unreadable $UNREADABLE_NAME exited 0"
    fi
    expect_in "$log" "::error::$UNREADABLE_NAME could not be read"
    expect_in "$log" "$UNREADABLE_NAME: a \"not found\" answer usually means a private repository"
    expect_gv "$sha" "$sha" "$log"
    have="$(cat ".vendored/manifests/$VENDOR_NAME.version" 2>/dev/null || true)"
    [ -n "$have" ] && [ "$have" != "$INSTALL_VERSION" ] \
        || fail "$VENDOR_NAME was not updated past $INSTALL_VERSION (it is at '$have')"
    check_installed "$have"
    echo "real-install: all went past the unreadable $UNREADABLE_NAME: $VENDOR_NAME $have and git-vendored $sha installed, the run failed naming it"
}

# ── Package vendors (gv-38d8.5) ───────────────────────────────────────────
#
# The scratch vendor repository the package cases install from: built with
# `git init` inside the scratch (under .git/, so out of `git status`) and
# reached by its file:// URL. Packages a and b each have <p>/install.sh,
# which installs <p>/tool.sh with the helper library's fetch_file (so a
# relative path resolving under <p>/ is proved on the real path), and the
# tag series <p>/vX.Y.Z; with "root", a root vendor (install.sh, tool.sh,
# tags vX.Y.Z) too. Two commits: 1.0.0 and 1.1.0 of every series.

# suite_installer: an install.sh as a vendor writes it, for the root or a
# package alike (the helpers resolve tool.sh under <p>/ for a package).
suite_installer() {
    cat <<'SH'
#!/bin/bash
set -euo pipefail
source "$VENDOR_LIB"
fetch_file tool.sh "$VENDOR_INSTALL_DIR/tool.sh"
printf '%s|%s\n' "$VENDOR_REF" "${VENDOR_PACKAGE-unset}" > "$VENDOR_INSTALL_DIR/env.txt"
echo "$VENDOR_INSTALL_DIR/env.txt" >> "$VENDOR_MANIFEST"
SH
}

# suite_git <args...>: git in the scratch vendor repository.
suite_git() {
    git -C "$SUITE" -c user.name=real-install \
        -c user.email=real-install@invalid -c commit.gpgsign=false \
        -c tag.gpgsign=false "$@"
}

# make_suite <root|noroot>: the scratch vendor repository at $SUITE, its
# URL in $SUITE_URL.
make_suite() {
    local with_root="$1" version series where
    SUITE="$PWD/.git/vendor-suite"
    SUITE_URL="file://$SUITE"
    git init -q -b main "$SUITE"
    for version in 1.0.0 1.1.0; do
        for series in a b root; do
            if [ "$series" = root ]; then
                [ "$with_root" = root ] || continue
                where=""
            else
                where="$series/"
            fi
            mkdir -p "$SUITE/${where:-.}"
            suite_installer > "$SUITE/${where}install.sh"
            echo "echo $series $version" > "$SUITE/${where}tool.sh"
        done
        suite_git add -A
        suite_git commit -q -m "$version"
        suite_git tag "a/v$version"
        suite_git tag "b/v$version"
        if [ "$with_root" = root ]; then
            suite_git tag "v$version"
        fi
    done
}

# check_package <vendor> <version>: the package vendor's manifests after an
# install: its version, commit, files (each present), registry (repo and
# package) and what its installer was given (VENDOR_REF, VENDOR_PACKAGE).
check_package() {
    local name="$1" want="$2" manifest=".vendored/manifests/$1" have file
    have="$(cat "$manifest.version" 2>/dev/null || true)"
    [ "$have" = "$want" ] || fail "$name is at '$have', expected $want"
    have="$(cat "$manifest.commit" 2>/dev/null || true)"
    [ "$have" = "$(suite_git rev-parse "$name/v$want^{commit}")" ] \
        || fail "$name's commit is '$have', not that of $name/v$want"
    [ -f "$manifest.files" ] || fail "$manifest.files is missing"
    while IFS= read -r file; do
        [ -z "$file" ] || [ -e "$file" ] || fail "$file (in $manifest.files) is missing"
    done < "$manifest.files"
    python3 - "$manifest.registry" "$SUITE_URL" "$name" <<'PY' || fail "$manifest.registry does not record repo and package"
import json, sys
reg = json.load(open(sys.argv[1]))
sys.exit(0 if (reg.get("repo"), reg.get("package")) == (sys.argv[2], sys.argv[3]) else 1)
PY
    [ "$(cat ".vendored/pkg/$name/tool.sh")" = "echo $name $want" ] \
        || fail "$name's tool.sh is not $name/tool.sh at $want"
    [ "$(cat ".vendored/pkg/$name/env.txt")" = "$name/v$want|$name" ] \
        || fail "$name's installer was not given VENDOR_REF=$name/v$want, VENDOR_PACKAGE=$name"
    echo "real-install: package $name $want installed, manifests complete"
}

#   package  - add of package a at 1.0.0 (`<url>:a --version 1.0.0`),
#              update to 1.1.0 by its vendor name, each committed with its
#              manifests checked, `.vendored/check` clean on the update
#              commit as on chore/install-a; then `.vendored/remove a` on
#              chore/remove-a: every manifest of a gone, `.vendored/check`
#              clean on that commit as on chore/remove-a.
case_package() {
    local base
    bootstrap
    make_suite root
    python3 .vendored/install "$SUITE_URL:a" --version 1.0.0
    check_package a 1.0.0
    commit "install a 1.0.0"
    base="$(git rev-parse HEAD)"
    python3 .vendored/install a
    check_package a 1.1.0
    commit "update a 1.1.0"
    CICD_SOURCE_BRANCH="chore/install-a" GITHUB_HEAD_REF="chore/install-a" \
        python3 .vendored/check --base "$base"
    base="$(git rev-parse HEAD)"
    git checkout -q -b chore/remove-a
    python3 .vendored/remove a --force
    local kind
    for kind in files version commit registry; do
        [ ! -e ".vendored/manifests/a.$kind" ] || fail "a.$kind was not removed"
    done
    commit "remove a"
    CICD_SOURCE_BRANCH="chore/remove-a" GITHUB_HEAD_REF="chore/remove-a" \
        python3 .vendored/check --base "$base"
    echo "real-install: package a added, updated and removed through git"
}

#   package-labelled - release-labels.json labels a/v1.1.0 `defect`:
#              `<url>:a --version 1.1.0` is refused with nothing changed;
#              latest of a is 1.0.0 (a/v1.1.0 passed over, named by its
#              full tag), while b and the root vendor, at the same 1.1.0,
#              install 1.1.0.
case_package_labelled() {
    local before log="$SCRATCH_LOG"
    bootstrap
    make_suite root
    cat > "$SUITE/release-labels.json" <<'JSON'
{"format": 1, "versions": {"a/v1.1.0": [{"name": "defect", "reason": "real-install label", "date": "2026-12-01", "commit": "0000000000000000000000000000000000000000", "fixed_in": "1.2.0"}]}}
JSON
    suite_git add -A
    suite_git commit -q -m labels
    before="$(git status --porcelain)"
    if run_logged "$log" python3 .vendored/install "$SUITE_URL:a" --version 1.1.0; then
        fail "a 1.1.0 (labelled) was not refused"
    fi
    expect_in "$log" "a a/v1.1.0 is ruled out by a label"
    [ "$(git status --porcelain)" = "$before" ] \
        || fail "the refused install changed the working tree"
    run_logged "$log" python3 .vendored/install "$SUITE_URL:a" \
        || fail "latest of a failed"
    expect_in "$log" "a: passed over a/v1.1.0 (newer than a/v1.0.0)"
    check_package a 1.0.0
    python3 .vendored/install "$SUITE_URL:b"
    check_package b 1.1.0
    python3 .vendored/install "$SUITE_URL"
    [ "$(cat .vendored/manifests/vendor-suite.version)" = 1.1.0 ] \
        || fail "the root vendor is not at 1.1.0"
    echo "real-install: a/v1.1.0 refused for a only; b and the root at 1.1.0"
}

#   package-override - a and b installed and committed, then an unreleased
#              commit in the vendor repository: VENDORED_OVERRIDES keyed by
#              the repository's file:// URL installs a and b (each by its
#              vendor name) at that one commit, each printing its
#              `installing override` line.
case_package_override() {
    local sha name log="$SCRATCH_LOG"
    bootstrap
    make_suite root
    python3 .vendored/install "$SUITE_URL:a"
    python3 .vendored/install "$SUITE_URL:b"
    commit "install a and b"
    echo "echo unreleased" > "$SUITE/a/tool.sh"
    suite_git add -A
    suite_git commit -q -m unreleased
    sha="$(suite_git rev-parse HEAD)"
    for name in a b; do
        VENDORED_OVERRIDES="$SUITE_URL=$sha" run_logged "$log" \
            python3 .vendored/install "$name" \
            || fail "$name under the override failed"
        expect_in "$log" "$name: installing override $sha ($sha)"
        [ "$(cat ".vendored/manifests/$name.commit")" = "$sha" ] \
            || fail "$name is not at the override's commit"
    done
    [ "$(cat .vendored/pkg/a/tool.sh)" = "echo unreleased" ] \
        || fail "a was not installed from the override's commit"
    echo "real-install: one repository-URL override installed a and b at $sha"
}

#   package-bare - a vendor repository with packages only (no root
#              install.sh, no root tags): `.vendored/install <url>` fails,
#              lists `<url>:a` and `<url>:b`, and changes nothing.
case_package_bare() {
    local before log="$SCRATCH_LOG"
    bootstrap
    make_suite noroot
    before="$(git status --porcelain)"
    if run_logged "$log" python3 .vendored/install "$SUITE_URL"; then
        fail "the bare address of a packages-only repository installed"
    fi
    expect_in "$log" "it releases packages: a, b"
    expect_in "$log" ".vendored/install $SUITE_URL:a"
    expect_in "$log" ".vendored/install $SUITE_URL:b"
    [ "$(git status --porcelain)" = "$before" ] \
        || fail "the refused bare address changed the working tree"
    echo "real-install: the bare address listed packages a and b, nothing installed"
}

# run_case <case> <label> [token]: one case in a fresh scratch repository.
run_case() {
    local name="$1" label="$2" token="${3:-}" scratch status
    scratch="$(mktemp -d "$CHECKOUT/.real-install.XXXXXX")"
    SCRATCHES+=("$scratch")
    echo "real-install: $label run, case $name"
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
        "case_${name//-/_}"
    )
    status=$?
    set -e
    [ "$status" -eq 0 ] || fail "$label run, case $name, failed (exit $status)"
    rm -rf "$scratch"
    echo "real-install: $label run, case $name, passed"
}

# run_once <label> [token]: the eight cases, then the four package cases.
run_once() {
    local name
    for name in install labelled override legacy remove upgrade first unreadable \
            package package-labelled package-override package-bare; do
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
