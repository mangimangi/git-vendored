#!/usr/bin/env bats
# ci/real-install.sh: a real install through git from inside the checkout,
# here with git, python3 and the candidate's install.sh stubbed (nothing
# reaches the network, nothing is installed). Checks the commands and pins,
# the anonymous and token runs, the copied extraheader, cleanup of the
# scratch, failures, that a sentinel token never reaches the output, and the
# three git-deps cases (absent, present, override) with their failures.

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
    "init -q .") mkdir -p .git ;;
    "rev-parse HEAD") echo "install-commit-sha" ;;
    "status --porcelain") [ -e .changed ] && echo " M changed" ;;
    "ls-remote https://github.com/mangimangi/git-vendored.git refs/heads/main")
        [ -n "${STUB_NO_HEAD:-}" ] || printf '%s\trefs/heads/main\n' "$HEAD_SHA" ;;
esac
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
case "$1" in
    -c) exec "$REAL_PYTHON3" "$@" ;;
    .vendored/install)
        case "$2 ${3:-} ${4:-}" in
            "mangimangi/git-deps --version 0.2.0")
                [ -n "${STUB_GD_FAIL:-}" ] && exit 6
                mkdir -p .vendored/pkg/git-deps
                printf '#!/bin/bash\necho "git-deps $*" >> "$STUB_LOG"\necho "{\\"format\\": 1, \\"version\\": \\"${STUB_GD_LATEST:-0.1.0}\\"}"\n' \
                    > .vendored/pkg/git-deps/git-deps
                chmod +x .vendored/pkg/git-deps/git-deps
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
        esac
        [ -z "${STUB_NO_NOTE:-}" ] && echo "::warning::git-deps not found (x): labels were not consulted; resolving versions from tags alone"
        version="$4"
        [ "$version" = "${STUB_FAIL_VERSION:-}" ] && exit 5
        mkdir -p .vendored/manifests .vendored/pkg/git-semver
        echo x > .vendored/pkg/git-semver/git-semver
        echo "${STUB_WRITE_VERSION:-$version}" > .vendored/manifests/git-semver.version
        echo "sha-$version" > .vendored/manifests/git-semver.commit
        printf '%s\n' .vendored/pkg/git-semver/git-semver ${STUB_EXTRA_FILE:-} \
            > .vendored/manifests/git-semver.files
        ;;
    */templates/install)
        echo "overrides=$GIT_DEPS_OVERRIDES" >> "$STUB_LOG"
        sha="${GIT_DEPS_OVERRIDES##*=}"
        if [ "${3:-}" = "--pr" ]; then
            [ -n "${STUB_PR_ALLOWED:-}" ] && exit 0
            echo "::error::--pr is refused while GIT_DEPS_OVERRIDES is set: x"
            exit 1
        fi
        mkdir -p .vendored/manifests
        echo "${STUB_OVERRIDE_RECORDS:-$sha}" > .vendored/manifests/git-vendored.version
        echo "$sha" > .vendored/manifests/git-vendored.commit
        echo "::warning::git-vendored: installing override $sha ($sha), not a release; labels not consulted"
        ;;
    .vendored/check)
        echo "check branch=$CICD_SOURCE_BRANCH head=$GITHUB_HEAD_REF" >> "$STUB_LOG"
        exit "${STUB_CHECK_STATUS:-0}"
        ;;
esac
exit 0
STUB
    chmod +x "$BIN/git" "$BIN/python3"
    export HEAD_SHA="0123456789abcdef0123456789abcdef01234567"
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
    [ "$(count 'python3 [.vendored/install]')" -eq 6 ]
    ! logged "gh_token=$SENTINEL"
    [ "$(count 'gh_token=<unset> others=')" -eq 10 ]
    [ "$(count 'commit -q -m')" -eq 7 ]
    [ "$(count 'install.sh [7.8.9]')" -eq 3 ]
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
    [ "$(count 'gh_token=<unset> others=')" -eq 10 ]
    [ "$(count "gh_token=$SENTINEL others=")" -eq 10 ]
    ! logged "others=outer"
    [ "$(count 'install.sh [7.8.9]')" -eq 6 ]
    no_scratch_left
}

@test "an empty CICD_WRITE_TOKEN: anonymous run only" {
    run_step CICD_WRITE_TOKEN=
    [ "$status" -eq 0 ]
    [[ "$output" == *"anonymous run only"* ]]
    [ "$(count 'install.sh [7.8.9]')" -eq 3 ]
}

@test "the checkout's extraheader is copied into the scratch, its value never printed" {
    run_step CICD_WRITE_TOKEN="$SENTINEL"
    [ "$status" -eq 0 ]
    logged "git -C $WORK get-regexp"
    [ "$(wc -l < "$STUB_GIT_CONFIG")" -eq 6 ]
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
    [[ "$output" == *"::error::real-install: anonymous run, git-deps absent, failed (exit 1)"* ]]
    ! logged "[git-semver] [--version] [0.2.0]"
    [ "$(count 'install.sh [7.8.9]')" -eq 1 ]
    [[ "$output" != *"$SENTINEL"* ]]
    no_scratch_left
}

@test "a failing update fails the step" {
    run_step STUB_FAIL_VERSION=0.2.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"anonymous run, git-deps absent, failed"* ]]
    ! logged "[.vendored/check]"
    no_scratch_left
}

@test "a failing bootstrap fails the step" {
    run_step STUB_BOOTSTRAP_STATUS=2
    [ "$status" -eq 1 ]
    ! logged "python3 [.vendored/install]"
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
    [[ "$output" == *"anonymous run, git-deps absent, failed (exit 1)"* ]]
    no_scratch_left
}

# ── the git-deps cases ────────────────────────────────────────────────────

@test "absent: the install says labels were not consulted, else the step fails" {
    run_step
    [ "$status" -eq 0 ]
    [[ "$output" == *"labels were not consulted"* ]]
    run_step STUB_NO_NOTE=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"expected in the output: labels were not consulted"* ]]
    no_scratch_left
}

@test "present: git-deps 0.2.0 installed, 0.0.33 refused, latest is git-deps's answer" {
    run_step
    [ "$status" -eq 0 ]
    logged "python3 [.vendored/install] [mangimangi/git-deps] [--version] [0.2.0]"
    logged "python3 [.vendored/install] [git-vendored] [--version] [0.0.33]"
    logged "python3 [.vendored/install] [git-vendored] cwd="
    logged "git-deps resolve --source git:https://github.com/mangimangi/git-vendored.git --json"
    [[ "$output" == *"git-vendored 0.0.33 refused, nothing changed"* ]]
    [[ "$output" == *"latest git-vendored is 0.1.0, past the labelled history"* ]]
    [[ "$output" == *"anonymous run, git-deps present, passed"* ]]
}

@test "present: a failing git-deps install fails the step" {
    run_step STUB_GD_FAIL=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-deps present, failed (exit 6)"* ]]
    no_scratch_left
}

@test "present: 0.0.33 not refused fails the step" {
    run_step STUB_NOT_REFUSED=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored 0.0.33 (labelled) was not refused"* ]]
}

@test "present: a refusal that changes the tree fails the step" {
    run_step STUB_REFUSAL_CHANGES=1
    [ "$status" -eq 1 ]
    [[ "$output" == *"the refused install changed the working tree"* ]]
}

@test "present: latest installing a labelled version fails the step" {
    run_step STUB_GV_INSTALLS=0.0.32 STUB_GD_LATEST=0.0.32
    [ "$status" -eq 1 ]
    [[ "$output" == *"latest installed the labelled git-vendored 0.0.32"* ]]
}

@test "present: latest other than git-deps's answer fails the step" {
    run_step STUB_GV_INSTALLS=0.1.0 STUB_GD_LATEST=0.2.0
    [ "$status" -eq 1 ]
    [[ "$output" == *"git-vendored is at 0.1.0, git-deps resolves 0.2.0"* ]]
}

@test "override: --pr refused, then installed at the head of main's sha" {
    run_step
    [ "$status" -eq 0 ]
    logged "git ls-remote https://github.com/mangimangi/git-vendored.git refs/heads/main"
    logged "python3 [$WORK/templates/install] [git-vendored] [--pr]"
    logged "python3 [$WORK/templates/install] [git-vendored] cwd="
    logged "overrides=https://github.com/mangimangi/git-vendored.git=$HEAD_SHA"
    [[ "$output" == *"git-vendored installed at override $HEAD_SHA"* ]]
    [[ "$output" == *"anonymous run, git-deps override, passed"* ]]
    # The override is never set for the other cases' installs.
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
