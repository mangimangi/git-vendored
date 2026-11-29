# real-install's override-to-HEAD cases need the commit on GitHub

> Captured: 2026-11-29

## What was happening

Implementing gv-4842.5 (restating `ci/real-install.sh`). Running the script locally as CI runs it, the new `legacy` case failed: the 0.2.3 handover (via git-deps) could not resolve `GIT_DEPS_OVERRIDES=https://github.com/mangimangi/git-vendored.git=<local HEAD>` — "has no branch, tag or commit '<sha>'" — because the commit was not pushed. `upgrade` and `unreadable` have the same dependency.

## Headache

real-install's legacy, upgrade and unreadable cases override git-vendored to the checkout's HEAD by its GitHub URL, so run locally on an unpushed commit they cannot fetch it and fail; only CI on a pushed PR head can run the whole script. A local mode (e.g. overriding to a file:// mirror of the checkout, or skipping those cases with a clear note) would let ci/real-install.sh be run as CI runs it before pushing (seen in gv-4842.5).
