#!/usr/bin/env bats
# templates/update-vendored.sh, as installed at
# .vendored/pkg/git-vendored/update-vendored.sh: hands the update-vendored
# job's CICD_INPUT_ values to the repository's .vendored/install (a stand-in)
# as argv elements, with GH_TOKEN from CICD_WRITE_TOKEN, else VENDOR_PAT (its
# old name, said once on stderr and passed on as CICD_WRITE_TOKEN).

load shipped-helpers

setup() { shipped_setup update-vendored.sh .vendored/install; }

@test "run from the root: .vendored/install there, all, latest, --pr --deps=install" {
    run_shipped
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/install [all] [--version] [latest] [--pr] [--deps=install]" ]
    logged "argc=5"
}

@test "empty inputs get the defaults" {
    run_shipped CICD_INPUT_VENDOR= CICD_INPUT_VERSION= CICD_INPUT_PRIVATE=
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/install [all] [--version] [latest] [--pr] [--deps=install]" ]
}

@test "each input reaches the command as one argument" {
    run_shipped CICD_INPUT_VENDOR=git-cicd CICD_INPUT_VERSION=0.0.5 CICD_INPUT_PRIVATE=false
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/install [git-cicd] [--version] [0.0.5] [--pr] [--deps=install]" ]
    logged "argc=5"
}

@test "private=true adds --private" {
    run_shipped CICD_INPUT_VENDOR=git-cicd CICD_INPUT_PRIVATE=true
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/install [git-cicd] [--version] [latest] [--pr] [--deps=install] [--private]" ]
    logged "argc=6"
}

@test "private other than true does not add --private" {
    local value
    for value in false TRUE yes 1 "true "; do
        : > "$STUB_LOG"
        run_shipped CICD_INPUT_PRIVATE="$value"
        [ "$status" -eq 0 ]
        ! logged "[--private]" || false
    done
}

@test "a value with spaces or shell characters is passed verbatim and nothing is executed" {
    run_shipped CICD_INPUT_VENDOR="$EVIL" CICD_INPUT_VERSION="$EVIL" CICD_INPUT_PRIVATE="$EVIL"
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/install [$EVIL] [--version] [$EVIL] [--pr] [--deps=install]" ]
    logged "argc=5"
    nothing_executed
}

@test "a value starting with a dash stays one argument in its place" {
    run_shipped CICD_INPUT_VENDOR=--help CICD_INPUT_VERSION="--pr --private"
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/install [--help] [--version] [--pr --private] [--pr] [--deps=install]" ]
}

@test "--allow-labelled is never passed, whatever the inputs" {
    local version
    for version in "" latest 0.0.33 "0.0.33 --allow-labelled"; do
        : > "$STUB_LOG"
        run_shipped CICD_INPUT_VENDOR=git-vendored CICD_INPUT_VERSION="$version"
        [ "$status" -eq 0 ]
        ! logged "[--allow-labelled]" || false
    done
}

@test "CICD_WRITE_TOKEN becomes GH_TOKEN, over VENDOR_PAT, and no token is printed" {
    run_shipped CICD_WRITE_TOKEN=secret-write-value VENDOR_PAT=secret-pat-value \
        GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=secret-write-value github_token=workflow-token cicd_write_token=secret-write-value"
    [[ "$output" != *secret-write-value* ]]
    [[ "$output" != *secret-pat-value* ]]
}

@test "VENDOR_PAT alone becomes GH_TOKEN and CICD_WRITE_TOKEN, is not printed, and is said once" {
    run_shipped VENDOR_PAT=secret-pat-value GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=secret-pat-value github_token=workflow-token cicd_write_token=secret-pat-value"
    [[ "$output" != *secret-pat-value* ]]
    [ "$(grep -c CICD_WRITE_TOKEN <<<"$output")" -eq 1 ]
    [[ "$output" == *"update-vendored: VENDOR_PAT is the old name of CICD_WRITE_TOKEN; it is still read for this release: use CICD_WRITE_TOKEN instead"* ]]
}

@test "CICD_WRITE_TOKEN alone: nothing is said about the old name" {
    run_shipped CICD_WRITE_TOKEN=secret-write-value
    [ "$status" -eq 0 ]
    logged "gh_token=secret-write-value github_token=<unset> cicd_write_token=secret-write-value"
    [[ "$output" != *VENDOR_PAT* ]]
}

@test "both write token names: the new one wins and nothing is said" {
    run_shipped CICD_WRITE_TOKEN=secret-write-value VENDOR_PAT=secret-pat-value
    [ "$status" -eq 0 ]
    logged "gh_token=secret-write-value github_token=<unset> cicd_write_token=secret-write-value"
    [[ "$output" != *VENDOR_PAT* ]]
}

@test "neither write token name: nothing is said" {
    run_shipped GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=<unset> github_token=workflow-token cicd_write_token=<unset>"
    [ -z "$output" ]
}

@test "a failing command prints no token either" {
    run_shipped CICD_WRITE_TOKEN=secret-write-value STUB_STATUS=3
    [ "$status" -eq 3 ]
    [[ "$output" != *secret-write-value* ]]
}

@test "without a write token, GH_TOKEN and GITHUB_TOKEN are left as they are" {
    run_shipped GH_TOKEN=gh-token GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=gh-token github_token=workflow-token cicd_write_token=<unset>"
}

@test "empty write tokens leave GH_TOKEN unset" {
    run_shipped CICD_WRITE_TOKEN= VENDOR_PAT= GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=<unset> github_token=workflow-token"
}

@test "the command's exit code is the step's exit code" {
    run_shipped STUB_STATUS=4
    [ "$status" -eq 4 ]
}

@test "its comments say what it is, not git-deps or a cron run" {
    ! grep -qi "git-deps\|cron" "$ROOT/templates/update-vendored.sh"
    grep -q "jobs.json" "$ROOT/templates/update-vendored.sh"
}
