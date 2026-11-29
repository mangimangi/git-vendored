#!/usr/bin/env bats
# ci/remove-vendored.sh: hands the remove-vendored job's CICD_INPUT_VENDOR to
# the installed .vendored/remove as one argv element with --pr, with GH_TOKEN
# from CICD_WRITE_TOKEN when it is set; an empty vendor is refused.

load ci-helpers

setup() {
    ci_setup
    unset CICD_INPUT_VENDOR
    # The python3 stub (standing in for .vendored/remove) logs each argument
    # in [brackets], the argument count, then the token variables.
    cat > "$BIN/python3" <<'STUB'
#!/bin/bash
line="python3"
for a in "$@"; do line+=" [$a]"; done
printf '%s\n' "$line" >> "$STUB_LOG"
printf 'argc=%s\n' "$#" >> "$STUB_LOG"
printf 'gh_token=%s github_token=%s write_token=%s\n' "${GH_TOKEN-<unset>}" \
    "${GITHUB_TOKEN-<unset>}" "${CICD_WRITE_TOKEN-<unset>}" >> "$STUB_LOG"
exit "${STUB_REMOVE_STATUS:-0}"
STUB
    chmod +x "$BIN/python3"
}

run_remove() { run env PATH="$BIN" "$@" bash "$ROOT/ci/remove-vendored.sh"; }

first_line() { head -n 1 "$STUB_LOG"; }

@test "the vendor reaches .vendored/remove as one argument with --pr" {
    run_remove CICD_INPUT_VENDOR=git-deps
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "python3 [.vendored/remove] [git-deps] [--pr]" ]
    logged "argc=3"
}

@test "no vendor input is refused and nothing runs" {
    run_remove
    [ "$status" -ne 0 ]
    [[ "$output" == *"vendor input is required"* ]]
    [ ! -s "$STUB_LOG" ]
}

@test "an empty vendor input is refused and nothing runs" {
    run_remove CICD_INPUT_VENDOR=
    [ "$status" -ne 0 ]
    [[ "$output" == *"vendor input is required"* ]]
    [ ! -s "$STUB_LOG" ]
}

@test "a hostile input arrives verbatim as one argument and is not executed" {
    local evil='x y; touch pwned-semi $(touch pwned-subst) `touch pwned-tick` && echo hi'
    run_remove CICD_INPUT_VENDOR="$evil"
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "python3 [.vendored/remove] [$evil] [--pr]" ]
    logged "argc=3"
    [[ "$output" != *hi* ]]
    [ ! -e pwned-semi ]
    [ ! -e pwned-subst ]
    [ ! -e pwned-tick ]
    [ ! -e "$ROOT/pwned-semi" ]
    [ ! -e "$ROOT/pwned-subst" ]
    [ ! -e "$ROOT/pwned-tick" ]
}

@test "a value starting with a dash stays one argument before --pr" {
    run_remove CICD_INPUT_VENDOR="--help"
    [ "$status" -eq 0 ]
    [ "$(first_line)" = "python3 [.vendored/remove] [--help] [--pr]" ]
}

@test "CICD_WRITE_TOKEN reaches remove, becomes GH_TOKEN, and is never echoed" {
    run_remove CICD_INPUT_VENDOR=git-deps CICD_WRITE_TOKEN=secret-write-value \
        GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=secret-write-value github_token=workflow-token write_token=secret-write-value"
    [[ "$output" != *secret-write-value* ]]
}

@test "a refused run does not print the token either" {
    run_remove CICD_INPUT_VENDOR= CICD_WRITE_TOKEN=secret-write-value
    [ "$status" -ne 0 ]
    [[ "$output" != *secret-write-value* ]]
}

@test "without a write token, GH_TOKEN and GITHUB_TOKEN are left as they are" {
    run_remove CICD_INPUT_VENDOR=git-deps GH_TOKEN=gh-token GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=gh-token github_token=workflow-token write_token=<unset>"
}

@test "an empty CICD_WRITE_TOKEN leaves GH_TOKEN unset" {
    run_remove CICD_INPUT_VENDOR=git-deps CICD_WRITE_TOKEN= GITHUB_TOKEN=workflow-token
    [ "$status" -eq 0 ]
    logged "gh_token=<unset> github_token=workflow-token"
}

@test "remove's exit code is the step's exit code" {
    run_remove CICD_INPUT_VENDOR=git-deps STUB_REMOVE_STATUS=3
    [ "$status" -eq 3 ]
}
