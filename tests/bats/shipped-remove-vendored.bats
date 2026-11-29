#!/usr/bin/env bats
# templates/remove-vendored.sh, as installed at
# .vendored/pkg/git-vendored/remove-vendored.sh: hands the remove-vendored
# job's CICD_INPUT_VENDOR to the repository's .vendored/remove (a stand-in)
# as one argv element with --pr, GH_TOKEN from CICD_WRITE_TOKEN when set; an
# empty vendor is refused.

load shipped-helpers

setup() { shipped_setup remove-vendored.sh .vendored/remove; }

@test "run from the root: the vendor reaches .vendored/remove there as one argument with --pr" {
    run_shipped CICD_INPUT_VENDOR=git-deps
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/remove [git-deps] [--pr]" ]
    logged "argc=2"
}

@test "no vendor input is refused and nothing runs" {
    run_shipped
    [ "$status" -eq 2 ]
    [[ "$output" == *"vendor input is required"* ]]
    [ ! -s "$STUB_LOG" ]
}

@test "an empty vendor input is refused and nothing runs" {
    run_shipped CICD_INPUT_VENDOR=
    [ "$status" -eq 2 ]
    [[ "$output" == *"vendor input is required"* ]]
    [ ! -s "$STUB_LOG" ]
}

@test "a value with spaces or shell characters is passed verbatim and nothing is executed" {
    run_shipped CICD_INPUT_VENDOR="$EVIL"
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/remove [$EVIL] [--pr]" ]
    logged "argc=2"
    nothing_executed
}

@test "a value starting with a dash stays one argument before --pr" {
    run_shipped CICD_INPUT_VENDOR="--force --help"
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "stand-in .vendored/remove [--force --help] [--pr]" ]
}

@test "CICD_WRITE_TOKEN reaches remove, becomes GH_TOKEN, and is not printed" {
    run_shipped CICD_INPUT_VENDOR=git-deps CICD_WRITE_TOKEN=secret-write-value \
        GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=secret-write-value github_token=workflow-token cicd_write_token=secret-write-value"
    [[ "$output" != *secret-write-value* ]]
}

@test "a refused run prints no token either" {
    run_shipped CICD_INPUT_VENDOR= CICD_WRITE_TOKEN=secret-write-value
    [ "$status" -ne 0 ]
    [[ "$output" != *secret-write-value* ]]
}

@test "without a write token, GH_TOKEN and GITHUB_TOKEN are left as they are" {
    run_shipped CICD_INPUT_VENDOR=git-deps GH_TOKEN=gh-token GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=gh-token github_token=workflow-token cicd_write_token=<unset>"
}

@test "an empty CICD_WRITE_TOKEN leaves GH_TOKEN unset" {
    run_shipped CICD_INPUT_VENDOR=git-deps CICD_WRITE_TOKEN= GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=<unset> github_token=workflow-token"
}

@test "the command's exit code is the step's exit code" {
    run_shipped CICD_INPUT_VENDOR=git-deps STUB_STATUS=3
    [ "$status" -eq 3 ]
}

@test "its comments say what it is, not git-deps or a cron run" {
    ! grep -qi "git-deps\|cron" "$ROOT/templates/remove-vendored.sh"
    grep -q "jobs.json" "$ROOT/templates/remove-vendored.sh"
}
