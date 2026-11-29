# Shared setup for the bats tests of the step scripts git-vendored ships
# (templates/update-vendored.sh, templates/remove-vendored.sh; gv-2792).
#
# Each test makes a repository root in a temp dir, installs the script there
# as install.sh does (.vendored/pkg/git-vendored/<script>), and puts a
# stand-in for the command it runs at .vendored/install or .vendored/remove:
# a Python script that logs each argument in [brackets], the argument count,
# and the token variables to $STUB_LOG (a file, never the output), then
# exits $STUB_STATUS. python3 is the real one; PATH is otherwise limited.

load ci-helpers

# shipped_setup <script> <command>: e.g. update-vendored.sh .vendored/install
shipped_setup() {
    ci_setup
    unset CICD_INPUT_VENDOR CICD_INPUT_VERSION CICD_INPUT_PRIVATE
    ln -s "$REAL_PYTHON3" "$BIN/python3"
    SHIPPED=".vendored/pkg/git-vendored/$1"
    mkdir -p "$WORK/.vendored/pkg/git-vendored"
    cp "$ROOT/templates/$1" "$WORK/$SHIPPED"
    chmod +x "$WORK/$SHIPPED"
    cat > "$WORK/$2" <<'STANDIN'
import os, sys
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(" ".join(["stand-in", sys.argv[0]] + [f"[{a}]" for a in sys.argv[1:]]) + "\n")
    log.write(f"argc={len(sys.argv) - 1}\n")
    names = ("GH_TOKEN", "GITHUB_TOKEN", "CICD_WRITE_TOKEN")
    log.write(" ".join(f"{n.lower()}={os.environ.get(n, '<unset>')}" for n in names) + "\n")
sys.exit(int(os.environ.get("STUB_STATUS", "0")))
STANDIN
}

# run_shipped [VAR=value ...]: the installed script, run from the root.
run_shipped() { run env PATH="$BIN" "$@" "$WORK/$SHIPPED"; }

first_line() { head -n 1 "$STUB_LOG"; }

# The hostile value: spaces, ;, $( ), backticks and &&.
EVIL='x y; touch pwned-semi $(touch pwned-subst) `touch pwned-tick` && echo hi'

nothing_executed() {
    [[ "$output" != *hi* ]]
    local f
    for f in pwned-semi pwned-subst pwned-tick; do
        [ ! -e "$WORK/$f" ]
        [ ! -e "$ROOT/$f" ]
        [ ! -e "$WORK/.vendored/pkg/git-vendored/$f" ]
    done
}
