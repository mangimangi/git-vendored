# PYTHONUNBUFFERED in the session container hides buffering bugs CI hits

> Captured: 2026-11-28

## What was happening

Solo session for gv-de3f: reproducing the `Real Install / git-vendored:real-install` failure from #155. `GITHUB_ACTIONS=true bash ci/real-install.sh` passed locally, even though CI failed with `expected in the output: installing override <sha> (<sha>)`. Only `env -u PYTHONUNBUFFERED ...` reproduced it. The cause was `_maybe_reexec`'s `os.execv`, which drops Python's buffered stdout when stdout is a file.

## Headache

The session container sets PYTHONUNBUFFERED=1, which hides output-buffering bugs that CI hits (gv-de3f: os.execv dropped buffered stdout; ci/real-install.sh passed locally until run with env -u PYTHONUNBUFFERED). ci/real-install.sh or ci/test.sh could unset it so local runs match the runner.
