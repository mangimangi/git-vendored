#!/usr/bin/env bats
# ci/real-install.sh: a real install through git from inside the checkout,
# here with git, python3 and the candidate's install.sh stubbed (nothing
# reaches the network, nothing is installed). Checks the commands and pins,
# the anonymous and token runs, the copied extraheader, cleanup of the
# scratch, failures, that a sentinel token never reaches the output, and the
# eight cases (install, labelled, override, remove (with --pr), registry,
# upgrade, first, unreadable), the two regenerate cases (regenerate,
# regenerate-control) and the four package cases (package,
# package-labelled, package-override, package-bare) with their failures.

load ci-helpers

SENTINEL="sentinel-real-install-token-deff"
HEADER_VALUE="AUTHORIZATION: basic c2VjcmV0LWhlYWRlci12YWx1ZQ=="

setup() {
    ci_setup
    echo "7.8.9" > "$WORK/VERSION"
    export STUB_GIT_CONFIG="$BATS_TEST_TMPDIR/git-config.log"
    : > "$STUB_GIT_CONFIG"
    export STUB_HEADERS="http.https://github.com/.extraheader $HEADER_VALUE"
    # The candidate's install.sh: logs how it was run.
    cat > "$WORK/install.sh" <<'STUB'
echo "install.sh [$*] checkout=$VENDOR_CHECKOUT cwd=$PWD" >> "$STUB_LOG"
# The files it ships for git-cicd, unless a test leaves one out.
pkg=.vendored/pkg/git-vendored
mkdir -p "$pkg" .vendored/manifests
for f in update-vendored.sh remove-vendored.sh jobs.json; do
    [ "$f" = "${STUB_NOT_SHIPPED:-}" ] && continue
    echo "# $f" > "$pkg/$f"
    case "$f" in *.sh) [ -n "${STUB_NOT_EXECUTABLE:-}" ] || chmod +x "$pkg/$f" ;; esac
    [ "$f" = "${STUB_NOT_LISTED:-}" ] || echo "$pkg/$f" >> .vendored/manifests/git-vendored.files
done
exit "${STUB_BOOTSTRAP_STATUS:-0}"
STUB
    cat > "$BIN/git" <<'STUB'
#!/bin/bash
if [ "$1" = "-C" ] && [ "$3 $4 $5" = "config --local --get-regexp" ]; then
    echo "git -C $2 get-regexp" >> "$STUB_LOG"
    [ -n "${STUB_HEADERS:-}" ] && printf '%s\n' "$STUB_HEADERS"
    exit 0
fi
if [ "$1" = "-C" ] && [ "$3 $4 $5" = "config --local --add" ]; then
    printf '%s\t%s\t%s\n' "$2" "$6" "$7" >> "$STUB_GIT_CONFIG"
    echo "git -C $2 config-add $6" >> "$STUB_LOG"
    exit 0
fi
echo "git $*" >> "$STUB_LOG"
case "$*" in
    "-C .git/gv-labels fetch -q --depth 1 https://github.com/mangimangi/git-vendored.git HEAD")
        exit "${STUB_LABELS_FETCH_STATUS:-0}" ;;
    "-C .git/gv-labels show FETCH_HEAD:release-labels.json")
        [ -z "${STUB_NEW_LABELS:-}" ] && exit 128
        printf '%s\n' "$STUB_NEW_LABELS"
        exit 0 ;;
    "-C .git/gv-labels show FETCH_HEAD:git-deps.labels.json")
        [ -n "${STUB_NO_LABELS_FILE:-}" ] && exit 128
        printf '%s\n' "$STUB_LABELS"
        exit 0 ;;
    "init -q .") mkdir -p .git ;;
    "init -q -b main "*/vendor-suite) mkdir -p "$5" ;;
    "-C "*"/vendor-suite "*" rev-parse "*) echo "suite-${!#}" ;;
    "rev-parse HEAD") echo "install-commit-sha" ;;
    "symbolic-ref --short HEAD") echo "${STUB_NOW_ON:-main}" ;;
    "--git-dir "*" rev-parse refs/heads/chore/remove-"*"~1")
        echo "${STUB_PUSHED_PARENT:-install-commit-sha}" ;;
    "status --porcelain") [ -e .changed ] && echo " M changed" ;;
    "show --name-only --format= HEAD")
        echo "${STUB_COMMITTED-.github/workflows/git-cicd-manual-update-vendored.yml}" ;;
    "ls-remote https://github.com/mangimangi/git-vendored.git refs/heads/main")
        [ -n "${STUB_NO_HEAD:-}" ] || printf '%s\trefs/heads/main\n' "$HEAD_SHA" ;;
    "ls-remote --tags --refs https://github.com/mangimangi/git-vendored.git")
        [ -n "${STUB_NO_TAGS:-}" ] && exit 0
        for v in 0.0.9 0.1.0 0.10.0-rc1 ${STUB_NEWEST:-0.2.0}; do
            printf 'sha-tag-%s\trefs/tags/v%s\n' "$v" "$v"
        done
        printf 'x\trefs/heads/v9.9.9\n' ;;
    "ls-remote --tags https://github.com/mangimangi/git-vendored.git refs/tags/v"*)
        v="${4#refs/tags/v}"; v="${v%^\{\}}"
        printf 'sha-tag-%s\trefs/tags/v%s\n' "$v" "$v"
        printf 'sha-commit-%s\trefs/tags/v%s^{}\n' "$v" "$v" ;;
    "clone -q --depth 1 --branch v"*)
        [ -n "${STUB_CLONE_FAIL:-}" ] && exit 128
        dest="${!#}"; version="${6#v}"
        mkdir -p "$dest"
        # The release's install.sh: installs git-vendored <version>.
        cat > "$dest/install.sh" <<'REL'
echo "release install.sh [$*] checkout=$VENDOR_CHECKOUT" >> "$STUB_LOG"
mkdir -p .vendored/manifests
echo "$1" > .vendored/manifests/git-vendored.version
echo "# git-vendored $1" > .vendored/install
mkdir -p .vendored/pkg/git-vendored
if [ -n "${STUB_SAME_JOBS:-}" ]; then
    echo "# jobs under test" > .vendored/pkg/git-vendored/jobs.json
else
    echo "# jobs $1" > .vendored/pkg/git-vendored/jobs.json
fi
REL
        ;;
esac
if [ "$1" = "-C" ] && [ "$3 $4" = "rev-parse HEAD" ]; then
    echo "$CHECKOUT_SHA"
fi
exit 0
STUB
    # python3: .vendored/install and the candidate's templates/install act
    # out each case (manifests, refusals, the lines the step looks for);
    # .vendored/check logs the branch and base; -c runs for real. GH_TOKEN
    # goes to the log (a file, never the output).
    cat > "$BIN/python3" <<'STUB'
#!/bin/bash
line="python3"
for a in "$@"; do line+=" [$a]"; done
printf '%s cwd=%s gh_token=%s others=%s\n' "$line" "$PWD" "${GH_TOKEN-<unset>}" \
    "${GITHUB_TOKEN-}${CICD_WRITE_TOKEN-}${CICD_READ_TOKEN-}${VENDOR_PAT-}" >> "$STUB_LOG"
# stub_package <url> <name> <version> <commit>: a package vendor's
# manifests and files, as the installer leaves them.
stub_package() {
    local d=".vendored/pkg/$2" m=".vendored/manifests/$2"
    mkdir -p "$d" .vendored/manifests
    echo "echo $2 ${STUB_PKG_TOOL:-$3}" > "$d/tool.sh"
    echo "$2/v$3|${STUB_PKG_ENV:-$2}" > "$d/env.txt"
    printf '%s\n' "$d/tool.sh" "$d/env.txt" ${STUB_PKG_EXTRA_FILE:-} > "$m.files"
    echo "$3" > "$m.version"
    echo "$4" > "$m.commit"
    printf '{"repo": "%s", "package": "%s"}\n' "$1" "${STUB_PKG_RECORDS:-$2}" > "$m.registry"
}
case "$1" in
    -c|-) exec "$REAL_PYTHON3" "$@" ;;
    .vendored/install)
        case "$2 ${3:-} ${4:-}" in
            file://*/.git/vendor-suite*)
                # The package cases' scratch vendor repository (built for
                # real with the stub git: files, no commits or tags).
                suite="${2#file://}"; suite="${suite%%:*}"
                suite_url="file://$suite"
                case "$2" in *:a|*:b) pkg="${2##*:}" ;; *) pkg="" ;; esac
                if [ -z "$pkg" ]; then
                    if [ ! -f "$suite/install.sh" ]; then
                        [ -n "${STUB_BARE_INSTALLS:-}" ] && exit 0
                        echo "::error::$suite_url has no installer at its root (install.sh); it releases packages: a, b"
                        echo "  .vendored/install $suite_url:a"
                        [ -n "${STUB_BARE_ONE:-}" ] || echo "  .vendored/install $suite_url:b"
                        exit 1
                    fi
                    mkdir -p .vendored/manifests
                    echo "${STUB_ROOT_VERSION:-1.1.0}" > .vendored/manifests/vendor-suite.version
                    exit 0
                fi
                version="${4:-latest}"
                labelled=""
                [ -f "$suite/release-labels.json" ] && [ "$pkg" = a ] && labelled=1
                if [ "$version" = 1.1.0 ] && [ -n "$labelled" ] && [ -z "${STUB_LABEL_IGNORED:-}" ]; then
                    [ -n "${STUB_PKG_REFUSAL_CHANGES:-}" ] && touch .changed
                    echo "::error::a a/v1.1.0 is ruled out by a label (release-labels.json of $suite_url):"
                    exit 1
                fi
                if [ "$version" = latest ]; then
                    version=1.1.0
                    if [ -n "$labelled" ] && [ -z "${STUB_LABEL_IGNORED:-}" ]; then
                        echo "a: passed over a/v1.1.0 (newer than a/v1.0.0): defect: real-install label (fixed in 1.2.0)"
                        version=1.0.0
                    fi
                fi
                stub_package "$suite_url" "$pkg" "$version" "suite-$pkg/v$version^{commit}"
                exit 0 ;;
            "a  "|"b  ")
                # A package vendor by its name: update, or an override.
                pkg="$2"
                suite_url="$(sed -n 's/.*"repo": "\([^"]*\)".*/\1/p' ".vendored/manifests/$pkg.registry")"
                if [ -n "${VENDORED_OVERRIDES:-}" ]; then
                    sha="${VENDORED_OVERRIDES##*=}"
                    [ "$pkg" = "${STUB_OVERRIDE_SKIPS:-}" ] && exit 0
                    echo "::warning::$pkg: installing override $sha ($sha), not a release; labels not consulted"
                    stub_package "$suite_url" "$pkg" "$sha" "$sha"
                    [ "$pkg" = a ] && echo "echo unreleased" > .vendored/pkg/a/tool.sh
                    exit 0
                fi
                stub_package "$suite_url" "$pkg" "${STUB_UPDATE_TO:-1.1.0}" "suite-$pkg/v${STUB_UPDATE_TO:-1.1.0}^{commit}"
                exit 0 ;;
            "git-vendored --version 0.0.33")
                [ -n "${STUB_REFUSAL_CHANGES:-}" ] && touch .changed
                [ -n "${STUB_NOT_REFUSED:-}" ] && exit 0
                echo "  defect: no install works (fixed in 0.0.34)"
                exit 1 ;;
            "git-vendored  ")
                mkdir -p .vendored/manifests
                echo "${STUB_GV_INSTALLS:-0.1.0}" > .vendored/manifests/git-vendored.version
                exit 0 ;;
            "git-vendored --version "*)
                # A release registering itself (GIT_VENDORED_HANDOVER set).
                echo "register handover=${GIT_VENDORED_HANDOVER:-} version=$4" >> "$STUB_LOG"
                [ -n "${STUB_NO_REGISTER:-}" ] && exit 0
                echo '{"repo": "mangimangi/git-vendored"}' > .vendored/manifests/git-vendored.registry
                exit 0 ;;
            "mangimangi/git-cicd  ")
                # The released git-cicd: a program that generates the
                # workflow from git-vendored's jobs.json and verifies it.
                mkdir -p .vendored/pkg/git-cicd .vendored/configs
                echo '{"jobs": {}}' > .vendored/configs/git-cicd.json
                cat > .vendored/pkg/git-cicd/git-cicd <<'CICD'
#!/bin/bash
echo "git-cicd $*" >> "$STUB_LOG"
wf=.github/workflows/git-cicd-manual-update-vendored.yml
case "$1" in
    generate)
        mkdir -p .github/workflows
        cat .vendored/pkg/git-vendored/jobs.json > "$wf" ;;
    verify)
        if [ -n "${STUB_VERIFY_PASSES:-}" ] || cmp -s .vendored/pkg/git-vendored/jobs.json "$wf"; then
            echo "workflows match config"
            exit 0
        fi
        echo "the workflows do not match the config"
        exit 1 ;;
esac
CICD
                chmod +x .vendored/pkg/git-cicd/git-cicd
                exit 0 ;;
            "all  ")
                echo "all overrides=${GIT_DEPS_OVERRIDES:-} no_regenerate=${GIT_VENDORED_NO_REGENERATE:-}" >> "$STUB_LOG"
                [ -n "${STUB_ALL_FAIL:-}" ] && exit 4
                m=.vendored/manifests/git-vendored
                if [ -n "${GIT_DEPS_OVERRIDES:-}" ]; then
                    # The released installer hands over to the commit under
                    # test, which installs itself.
                    sha="${GIT_DEPS_OVERRIDES##*=}"
                    echo "::warning::git-vendored: handing over to override $sha ($sha), not a release; labels not consulted"
                    if [ -f .vendored/manifests/no-such-vendor.registry ]; then
                        # The unreadable case: the others update, the run
                        # fails naming the vendor it could not read.
                        echo "$sha" > "$m.version"
                        echo "$sha" > "$m.commit"
                        [ -n "${STUB_SEMVER_STAYS:-}" ] || echo 0.5.0 > .vendored/manifests/git-semver.version
                        echo "results=[{\"vendor\": \"git-semver\", \"new_version\": \"0.5.0\"}, {\"vendor\": \"git-vendored\", \"new_version\": \"$sha\", \"changed\": true}]"
                        [ -n "${STUB_UNNAMED:-}" ] || {
                            echo '::error::no-such-vendor: a "not found" answer usually means a private repository; mark it private ...'
                            echo "::error::no-such-vendor could not be read (git-deps could not read x); it was not installed"
                        }
                        exit "${STUB_UNREADABLE_EXIT:-1}"
                    fi
                    if [ -x .vendored/pkg/git-cicd/git-cicd ]; then
                        # The regenerate cases: the commit under test ships
                        # its jobs.json and regenerates git-cicd's workflows.
                        cp "$CHECKOUT_DIR/templates/jobs.json" .vendored/pkg/git-vendored/jobs.json
                        if [ -n "${GIT_VENDORED_NO_REGENERATE:-}" ]; then
                            echo "git-cicd generate: not run (GIT_VENDORED_NO_REGENERATE is set, for a test)"
                        elif [ -z "${STUB_NO_REGEN:-}" ]; then
                            .vendored/pkg/git-cicd/git-cicd generate
                            echo "git-cicd generate: workflows changed: .github/workflows/git-cicd-manual-update-vendored.yml"
                        fi
                    fi
                    echo "${STUB_UPGRADE_RECORDS:-$sha}" > "$m.version"
                    echo "$sha" > "$m.commit"
                    [ -n "${STUB_OLD_INSTALLER:-}" ] || cp "$CHECKOUT_DIR/templates/install" .vendored/install
                    echo "results=[{\"vendor\": \"git-vendored\", \"new_version\": \"${STUB_REPORTED:-$sha}\", \"changed\": true}]"
                    echo "changed_count=1"
                    exit 0
                fi
                newest="${STUB_NEWEST:-0.2.0}"
                if [ "$newest" = 0.2.0 ] && [ -z "${STUB_FIXED:-}" ]; then
                    # 0.2.0's defect: the old installer re-executed.
                    echo "Coordinator updated on disk, re-executing with new version..."
                    printf 'vendor=git-semver\nnew_version=0.5.0\nvendor=git-vendored\nold_version=unknown\nnew_version=%s\nchanged=true\n' \
                        "$(cat "$m.version")"
                    exit 0
                fi
                echo "$newest" > "$m.version"
                echo "sha-commit-$newest" > "$m.commit"
                echo "results=[{\"vendor\": \"git-semver\", \"new_version\": \"0.5.0\"}, {\"vendor\": \"git-vendored\", \"new_version\": \"${STUB_FIRST_REPORTED:-$newest}\", \"changed\": true}]"
                exit 0 ;;
        esac
        [ -n "${STUB_NOTE:-}" ] && echo "::warning::git-deps not found (x): labels were not consulted; resolving versions from tags alone"
        version="$4"
        [ "$version" = "${STUB_FAIL_VERSION:-}" ] && exit 5
        mkdir -p .vendored/manifests .vendored/pkg/git-semver
        echo x > .vendored/pkg/git-semver/git-semver
        echo "${STUB_WRITE_VERSION:-$version}" > .vendored/manifests/git-semver.version
        echo "sha-$version" > .vendored/manifests/git-semver.commit
        [ -n "${STUB_NO_REGISTRY:-}" ] || \
            echo '{"repo": "mangimangi/git-semver", "allowed": ["a"]}' \
            > .vendored/manifests/git-semver.registry
        printf '%s\n' .vendored/pkg/git-semver/git-semver ${STUB_EXTRA_FILE:-} \
            > .vendored/manifests/git-semver.files
        ;;
    */templates/install)
        echo "overrides=$VENDORED_OVERRIDES old=${GIT_DEPS_OVERRIDES:-}" >> "$STUB_LOG"
        sha="${VENDORED_OVERRIDES##*=}"
        if [ "${3:-}" = "--pr" ]; then
            [ -n "${STUB_PR_ALLOWED:-}" ] && exit 0
            echo "::error::--pr is refused while VENDORED_OVERRIDES is set: x"
            exit 1
        fi
        mkdir -p .vendored/manifests
        echo "${STUB_OVERRIDE_RECORDS:-$sha}" > .vendored/manifests/git-vendored.version
        echo "$sha" > .vendored/manifests/git-vendored.commit
        echo "::warning::git-vendored: installing override $sha ($sha), not a release; labels not consulted"
        ;;
    .vendored/check)
        echo "check branch=$CICD_SOURCE_BRANCH head=$GITHUB_HEAD_REF" >> "$STUB_LOG"
        if [ "$CICD_SOURCE_BRANCH" = chore/not-a-removal ]; then
            exit "${STUB_OTHER_BRANCH_STATUS:-1}"
        fi
        if [ "$CICD_SOURCE_BRANCH" = owner/set-automerge ]; then
            grep -q '"automerge": true' .vendored/manifests/git-semver.registry || exit 9
            exit "${STUB_AUTOMERGE_STATUS:-0}"
        fi
        if [ "$CICD_SOURCE_BRANCH" = owner/widen-allowed ]; then
            grep -q 'widened/\*\*' .vendored/manifests/git-semver.registry || exit 9
            [ -n "${STUB_WIDEN_UNNAMED:-}" ] || \
                echo ".vendored/manifests/git-semver.registry changes vendor-owned field: allowed"
            exit "${STUB_WIDEN_STATUS:-1}"
        fi
        exit "${STUB_CHECK_STATUS:-0}"
        ;;
    .vendored/remove)
        echo "remove $2 $3" >> "$STUB_LOG"
        [ -n "${STUB_REMOVE_FAIL:-}" ] && exit 3
        [ -n "${STUB_REMOVE_KEEPS:-}" ] || rm -f ".vendored/manifests/$2."*
        [ "$2" = a ] && [ -n "${STUB_PKG_REMOVE_KEEPS:-}" ] && echo x > .vendored/manifests/a.registry
        if [ "${3:-}" = "--pr" ]; then
            # The pull request call, made through the gh first on PATH (the
            # step's stub) with the write token, as templates/remove makes it.
            [ -n "${STUB_PR_FAIL:-}" ] && exit 7
            [ -n "${STUB_PR_PRINTS_TOKEN:-}" ] && echo "token: $CICD_WRITE_TOKEN"
            [ -n "${STUB_PR_NO_CALL:-}" ] && { echo "Created PR: https://real-install.invalid/o/r/pull/1"; exit 0; }
            url="$(GH_TOKEN="${STUB_PR_TOKEN:-$CICD_WRITE_TOKEN}" gh pr create --title "chore: remove $2" \
                --body "b" --head "chore/remove-$2" --base "${STUB_PR_BASE:-main}")"
            echo "Created PR: $url"
            exit 0
        fi
        [ -n "${STUB_REMOVE_SILENT:-}" ] || \
            echo "Commit this on a branch named chore/remove-$2: the vendor check accepts the removal there."
        ;;
esac
exit 0
STUB
    chmod +x "$BIN/git" "$BIN/python3"
    # git-vendored's labels as the stub's default branch has them: the
    # newest release labelled, so latest is the one before it.
    export STUB_LABELS='{"format": 1, "versions": {"v0.2.0": [{"name": "defect"}], "v0.1.0": [{"name": "slow"}]}}'
    export HEAD_SHA="0123456789abcdef0123456789abcdef01234567"
    export CHECKOUT_SHA="fedcba9876543210fedcba9876543210fedcba98"
    export CHECKOUT_DIR="$WORK"
    mkdir -p "$WORK/templates"
    echo "# the installer under test" > "$WORK/templates/install"
    echo "# jobs under test" > "$WORK/templates/jobs.json"
}

run_step() { run env PATH="$BIN" "$@" bash "$ROOT/ci/real-install.sh"; }

count() { grep -cF -- "$1" "$STUB_LOG" || true; }

no_scratch_left() { ! ls -d "$WORK"/.real-install.* >/dev/null 2>&1; }

@test "without a token: one anonymous run, with the pins, and the note" {
    run_step
    [ "$status" -eq 0 ]
    [[ "$output" == *"no CICD_WRITE_TOKEN (a pull request from a fork has none): anonymous run only"* ]]
    [[ "$output" == *"real-install: passed"* ]]
    logged "install.sh [7.8.9] checkout=$WORK cwd=$WORK/.real-install."
    logged "python3 [.vendored/install] [mangimangi/git-semver] [--version] [0.1.2] cwd=$WORK/.real-install."
    logged "python3 [.vendored/install] [git-semver] [--version] [0.2.0]"
    logged "python3 [.vendored/check] [--base] [install-commit-sha]"
    logged "check branch=chore/install-git-semver head=chore/install-git-semver"
    logged "git init -q ."
    [ "$(count 'python3 [.vendored/install]')" -eq 32 ]
    ! logged "gh_token=$SENTINEL"
    [ "$(count 'gh_token=<unset> others=')" -eq 60 ]
    [ "$(count 'commit -q -m')" -eq 42 ]
    [ "$(count 'install.sh [7.8.9]')" -eq 9 ]
    no_scratch_left
}

@test "with a token: anonymous run, then a token run with GH_TOKEN; the token is never printed" {
    run_step CICD_WRITE_TOKEN="$SENTINEL" GH_TOKEN=outer GITHUB_TOKEN=outer \
        VENDOR_PAT=outer CICD_READ_TOKEN=outer
    [ "$status" -eq 0 ]
    [[ "$output" == *"real-install: anonymous run passed"* ]]
    [[ "$output" == *"real-install: token (CICD_WRITE_TOKEN) run passed"* ]]
    [[ "$output" != *"anonymous run only"* ]]
    [[ "$output" != *"$SENTINEL"* ]]
    [[ "$output" != *outer* ]]
    [ "$(count 'gh_token=<unset> others=')" -eq 60 ]
    [ "$(count "gh_token=$SENTINEL others=")" -eq 60 ]
    ! logged "others=outer"
    [ "$(count 'install.sh [7.8.9]')" -eq 18 ]
    no_scratch_left
}

@test "an empty CICD_WRITE_TOKEN: anonymous run only" {
    run_step CICD_WRITE_TOKEN=
    [ "$status" -eq 0 ]
    [[ "$output" == *"anonymous run only"* ]]
    [ "$(count 'install.sh [7.8.9]')" -eq 9 ]
}

@test "the checkout's extraheader is copied into the scratch, its value never printed" {
    run_step CICD_WRITE_TOKEN="$SENTINEL"
    [ "$status" -eq 0 ]
    logged "git -C $WORK get-regexp"
    [ "$(wc -l < "$STUB_GIT_CONFIG")" -eq 28 ]
    while IFS=$'\t' read -r dir key value; do
        [[ "$dir" == "$WORK/.real-install."* ]]
        [ "$key" = "http.https://github.com/.extraheader" ]
        [ "$value" = "$HEADER_VALUE" ]
    done < "$STUB_GIT_CONFIG"
    [[ "$output" == *"copied 1 http extraheader entry from the checkout"* ]]
    [[ "$output" != *"c2VjcmV0LWhlYWRlci12YWx1ZQ"* ]]
}

@test "no extraheader in the checkout: none copied" {
    run_step STUB_HEADERS=
    [ "$status" -eq 0 ]
    [[ "$output" == *"copied 0 http extraheader entries"* ]]
    [ ! -s "$STUB_GIT_CONFIG" ]
}

@test "a failing install fails the step and removes the scratch" {
    run_step STUB_FAIL_VERSION=0.1.2 CICD_WRITE_TOKEN="$SENTINEL"
    [ "$status" -eq 1 ]
    [[ "$output" == *"::error::real-install: install of mangimangi/git-semver 0.1.2 failed"* ]]
    [[ "$output" == *"::error::real-install: anonymous run, case install, failed (exit 1)"* ]]
    ! logged "[git-semver] [--version] [0.2.0]"
    [ "$(count 'install.sh [7.8.9]')" -eq 1 ]
    [[ "$output" != *"$SENTINEL"* ]]
    no_scratch_left
}

@test "a failing update fails the step" {
    run_step STUB_FAIL_VERSION=0.2.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"anonymous run, case install, failed"* ]]
    ! logged "[.vendored/check]"
    no_scratch_left
}

@test "a failing bootstrap fails the step" {
    run_step STUB_BOOTSTRAP_STATUS=2
    [ "$status" -eq 1 ]
    ! logged "python3 [.vendored/install]"
    no_scratch_left
}

@test "the bootstrap's shipped jobs file and step scripts are checked" {
    local f
    for f in update-vendored.sh remove-vendored.sh jobs.json; do
        : > "$STUB_LOG"
        run_step STUB_NOT_SHIPPED="$f"
        [ "$status" -eq 1 ]
        [[ "$output" == *"the bootstrap did not install .vendored/pkg/git-vendored/$f"* ]]
        ! logged "python3 [.vendored/install]"
        no_scratch_left
    done
}

@test "a shipped file missing from the manifest fails the step" {
    run_step STUB_NOT_LISTED=jobs.json
    [ "$status" -eq 1 ]
    [[ "$output" == *".vendored/pkg/git-vendored/jobs.json is not listed in .vendored/manifests/git-vendored.files"* ]]
    no_scratch_left
}

@test "a shipped step script that is not executable fails the step" {
    run_step STUB_NOT_EXECUTABLE=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"installed .vendored/pkg/git-vendored/update-vendored.sh not executable"* ]]
    no_scratch_left
}

@test "a wrong installed version fails the step" {
    run_step STUB_WRITE_VERSION=0.0.1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-semver is at 0.0.1, expected 0.1.2"* ]]
    no_scratch_left
}

@test "a file listed in the manifest but missing fails the step" {
    run_step STUB_EXTRA_FILE=.vendored/pkg/git-semver/missing
    [ "$status" -eq 1 ]
    [[ "$output" == *".vendored/pkg/git-semver/missing (in .vendored/manifests/git-semver.files) is missing"* ]]
}

@test "a failing .vendored/check fails the step" {
    run_step STUB_CHECK_STATUS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"anonymous run, case install, failed (exit 1)"* ]]
    no_scratch_left
}

# ── labels and overrides, with no git-deps ────────────────────────────────

@test "install: nothing says labels were not consulted, else the step fails" {
    run_step
    [ "$status" -eq 0 ]
    [[ "$output" != *"labels were not consulted"* ]]
    [[ "$output" == *"anonymous run, case install, passed"* ]]
    run_step STUB_NOTE=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"not expected in the output: labels were not consulted"* ]]
    no_scratch_left
}

@test "labelled: 0.0.33 refused with no git-deps; latest is what tags and labels give" {
    run_step
    [ "$status" -eq 0 ]
    logged "python3 [.vendored/install] [git-vendored] [--version] [0.0.33]"
    logged "python3 [.vendored/install] [git-vendored] cwd="
    logged "git init -q .git/gv-labels"
    logged "git -C .git/gv-labels fetch -q --depth 1 https://github.com/mangimangi/git-vendored.git HEAD"
    logged "git -C .git/gv-labels show FETCH_HEAD:release-labels.json"
    logged "git -C .git/gv-labels show FETCH_HEAD:git-deps.labels.json"
    ! logged "git-deps resolve"
    [[ "$output" == *"git-vendored 0.0.33 refused, nothing changed"* ]]
    [[ "$output" == *"latest git-vendored is 0.1.0, past the labelled history"* ]]
    [[ "$output" == *"anonymous run, case labelled, passed"* ]]
}

@test "labelled: 0.0.33 not refused fails the step" {
    run_step STUB_NOT_REFUSED=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored 0.0.33 (labelled) was not refused"* ]]
}

@test "labelled: a refusal that changes the tree fails the step" {
    run_step STUB_REFUSAL_CHANGES=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"the refused install changed the working tree"* ]]
}

@test "labelled: latest installing a labelled version fails the step" {
    run_step STUB_GV_INSTALLS=0.0.32
    [ "$status" -eq 1 ]
    [[ "$output" == *"latest installed the labelled git-vendored 0.0.32"* ]]
}

@test "labelled: latest other than the tags and labels give fails the step" {
    run_step STUB_GV_INSTALLS=0.2.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored is at 0.2.0, its tags and labels give 0.1.0"* ]]
}

@test "labelled: with no labels file, latest is the newest release" {
    run_step STUB_NO_LABELS_FILE=1 STUB_GV_INSTALLS=0.2.0
    [[ "$output" == *"latest git-vendored is 0.2.0, past the labelled history"* ]]
}

@test "labelled: release-labels.json, when there, is read and the old file is not" {
    run_step STUB_NEW_LABELS='{"format": 1, "versions": {}}' STUB_GV_INSTALLS=0.2.0
    [ "$status" -eq 0 ]
    [[ "$output" == *"latest git-vendored is 0.2.0, past the labelled history"* ]]
    logged "git -C .git/gv-labels show FETCH_HEAD:release-labels.json"
    ! logged "git -C .git/gv-labels show FETCH_HEAD:git-deps.labels.json" || false
}

@test "labelled: every release labelled fails the step" {
    run_step STUB_LABELS='{"format": 1, "versions": {"v0.2.0": [{"name": "eol"}], "v0.1.0": [{"name": "defect"}], "v0.0.9": [{"name": "defect"}]}}'
    [ "$status" -eq 1 ]
    [[ "$output" == *"no release of https://github.com/mangimangi/git-vendored.git is free of labels"* ]]
}

@test "labelled: the labels cannot be fetched fails the step" {
    run_step STUB_LABELS_FETCH_STATUS=128
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot fetch the default branch of https://github.com/mangimangi/git-vendored.git"* ]]
    no_scratch_left
}

@test "override: --pr refused, then installed at the head of main's sha" {
    run_step
    [ "$status" -eq 0 ]
    logged "git ls-remote https://github.com/mangimangi/git-vendored.git refs/heads/main"
    logged "python3 [$WORK/templates/install] [git-vendored] [--pr]"
    logged "python3 [$WORK/templates/install] [git-vendored] cwd="
    # The new name: this commit's installer reads it; the old is not set.
    logged "overrides=https://github.com/mangimangi/git-vendored.git=$HEAD_SHA old="
    [[ "$output" == *"git-vendored installed at override $HEAD_SHA"* ]]
    [[ "$output" == *"anonymous run, case override, passed"* ]]
    # The override is never set for the other cases' single installs.
    ! grep -F "[.vendored/install]" "$STUB_LOG" | grep -qF "overrides=" || false
}

@test "override: --pr allowed fails the step" {
    run_step STUB_PR_ALLOWED=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"--pr under an override was not refused"* ]]
}

@test "override: a version other than the sha fails the step" {
    run_step STUB_OVERRIDE_RECORDS=main
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored's version is main, expected the override $HEAD_SHA"* ]]
}

@test "override: no head of main fails the step" {
    run_step STUB_NO_HEAD=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot read the head of"* ]]
    no_scratch_left
}

# ── a removal through the vendor check ────────────────────────────────────

@test "remove: removed on chore/remove-git-semver, the check passes there and fails elsewhere" {
    run_step
    [ "$status" -eq 0 ]
    logged "git checkout -q -b chore/remove-git-semver"
    logged "python3 [.vendored/remove] [git-semver] [--force]"
    logged "check branch=chore/remove-git-semver head=chore/remove-git-semver"
    logged "check branch=chore/not-a-removal head=chore/not-a-removal"
    [[ "$output" == *"git-semver removed on chore/remove-git-semver, the vendor check passed there and only there"* ]]
    [[ "$output" == *"anonymous run, case remove, passed"* ]]
}

@test "remove: --pr against a scratch origin, the call into the starting branch, the pushed branch checked" {
    run_step
    [ "$status" -eq 0 ]
    logged "git checkout -q -f main"
    logged "git branch -q -D chore/remove-git-semver"
    logged "git init -q --bare $WORK/.real-install."
    logged "git remote add origin $WORK/.real-install."
    logged "python3 [.vendored/remove] [git-semver] [--pr]"
    logged "rev-parse refs/heads/chore/remove-git-semver~1"
    logged "git fetch -q origin chore/remove-git-semver"
    logged "git checkout -q --detach FETCH_HEAD"
    [ "$(count 'check branch=chore/remove-git-semver head=chore/remove-git-semver')" -eq 2 ]
    [[ "$output" == *"--pr pushed chore/remove-git-semver to a scratch origin (one commit, the vendor check passes), proposed it into main, back on main"* ]]
    [[ "$output" != *"real-install-fake-write-token"* ]]
}

@test "remove: a failing --pr fails the step" {
    run_step STUB_PR_FAIL=1
    [ "$status" -eq 1 ]
    [[ "$output" == *".vendored/remove git-semver --pr failed"* ]]
}

@test "remove: --pr printing the token fails the step" {
    run_step STUB_PR_PRINTS_TOKEN=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"not expected in the output: real-install-fake-write-token"* ]]
}

@test "remove: --pr making no pull request call fails the step" {
    run_step STUB_PR_NO_CALL=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"made no pull request call"* ]]
}

@test "remove: a pull request into another branch fails the step" {
    run_step STUB_PR_BASE=elsewhere
    [ "$status" -eq 1 ]
    [[ "$output" == *"the pull request is not into main"* ]]
}

@test "remove: a pull request call without the write token fails the step" {
    run_step STUB_PR_TOKEN=other
    [ "$status" -eq 1 ]
    [[ "$output" == *"not made with the write token"* ]]
}

@test "remove: --pr leaving the checkout elsewhere fails the step" {
    run_step STUB_NOW_ON=chore/remove-git-semver
    [ "$status" -eq 1 ]
}

@test "remove: a pushed branch that is not one commit on the start fails the step" {
    run_step STUB_PUSHED_PARENT=other-sha
    [ "$status" -eq 1 ]
    [[ "$output" == *"the pushed chore/remove-git-semver is not one commit on main"* ]]
}

@test "remove: a failing remove fails the step" {
    run_step STUB_REMOVE_FAIL=1
    [ "$status" -eq 1 ]
    [[ "$output" == *".vendored/remove git-semver failed"* ]]
}

@test "remove: no branch named by remove fails the step" {
    run_step STUB_REMOVE_SILENT=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"expected in the output: chore/remove-git-semver"* ]]
}

@test "remove: a manifest left behind fails the step" {
    run_step STUB_REMOVE_KEEPS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-semver's manifest is still there after its removal"* ]]
}

@test "remove: the check failing on the removal branch fails the step" {
    run_step STUB_CHECK_STATUS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"failed (exit 1)"* ]]
}

@test "remove: the check passing on another branch fails the step" {
    run_step STUB_OTHER_BRANCH_STATUS=0
    [ "$status" -eq 1 ]
    [[ "$output" == *"the removal of git-semver passed the vendor check on another branch"* ]]
}

# ── a repository-owned registry field (gv-8c5a) ───────────────────────────

@test "registry: automerge set passes the check on its branch, allowed widened fails it" {
    run_step
    [ "$status" -eq 0 ]
    logged "git checkout -q -b owner/set-automerge"
    logged "check branch=owner/set-automerge head=owner/set-automerge"
    logged "git checkout -q -b owner/widen-allowed"
    logged "check branch=owner/widen-allowed head=owner/widen-allowed"
    [[ "$output" == *"git-semver's registry: automerge may change on an ordinary branch, allowed may not"* ]]
    [[ "$output" == *"anonymous run, case registry, passed"* ]]
}

@test "registry: no .registry after the install fails the step" {
    run_step STUB_NO_REGISTRY=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-semver has no .registry after its install"* ]]
}

@test "registry: the check failing on automerge fails the step" {
    run_step STUB_AUTOMERGE_STATUS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"setting automerge in git-semver's registry failed the vendor check"* ]]
}

@test "registry: the check passing on a widened allowed fails the step" {
    run_step STUB_WIDEN_STATUS=0
    [ "$status" -eq 1 ]
    [[ "$output" == *"widening allowed in git-semver's registry passed the vendor check"* ]]
}

@test "registry: a violation that does not name allowed fails the step" {
    run_step STUB_WIDEN_UNNAMED=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"expected in the output: .vendored/manifests/git-semver.registry changes vendor-owned field: allowed"* ]]
}

# ── from an installed release (gv-27ec) ───────────────────────────────────

@test "upgrade: the newest release, registered, hands over to the commit under test" {
    run_step
    [ "$status" -eq 0 ]
    logged "git clone -q --depth 1 --branch v0.2.0 -c advice.detachedHead=false https://github.com/mangimangi/git-vendored.git .git/gv-release"
    logged "release install.sh [0.2.0] checkout=$WORK/.real-install."
    logged "register handover=0.2.0 version=0.2.0"
    logged "git -C $WORK rev-parse HEAD"
    logged "all overrides=https://github.com/mangimangi/git-vendored.git=$CHECKOUT_SHA"
    [[ "$output" == *"all from registered git-vendored 0.2.0 ended at $CHECKOUT_SHA"* ]]
    [[ "$output" == *"anonymous run, case upgrade, passed"* ]]
    # The override is set for that run and the unreadable case's.
    [ "$(grep -c "^all overrides=https" "$STUB_LOG")" -eq 4 ]
    # Between the release's registration and the first overridden all (the
    # upgrade case's), git-semver 0.1.2 is installed: a vendor that sorts
    # before git-vendored, as the update job meets one.
    run awk '/register handover=0.2.0 version=0.2.0/ { sem = "missing" }
             /python3 \[.vendored\/install\] \[mangimangi\/git-semver\] \[--version\] \[0.1.2\]/ && sem { sem = "ordered" }
             /^all overrides=https/ { print sem; exit }' "$STUB_LOG"
    [ "$output" = ordered ]
    [ "$(grep -cx "all overrides= no_regenerate=" "$STUB_LOG")" -eq 1 ]
}

@test "upgrade: the newest release is the highest v<X.Y.Z> tag" {
    run_step STUB_NEWEST=0.12.3 STUB_GV_INSTALLS=0.12.3
    [ "$status" -eq 0 ]
    logged "release install.sh [0.12.3]"
    logged "register handover=0.12.3 version=0.12.3"
}

@test "no release tags fails the step (labelled, the first case to read them)" {
    run_step STUB_NO_TAGS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"no release of https://github.com/mangimangi/git-vendored.git is free of labels"* ]]
    no_scratch_left
}

@test "a failing clone of a release fails the step (upgrade, the first case to clone)" {
    run_step STUB_CLONE_FAIL=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"cannot clone git-vendored v0.2.0"* ]]
    [[ "$output" == *"case upgrade, failed"* ]]
}

@test "a release that does not register itself fails the step" {
    run_step STUB_NO_REGISTER=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored 0.2.0 did not register itself"* ]]
}

@test "a failing all fails the step (upgrade, the first case to run all)" {
    run_step STUB_ALL_FAIL=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"all from git-vendored 0.2.0 to $CHECKOUT_SHA failed"* ]]
}

@test "upgrade: git-vendored left at another version fails the step" {
    run_step STUB_UPGRADE_RECORDS=0.2.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored is at '0.2.0', expected $CHECKOUT_SHA"* ]]
}

@test "upgrade: a reported version other than the manifest's fails the step" {
    run_step STUB_REPORTED=0.1.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored was reported at '0.1.0', its manifest says $CHECKOUT_SHA"* ]]
}

@test "upgrade: an installer other than the one under test fails the step" {
    run_step STUB_OLD_INSTALLER=1
    [ "$status" -eq 1 ]
    [[ "$output" == *".vendored/install is not the installer under test"* ]]
}

@test "first: while 0.2.0 is the newest, the known result is asserted and said" {
    run_step
    [ "$status" -eq 0 ]
    logged "release install.sh [0.1.0]"
    logged "register handover=0.1.0 version=0.1.0"
    [[ "$output" == *"known result: the newest release, 0.2.0, leaves a registered 0.1.0 at 0.1.0 (gv-27ec"* ]]
    [[ "$output" == *"anonymous run, case first, passed"* ]]
}

@test "first: 0.2.0 newest but git-vendored updated is not the known result" {
    run_step STUB_FIXED=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"expected in the output: Coordinator updated on disk, re-executing"* ]]
}

@test "first: a fixed newest release must be reached" {
    run_step STUB_NEWEST=0.2.1 STUB_GV_INSTALLS=0.2.1
    [ "$status" -eq 0 ]
    logged "ls-remote --tags https://github.com/mangimangi/git-vendored.git refs/tags/v0.2.1^{} refs/tags/v0.2.1"
    [[ "$output" == *"all from registered git-vendored 0.1.0 ended at 0.2.1"* ]]
    [[ "$output" != *"known result"* ]]
}

@test "first: a fixed newest release reported at another version fails the step" {
    run_step STUB_NEWEST=0.2.1 STUB_GV_INSTALLS=0.2.1 STUB_FIRST_REPORTED=0.1.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored was reported at '0.1.0', its manifest says 0.2.1"* ]]
}

@test "unreadable: all goes past the unreadable vendor, updates the others, fails naming it" {
    run_step
    [ "$status" -eq 0 ]
    logged "python3 [.vendored/install] [mangimangi/git-semver] [--version] [0.1.2]"
    [[ "$output" == *"all went past the unreadable no-such-vendor: git-semver 0.5.0 and git-vendored $CHECKOUT_SHA installed"* ]]
    [[ "$output" == *"anonymous run, case unreadable, passed"* ]]
    [ "$(grep -c "^all overrides=https" "$STUB_LOG")" -eq 4 ]
}

@test "unreadable: all exiting 0 fails the step" {
    run_step STUB_UNREADABLE_EXIT=0
    [ "$status" -eq 1 ]
    [[ "$output" == *"all with the unreadable no-such-vendor exited 0"* ]]
    no_scratch_left
}

@test "unreadable: the vendor not named fails the step" {
    run_step STUB_UNNAMED=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"expected in the output: ::error::no-such-vendor could not be read"* ]]
}

@test "unreadable: the real vendor not updated fails the step" {
    run_step STUB_SEMVER_STAYS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-semver was not updated past 0.1.2 (it is at '0.1.2')"* ]]
}

# ── package vendors (gv-38d8.5) ─────────────────────────────────────────

@test "package cases run by name in both runs" {
    run_step CICD_WRITE_TOKEN="$SENTINEL"
    [ "$status" -eq 0 ]
    for name in package package-labelled package-override package-bare; do
        [[ "$output" == *"real-install: anonymous run, case $name, passed"* ]]
        [[ "$output" == *"real-install: token (CICD_WRITE_TOKEN) run, case $name, passed"* ]]
    done
    [[ "$output" != *"$SENTINEL"* ]]
    no_scratch_left
}

@test "package: added at 1.0.0, updated, removed; the check on each branch" {
    run_step
    [ "$status" -eq 0 ]
    logged "git init -q -b main $WORK/.real-install."
    logged "python3 [.vendored/install] [file://$WORK/.real-install."
    logged "/.git/vendor-suite:a] [--version] [1.0.0]"
    logged "python3 [.vendored/install] [a] cwd="
    logged "check branch=chore/install-a head=chore/install-a"
    logged "remove a --force"
    logged "check branch=chore/remove-a head=chore/remove-a"
    [[ "$output" == *"real-install: package a 1.0.0 installed, manifests complete"* ]]
    [[ "$output" == *"real-install: package a 1.1.0 installed, manifests complete"* ]]
    [[ "$output" == *"real-install: package a added, updated and removed through git"* ]]
}

@test "package: an update to another version fails the step" {
    run_step STUB_UPDATE_TO=1.0.1
    [ "$status" -ne 0 ]
    [[ "$output" == *"a is at '1.0.1', expected 1.1.0"* ]]
    [[ "$output" == *"case package, failed"* ]]
}

@test "package: an installer not given VENDOR_PACKAGE fails the step" {
    run_step STUB_PKG_ENV=unset
    [ "$status" -ne 0 ]
    [[ "$output" == *"a's installer was not given VENDOR_REF=a/v1.0.0, VENDOR_PACKAGE=a"* ]]
}

@test "package: the root's tool.sh installed for a package fails the step" {
    run_step STUB_PKG_TOOL=root
    [ "$status" -ne 0 ]
    [[ "$output" == *"a's tool.sh is not a/tool.sh at 1.0.0"* ]]
}

@test "package: a registry without the package fails the step" {
    run_step STUB_PKG_RECORDS=other
    [ "$status" -ne 0 ]
    [[ "$output" == *".vendored/manifests/a.registry does not record repo and package"* ]]
}

@test "package: a file listed but missing fails the step" {
    run_step STUB_PKG_EXTRA_FILE=.vendored/pkg/a/missing
    [ "$status" -ne 0 ]
    [[ "$output" == *".vendored/pkg/a/missing (in .vendored/manifests/a.files) is missing"* ]]
}

@test "package: a manifest left by the removal fails the step" {
    run_step STUB_PKG_REMOVE_KEEPS=1
    [ "$status" -ne 0 ]
    [[ "$output" == *"a.registry was not removed"* ]]
}

@test "package-labelled: refused for a, a passed over, b and the root at 1.1.0" {
    run_step
    [ "$status" -eq 0 ]
    logged "/.git/vendor-suite:a] [--version] [1.1.0]"
    logged "/.git/vendor-suite:b] cwd="
    logged "/.git/vendor-suite] cwd="
    [[ "$output" == *"::error::a a/v1.1.0 is ruled out by a label"* ]]
    [[ "$output" == *"a: passed over a/v1.1.0 (newer than a/v1.0.0)"* ]]
    [[ "$output" == *"real-install: a/v1.1.0 refused for a only; b and the root at 1.1.0"* ]]
}

@test "package-labelled: the labelled version installed fails the step" {
    run_step STUB_LABEL_IGNORED=1
    [ "$status" -ne 0 ]
    [[ "$output" == *"a 1.1.0 (labelled) was not refused"* ]]
}

@test "package-labelled: a refusal that changes the tree fails the step" {
    run_step STUB_PKG_REFUSAL_CHANGES=1
    [ "$status" -ne 0 ]
    [[ "$output" == *"case package-labelled, failed"* ]]
    [[ "$output" == *"the refused install changed the working tree"* ]]
}

@test "package-labelled: the root at another version fails the step" {
    run_step STUB_ROOT_VERSION=1.0.0
    [ "$status" -ne 0 ]
    [[ "$output" == *"the root vendor is not at 1.1.0"* ]]
}

@test "package-override: one repository-URL override installs a and b at one commit" {
    run_step
    [ "$status" -eq 0 ]
    [[ "$output" == *"a: installing override suite-HEAD (suite-HEAD)"* ]]
    [[ "$output" == *"b: installing override suite-HEAD (suite-HEAD)"* ]]
    [[ "$output" == *"one repository-URL override installed a and b at suite-HEAD"* ]]
}

@test "package-override: a package the override does not reach fails the step" {
    run_step STUB_OVERRIDE_SKIPS=b
    [ "$status" -ne 0 ]
    [[ "$output" == *"expected in the output: b: installing override"* ]]
}

@test "package-bare: the bare address lists both packages and installs nothing" {
    run_step
    [ "$status" -eq 0 ]
    [[ "$output" == *"it releases packages: a, b"* ]]
    [[ "$output" == *"the bare address listed packages a and b, nothing installed"* ]]
}

@test "package-bare: a bare address that installs fails the step" {
    run_step STUB_BARE_INSTALLS=1
    [ "$status" -ne 0 ]
    [[ "$output" == *"the bare address of a packages-only repository installed"* ]]
}

@test "package-bare: a list without b fails the step" {
    run_step STUB_BARE_ONE=1
    [ "$status" -ne 0 ]
    [[ "$output" == *"expected in the output: .vendored/install file://"* ]]
}

# ── regenerate (gv-5bd7) ──────────────────────────────────────────────────

@test "regenerate cases run by name in both runs" {
    run_step CICD_WRITE_TOKEN="$SENTINEL"
    [ "$status" -eq 0 ]
    for name in regenerate regenerate-control; do
        [[ "$output" == *"real-install: anonymous run, case $name, passed"* ]]
        [[ "$output" == *"real-install: token (CICD_WRITE_TOKEN) run, case $name, passed"* ]]
    done
}

@test "regenerate: from 0.3.3 with git-cicd including the shipped jobs, the update regenerates the workflow" {
    run_step
    [ "$status" -eq 0 ]
    logged "release install.sh [0.3.3]"
    logged "register handover=0.3.3 version=0.3.3"
    logged "python3 [.vendored/install] [mangimangi/git-cicd]"
    logged "all overrides=https://github.com/mangimangi/git-vendored.git=$CHECKOUT_SHA no_regenerate="
    logged "all overrides=https://github.com/mangimangi/git-vendored.git=$CHECKOUT_SHA no_regenerate=1"
    logged "check branch=chore/install-git-vendored head=chore/install-git-vendored"
    [[ "$output" == *"all from git-vendored 0.3.3 to $CHECKOUT_SHA regenerated .github/workflows/git-cicd-manual-update-vendored.yml in the update's commit; git-cicd verify and the vendor check pass"* ]]
    [[ "$output" == *"without the regeneration, git-cicd verify fails after the same update (control)"* ]]
}

@test "regenerate: a release shipping this commit's jobs.json fails the step" {
    run_step STUB_SAME_JOBS=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored 0.3.3 ships the jobs.json of the commit under test: nothing to regenerate"* ]]
}

@test "regenerate: an update that does not regenerate fails the step" {
    run_step STUB_NO_REGEN=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"the update did not say that git-cicd generate changed .github/workflows/git-cicd-manual-update-vendored.yml"* ]]
    [[ "$output" == *"case regenerate, failed"* ]]
}

@test "regenerate: the workflow missing from the update's commit fails the step" {
    run_step STUB_COMMITTED=
    [ "$status" -eq 1 ]
    [[ "$output" == *".github/workflows/git-cicd-manual-update-vendored.yml is not in the update's commit"* ]]
}

@test "regenerate-control: verify passing without the regeneration fails the step" {
    run_step STUB_VERIFY_PASSES=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-cicd verify passes without the regeneration: the regenerate case proves nothing"* ]]
    [[ "$output" == *"case regenerate-control, failed"* ]]
}
